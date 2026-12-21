"""The invitation email (owner, 2026-12-14): its words, and the rule that nothing follows the
username or the temporary password on its line.

A new user had pasted the temporary password where the authenticator app's six digits belong:
Cognito's own sentence ran "... and temporary password is <password>.", Gmail offered the
password as a "code" to copy, and the full stop was copied with it.
"""

from __future__ import annotations

from pathlib import Path
from typing import Any

import pulumi
import pytest

from assay_infra import auth, invitation
from assay_infra.config import AuthConfig, build_dns
from tests.unit.conftest import ACCOUNT_ID, REGION, SIGN_IN_ARGS, after_settled, registered

URL = "https://portal.example.test/"
ADMIN_URL = "https://admin.example.test/"
# Each pool's own sign-in host: where Cognito's pages are, and what an authenticator app
# names its entry after (owner, 2026-12-19).
HOST = "signin.example.test"
ADMIN_HOST = "admin-signin.example.test"


def written(url: str = URL, days: int = 7, host: str = HOST) -> invitation.Invitation:
    return invitation.write(url, days, host)


def test_the_words_are_the_owners() -> None:
    """Line for line as a reader sees it, for the tenant portal and seven days."""
    assert invitation.SUBJECT == "Your Assay Insights account is ready"
    assert invitation.as_read(written().email_message).splitlines() == [
        "You have been invited to Assay Insights.",
        "Sign in here:",
        "https://portal.example.test/",
        "Email: {username}",
        "Temporary password: {####}",
        "",
        "What happens next:",
        "",
        "You choose a new password. The temporary password above works once and expires in 7 days.",
        "You set up an authenticator app on your phone (for example Microsoft Authenticator, "
        "Google Authenticator or 1Password). The page shows a QR code to scan. Your app will "
        'list it as "signin.example.test" followed by a long ID. Most apps let you rename it '
        "to Assay Insights.",
        "You type the 6-digit code from that app. That code is not in this email.",
        "",
        "After that, each sign-in asks for your password and a 6-digit code from the app.",
        "If you did not expect this invitation, you can ignore this email.",
    ]


def test_the_three_steps_are_a_numbered_list_and_the_address_is_a_link_on_its_own_line() -> None:
    message = written().email_message
    assert message.count("<li>") == message.count("</li>") == 3
    assert message.index("<ol>") < message.index("<li>") < message.index("</ol>")
    # The link is the whole of its line, and what it shows is where it goes.
    assert f'<br><a href="{URL}">{URL}</a></p>' in message.splitlines()
    assert message.count("<a ") == 1 and message.count("http") == 2


@pytest.mark.parametrize("placeholder", invitation.PLACEHOLDERS)
@pytest.mark.parametrize("url", [URL, ADMIN_URL])
def test_nothing_follows_either_placeholder_on_its_line(placeholder: str, url: str) -> None:
    """The owner's rule, on the email as it is written and as it is read, and on the SMS
    text: after the username and after the temporary password comes the end of the line."""
    made = written(url)
    for text in (made.email_message, invitation.as_read(made.email_message), made.sms_message):
        assert text.count(placeholder) == 1
        [line] = [line for line in text.split("\n") if placeholder in line]
        assert line.endswith(placeholder), line
        # And it is Cognito's own placeholder, whole: nothing was put inside it.
        assert placeholder in ("{username}", "{####}")
    assert invitation.problems(made) == []


@pytest.mark.parametrize(
    "after",
    [".", ",", '"', "'", ")", "]", "}", " ", "</p>", "<br>", "</b>", " and", "\t", "\r\n", ";"],
)
@pytest.mark.parametrize("placeholder", invitation.PLACEHOLDERS)
@pytest.mark.parametrize("field", ["email_message", "sms_message"])
def test_any_character_after_a_placeholder_on_its_line_is_refused(
    after: str, placeholder: str, field: str
) -> None:
    """The test the owner asked for: it fails if any character follows either placeholder on
    its line. A full stop, a comma, a quote mark, a bracket, a space, a tag: each is named."""
    good = written()
    text = getattr(good, field)
    broken = invitation.Invitation(
        **{
            "email_message": good.email_message,
            "email_subject": good.email_subject,
            "sms_message": good.sms_message,
            field: text.replace(placeholder, placeholder + after),
        }
    )
    found = invitation.problems(broken)
    assert found, (after, placeholder, field)
    assert all(placeholder in problem and "follows" in problem for problem in found)
    # A tag straight after a placeholder is no character to a reader, and is refused all the
    # same: the source's own line must end there.
    assert any("as written" in problem for problem in found)


def test_cognitos_own_sentence_would_be_refused() -> None:
    """What the pools sent until now, by the same rule."""
    old = invitation.Invitation(
        email_message="Your username is {username} and temporary password is {####}.",
        email_subject="Your temporary password",
        sms_message="Your username is {username} and temporary password is {####}.",
    )
    assert invitation.problems(old) == [
        "in the email message as written, ' ' follows {username} on its line",
        "in the email message as read, ' ' follows {username} on its line",
        "in the email message as written, '.' follows {####} on its line",
        "in the email message as read, '.' follows {####} on its line",
        "in the SMS message as written, ' ' follows {username} on its line",
        "in the SMS message as read, ' ' follows {username} on its line",
        "in the SMS message as written, '.' follows {####} on its line",
        "in the SMS message as read, '.' follows {####} on its line",
    ]


def test_a_missing_or_repeated_placeholder_and_cognitos_limits_are_refused() -> None:
    good = written()

    def with_(**changed: str) -> list[str]:
        fields = {
            "email_message": good.email_message,
            "email_subject": good.email_subject,
            "sms_message": good.sms_message,
        } | changed
        return invitation.problems(invitation.Invitation(**fields))

    assert with_(email_message=good.email_message.replace("{####}", "")) == [
        "the email message has {####} 0 times"
    ]
    assert with_(sms_message=good.sms_message + "\n{username}") == [
        "the SMS message has {username} 2 times"
    ]
    assert with_(sms_message="x" * 100 + good.sms_message) == [
        "the SMS message has 160 characters, not 6 to 140"
    ]
    assert with_(email_subject="") == ["the email subject has 0 characters, not 1 to 140"]
    assert with_(email_subject="Welcome, {username}") == [
        "the email subject is one line with no placeholder"
    ]
    assert with_(email_subject="A\x00B") == [
        "the email subject has a character Cognito does not accept"
    ]
    # Cognito's limits, as its API reference gives them.
    assert (invitation.EMAIL_MAX, invitation.SUBJECT_MAX, invitation.SMS_MAX) == (20_000, 140, 140)
    assert len(good.email_message) < 1_000 and len(good.sms_message) <= 140


def test_the_days_and_the_address_are_handed_in_and_checked() -> None:
    assert "expires in 7 days.</li>" in written(days=7).email_message
    assert "expires in 3 days.</li>" in written(days=3).email_message
    assert "expires in 1 day.</li>" in written(days=1).email_message
    with pytest.raises(ValueError, match="at least a day"):
        invitation.write(URL, 0, HOST)
    for bad in (
        "http://portal.example.test/",
        "https://portal.example.test",
        "https://portal.example.test/sign-in",
        'https://portal.example.test/"><script>',
        "https://Portal.Example.Test/",
        "https://portal.example.test/ ",
        "https:///",
        "",
    ):
        with pytest.raises(ValueError, match="sign-in address"):
            invitation.write(bad, 7, HOST)


def test_no_address_and_no_number_of_days_is_written_in_the_module() -> None:
    """The address is the stack's own host and the days the pool's own setting."""
    source = Path(invitation.__file__).read_text(encoding="utf-8")
    assert "assayinsights" not in source and ".ai" not in source
    assert "7 days" not in source and "TEMPORARY_PASSWORD_DAYS" not in source
    # Pure text: the isolation run builds the same words without Pulumi or AWS.
    top = [line for line in source.splitlines() if line.startswith(("import ", "from "))]
    assert top == [
        "from __future__ import annotations",
        "import re",
        "import unicodedata",
        "from dataclasses import dataclass",
    ]


def test_the_api_names_of_the_three_fields() -> None:
    made = written()
    assert made.as_cognito() == {
        "EmailMessage": made.email_message,
        "EmailSubject": made.email_subject,
        "SMSMessage": made.sms_message,
    }


# --- What the authenticator app will name its entry (owner, 2026-12-19) -------------------------


def test_step_two_says_what_the_app_will_list_and_names_the_pools_own_host() -> None:
    """The owner's sentence, with the host handed in: once, in step 2, and in no other step."""
    for host in (HOST, ADMIN_HOST):
        message = written(host=host).email_message
        sentence = (
            f'Your app will list it as "{host}" followed by a long ID. Most apps let you '
            "rename it to Assay Insights."
        )
        steps = [line for line in invitation.as_read(message).splitlines() if sentence in line]
        assert len(steps) == 1 and steps[0].startswith("You set up an authenticator app")
        assert steps[0].endswith(sentence)
        assert message.count(host) == 1
    # The sentence holds neither placeholder, and the placeholders' lines are as they were.
    read = invitation.as_read(written().email_message).splitlines()
    assert "Email: {username}" in read and "Temporary password: {####}" in read
    assert invitation.problems(written()) == []


def test_the_sign_in_host_is_handed_in_and_must_be_a_host_name_and_nothing_else() -> None:
    assert invitation.SIGN_IN_HOST.fullmatch(HOST) and invitation.SIGN_IN_HOST.fullmatch(ADMIN_HOST)
    for bad in (
        "",
        "https://signin.example.test",
        "signin.example.test/",
        "Signin.Example.Test",
        "signin.example.test ",
        'signin.example.test"><script>',
        "signin example test",
        "{username}",
        "{####}",
        ".signin.example.test",
    ):
        with pytest.raises(ValueError, match="sign-in host"):
            invitation.write(URL, 7, bad)


def test_a_sign_in_host_can_never_put_a_placeholder_into_the_email() -> None:
    """A brace is no character of a host name, so the host cannot bring a second
    `{username}` or `{####}` in, or anything after one."""
    for character in '{}#<>"\n /':
        assert not invitation.SIGN_IN_HOST.fullmatch(f"signin{character}example.test")


# --- The two pools -----------------------------------------------------------------------------


def _pool(kind: str, prefix: str) -> dict[str, Any]:
    [(_, pool)] = registered("aws:cognito/userPool:UserPool", f"{prefix}-{kind}-pool")
    return dict(pool)


@pulumi.runtime.test
def test_each_pool_invites_to_its_own_portal_with_its_own_days() -> Any:
    """2a and 2b: the tenant pool's link is the tenant portal's sign-in page and the platform
    pool's the admin portal's; the days in both are the pools' own setting."""
    dns = build_dns("example.test", "portal.example.test", "admin.example.test")
    made = auth.Auth(
        "invite-auth",
        cfg=AuthConfig(),
        dns=dns,
        **SIGN_IN_ARGS,
        region=REGION,
        account_id=ACCOUNT_ID,
        repo_root=Path(__file__).resolve().parents[2],
        auth_event_lambda_arn=f"arn:aws:lambda:{REGION}:{ACCOUNT_ID}:function:auth-event-trigger",
        jwks_fetcher=lambda region, pool_id: '{"keys": []}',
    )

    def check(_: list[Any]) -> None:
        for kind, url, host in (("tenant", URL, HOST), ("platform", ADMIN_URL, ADMIN_HOST)):
            pool = _pool(kind, "invite-auth")
            # (The mocks hand a number back as a float.)
            assert pool["passwordPolicy"]["temporaryPasswordValidityDays"] == 7
            days = auth.TEMPORARY_PASSWORD_DAYS
            assert days == 7
            # Since 2026-12-21 (owner) the tenant pool's is the set-up invitation.
            expected = (
                invitation.write_setup(url, days)
                if kind == "tenant"
                else invitation.write(url, days, host)
            )
            template = pool["adminCreateUserConfig"]["inviteMessageTemplate"]
            assert template == {
                "emailMessage": expected.email_message,
                "emailSubject": expected.email_subject,
                "smsMessage": expected.sms_message,
            }
            assert f"expires in {days} days." in template["emailMessage"]
            other = ADMIN_URL if url == URL else URL
            assert url in template["emailMessage"] and other not in template["emailMessage"]
            other_host = ADMIN_HOST if host == HOST else HOST
            assert f'"{other_host}"' not in template["emailMessage"]
            if kind == "tenant":
                # Its link is the portal's set-up page, and it names no sign-in host: the
                # page names the authenticator entry itself.
                assert f'<a href="{url}setup">' in template["emailMessage"]
                assert f'"{host}"' not in template["emailMessage"]
            else:
                # Step 2 names this pool's own sign-in host, in quotes.
                assert f'"{host}"' in template["emailMessage"]
            # Still protected: an invitation is an update of the pool, never a new pool.
            assert pool["deletionProtection"] == "ACTIVE"

    return after_settled(made.tenant.pool.id, made.platform.pool.id).apply(check)


def test_the_sign_in_address_is_the_portals_root() -> None:
    assert auth.sign_in_url("portal.example.test") == URL
    assert auth.SIGNED_OUT_PATH == "/"
