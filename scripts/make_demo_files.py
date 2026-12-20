"""Write the demonstration set: made-up loan packets for the investor demo (owner,
2026-12-07). Every person, company, figure and e-signing service in them is fictional, and
every page says so. Nothing imitates a real company's forms, certificates or branding.

    uv run scripts/make_demo_files.py --tenant-id <the demo tenant's ID>

Writes 14 PDFs and 2 companion files to `.test-files/demo/` (which Git ignores). Upload the
folder's files in one batch as the demo tenant's admin, and close the batch. With `--fresh`
every page carries a new run line, so the set is new documents to a tenant that already
holds it.

The values each document prints, and the answers the demo questions should give, are in
`DEMO_LOANS` and `QUESTIONS` below: made-up figures only.
"""

from __future__ import annotations

import argparse
import importlib.util
import json
import secrets
import sys
import uuid
from dataclasses import dataclass
from pathlib import Path
from typing import Any


def _base() -> Any:
    """`scripts/make_test_files.py`, loaded: its PDF builder makes these pages too."""
    path = Path(__file__).resolve().parent / "make_test_files.py"
    spec = importlib.util.spec_from_file_location("make_test_files", path)
    if spec is None or spec.loader is None:
        raise RuntimeError("scripts/make_test_files.py cannot be loaded")
    module = importlib.util.module_from_spec(spec)
    sys.modules.setdefault("make_test_files", module)
    spec.loader.exec_module(module)
    return module


base = _base()

OUT = base.ROOT / ".test-files" / "demo"
NOTE = "DEMONSTRATION SAMPLE - fictional people, companies and figures. Not a real loan."
LENDER = "Cobalt Harbor Lending, LLC (fictional)"
LENDER_ADDRESS = "500 Sample Avenue, Suite 12, Springfield, ST 00000"
ESIGN = "Inkbridge e-Sign (fictional e-signing service)"
BANK = "Riverbend Community Bank (fictional)"
ROOM = 84


@dataclass(frozen=True)
class Loan:
    key: str
    borrower: str
    co_borrower: str | None
    amount: str
    apr: str
    months: int
    payment: str
    first_payment: str
    maturity: str
    loan_number: str
    note_date: str
    purpose: str
    # Electronically signed through the fictional service (an audit trail page), or in person.
    signed_at: str | None
    ip: str | None
    account_last4: str


DEMO_LOANS: tuple[Loan, ...] = (
    Loan(
        "ortiz",
        "Maya Ortiz",
        None,
        "40,000.00",
        "31.90",
        36,
        "1,742.18",
        "2027-01-15",
        "2029-12-15",
        "CHL-24001",
        "2026-11-03",
        "debt consolidation",
        "2026-11-03 15:12:08 UTC",
        "203.0.113.21",
        "4471",
    ),
    Loan(
        "okafor",
        "Daniel Okafor",
        "Grace Okafor",
        "125,000.00",
        "8.75",
        120,
        "1,566.05",
        "2027-02-01",
        "2037-01-01",
        "CHL-24002",
        "2026-11-05",
        "home improvement",
        "2026-11-05 18:40:51 UTC",
        "203.0.113.48",
        "9032",
    ),
    Loan(
        "raman",
        "Priya Raman",
        None,
        "15,000.00",
        "34.50",
        24,
        "882.40",
        "2027-01-20",
        "2028-12-20",
        "CHL-24003",
        "2026-11-09",
        "medical expenses",
        "2026-11-09 13:02:37 UTC",
        "198.51.100.77",
        "1188",
    ),
    Loan(
        "becker",
        "Thomas Becker",
        None,
        "60,000.00",
        "12.25",
        60,
        "1,342.27",
        "2027-02-10",
        "2032-01-10",
        "CHL-24004",
        "2026-11-12",
        "small business equipment",
        "2026-11-12 16:25:03 UTC",
        "198.51.100.12",
        "6620",
    ),
    Loan(
        "petrova",
        "Elena Petrova",
        None,
        "250,000.00",
        "6.95",
        360,
        "1,654.87",
        "2027-03-01",
        "2057-02-01",
        "CHL-24005",
        "2026-11-16",
        "purchase of a residence",
        "2026-11-16 20:11:44 UTC",
        "203.0.113.90",
        "3051",
    ),
    Loan(
        "bell",
        "Marcus Bell",
        None,
        "8,500.00",
        "29.99",
        18,
        "593.14",
        "2027-01-05",
        "2028-06-05",
        "CHL-24006",
        "2026-11-18",
        "vehicle repair",
        "2026-11-18 14:47:19 UTC",
        "198.51.100.140",
        "7714",
    ),
    Loan(
        "lindqvist",
        "Sofia Lindqvist",
        None,
        "32,000.00",
        "18.40",
        48,
        "940.72",
        "2027-02-15",
        "2031-01-15",
        "CHL-24007",
        "2026-11-20",
        "education costs",
        None,
        None,
        "2209",
    ),
    Loan(
        "carter",
        "Jamal Carter",
        "Aisha Carter",
        "90,000.00",
        "9.80",
        84,
        "1,500.66",
        "2027-03-10",
        "2034-02-10",
        "CHL-24008",
        "2026-11-23",
        "home addition",
        None,
        None,
        "5546",
    ),
)


def email(name: str) -> str:
    return ".".join(name.lower().split()) + "@example.com"


def _lines(*paragraphs: str) -> list[str]:
    out: list[str] = []
    for p in paragraphs:
        out += base.wrapped(p, ROOM) if p else [""]
    return out


def note_page(loan: Loan) -> list[str]:
    borrowers = loan.borrower + (f" and {loan.co_borrower}" if loan.co_borrower else "")
    roles = f'{loan.borrower} (the "Borrower")' + (
        f' and {loan.co_borrower} (the "Co-Borrower")' if loan.co_borrower else ""
    )
    return [
        NOTE,
        "",
        "PROMISSORY NOTE",
        f"Lender: {LENDER}",
        f"Borrower: {loan.borrower}",
        *([f"Co-Borrower: {loan.co_borrower}"] if loan.co_borrower else []),
        f"Loan number: {loan.loan_number}   Date of note: {loan.note_date}",
        f"Principal amount: ${loan.amount}   Annual percentage rate: {loan.apr}%",
        f"Term: {loan.months} months   Monthly payment: ${loan.payment}",
        f"First payment date: {loan.first_payment}   Maturity date: {loan.maturity}",
        "",
        *_lines(
            f"1. PROMISE TO PAY. For value received, {roles} promise to pay to {LENDER} the "
            f"principal amount of ${loan.amount}, with interest at the annual percentage rate "
            f"of {loan.apr}%, in {loan.months} monthly payments of ${loan.payment}, beginning "
            f"on {loan.first_payment} and ending on the maturity date of {loan.maturity}.",
            f"2. PURPOSE. The proceeds of this loan are to be used for {loan.purpose}.",
            "3. LATE CHARGE. A payment received more than 15 days after its due date incurs a "
            "late charge of 5% of the payment due.",
            f"4. SIGNATURES. {borrowers} sign this note below.",
        ),
    ]


def disclosure_page(loan: Loan) -> list[str]:
    total = f"{float(loan.payment.replace(',', '')) * loan.months:,.2f}"
    return [
        NOTE,
        "",
        "LOAN DISCLOSURE STATEMENT",
        f"Lender: {LENDER}   Loan number: {loan.loan_number}",
        f"Borrower: {loan.borrower}",
        f"Annual percentage rate: {loan.apr}%",
        f"Amount financed: ${loan.amount}",
        f"Number of payments: {loan.months}   Payment amount: ${loan.payment}",
        f"Total of payments: ${total}",
        "",
        *_lines(
            "This statement summarizes the cost of the credit described in the promissory "
            "note of the same loan number. Keep it with your records."
        ),
    ]


def authorization_page(loan: Loan) -> list[str]:
    return [
        NOTE,
        "",
        "PAYMENT AUTHORIZATION",
        f"Loan number: {loan.loan_number}",
        f"Account holder: {loan.borrower}",
        f"Bank: {BANK}",
        "Routing number: 999000123",
        f"Account number: 00007731{loan.account_last4}",
        f"Monthly debit amount: ${loan.payment}   First debit date: {loan.first_payment}",
        "",
        *_lines(
            f"I authorize {LENDER} to debit the account above each month for the payment "
            "due on my loan, until the loan is paid in full or I revoke this authorization "
            "in writing."
        ),
    ]


def audit_trail_page(loan: Loan) -> list[str]:
    if loan.signed_at is None or loan.ip is None:
        raise ValueError(f"{loan.key} was signed in person")
    signers = [loan.borrower, *([loan.co_borrower] if loan.co_borrower else [])]
    envelope = uuid.uuid5(uuid.NAMESPACE_URL, f"demo:{loan.loan_number}")
    lines = [
        NOTE,
        "",
        f"E-SIGNATURE AUDIT TRAIL - {ESIGN}",
        f"Envelope ID: {envelope}",
        f"Document: Loan agreement {loan.loan_number}",
        "",
    ]
    for n, name in enumerate(signers):
        lines += [
            f"Signer: {name} <{email(name)}>",
            f"Signed: {loan.signed_at}   IP address: {loan.ip}   Authentication: email code",
            f"Event: Viewed and signed by {name}",
            "",
        ]
        _ = n
    return lines


def signed_in_person_page(loan: Loan) -> list[str]:
    signers = [loan.borrower, *([loan.co_borrower] if loan.co_borrower else [])]
    return [
        NOTE,
        "",
        "SIGNATURE PAGE",
        f"Loan number: {loan.loan_number}",
        *[
            f"Signed in person by {name} on {loan.note_date} at the lender's office."
            for name in signers
        ],
        f"Witnessed for {LENDER}: Loan Officer R. Example",
    ]


# The one packet meant to need review (owner, 2026-12-07): signed in person, with its
# signature page last, after the payment authorization, and with no title or loan number of
# its own, so that it could belong to the note (whose borrowers "sign this note below") or
# to the authorization. The split step then places it with low confidence, a reason for
# review a document type may ignore ("Some pages may be assigned to the wrong form"):
# measured on Claude Haiku 5.5, in about half of the runs. Every other packet signed in
# person has its signature page, titled, straight after the note.
UNCERTAIN_PACKET = "lindqvist"


def uncertain_signature_page(loan: Loan) -> list[str]:
    """The signature page with nothing that ties it to one form: no title, no loan number."""
    return [
        line
        for line in signed_in_person_page(loan)
        if line != "SIGNATURE PAGE" and not line.startswith("Loan number")
    ]


def loan_application_pages(loan: Loan) -> list[list[str]]:
    return [
        [
            NOTE,
            "",
            "LOAN APPLICATION",
            f"Applicant name: {loan.borrower}",
            f"Phone: +1 555 0100 {loan.account_last4}",
            f"Loan amount requested: ${loan.amount}   Term: {loan.months} months",
            f"Loan purpose: {loan.purpose}",
            "Employer: Example Manufacturing Co. (fictional)   Annual income: $84,000.00",
            f"Application date: {loan.note_date}",
            f"Lender: {LENDER}",
        ]
    ]


def modification_page() -> list[str]:
    loan = DEMO_LOANS[1]
    return [
        NOTE,
        "",
        "LOAN MODIFICATION AGREEMENT",
        f"Lender: {LENDER}   Loan number: {loan.loan_number}",
        f"Borrower: {loan.borrower}   Co-Borrower: {loan.co_borrower}",
        "Effective date: 2026-12-01",
        f"Original annual percentage rate: {loan.apr}%   New annual percentage rate: 7.95%",
        f"Original monthly payment: ${loan.payment}   New monthly payment: $1,512.23",
        "",
        *_lines(
            "All other terms of the promissory note of the same loan number stay as they "
            "were. This modification follows the borrowers' request of 2026-11-20."
        ),
    ]


def receipt_page() -> list[str]:
    loan = DEMO_LOANS[0]
    return [
        NOTE,
        "",
        "PAYMENT RECEIPT",
        f"Received from: {loan.borrower}",
        f"Loan number: {loan.loan_number}",
        "Payment date: 2027-01-15   Amount received: $1,742.18",
        "Applied to: principal $678.85, interest $1,063.33",
        "Remaining principal balance: $39,321.15",
        f"Issued by {LENDER}",
    ]


def payoff_letter_page() -> list[str]:
    loan = DEMO_LOANS[3]
    return [
        NOTE,
        "",
        f"{LENDER}",
        LENDER_ADDRESS,
        "",
        "Date: 2026-12-02",
        f"Re: Payoff quote for loan {loan.loan_number}",
        "",
        f"Dear {loan.borrower},",
        "",
        *_lines(
            f"As you requested, the amount needed to pay your loan {loan.loan_number} in full "
            "is $58,912.40 if received by 2026-12-31. After that date please ask us for a new "
            "quote. Payments may be made by wire transfer or certified check.",
            "Sincerely,",
            "Loan Servicing Team",
        ),
    ]


def companion(tenant_id: uuid.UUID | None, loan: Loan) -> bytes:
    body = {
        **({"TenantID": str(tenant_id)} if tenant_id else {}),
        "ApplicationId": f"APP-{loan.loan_number}",
        "LoanNumber": loan.loan_number,
        "CreateDate": loan.note_date,
        "CompleteDate": loan.note_date,
        "Signer1Name": loan.borrower,
        "Signer1Email": email(loan.borrower),
        "LoanTerm": loan.months,
        "LoanInterestRate": float(loan.apr),
        "Branch": "Springfield (fictional)",
    }
    return json.dumps(body, indent=2).encode()


def demo_files(tenant_id: uuid.UUID | None, run: str | None = None) -> dict[str, bytes]:
    """Every file of the set, by name."""

    def document(name: str, pages: list[list[str]]) -> tuple[str, bytes]:
        if run is not None:
            for page in pages:
                page.insert(1, f"Demo run: {run}")
        return name, base.pdf(pages, seed=f"demo:{name}:{run or ''}")

    out: dict[str, bytes] = {}
    for n, loan in enumerate(DEMO_LOANS, start=1):
        if loan.signed_at:
            pages = [note_page(loan), disclosure_page(loan), authorization_page(loan)]
            pages.append(audit_trail_page(loan))
        else:
            # Signed in person: the note says its borrowers "sign this note below", so its
            # signature page follows the note (owner, 2026-12-07). After the payment
            # authorization it read as that form's signatures.
            pages = [note_page(loan), signed_in_person_page(loan), disclosure_page(loan)]
            pages.append(authorization_page(loan))
            if loan.key == UNCERTAIN_PACKET:
                pages = [pages[0], pages[2], pages[3], uncertain_signature_page(loan)]
        name, body = document(f"{n:02d}-loan-packet-{loan.key}.pdf", pages)
        out[name] = body
    for n, loan in ((9, DEMO_LOANS[0]), (10, DEMO_LOANS[4])):
        name, body = document(
            f"{n:02d}-loan-application-{loan.key}.pdf", loan_application_pages(loan)
        )
        out[name] = body
        out[name.replace(".pdf", ".json")] = companion(tenant_id, loan)
    for name, page in (
        ("11-loan-modification-okafor.pdf", modification_page()),
        ("12-payment-receipt-ortiz.pdf", receipt_page()),
        ("13-payoff-letter-becker.pdf", payoff_letter_page()),
    ):
        out[name] = document(name, [page])[1]
    lindqvist = DEMO_LOANS[6]
    out["14-loan-application-lindqvist.pdf"] = document(
        "14-loan-application-lindqvist.pdf", loan_application_pages(lindqvist)
    )[1]
    return out


# The demo questions, and the answers the set should give (made-up figures).
QUESTIONS: tuple[tuple[str, str, str], ...] = (
    (
        "text",
        "What is the annual percentage rate on Maya Ortiz's loan?",
        "31.90%, on the promissory note and the disclosure statement of loan CHL-24001.",
    ),
    (
        "across",
        "Which loans have an annual percentage rate above 30 percent?",
        "Maya Ortiz (31.90%, CHL-24001) and Priya Raman (34.50%, CHL-24003). Marcus Bell's "
        "29.99% is just below.",
    ),
    (
        "across",
        "Who signed each loan electronically, and when?",
        "Maya Ortiz 2026-11-03 15:12 UTC; Daniel and Grace Okafor 2026-11-05 18:40 UTC; Priya "
        "Raman 2026-11-09 13:02 UTC; Thomas Becker 2026-11-12 16:25 UTC; Elena Petrova "
        "2026-11-16 20:11 UTC; Marcus Bell 2026-11-18 14:47 UTC. Sofia Lindqvist and the Carters "
        "signed in person.",
    ),
    (
        "text",
        "Who is the co-borrower on Daniel Okafor's loan, and what is the monthly payment?",
        "Grace Okafor; $1,566.05 a month (before the modification).",
    ),
    (
        "across",
        "What is the largest loan amount, and who is the borrower?",
        "$250,000.00, Elena Petrova (CHL-24005).",
    ),
    (
        "text",
        "What did the loan modification change?",
        "The Okafor loan CHL-24002, from 2026-12-01: the rate from 8.75% to 7.95% and the monthly "
        "payment from $1,566.05 to $1,512.23.",
    ),
    (
        "text",
        "How much did Maya Ortiz pay on 2027-01-15, and what principal remains?",
        "$1,742.18; remaining principal $39,321.15 (payment receipt).",
    ),
    (
        "text",
        "What is the payoff amount for Thomas Becker's loan?",
        "$58,912.40 if received by 2026-12-31 (payoff letter).",
    ),
    (
        "across",
        "Which borrowers authorized automatic monthly debits?",
        "All eight loan packets carry a payment authorization at Riverbend Community Bank "
        "(fictional); account numbers show only their last four digits.",
    ),
    ("negative", "What is Maya Ortiz's credit score?", "The documents do not answer it."),
)


def main() -> int:
    parser = argparse.ArgumentParser(description=(__doc__ or "").splitlines()[0])
    parser.add_argument(
        "--tenant-id", type=uuid.UUID, help="the demo tenant's ID, for the companion files"
    )
    parser.add_argument("--out", type=Path, default=OUT)
    parser.add_argument("--fresh", action="store_true", help="a new run line on every page")
    args = parser.parse_args()
    run = secrets.token_hex(4) if args.fresh else None
    args.out.mkdir(parents=True, exist_ok=True)
    files = demo_files(args.tenant_id, run)
    for name, body in files.items():
        (args.out / name).write_bytes(body)
    print(f"Wrote {len(files)} files to {args.out}" + (f" (run {run})" if run else ""))
    if args.tenant_id is None:
        print("No --tenant-id: the two companion files carry no TenantID and will be rejected.")
    return 0


if __name__ == "__main__":
    sys.exit(main())
