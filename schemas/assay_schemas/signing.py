"""What the worker and the API both say about signature stamps on the pages (build step 6;
owner, 2026-12-01 and 2026-12-02; migration 0019).

A stamp is a slice of a page's text that an e-signing service printed there: a name with a
date and a time, or the envelope ID in a page's heading. The worker reads stamps by rule and
holds them to the document's audit trail; the API reads the rows back for the tenant's own
panel. The codes both use are here, so neither writes one out a second time.

A stamp says what the page shows. It is never a signer, and nothing here calls it one.
"""

from __future__ import annotations

import re

# `signature_stamps.kind`.
SIGNATURE, ENVELOPE = "signature", "envelope_id"
# `signature_stamps.platform`: the platforms whose signature stamp is read.
ACROBAT_SIGN = "acrobat_sign"

# `signature_stamps.comparison`: what the `signers` step found when it held a stamp to the
# document's audit trail. Nothing: there was nothing to compare it with.
AGREES = "agrees"
# The audit trail does not have that name as signed. A reason for review.
WHO = "who"
# The stamp's time and the trail's differ by more than the tolerance. A reason for review.
WHEN = "when"
# The name is the trail's, and a time could not be compared. A note.
NOT_COMPARABLE = "not_comparable"
# An envelope stamp that is not the audit trail's envelope ID, or one of several on the pages.
ENVELOPE_DIFFERS = "envelope"

# Reasons for review the comparison records, as codes.
SIGNERS_DISAGREE = "signers_disagree"
SIGNING_TIMES_DISAGREE = "signing_times_disagree"
ENVELOPE_IDS_DISAGREE = "envelope_ids_disagree"

# The signature check's states and the reason codes that go with each (migrations 0014 and
# 0020; the sandbox job's own lists are `runner.SIGNATURE_WHYS`, and a test holds the two
# equal). The check says whether the PDF changed after it was signed, never who signed it.
# `older_method` and `unchanged_sha1` are for a signature made by an older method (owner,
# 2026-12-03).
SIGNATURE_STATE_WHYS: dict[str, frozenset[str]] = {
    "none": frozenset(),
    "not_modified": frozenset({"tolerated_free_entry"}),
    "modified": frozenset(
        {
            "covered_bytes_changed",
            "signature_does_not_hold",
            "less_than_a_revision",
            "later_changes",
            "sha1_digest_differs",
            "sha1_signature_does_not_hold",
        }
    ),
    "unchecked": frozenset(
        {
            "not_opened",
            "too_many_signatures",
            "readers_disagree",
            "weak_digest",
            "unknown_kind",
            "pdf_refused",
            "signature_refused",
            "error",
            "content_after_signed_range",
            "range_leaves_bytes_unsigned",
            "byte_range_not_read",
            # Owner, 2026-12-04: malformed, or its test raised an error.
            "structure_not_read",
            "signature_check_failed",
        }
    ),
    "older_method": frozenset(
        {
            "method_not_checked",
            "not_the_only_signature",
            "signed_attributes",
            # No longer answered (owner, 2026-12-04: a code's meaning never changes once
            # rows are stored under it). Rows stored before keep it, and it is shown.
            "signature_not_confirmed",
            # A signer's digest of a kind that is not judged.
            "digest_kind_not_checked",
        }
    ),
    "unchanged_sha1": frozenset(),
}
SIGNATURE_WHY_CODES: frozenset[str] = frozenset().union(*SIGNATURE_STATE_WHYS.values())


def signature_why(state: str, stored: object) -> str | None:
    """The reason code stored with a signature check's answer, if it is one of the fixed
    codes that go with that state. Anything else is not shown."""
    if isinstance(stored, str) and stored in SIGNATURE_STATE_WHYS.get(state, frozenset()):
        return stored
    return None


# What says a signer signed, in an audit trail's event: "Signed", "E-signed", "Document
# signed". "Sent for signature" and "Viewed" do not.
_SIGNED_EVENT = re.compile(r"(?i)\b(?:e-?)?signed\b")
_EVENT_CHARS = 200


def is_signing(event: str) -> bool:
    """Whether an audit trail's event says its signer signed."""
    return _SIGNED_EVENT.search(event[:_EVENT_CHARS]) is not None
