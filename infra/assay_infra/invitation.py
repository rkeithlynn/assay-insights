"""The invitation email a new user gets (owner, 2026-12-14).

Cognito's own text was "Your username is ... and temporary password is ...". Gmail showed
that password as a "code" with a Copy button, Cognito's set-up page then asked to "Enter
code", and a user pasted the password where the authenticator app's six digits belong. The
sentence also ended with a full stop straight after the password, which was copied with it.

The text below is the owner's. Its rules:

- the sign-in address is a link, on a line of its own, to the portal's sign-in page;
- **the username and the temporary password each end their line: nothing follows either
  placeholder**, in the email's source and in what a reader sees (no full stop, comma, quote
  mark, bracket or tag). `problems()` holds it, and the program refuses to build a pool with
  an invitation that breaks it;
- the days are the pool's own setting, and the address is the portal's own host: both are
  handed in, and neither is written here;
- step 2 says what an authenticator app will name its new entry (owner, 2026-12-19, after
  the invite test): the pool's own sign-in host, followed by a long ID. Cognito's set-up
  page writes that name and nothing documented changes it, so the email says it beforehand.
  The host is handed in too.

**Two invitations since 2026-12-21 (owner).** `write` is the one above, and is the
platform pool's: its users set up on Cognito's own page. `write_setup` is the tenant
pool's: its link goes to the portal's own set-up page (`SETUP_PATH`), where the
authenticator entry is named "Assay Insights" with the user's email, so it has no
sentence about a sign-in host. The same rules hold for both.

Cognito has one email body for an invitation, and it may hold HTML; there is no separate
plain-text version to write. The SMS message exists because the provider sends all three
fields of an invitation template and Cognito refuses an empty one; no SMS is ever sent (the
pools have no SMS configuration). It follows the same rules.

Pure text: no Pulumi and no AWS import, so the isolation run can build the same words.
"""

from __future__ import annotations

import re
import unicodedata
from dataclasses import dataclass

# Cognito's two placeholders, exactly as it replaces them.
USERNAME = "{username}"
TEMPORARY = "{####}"
PLACEHOLDERS = (USERNAME, TEMPORARY)

SUBJECT = "Your Assay Insights account is ready"

# Cognito's limits (API reference, MessageTemplateType).
EMAIL_MAX, SUBJECT_MAX, SMS_MAX, MESSAGE_MIN = 20_000, 140, 140, 6
# A sign-in address is https, a host name and the root path: nothing that could carry markup.
SIGN_IN_URL = re.compile(r"https://[a-z0-9](?:[a-z0-9.-]{0,251}[a-z0-9])?/")
# A pool's sign-in host, as an authenticator app shows it: a host name and nothing else.
SIGN_IN_HOST = re.compile(r"[a-z0-9](?:[a-z0-9.-]{0,251}[a-z0-9])?")
TAG = re.compile(r"<[^<>]{1,200}>")
# The portal's set-up page, under its sign-in address (portal/src/setup.ts has the same
# path; tests/unit/test_setup_client.py holds the two together).
SETUP_PATH = "setup"
# What the portal's set-up page names the authenticator entry (portal/src/cognito.ts).
AUTHENTICATOR_NAME = "Assay Insights"


@dataclass(frozen=True)
class Invitation:
    email_message: str
    email_subject: str
    sms_message: str

    def as_cognito(self) -> dict[str, str]:
        """The template as Cognito's API names its three fields."""
        return {
            "EmailMessage": self.email_message,
            "EmailSubject": self.email_subject,
            "SMSMessage": self.sms_message,
        }


def email_message(sign_in_url: str, days: int, sign_in_host: str) -> str:
    """The invitation's body. Each placeholder is the last thing on its line of the source,
    and the tag that ends its line for the reader begins the next source line.

    `sign_in_url` is the portal's own page, where the reader starts. `sign_in_host` is the
    pool's sign-in host, where Cognito's pages are: an authenticator app names its entry
    after it."""
    if not SIGN_IN_URL.fullmatch(sign_in_url):
        raise ValueError("the invitation's sign-in address must be https://<host>/")
    if not SIGN_IN_HOST.fullmatch(sign_in_host):
        raise ValueError("the invitation's sign-in host must be a host name and nothing else")
    if days < 1:
        raise ValueError("the invitation's temporary password must last at least a day")
    lasts = "1 day" if days == 1 else f"{days} days"
    return "\n".join(
        [
            "<p>You have been invited to Assay Insights.</p>",
            "<p>Sign in here:",
            f'<br><a href="{sign_in_url}">{sign_in_url}</a></p>',
            f"<p>Email: {USERNAME}",
            f"<br>Temporary password: {TEMPORARY}",
            "</p>",
            "<p>What happens next:</p>",
            "<ol>",
            "<li>You choose a new password. The temporary password above works once and "
            f"expires in {lasts}.</li>",
            "<li>You set up an authenticator app on your phone (for example Microsoft "
            "Authenticator, Google Authenticator or 1Password). The page shows a QR code to "
            f'scan. Your app will list it as "{sign_in_host}" followed by a long ID. Most apps '
            "let you rename it to Assay Insights.</li>",
            "<li>You type the 6-digit code from that app. That code is not in this email.</li>",
            "</ol>",
            "<p>After that, each sign-in asks for your password and a 6-digit code from the "
            "app.</p>",
            "<p>If you did not expect this invitation, you can ignore this email.</p>",
        ]
    )


def setup_url(sign_in_url: str) -> str:
    """The portal's set-up page, for a portal whose sign-in page is at this address."""
    if not SIGN_IN_URL.fullmatch(sign_in_url):
        raise ValueError("the invitation's sign-in address must be https://<host>/")
    return f"{sign_in_url}{SETUP_PATH}"


def setup_email_message(sign_in_url: str, days: int) -> str:
    """The tenant pool's invitation (owner, 2026-12-21): the reader sets the account up on
    the portal's own page, and signs in afterwards. Each placeholder is the last thing on
    its line, as in `email_message`."""
    link = setup_url(sign_in_url)
    if days < 1:
        raise ValueError("the invitation's temporary password must last at least a day")
    lasts = "1 day" if days == 1 else f"{days} days"
    return "\n".join(
        [
            "<p>You have been invited to Assay Insights.</p>",
            "<p>Set up your account here:",
            f'<br><a href="{link}">{link}</a></p>',
            f"<p>Email: {USERNAME}",
            f"<br>Temporary password: {TEMPORARY}",
            "</p>",
            "<p>What happens on that page:</p>",
            "<ol>",
            "<li>You enter your email and the temporary password above, then choose a new "
            f"password. The temporary password expires in {lasts}.</li>",
            "<li>You set up an authenticator app on your phone (for example Microsoft "
            "Authenticator, Google Authenticator or 1Password). The page shows a QR code to "
            f'scan. Your app will list it as "{AUTHENTICATOR_NAME}" with your email '
            "address.</li>",
            "<li>You type the 6-digit code from that app. That code is not in this email.</li>",
            "</ol>",
            "<p>After that, you sign in here:",
            f'<br><a href="{sign_in_url}">{sign_in_url}</a></p>',
            "<p>Each sign-in asks for your password and a 6-digit code from the app.</p>",
            "<p>If you did not expect this invitation, you can ignore this email.</p>",
        ]
    )


def sms_message() -> str:
    """Never sent: the pools have no SMS configuration. Cognito still requires it of a
    template, with both placeholders, in 6 to 140 characters."""
    return f"Assay Insights. Email: {USERNAME}\nTemporary password: {TEMPORARY}"


def as_read(message: str) -> str:
    """The message with its tags taken out: the text a reader sees, line for line."""
    return TAG.sub("", message)


def _allowed(character: str) -> bool:
    # Cognito's pattern: letters, marks, symbols, numbers, punctuation and white space.
    return character.isspace() or unicodedata.category(character)[0] in "LMSNP"


def problems(invitation: Invitation) -> list[str]:
    """Everything wrong with an invitation, in words; empty when it may be sent."""
    found: list[str] = []
    sizes = (
        ("email message", invitation.email_message, MESSAGE_MIN, EMAIL_MAX),
        ("email subject", invitation.email_subject, 1, SUBJECT_MAX),
        ("SMS message", invitation.sms_message, MESSAGE_MIN, SMS_MAX),
    )
    for name, text, least, most in sizes:
        if not least <= len(text) <= most:
            found.append(f"the {name} has {len(text)} characters, not {least} to {most}")
        if not all(_allowed(c) for c in text):
            found.append(f"the {name} has a character Cognito does not accept")
    if "\n" in invitation.email_subject or any(p in invitation.email_subject for p in PLACEHOLDERS):
        found.append("the email subject is one line with no placeholder")
    for name, text in (
        ("email message", invitation.email_message),
        ("SMS message", invitation.sms_message),
    ):
        for placeholder in PLACEHOLDERS:
            if text.count(placeholder) != 1:
                found.append(f"the {name} has {placeholder} {text.count(placeholder)} times")
                continue
            # As written and as read: the placeholder ends its line.
            for form, shown in (("written", text), ("read", as_read(text))):
                after = shown[shown.index(placeholder) + len(placeholder) :]
                if after and not after.startswith("\n"):
                    found.append(
                        f"in the {name} as {form}, {after[0]!r} follows {placeholder} on its line"
                    )
    return found


def write(sign_in_url: str, days: int, sign_in_host: str) -> Invitation:
    """The invitation for a portal at this address, in a pool whose temporary passwords last
    this many days and whose sign-in pages are at this host. Raises if it would break a
    rule."""
    invitation = Invitation(
        email_message=email_message(sign_in_url, days, sign_in_host),
        email_subject=SUBJECT,
        sms_message=sms_message(),
    )
    wrong = problems(invitation)
    if wrong:
        raise ValueError("the invitation breaks its rules: " + "; ".join(wrong))
    return invitation


def write_setup(sign_in_url: str, days: int) -> Invitation:
    """The tenant pool's invitation (owner, 2026-12-21), for a portal whose sign-in page is at
    this address and a pool whose temporary passwords last this many days. Raises if it would
    break a rule."""
    invitation = Invitation(
        email_message=setup_email_message(sign_in_url, days),
        email_subject=SUBJECT,
        sms_message=sms_message(),
    )
    wrong = problems(invitation)
    if wrong:
        raise ValueError("the invitation breaks its rules: " + "; ".join(wrong))
    return invitation
