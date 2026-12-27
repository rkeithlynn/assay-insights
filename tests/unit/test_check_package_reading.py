"""`scripts/check_package_reading.py` (owner, 2026-12-27): the measurement of how a draft
package's photographs are read, with a stand-in for Textract and for the model. No test here
makes a billed call.

What is held: the made-up package's values are on its pages as the script says they are
printed; a picture goes to Textract's stand-in and never to the model's; the request is the
extract step's own; the counts are right for answers that are right, wrong, missing and not
usable; the names are compared with Contract Analysis's own rule; the cost limit stops the
run before the call that would pass it; and the script holds no model ID, no price and no
retry of its own.
"""

from __future__ import annotations

import importlib.util
import re
import sys
from decimal import Decimal
from pathlib import Path
from types import ModuleType, SimpleNamespace
from typing import Any

import pytest

from assay_schemas.extraction import ID_DOCUMENT, LOAN_APPLICATION, PAYSTUB
from assay_workers.worker import ask, extract, ocr
from tests.unit.stage3 import Call, FakeModels
from tests.unit.test_check_extraction_tools import PROFILE
from tests.unit.test_check_extraction_tools import script as tools_script
from tests.unit.test_make_test_files import script as make_script  # noqa: F401

SCRIPT = Path(__file__).resolve().parents[2] / "scripts" / "check_package_reading.py"
PNG = b"\x89PNG\r\n\x1a\n"


def reading() -> ModuleType:
    name = "check_package_reading_under_test"
    if name not in sys.modules:
        spec = importlib.util.spec_from_file_location(name, SCRIPT)
        assert spec is not None and spec.loader is not None
        module = importlib.util.module_from_spec(spec)
        sys.modules[name] = module
        spec.loader.exec_module(module)
    return sys.modules[name]


def tools() -> ModuleType:
    module = tools_script()
    module.__dict__["DATE_ORDER"] = "month_first"
    return module


@pytest.fixture
def make(make_script: ModuleType) -> Any:  # noqa: F811
    """The test-file script with a camera that draws nothing: a picture is the PNG
    signature and then the lines it was taken of, so the stand-in for Textract can 'read'
    it. The pictures taken are kept."""
    taken: list[tuple[str, float, int, str | None, bytes]] = []

    def photo(
        lines: list[str],
        seed: str,
        *,
        mark: str | None,
        mark_grey: float,
        degrees: float,
        dpi: int,
    ) -> bytes:
        picture = PNG + "\n".join(lines).encode()
        taken.append((seed, degrees, dpi, None if mark is None else f"{mark} {mark_grey}", picture))
        return picture

    return SimpleNamespace(
        draft_pages=make_script.draft_pages,
        DRAFT_APPLICANT=make_script.DRAFT_APPLICANT,
        DRAFT_OTHER_PERSON=make_script.DRAFT_OTHER_PERSON,
        DRAFT_LOAN=make_script.DRAFT_LOAN,
        SPECIMEN_MARK=make_script.SPECIMEN_MARK,
        SPECIMEN_GREY=make_script.SPECIMEN_GREY,
        MARK_GREY=make_script.MARK_GREY,
        photo=photo,
        taken=taken,
    )


class Textract:
    """Reads a picture of the stand-in camera: its lines, with the mark's word between
    them where the picture has one."""

    def __init__(self) -> None:
        self.pictures: list[bytes] = []

    def read(self, picture: bytes) -> ocr.OcrPage:
        assert picture.startswith(PNG)
        self.pictures.append(picture)
        text = picture[len(PNG) :].decode()
        words = tuple(
            (0, 0, 100, 100, word, 0.99 if index else 0.71)
            for index, word in enumerate(text.split())
        )
        return ocr.OcrPage(text, words, 0.98, "1.0", "request-1")


def answers_for(package: Any, *, change: dict[str, str | None] | None = None) -> Any:
    """An answer function for the stand-in model: the fields of whichever page the request
    shows, each quoted by its own line. `change`: a field's value to give instead, or None
    to leave the field out."""
    change = change or {}

    def answer(call: Call) -> dict[str, Any]:
        # The two ID fronts print the same values: either answers for both.
        subject = next(
            s
            for s in package.values()
            if extract.TOOLS[s.form_type].name == call.tool.name and s.name in call.text
        )
        fields = []
        for name, stored, printed in subject.values:
            if name in change and change[name] is None:
                continue
            [line] = [line for line in subject.lines if printed in line][:1]
            fields.append(
                {
                    "name": name,
                    "value": change.get(name, stored),
                    "page": 1,
                    "confidence": 0.9,
                    "quote": line,
                }
            )
        return {"fields": fields}

    return answer


def models(package: Any, **options: Any) -> FakeModels:
    answer = answers_for(package, **options)
    return FakeModels(
        answers={
            extract.TOOLS[form].name: answer for form in (LOAN_APPLICATION, PAYSTUB, ID_DOCUMENT)
        }
    )


def cost(limit: str = "2.00") -> Any:
    return reading().Cost(Decimal(limit), Decimal("0.0015"), Decimal("1"), Decimal("5"))


def run(make: Any, bedrock: Any, spent: Any, **options: Any) -> tuple[bool, list[str], Textract]:
    said: list[str] = []
    textract = Textract()
    finished = reading().measure(
        make, tools(), textract.read, bedrock, PROFILE, spent, say=said.append, **options
    )
    return finished, said, textract


# --- The made-up package ----------------------------------------------------------------------


def test_every_value_said_to_be_printed_is_on_its_page_as_printed(make: Any) -> None:
    m = reading()
    package = m.subjects(make)
    assert list(package) == [m.APPLICATION, m.STUB, m.OTHER_STUB, m.FRONT, m.DARK_FRONT]
    for subject in package.values():
        text = "\n".join(subject.lines)
        assert m.printed_read(text, subject) == [name for name, _s, _p in subject.values]
        # A page with one of its lines gone no longer has that line's values.
        without = "\n".join(line for line in subject.lines if subject.name not in line)
        assert m.NAME_FIELD[subject.form_type] not in m.printed_read(without, subject)
    assert package[m.STUB].name == package[m.FRONT].name == make.DRAFT_APPLICANT
    assert package[m.OTHER_STUB].name == make.DRAFT_OTHER_PERSON
    assert package[m.FRONT].mark == package[m.DARK_FRONT].mark == "SPECIMEN"
    # The ID front as the test-file command writes it, and the same with a darker mark.
    assert package[m.FRONT].mark_grey == make.SPECIMEN_GREY == 0.9
    assert package[m.DARK_FRONT].mark_grey == make.MARK_GREY == 0.78
    assert package[m.DARK_FRONT].values == package[m.FRONT].values
    assert package[m.STUB].mark is None and package[m.APPLICATION].mark is None


def test_the_splits_own_title_rule_names_each_pages_kind(make: Any) -> None:
    m = reading()
    package = m.subjects(make)
    kinds = {label: m.kind_by_rule("\n".join(s.lines)) for label, s in package.items()}
    assert kinds == {
        m.APPLICATION: LOAN_APPLICATION,
        m.STUB: PAYSTUB,
        m.OTHER_STUB: PAYSTUB,
        m.FRONT: ID_DOCUMENT,
        m.DARK_FRONT: ID_DOCUMENT,
    }
    assert m.kind_by_rule("A letter about nothing in particular.") is None


def test_a_returned_value_is_right_only_as_the_pages_own() -> None:
    m = reading()
    assert m.right("gross_pay", "4000.00", "4000.00")
    assert not m.right("gross_pay", "4000.00", "4000")
    assert m.right("employee_name", "Mae Testperson", "MAE  TESTPERSON")
    assert not m.right("employee_name", "Mae Testperson", "Mae Testperson Jr")
    # A text the page prints with more words: the answer holds the stored form's words.
    assert m.right("issuing_authority", "State of Example", "STATE OF EXAMPLE - A FICTIONAL ISSUER")
    assert not m.right("issuing_authority", "State of Example", "State of Elsewhere")


# --- The whole measurement, with stand-ins ---------------------------------------------------


def test_every_picture_goes_to_textract_and_no_picture_goes_to_the_model(make: Any) -> None:
    m = reading()
    package = m.subjects(make)
    bedrock = models(package)
    spent = cost()
    finished, _said, textract = run(make, bedrock, spent, repeat=3)
    assert finished
    # Sixteen pictures: the pay stub, the ID front and the ID front with a darker mark five
    # ways each, the other stub once.
    assert len(textract.pictures) == spent.pages == 16
    assert [(seed, degrees, dpi) for seed, degrees, dpi, _mark, _p in make.taken] == (
        [(f"reading:{m.STUB}", degrees, dpi) for _way, degrees, dpi in m.WAYS]
        + [(f"reading:{m.FRONT}", degrees, dpi) for _way, degrees, dpi in m.WAYS]
        + [(f"reading:{m.DARK_FRONT}", degrees, dpi) for _way, degrees, dpi in m.WAYS]
        + [(f"reading:{m.OTHER_STUB}", 3.0, 150)]
    )
    assert m.WAYS[0] == (m.AS_MADE, 3.0, 150)
    # Only the ID is taken with the mark across it.
    assert {seed: mark for seed, _d, _dpi, mark, _p in make.taken} == {
        f"reading:{m.STUB}": None,
        f"reading:{m.FRONT}": "SPECIMEN 0.9",
        f"reading:{m.DARK_FRONT}": "SPECIMEN 0.78",
        f"reading:{m.OTHER_STUB}": None,
    }
    # Seventeen pages of text, three answers each: the sixteen readings and the application.
    assert len(bedrock.calls) == spent.calls == 51
    for call in bedrock.calls:
        assert isinstance(call.text, str) and "PNG" not in call.text
        assert call.profile_id == PROFILE and call.strict is True
        # The extract step's own request: its rules, its tool, its cap, the text as data.
        assert call.system.startswith(ask.DATA_RULES)
        assert call.tool in extract.TOOLS.values()
        assert call.max_tokens == extract.MAX_OUTPUT_TOKENS
        assert "BEGIN DOCUMENT TEXT" in call.text and "END DOCUMENT TEXT" in call.text
    assert sum(1 for call in bedrock.calls if call.tool is extract.TOOLS[LOAN_APPLICATION]) == 3


def test_right_answers_are_counted_right_and_the_names_agree_or_differ_as_made(make: Any) -> None:
    m = reading()
    finished, said, _textract = run(make, models(m.subjects(make)), cost(), repeat=4)
    assert finished
    report = "\n".join(said)
    assert f"  {m.STUB}, {m.AS_MADE} (3 degrees, 150 dots an inch, " in report
    assert "7 of 7 printed values read as printed; " in report
    assert "8 of 8 printed values read as printed; " in report
    assert "mean confidence 0.980, lowest 0.710; kind by rule: paystub" in report
    assert "kind by rule: id_document" in report
    assert (
        f"  {m.STUB}, {m.AS_MADE}: 4 of 4 answers usable; printed values right 28 of 28, "
        "another value 0, left out 0; 28 fields returned, 0 not found on the page, "
        "0 kept as written"
    ) in said
    assert (
        f"  {m.FRONT}, smallest: 4 of 4 answers usable; printed values right 32 of 32, "
        "another value 0, left out 0; 32 fields returned, 0 not found on the page, "
        "0 kept as written"
    ) in said
    assert (
        "  application, pay stub and ID front: the three names agree in 4 of 4 sets of "
        "answers, differ in 0, a name missing in 0"
    ) in said
    assert (
        "  application and the pay stub in another name: the names differ in 4 of 4, "
        "agree in 0, a name missing in 0"
    ) in said
    assert said[-1].startswith("Cost: 16 Textract pages, $0.0240; 68 model calls, ")
    # Nothing of a value without --show-values: no name, no number of the package.
    assert "Testperson" not in report and "Otherperson" not in report
    assert "E000" not in report and "4000" not in report and "4,000" not in report


def test_a_wrong_value_a_missing_one_and_an_unusable_answer_are_each_counted(make: Any) -> None:
    m = reading()
    package = m.subjects(make)
    stub = package[m.STUB]
    found = [
        SimpleNamespace(
            name="employee_name", value="Mae Testperson", grounded=True, as_written=None
        ),
        SimpleNamespace(name="gross_pay", value="400.00", grounded=False, as_written=None),
        SimpleNamespace(name="net_pay", value="$3,000", grounded=True, as_written="not_a_number"),
        SimpleNamespace(
            name="employer_name", value="Example Employer, Inc.", grounded=True, as_written=None
        ),
    ]
    tally = m.tallied(stub, [found, None])
    assert (tally.answers, tally.not_usable) == (2, 1)
    assert tally.right == {"employee_name": 1, "employer_name": 1}
    assert tally.other_value == {"gross_pay": 1, "net_pay": 1}
    # The three the answer did not give, and all seven of the answer that was not usable.
    assert sum(tally.left_out.values()) == 3 + 7
    assert (tally.fields, tally.not_grounded, tally.as_written) == (4, 1, 1)
    assert tally.names == ["Mae Testperson", None]


def test_a_model_that_leaves_the_name_out_is_said_so_and_not_counted_as_agreeing(
    make: Any,
) -> None:
    m = reading()
    bedrock = models(m.subjects(make), change={"employee_name": None})
    finished, said, _textract = run(make, bedrock, cost(), repeat=2)
    assert finished
    assert (
        "  application, pay stub and ID front: the three names agree in 0 of 2 sets of "
        "answers, differ in 0, a name missing in 2"
    ) in said
    assert "      employee_name: right 0, another value 0, left out 2" in said


def test_names_are_compared_with_contract_analysiss_own_rule() -> None:
    m = reading()
    one = ["Mae Testperson", "Mae Testperson", None, "Mae Testperson"]
    two = ["MAE TESTPERSON", "Mae Otherperson", "Mae Testperson", "Mae A. Testperson"]
    assert m.names_across(one, two) == (2, 1, 1)
    with pytest.raises(ValueError):
        m.names_across(one, two[:2])


# --- The limit -------------------------------------------------------------------------------


def test_the_run_stops_before_the_textract_page_that_would_pass_the_limit(make: Any) -> None:
    m = reading()
    bedrock = models(m.subjects(make))
    spent = cost("0.0040")
    finished, said, textract = run(make, bedrock, spent, repeat=2)
    assert not finished
    assert len(textract.pictures) == spent.pages == 2 and bedrock.calls == []
    assert "  STOPPED: the next Textract page could take the cost over $0.0040." in said
    assert spent.total <= spent.limit


def test_the_run_stops_before_the_model_call_that_would_pass_the_limit(make: Any) -> None:
    m = reading()
    bedrock = models(m.subjects(make))
    # Room for the sixteen pages and for a few calls: the first call is weighed a token a
    # byte with its whole output cap, each later one at twice the dearest so far.
    spent = cost("0.0800")
    finished, said, textract = run(make, bedrock, spent, repeat=50)
    assert not finished and len(textract.pictures) == 16
    assert 0 < len(bedrock.calls) == spent.calls < 50 * 17
    assert spent.total <= spent.limit
    assert spent.total + 2 * spent.dearest > spent.limit
    assert any(line.startswith("  STOPPED: the next model call could take") for line in said)


def test_a_limit_too_small_for_the_first_model_call_sends_none(make: Any) -> None:
    m = reading()
    bedrock = models(m.subjects(make))
    spent = cost("0.0245")
    finished, _said, textract = run(make, bedrock, spent, repeat=1)
    assert not finished and len(textract.pictures) == 16 and bedrock.calls == []


def test_photos_only_makes_no_model_call(make: Any) -> None:
    m = reading()
    bedrock = models(m.subjects(make))
    finished, said, textract = run(make, bedrock, cost(), repeat=5, photos_only=True)
    assert finished and len(textract.pictures) == 16 and bedrock.calls == []
    assert not any(line.startswith("2.") or line.startswith("3.") for line in said)


def test_only_one_picture_is_read_and_extracted_and_no_names_are_compared(make: Any) -> None:
    m = reading()
    bedrock = models(m.subjects(make))
    spent = cost()
    finished, said, textract = run(make, bedrock, spent, repeat=2, only=m.DARK_FRONT)
    assert finished and len(textract.pictures) == spent.pages == 5
    assert {seed for seed, *_rest in make.taken} == {f"reading:{m.DARK_FRONT}"}
    assert len(bedrock.calls) == 10
    assert all(call.tool is extract.TOOLS[ID_DOCUMENT] for call in bedrock.calls)
    assert not any(line.startswith("3.") for line in said)


def test_a_refused_page_or_call_ends_the_run_and_is_said(make: Any) -> None:
    m = reading()
    package = m.subjects(make)

    def refuses(_picture: bytes) -> ocr.OcrPage:
        raise ocr.OcrFailed("ThrottlingException")

    said: list[str] = []
    spent = cost()
    assert not m.measure(
        make, tools(), refuses, models(package), PROFILE, spent, repeat=1, say=said.append
    )
    assert f"  STOPPED: Textract refused {m.STUB}, {m.AS_MADE}: ThrottlingException." in said
    assert spent.pages == 0 and spent.calls == 0


# --- What the script may not hold -------------------------------------------------------------


def test_the_script_holds_no_model_id_no_price_and_asks_each_thing_once() -> None:
    source = SCRIPT.read_text(encoding="utf-8")
    assert not re.search(r"anthropic|claude-|haiku|sonnet|opus|titan", source, re.IGNORECASE)
    assert "0.0015" not in source and "textractPricePerPage" in source
    assert 'tools.stack_config("defaultIngestModel"' in source
    assert "ocr.TextractOcr(client, retry_seconds=0.0)" in source
    assert "tools.one_try(session)" in source
    # The limit is not optional.
    assert 'parser.add_argument("--max-cost", type=Decimal, required=True)' in source
    # It writes nothing in AWS and no file: the only clients are Textract's and the model's.
    assert source.count("session.client(") == 1 and "put_object" not in source
    assert "write_bytes" not in source and "write_text" not in source


def test_textract_is_asked_once_a_page_with_no_retry(make: Any) -> None:
    m = reading()

    class Client:
        calls = 0

        def detect_document_text(self, **request: Any) -> dict[str, Any]:
            Client.calls += 1
            assert set(request) == {"Document"} and set(request["Document"]) == {"Bytes"}
            from botocore.exceptions import ClientError

            raise ClientError({"Error": {"Code": "ThrottlingException"}}, "DetectDocumentText")

    session = SimpleNamespace(client=lambda _service, config: Client())
    with pytest.raises(ocr.OcrFailed):
        m.one_try_ocr(session).read(PNG)
    assert Client.calls == 1
