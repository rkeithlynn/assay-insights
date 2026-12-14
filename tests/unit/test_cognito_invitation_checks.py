"""The isolation run's checks for the invitation email (owner, 2026-12-14).

AWS's API reference says a custom invitation message is "allowed only if EmailSendingAccount
is DEVELOPER" (SES), and the pools use Cognito's built-in sender. So before a deploy changes
a real pool, the replica shows what Cognito does: `scripts/run_isolation.py --replica-only`.
Here the checks run against stand-ins: they pass for a Cognito that accepts and stores the
text, and fail by name for one that refuses it, changes it, or was never given it.
"""

from __future__ import annotations

from pathlib import Path
from typing import Any

import pytest

from assay_infra import invitation
from tests.isolation import cognito_clients as checks
from tests.unit.test_cognito_invited_user_checks import failing, refused

ROOT = Path(checks.__file__).resolve().parents[2]


def write(sign_in_url: str, days: int) -> dict[str, str]:
    return invitation.write(sign_in_url, days).as_cognito()


def pool_of(days: int = 7, stored: dict[str, str] | None = None) -> dict[str, Any]:
    admin: dict[str, Any] = {"AllowAdminCreateUserOnly": True, "UnusedAccountValidityDays": days}
    if stored is not None:
        admin["InviteMessageTemplate"] = stored
    return {
        "AdminCreateUserConfig": admin,
        "EmailConfiguration": {"EmailSendingAccount": "COGNITO_DEFAULT"},
        "Policies": {"PasswordPolicy": {"TemporaryPasswordValidityDays": days}},
    }


class Deployed:
    """Two deployed pools, each with its portal client. Reads only."""

    def __init__(self, pools: dict[str, dict[str, Any]], hosts: dict[str, str]) -> None:
        self.pools, self.hosts = pools, hosts
        self.calls: list[str] = []

    def describe_user_pool(self, *, UserPoolId: str) -> dict[str, Any]:
        self.calls.append("describe_user_pool")
        return {"UserPool": self.pools[UserPoolId]}

    def describe_user_pool_client(self, *, UserPoolId: str, ClientId: str) -> dict[str, Any]:
        self.calls.append("describe_user_pool_client")
        host = self.hosts[UserPoolId]
        return {"UserPoolClient": {"CallbackURLs": [f"https://{host}/auth/callback"]}}


HOSTS = {"t-pool": "portal.example.test", "p-pool": "admin.example.test"}
CLIENTS = {"tenant": ("t-pool", "t-client"), "platform": ("p-pool", "p-client")}
TENANT = "tenant pool: the invitation is the program's, with its portal's address and its own days"
PLATFORM = TENANT.replace("tenant", "platform")


def test_each_deployed_pools_invitation_is_built_from_its_own_address_and_days() -> None:
    cognito = Deployed(
        {
            "t-pool": pool_of(7, write("https://portal.example.test/", 7)),
            "p-pool": pool_of(3, write("https://admin.example.test/", 3)),
        },
        HOSTS,
    )
    found = checks.deployed_invitations(cognito, CLIENTS, write)
    assert [c.check for c in found] == [PLATFORM, TENANT]
    assert failing(found) == []
    assert set(cognito.calls) == {"describe_user_pool", "describe_user_pool_client"}


def test_a_pool_that_was_never_given_the_invitation_fails_by_name() -> None:
    """Both pools before the deploy that carries it."""
    cognito = Deployed({"t-pool": pool_of(), "p-pool": pool_of()}, HOSTS)
    assert failing(checks.deployed_invitations(cognito, CLIENTS, write)) == [
        f"{PLATFORM}: expected as_written, was no invitation of its own",
        f"{TENANT}: expected as_written, was no invitation of its own",
    ]


def test_another_portals_address_or_other_days_fail_by_the_field_that_differs() -> None:
    cognito = Deployed(
        {
            # The admin portal's link in the tenant pool's invitation.
            "t-pool": pool_of(7, write("https://admin.example.test/", 7)),
            # Days that are not the pool's own, and another subject.
            "p-pool": pool_of(7, write("https://admin.example.test/", 3) | {"EmailSubject": "Hi"}),
        },
        HOSTS,
    )
    assert failing(checks.deployed_invitations(cognito, CLIENTS, write)) == [
        f"{PLATFORM}: expected as_written, was differs in EmailMessage, EmailSubject",
        f"{TENANT}: expected as_written, was differs in EmailMessage",
    ]


# --- The replica ------------------------------------------------------------------------------


class Replica:
    """A new replica pool. `refuses`: Cognito's refusal of the update. `stores`: what it does
    to the text it is handed. `sender`: how the pool sends email."""

    def __init__(
        self,
        *,
        refuses: str | None = None,
        stores: Any = lambda template: template,
        sender: str = "COGNITO_DEFAULT",
    ) -> None:
        self.pool = pool_of()
        self.pool["EmailConfiguration"] = {"EmailSendingAccount": sender}
        self.refuses, self.stores = refuses, stores
        self.updates: list[dict[str, Any]] = []

    def update_user_pool(self, **request: Any) -> dict[str, Any]:
        self.updates.append(request)
        if self.refuses:
            raise refused(self.refuses)
        template = request["AdminCreateUserConfig"]["InviteMessageTemplate"]
        self.pool["AdminCreateUserConfig"] = {
            "AllowAdminCreateUserOnly": True,
            "InviteMessageTemplate": self.stores(dict(template)),
        }
        return {}

    def describe_user_pool(self, *, UserPoolId: str) -> dict[str, Any]:
        return {"UserPool": self.pool}


WANTED = write("https://portal.example.test/", 7)
SENDER = "replica: sends email with Cognito's built-in sender, as the deployed pools do"
ACCEPTS = "replica: Cognito accepts the invitation in place with that sender"
STORES = "replica: Cognito stores the invitation as it was written"


def rehearse(replica: Replica) -> list[checks.Check]:
    return checks.invitation_rehearsal(replica, pool_id="replica", invitation=WANTED)


def test_a_cognito_that_accepts_and_stores_the_invitation_passes_and_is_asked_once() -> None:
    replica = Replica()
    found = rehearse(replica)
    assert [c.check for c in found] == [SENDER, ACCEPTS, STORES]
    assert failing(found) == []
    # One update, in place, of the invitation and nothing else of the pool's own.
    assert replica.updates == [
        {
            "UserPoolId": "replica",
            "DeletionProtection": "INACTIVE",
            "AdminCreateUserConfig": {
                "AllowAdminCreateUserOnly": True,
                "InviteMessageTemplate": WANTED,
            },
        }
    ]


def test_a_cognito_that_refuses_a_custom_message_with_its_own_sender_fails_by_name() -> None:
    """What AWS's API reference says would happen. Asked once: a refusal is not retried."""
    replica = Replica(refuses="InvalidParameterException")
    assert failing(rehearse(replica)) == [
        f"{ACCEPTS}: expected accepted, was refused:InvalidParameterException",
        f"{STORES}: expected as_written, was no invitation of its own",
    ]
    assert len(replica.updates) == 1


@pytest.mark.parametrize(
    ("stores", "differs"),
    [
        (lambda t: t | {"EmailMessage": t["EmailMessage"].replace("\n", " ")}, "EmailMessage"),
        (lambda t: t | {"EmailMessage": t["EmailMessage"] + "."}, "EmailMessage"),
        (lambda t: {k: v for k, v in t.items() if k != "SMSMessage"}, "SMSMessage"),
        (lambda t: t | {"EmailSubject": "Your temporary password"}, "EmailSubject"),
    ],
)
def test_a_cognito_that_changes_the_text_it_stores_fails_by_the_field(
    stores: Any, differs: str
) -> None:
    """A line break taken out would put text after a placeholder on its line."""
    assert failing(rehearse(Replica(stores=stores))) == [
        f"{STORES}: expected as_written, was differs in {differs}"
    ]


def test_a_replica_with_another_sender_would_prove_nothing_and_fails() -> None:
    assert failing(rehearse(Replica(sender="DEVELOPER"))) == [
        f"{SENDER}: expected COGNITO_DEFAULT, was DEVELOPER"
    ]


# --- Where the run makes them ----------------------------------------------------------------


def test_the_replicas_invitation_is_the_tenant_pools_own_and_is_set_before_anything_else() -> None:
    """Read from the source: `replica_attempt` needs Cognito itself. `UpdateUserPool` puts
    every setting it is not given back to its default, so the rehearsal comes while the
    replica has none of its own: before its MFA setting and before its client."""
    source = Path(checks.__file__).read_text(encoding="utf-8")
    body = source[source.index("def replica_attempt(") : source.index("\ndef run(")]
    order = [
        body.index("checks += invitation_rehearsal("),
        body.index("cognito.set_user_pool_mfa_config("),
        body.index("cognito.create_user_pool_client("),
    ]
    assert order == sorted(order)
    assert "invitation=_pools_invitation(real_pool, real_client, invitation)," in body
    assert source.count("update_user_pool(") == 1
    # The module is also in the isolation Lambda's image, which has no infra code.
    top = [line for line in source.splitlines() if line.startswith(("import ", "from "))]
    assert not [line for line in top if "assay_infra" in line]


def test_the_script_hands_the_programs_text_over_and_can_run_the_replica_alone() -> None:
    script = (ROOT / "scripts" / "run_isolation.py").read_text(encoding="utf-8")
    assert "from assay_infra import invitation\n" in script
    assert "    return invitation.write(sign_in_url, days).as_cognito()\n" in script
    assert script.count("invitation=written_invitation,") == 2
    assert '"--replica-only",' in script
    # The replica alone: decided before anything deployed is asked or anything billed runs.
    main = script[script.index("def main() -> int:") :]
    assert main.index("if args.replica_only:") < main.index("run_endpoint_check_bucket(")
    alone = script[script.index("def run_replica_only(") : script.index("def run_api_bedrock(")]
    assert "cognito_clients.replica_attempt(" in alone
    for other in ("run_tests(", "run_probe(", "run_worker_probe(", "invoke_runner(", "lambda"):
        assert other not in alone, other


def test_the_address_is_the_clients_own_callback_host_and_the_days_the_pools_own() -> None:
    pool = pool_of(5)
    client = {"CallbackURLs": ["https://portal.example.test/auth/callback"]}
    assert checks._pools_invitation(pool, client, write) == write("https://portal.example.test/", 5)
    # A client with no callback address cannot be written an invitation: it raises, loudly.
    with pytest.raises(ValueError, match="sign-in address"):
        checks._pools_invitation(pool, {"CallbackURLs": []}, write)
