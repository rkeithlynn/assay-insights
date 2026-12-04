"""A certifying signature's time is never shown as the time a person signed (owner,
2026-12-01).

A PDF from an e-signing service can carry a certifying digital signature that the service
made when the file was downloaded or sealed. Its signing time is that moment, not the moment
anyone signed. The signature check (`pyHanko`, not built yet) says only whether the PDF
changed after it was signed, so what it stores and what the API answers hold no time of the
signature's at all, and nothing can copy one into a signer or a signing event.

This pins today's shape. Whoever builds the check and wants a time here changes this test,
and an existing assertion is shown to the owner before it is changed.
"""

from __future__ import annotations

from sqlalchemy import Date, DateTime, Time

from assay_api.routes.documents import SignatureOut
from assay_db.models import SIGNER_SOURCES, SignatureCheck, Signer, SigningEvent
from assay_schemas.signing import SIGNATURE_WHY_CODES


def test_the_api_answers_a_signature_state_and_a_count_and_no_time() -> None:
    # `why` (owner, 2026-12-03): the check's reason, as one of a fixed set of codes.
    # A code is no time, and holds none.
    assert set(SignatureOut.model_fields) == {"state", "signatures", "why"}
    assert SignatureOut.model_fields["why"].annotation == (str | None)
    for code in SIGNATURE_WHY_CODES:
        assert not any(word in code for word in ("time", "date", "when")), code


def test_the_stored_check_has_one_time_and_it_is_the_checks_own() -> None:
    times = {
        column.name
        for column in SignatureCheck.__table__.columns
        if isinstance(column.type, (DateTime, Date, Time))
    }
    # When the check ran. Not when the PDF was signed, and not when a person signed.
    assert times == {"checked_at"}


def test_a_signers_time_comes_from_an_audit_trail_or_a_companion_file_and_nothing_else() -> None:
    # The only columns that hold a time a person signed at, and the only sources a signer has.
    # A digital signature is not a source of signers.
    assert "signed_at" in Signer.__table__.columns
    assert "occurred_at" in SigningEvent.__table__.columns
    assert SIGNER_SOURCES == ("audit_trail", "companion")
