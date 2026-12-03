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

# What says a signer signed, in an audit trail's event: "Signed", "E-signed", "Document
# signed". "Sent for signature" and "Viewed" do not.
_SIGNED_EVENT = re.compile(r"(?i)\b(?:e-?)?signed\b")
_EVENT_CHARS = 200


def is_signing(event: str) -> bool:
    """Whether an audit trail's event says its signer signed."""
    return _SIGNED_EVENT.search(event[:_EVENT_CHARS]) is not None
