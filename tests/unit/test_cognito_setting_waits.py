"""The isolation run waits for a pool setting by name, and never asks a check's call twice.

Owner, 2026-12-14. In one run of that evening the replica's check "the invited user sets it
up once and is signed in" was refused `SoftwareTokenMFANotFoundException`; the run after it
passed. CloudTrail has the refused call: `AssociateSoftwareToken`, six seconds after the
replica's authenticator-app setting was first made. The check after it passed although no
sign-in had been made.

Held here, against stand-ins and a clock the tests move:

- the wait before the MFA rehearsals (`setting_in_effect`): only the pool's own "not enabled"
  answer is waited out, only up to its limit, and the failure names the condition;
- a move of the MFA mode is read back until it holds, with a limit;
- inside a rehearsal every call is made once: the refusal of that evening fails its check,
  names the call, and the trigger-rule check after it is not judged.
"""

from __future__ import annotations

from pathlib import Path
from typing import Any

import pytest
from botocore.exceptions import ClientError

from assay_api import cognito_pre_token
from tests.isolation import cognito_clients as checks
from tests.unit.test_cognito_invited_user_checks import Cognito, failing, refused

NOT_ENABLED = "SoftwareTokenMFANotFoundException"
SET_UP = "replica: the invited user sets it up once and is signed in"
SAYS_PASSED = "replica: the pre-token trigger's rule says that user's session passed MFA"


class Clock:
    def __init__(self) -> None:
        self.now = 1000.0
        self.pauses: list[float] = []

    def sleep(self, seconds: float) -> None:
        self.pauses.append(seconds)
        self.now += seconds


@pytest.fixture
def clock(monkeypatch: pytest.MonkeyPatch) -> Clock:
    moved = Clock()
    monkeypatch.setattr(checks, "_now", lambda: moved.now)
    monkeypatch.setattr("tests.isolation.cognito_clients.time.sleep", moved.sleep)
    return moved


class Signed:
    """A signed-in user's own client: `AssociateSoftwareToken` answers from a script, then
    is answered for good. An entry of the script is an error's code, or None for an answer."""

    def __init__(self, *script: str | None) -> None:
        self.script = list(script)
        self.calls: list[str] = []

    def associate_software_token(self, *, AccessToken: str) -> dict[str, Any]:
        self.calls.append(AccessToken)
        code = self.script.pop(0) if self.script else None
        if code is not None:
            raise refused(code)
        return {"SecretCode": "GEZDGNBVGY3TQOJQ"}


def test_a_setting_that_is_in_effect_is_seen_after_five_answers_in_a_row(clock: Clock) -> None:
    user = Signed()
    check = checks.setting_in_effect(user, "the-access-token")
    assert check.ok and (check.expected, check.outcome) == ("in_effect", "in_effect")
    assert check.check == "replica: Cognito acts on the authenticator-app setting before it is used"
    assert (
        user.calls
        == ["the-access-token"] * checks.SETTING_ANSWERS_IN_A_ROW
        == ["the-access-token"] * 5
    )
    assert check.note == "waited 4 seconds; refused as not enabled 0 times"


def test_the_pools_not_enabled_answer_is_waited_out_and_counted(clock: Clock) -> None:
    """What that evening's run met: refused for a while, then answered."""
    user = Signed(NOT_ENABLED, NOT_ENABLED, NOT_ENABLED)
    check = checks.setting_in_effect(user, "t")
    assert check.ok
    assert len(user.calls) == 8
    assert check.note == "waited 7 seconds; refused as not enabled 3 times"


def test_the_answers_must_be_in_a_row(clock: Clock) -> None:
    """Four answers and then a refusal are not five: a part of Cognito still lacks it."""
    user = Signed(None, None, None, None, NOT_ENABLED)
    check = checks.setting_in_effect(user, "t")
    assert check.ok
    assert len(user.calls) == 4 + 1 + 5


def test_a_setting_that_never_comes_fails_at_the_limit_and_names_the_condition(
    clock: Clock,
) -> None:
    user = Signed(*[NOT_ENABLED] * 1000)
    check = checks.setting_in_effect(user, "t")
    assert not check.ok
    assert check.outcome == (
        "never: AssociateSoftwareToken was not answered 5 times in a row within 60 seconds; "
        "Cognito still answered SoftwareTokenMFANotFoundException"
    )
    # A call a second, up to the limit and no further.
    assert len(user.calls) == 61
    assert checks.SETTING_WAIT_SECONDS == 60 and checks.WAIT_STEP_SECONDS == 1


@pytest.mark.parametrize(
    "other", ["NotAuthorizedException", "InvalidParameterException", "TooManyRequestsException"]
)
def test_any_other_refusal_is_not_waited_out(clock: Clock, other: str) -> None:
    """Only the pool's "not enabled" answer is a matter of time. Anything else is a refusal:
    the wait ends with it, at the first call, and nothing is asked again."""
    user = Signed(other)
    check = checks.setting_in_effect(user, "t")
    assert check.outcome == f"refused:{other} at AssociateSoftwareToken"
    assert len(user.calls) == 1 and clock.pauses == []
    late = Signed(None, None, other)
    assert checks.setting_in_effect(late, "t").outcome == (
        f"refused:{other} at AssociateSoftwareToken"
    )
    assert len(late.calls) == 3


def test_a_note_is_printed_and_never_judged() -> None:
    plain = checks.Check("a", "x", "x")
    noted = checks.Check("a", "x", "x", note="waited 4 seconds")
    assert plain == noted and plain.ok and noted.ok
    assert "note" not in noted.as_dict()
    script = (
        Path(checks.__file__).resolve().parents[2] / "scripts" / "run_isolation.py"
    ).read_text(encoding="utf-8")
    assert 'f" [{check.note}]" if check.note else ""' in script


# --- A move of the MFA mode ------------------------------------------------------------------


class Pool:
    """A pool whose mode reads stale for a number of reads after a move."""

    def __init__(self, *, stale_reads: int = 0, refuses: str | None = None) -> None:
        self.mode, self.before = "OPTIONAL", "OPTIONAL"
        self.stale_reads, self.refuses = stale_reads, refuses
        self.sets = self.reads = 0

    def set_user_pool_mfa_config(self, *, UserPoolId: str, **config: Any) -> dict[str, Any]:
        self.sets += 1
        if self.refuses:
            raise refused(self.refuses)
        assert config["SoftwareTokenMfaConfiguration"] == {"Enabled": True}
        self.before, self.mode = self.mode, config["MfaConfiguration"]
        return {}

    def get_user_pool_mfa_config(self, *, UserPoolId: str) -> dict[str, Any]:
        self.reads += 1
        stale = self.reads <= self.stale_reads
        return {"MfaConfiguration": self.before if stale else self.mode}


def test_a_move_is_read_back_three_times_in_a_row(clock: Clock) -> None:
    pool = Pool()
    assert checks._mfa_move(pool, "pool", "ON") == "accepted"
    assert (pool.sets, pool.reads) == (1, 3) == (1, checks.MODE_READS_IN_A_ROW)


def test_a_move_that_reads_stale_at_first_is_waited_for(clock: Clock) -> None:
    pool = Pool(stale_reads=4)
    assert checks._mfa_move(pool, "pool", "ON") == "accepted"
    assert (pool.sets, pool.reads) == (1, 7)


def test_a_move_that_never_reads_back_fails_at_the_limit_and_says_so(clock: Clock) -> None:
    pool = Pool(stale_reads=10_000)
    assert checks._mfa_move(pool, "pool", "ON") == (
        "reads:OPTIONAL (the pool did not read ON 3 times in a row within 30 seconds of the move)"
    )
    assert pool.sets == 1 and pool.reads == 31


def test_a_refused_move_is_reported_at_once_and_never_asked_again(clock: Clock) -> None:
    pool = Pool(refuses="InvalidParameterException")
    assert checks._mfa_move(pool, "pool", "ON") == "refused:InvalidParameterException"
    assert (pool.sets, pool.reads) == (1, 0) and clock.pauses == []


# --- Inside a rehearsal: every call once -----------------------------------------------------


class NotReady(Cognito):
    """The pool of that evening's failed run: the set-up's first call is refused as not
    enabled, however often it is asked."""

    def __init__(self, at: str) -> None:
        super().__init__()
        self.at = at
        self.asked: dict[str, int] = {"associate": 0, "verify": 0}

    def associate_software_token(self, *, Session: str) -> dict[str, Any]:
        self.asked["associate"] += 1
        if self.at == "associate":
            raise refused(NOT_ENABLED)
        return super().associate_software_token(Session=Session)

    def verify_software_token(self, *, Session: str, UserCode: str) -> dict[str, Any]:
        self.asked["verify"] += 1
        if self.at == "verify":
            raise refused(NOT_ENABLED)
        return super().verify_software_token(Session=Session, UserCode=UserCode)


def rehearse(pool: Cognito) -> list[checks.Check]:
    return checks.invited_user_rehearsal(
        pool,
        pool,
        pool_id="pool",
        client_id="client",
        tenant_attribute="custom:tenant_id",
        rule=cognito_pre_token.passed_mfa,
    )


@pytest.mark.parametrize(
    ("at", "call", "asked"),
    [
        ("associate", "AssociateSoftwareToken", {"associate": 1, "verify": 0}),
        ("verify", "VerifySoftwareToken", {"associate": 1, "verify": 1}),
    ],
)
def test_the_refusal_of_that_evening_fails_two_checks_by_name_and_is_asked_once(
    clock: Clock, at: str, call: str, asked: dict[str, int]
) -> None:
    """The set-up's check names the call that was refused. The check after it, which passed
    that evening with no sign-in made, is not judged and says why. Nothing is asked twice."""
    pool = NotReady(at)
    assert failing(rehearse(pool)) == [
        f"{SET_UP}: expected signed_in, was refused:{NOT_ENABLED} at {call}",
        f"{SAYS_PASSED}: expected passed_mfa, was not_judged: the set-up did not end in a "
        f"sign-in (refused:{NOT_ENABLED} at {call})",
    ]
    assert pool.asked == asked


def test_the_rule_is_not_asked_when_no_sign_in_was_completed(clock: Clock) -> None:
    asked: list[str] = []

    def rule(pool_id: str, username: str, client: Any) -> tuple[bool, str]:
        asked.append(username)
        return True, "pool_requires_mfa"

    pool = NotReady("associate")
    found = checks.invited_user_rehearsal(
        pool,
        pool,
        pool_id="pool",
        client_id="client",
        tenant_attribute="custom:tenant_id",
        rule=rule,
    )
    # Asked of the two users of the backstop, never of the invited user who was not signed in.
    assert len(asked) == 2 and not [name for name in asked if name.startswith("invited-")]
    # (This stand-in rule says "passed" of everyone, so the backstop's two checks fail too.)
    assert [c.check for c in found if not c.ok][:2] == [SET_UP, SAYS_PASSED]


def test_a_set_up_that_is_refused_at_the_challenge_names_that_call(clock: Clock) -> None:
    class Signer:
        def associate_software_token(self, *, Session: str) -> dict[str, Any]:
            return {"SecretCode": "GEZDGNBVGY3TQOJQ", "Session": "associated"}

        def verify_software_token(self, *, Session: str, UserCode: str) -> dict[str, Any]:
            return {"Session": "verified"}

    def finish(session: str) -> dict[str, Any]:
        assert session == "verified"
        raise ClientError({"Error": {"Code": "NotAuthorizedException"}}, "RespondToAuthChallenge")

    assert checks._set_up_app(Signer(), "setup", finish) == (
        "refused:NotAuthorizedException at RespondToAuthChallenge",
        {},
    )
    assert checks._set_up_app(Signer(), "setup", lambda s: {"ChallengeName": "SMS_MFA"})[0] == (
        "challenge:SMS_MFA"
    )


# --- Where the run makes the setting, and where it waits -------------------------------------


def test_the_replica_has_the_setting_from_the_start_and_the_wait_comes_before_the_rehearsals() -> (
    None
):
    """Read from the source: `replica_attempt` needs Cognito itself. The setting is the first
    thing made on a new replica, the refresh checks (some fifteen seconds) lie between it
    and its first use, and the wait stands directly before the first rehearsal."""
    source = Path(checks.__file__).read_text(encoding="utf-8")
    body = source[source.index("def replica_attempt(") : source.index("\ndef run(")]
    order = [
        body.index("cognito.set_user_pool_mfa_config("),
        body.index("cognito.create_user_pool_client("),
        body.index("checks += refresh_checks("),
        body.index("checks.append(setting_in_effect(as_user, token))"),
        body.index("checks += mfa_rehearsal("),
        body.index("checks += invited_user_rehearsal("),
    ]
    assert order == sorted(order)
    assert body.count("cognito.set_user_pool_mfa_config(") == 1
    # No retry of a rehearsal's own call anywhere: the only loops are the two named waits.
    assert source.count("while True:") == 2
