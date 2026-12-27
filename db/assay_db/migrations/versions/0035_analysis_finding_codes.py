"""Contract Analysis: four more finding codes and one more subject

Owner, 2026-12-26. Contract Analysis gains checks of code's own over what an e-signature
audit trail states and over an identity document's machine-readable zone, and a fixed code
for a page that holds text addressed to whoever reads the documents. The database keeps a
finding's code and what it concerns as fixed words (`ck_analysis_findings_code`,
`ck_analysis_findings_subject`, migration `0033`), so the two lists grow here:

- **Codes:** `text_addressed_to_reader`, `signers_share_email`,
  `signer_differs_from_applicant`, `check_digits_do_not_match`.
- **Subject:** `signing` (who signed and when, as an audit trail states it).

Each check is dropped and made again with its longer list, in this revision's one
transaction. **No table, column, grant, policy, view or function.** A check is validated
against the rows there are without asking any policy, and a list that only grows refuses
none of them.

Additive, and safe for the code already running: the code before it writes only codes and
subjects of the shorter lists. **The code that comes with it writes the new ones**: until
this revision is in, an analysis that makes one of the new findings fails when its findings
are written (the database refuses the code), and nothing of that analysis is kept. Every
other analysis works in between.

A downgrade puts the shorter lists back. The database refuses it while a finding holds one
of the new codes or the new subject: nothing is deleted to make room.

Revision ID: 0035
Revises: 0034
Create Date: 2026-12-26 03:00:00.000000
"""

from __future__ import annotations

from collections.abc import Sequence

from alembic import op

revision: str = "0035"
down_revision: str | None = "0034"
branch_labels: str | Sequence[str] | None = None
depends_on: str | Sequence[str] | None = None

# Frozen with this revision on purpose.
FINDINGS = "analysis_findings"
CODES_0033 = (
    "name_differs",
    "employer_differs",
    "income_differs",
    "amount_differs",
    "birth_date_differs",
    "date_differs",
    "address_differs",
    "identifier_differs",
    "statement_contradicted",
    "figures_do_not_add_up",
    "dates_out_of_order",
    "document_expired",
    "content_missing",
    "other_concern",
)
NEW_CODES = (
    "text_addressed_to_reader",
    "signers_share_email",
    "signer_differs_from_applicant",
    "check_digits_do_not_match",
)
CODES = (*CODES_0033, *NEW_CODES)
SUBJECTS_0033 = (
    "applicant_name",
    "employer",
    "income",
    "pay",
    "loan_amount",
    "amount",
    "birth_date",
    "date",
    "address",
    "identity_document",
    "identifier",
    "other",
)
NEW_SUBJECTS = ("signing",)
SUBJECTS = (*SUBJECTS_0033, *NEW_SUBJECTS)
CODE_CHECK = "ck_analysis_findings_code"
SUBJECT_CHECK = "ck_analysis_findings_subject"


def _one_of(column: str, values: tuple[str, ...]) -> str:
    return f"{column} IN (" + ", ".join(f"'{v}'" for v in values) + ")"


def _replace(codes: tuple[str, ...], subjects: tuple[str, ...]) -> None:
    for name, column, values in (
        (CODE_CHECK, "code", codes),
        (SUBJECT_CHECK, "subject", subjects),
    ):
        op.drop_constraint(op.f(name), FINDINGS, schema="assay", type_="check")
        op.create_check_constraint(op.f(name), FINDINGS, _one_of(column, values), schema="assay")


def upgrade() -> None:
    _replace(CODES, SUBJECTS)


def downgrade() -> None:
    _replace(CODES_0033, SUBJECTS_0033)
