"""The demonstration set (owner, 2026-12-07): made-up loan packets that say on every page
that they are fictional, imitate no real company, and read the way the pipeline expects."""

from __future__ import annotations

import importlib.util
import json
import sys
import uuid
from collections.abc import Callable
from pathlib import Path
from types import ModuleType

import pytest

from assay_schemas.extraction import AUDIT_TRAIL, LOAN_APPLICATION
from assay_workers.worker import placed, split
from tests.unit import placed_pages as pp

ROOT = Path(__file__).resolve().parents[2]
TENANT = uuid.UUID("7f3a91c2-0000-4000-8000-000000000001")
# Names of real companies and their certificates that the set must never carry.
FORBIDDEN = (
    "docusign",
    "crypton",
    "adobe",
    "acrobat",
    "certificate of completion",
)


@pytest.fixture(scope="module")
def demo() -> ModuleType:
    sys.path.insert(0, str(ROOT / "scripts"))
    spec = importlib.util.spec_from_file_location(
        "make_demo_files", ROOT / "scripts" / "make_demo_files.py"
    )
    assert spec and spec.loader
    module = importlib.util.module_from_spec(spec)
    sys.modules["make_demo_files"] = module
    spec.loader.exec_module(module)
    return module


@pytest.fixture(scope="module")
def files(demo: ModuleType) -> dict[str, bytes]:
    found: dict[str, bytes] = demo.demo_files(TENANT)
    return found


def page_of(pages: list[str]) -> Callable[[int], str]:
    def text_of(number: int) -> str:
        return pages[number - 1]

    return text_of


def texts(body: bytes) -> list[str]:
    return [page.text for page in pp.seen(body)]


def test_the_set_is_14_pdfs_and_2_companion_files(files: dict[str, bytes]) -> None:
    pdfs = [n for n in files if n.endswith(".pdf")]
    assert len(pdfs) == 14 and len(files) == 16
    for name in (n for n in files if n.endswith(".json")):
        assert name.replace(".json", ".pdf") in files
        assert json.loads(files[name])["TenantID"] == str(TENANT)


def test_every_page_says_it_is_fictional_and_no_real_company_is_named(
    demo: ModuleType, files: dict[str, bytes]
) -> None:
    for name, body in files.items():
        if not name.endswith(".pdf"):
            assert not any(word in body.decode().casefold() for word in FORBIDDEN), name
            continue
        for text in texts(body):
            assert demo.NOTE in " ".join(text.split()), name
            assert not any(word in text.casefold() for word in FORBIDDEN), name


def test_the_electronically_signed_packets_end_with_an_audit_trail_a_rule_places(
    demo: ModuleType, files: dict[str, bytes]
) -> None:
    for n, loan in enumerate(demo.DEMO_LOANS, start=1):
        body = files[f"{n:02d}-loan-packet-{loan.key}.pdf"]
        pages = texts(body)
        assert len(pages) == 4
        rules = split.by_rules(placed._Texts(len(pages), page_of(pages)))
        audit = {k for k, p in rules.items() if p.form_type == AUDIT_TRAIL}
        assert audit == ({4} if loan.signed_at else set()), loan.key


def test_the_loan_applications_are_placed_by_rule(files: dict[str, bytes]) -> None:
    for name in (
        "09-loan-application-ortiz.pdf",
        "10-loan-application-petrova.pdf",
        "14-loan-application-lindqvist.pdf",
    ):
        pages = texts(files[name])
        rules = split.by_rules(placed._Texts(len(pages), page_of(pages)))
        assert {p.form_type for p in rules.values()} == {LOAN_APPLICATION}, name


def test_a_fresh_set_is_new_documents(demo: ModuleType) -> None:
    one, two = demo.demo_files(TENANT, "aaaa1111"), demo.demo_files(TENANT, "bbbb2222")
    assert all(one[n] != two[n] for n in one if n.endswith(".pdf"))
    assert demo.demo_files(TENANT) == demo.demo_files(TENANT)


def test_every_demo_question_has_an_answer_and_a_kind(demo: ModuleType) -> None:
    kinds = {kind for kind, _, _ in demo.QUESTIONS}
    assert kinds == {"text", "across", "negative"} and 8 <= len(demo.QUESTIONS) <= 10


def test_only_the_uncertain_packet_has_its_signature_page_after_the_authorization(
    files: dict[str, bytes], demo: ModuleType
) -> None:
    """The one packet meant to need review (owner, 2026-12-07): Lindqvist's signature page
    follows the payment authorization, with no title or loan number; Carter's, also signed
    in person, follows the note."""
    assert demo.UNCERTAIN_PACKET == "lindqvist"
    lindqvist = texts(files["07-loan-packet-lindqvist.pdf"])
    carter = texts(files["08-loan-packet-carter.pdf"])
    assert (
        "PAYMENT AUTHORIZATION" in lindqvist[2]
        and "Signed in person by Sofia Lindqvist" in lindqvist[3]
    )
    # Nothing ties the last page to one form: no title, no loan number.
    assert "SIGNATURE PAGE" not in lindqvist[3] and "CHL-24007" not in lindqvist[3]
    assert split.title_of(split.heading_of(lindqvist[3])) is None
    assert "PROMISSORY NOTE" in carter[0] and "SIGNATURE PAGE" in carter[1]
    assert "PAYMENT AUTHORIZATION" in carter[3]
