"""A model with a higher price for long prompts never gets one (the catalog deploy; owner,
2026-12-04).

`WorkerModel.long_prompt_tokens` is the number of prompt tokens above which AWS charges the
model a higher price. A request to such a model is held to `ask.LONG_PROMPT_SHARE_PERCENT` of
that number, counted in bytes: its instructions, its tool, its text and the request's own
overhead. A token is never shorter than a byte, so the prompt is under the number.

**A model without the number keeps its requests exactly as they were** (the owner's change):
the windows of `ask.windows` and the calls of the split step are compared here with what the
code before the catalog deploy made, kept in this file word for word.
"""

from __future__ import annotations

import itertools
import json
import logging
import uuid
from collections.abc import Iterator, Sequence
from contextlib import contextmanager
from decimal import Decimal
from pathlib import Path
from typing import Any

import pytest

from assay_db import catalog
from assay_infra import config as infra_config
from assay_schemas.extraction import FORMS, MAX_PAGES_PER_CALL
from assay_workers.worker import ask, budget, extract, signers, split
from assay_workers.worker import run as worker_run
from assay_workers.worker.model import Tool, WorkerModel
from assay_workers.worker.pagetext import PageTexts
from tests.unit.pgtest import requires_db
from tests.unit.stage3 import FakeModels, reads_the_package, tool_call
from tests.unit.step6 import TEST_INGEST_MODEL, Db, FakeQueue, FakeStorage
from tests.unit.test_pipeline_step6 import World
from tests.unit.test_worker_stage2 import start
from tests.unit.test_worker_stage3 import detail, note, package, pdf
from tests.unit.test_worker_step6 import deps_for

HAIKU_LIKE = 100_000  # a threshold as a real model has one; made up here


def model(long_prompt_tokens: int | None = None, *, strict: bool = True) -> WorkerModel:
    return WorkerModel(
        model_id=uuid.uuid4(),
        profile_id="us.example.model-v1",
        price_in=Decimal("0.11"),
        price_out=Decimal("0.55"),
        strict_tools=strict,
        long_prompt_tokens=long_prompt_tokens,
    )


def store(tmp_path: Path, texts: Sequence[str]) -> PageTexts:
    pages = [{"page": n, "source": "native", "text": text} for n, text in enumerate(texts, 1)]
    return PageTexts.from_pages(pages, tmp_path / f"pages-{uuid.uuid4().hex}.jsonl")


# What a request holds beside its block of text, for every kind of call the steps make.
CALLS: list[tuple[str, str, Tool]] = [
    ("split", split.INSTRUCTIONS, split.TOOL),
    ("signers", signers.INSTRUCTIONS, signers.TOOL),
    *[
        (f"extract {name}", extract.instructions(spec), extract.TOOLS[name])
        for name, spec in FORMS.items()
        if name in extract.TOOLS
    ],
]


def request_bytes(instructions: str, tool: Tool, block: str) -> int:
    """A whole request as the cost reservation counts it: every byte the model reads, and the
    request's own overhead."""
    schema = json.dumps(dict(tool.schema), separators=(",", ":"))
    parts = (ask.DATA_RULES + instructions, block, tool.name, tool.description, schema)
    return sum(len(part.encode("utf-8")) for part in parts) + budget.REQUEST_OVERHEAD_TOKENS


# --- The arithmetic -------------------------------------------------------------------------------


def test_the_share_is_one_named_number_and_it_is_ninety_percent() -> None:
    assert ask.LONG_PROMPT_SHARE_PERCENT == 90
    source = Path(ask.__file__).read_text(encoding="utf-8")
    # The share is written once; nothing else in the module scales a threshold.
    assert source.count("LONG_PROMPT_SHARE_PERCENT // 100") == 1


@pytest.mark.parametrize(
    "pages",
    [
        [],
        [(1, "")],
        [(1, "plain text"), (2, "more\nlines\n")],
        [(7, "héllo wörld"), (12, "日本語のテキスト"), (300, "😀 four bytes each 😀")],
        [(n, "x" * n) for n in range(1, 60)],
    ],
)
def test_a_blocks_size_is_known_without_making_it(pages: list[tuple[int, str]]) -> None:
    """`framed_bytes` is exact: the marker lines carry a value of a fixed length."""
    for _ in range(3):  # a new value each time, the same size
        assert ask.framed_bytes(pages) == len(ask.frame(pages).encode("utf-8"))


def test_a_model_with_one_price_has_no_ceiling() -> None:
    for _name, instructions, tool in CALLS:
        assert ask.text_room(model(None), instructions=instructions, tool=tool) is None


@pytest.mark.parametrize("threshold", [10_000, 50_000, HAIKU_LIKE, 1_000_000])
def test_the_room_for_text_is_the_share_less_everything_else_in_the_request(
    threshold: int,
) -> None:
    for _name, instructions, tool in CALLS:
        room = ask.text_room(model(threshold), instructions=instructions, tool=tool)
        assert room is not None
        # A block that fills the room makes a request of exactly the share, in bytes.
        assert request_bytes(instructions, tool, "x" * room) == threshold * 90 // 100
        # So its prompt has fewer tokens than the threshold: a token is at least a byte.
        assert request_bytes(instructions, tool, "x" * room) < threshold


def test_every_call_has_room_at_the_smallest_threshold_config_accepts() -> None:
    """Stack config and the catalog loader refuse a threshold under 10,000. At exactly that,
    every kind of call still has room for text beside its own instructions and tool."""
    assert infra_config.MIN_LONG_PROMPT_TOKENS == catalog.MIN_LONG_PROMPT_TOKENS == 10_000
    for name, instructions, tool in CALLS:
        room = ask.text_room(model(10_000), instructions=instructions, tool=tool)
        assert room is not None and room >= ask.MIN_TEXT_ROOM_BYTES, name


def test_a_threshold_that_leaves_no_room_fails_by_name_and_sends_nothing() -> None:
    """Not reachable through config. If it were: the step fails with a name of its own."""
    with pytest.raises(ask.NoRoomForText) as refused:
        ask.text_room(model(5_000), instructions=split.INSTRUCTIONS, tool=split.TOOL)
    assert refused.value.error_type == "NoRoomUnderLongPromptThreshold"


# --- A model with one price: its windows and calls are what they were -----------------------------


def windows_before_the_catalog_deploy(
    texts: PageTexts,
    pages: Sequence[int],
    *,
    page_chars: int = 20_000,
    call_chars: int = 120_000,
    overlap: int = 1,
) -> list[tuple[tuple[int, ...], tuple[int, ...], tuple[str, ...]]]:
    """`ask.windows` as it was at the commit before the catalog deploy, word for word but for
    what it returns: (pages, cut, bodies) for each window."""
    cut_text: dict[int, str] = {}
    cut: set[int] = set()
    for number in pages:
        body = texts.page(number).text
        if len(body) > page_chars:
            body = body[:page_chars]
            cut.add(number)
        cut_text[number] = body
    found: list[tuple[tuple[int, ...], tuple[int, ...], tuple[str, ...]]] = []
    start = 0
    ordered = list(pages)
    while start < len(ordered):
        size, end = 0, start
        while end < len(ordered) and (
            end == start or size + len(cut_text[ordered[end]]) <= call_chars
        ):
            size += len(cut_text[ordered[end]])
            end += 1
        chosen = tuple(ordered[start:end])
        found.append(
            (chosen, tuple(n for n in chosen if n in cut), tuple(cut_text[n] for n in chosen))
        )
        if end >= len(ordered):
            break
        start = max(end - overlap, start + 1)
    return found


def documents() -> dict[str, list[str]]:
    line = "The borrower agrees to the terms set out in this section of the agreement.\n"
    return {
        "three short pages": ["Loan application\nBorrower: A", "Pay stub", "Certificate"],
        "one long form": [line * 400 for _ in range(12)],  # about 30,000 characters a page
        "a page over the page limit": ["short", line * 300, "z" * 25_000, line * 5],
        "pages of exactly the limits": ["a" * 20_000, "b" * 20_000, "c" * 120_000, "d"],
        "many small pages": [f"Page {n}\n" + line * 3 for n in range(1, 400)],
        "text of several bytes a character": [
            "日本語のテキスト。" * 2_000,
            "😀" * 15_000,
            "é" * 30_000,
        ],
        "empty pages": ["", "", "x", ""],
    }


@pytest.mark.parametrize("name", sorted(documents()))
def test_a_model_with_one_price_keeps_its_windows_byte_for_byte(tmp_path: Path, name: str) -> None:
    """The three catalog models have no threshold. Their windows, for extraction and for the
    signers step, are exactly those the code made before the catalog deploy."""
    texts = store(tmp_path, documents()[name])
    try:
        pages = list(range(1, len(texts) + 1))
        was = windows_before_the_catalog_deploy(texts, pages)
        for _kind, instructions, tool in CALLS:
            room = ask.text_room(model(None), instructions=instructions, tool=tool)
            assert room is None
            now = ask.windows(texts, pages, max_bytes=room)
            assert [(w.pages, w.cut, w.bodies) for w in now] == was
        # And with nothing said at all, as every caller called it before.
        assert [(w.pages, w.cut, w.bodies) for w in ask.windows(texts, pages)] == was
    finally:
        texts.close()
    assert (ask.MAX_CALL_CHARS, ask.MAX_PAGE_CHARS) == (120_000, 20_000)


@pytest.mark.parametrize("pages", [0, 1, 39, 40, 41, 80, 97])
def test_a_model_with_one_price_keeps_the_splits_forty_pages_of_1500(
    tmp_path: Path, pages: int
) -> None:
    """The split's calls for a model with no threshold: forty pages a call, by count alone,
    the first 1,500 characters of each. As before, whatever the text weighs in bytes."""
    texts = store(tmp_path, [f"Page {n} " + "日本語😀é" * 900 for n in range(1, pages + 1)])
    try:
        left = list(range(1, pages + 1))
        was = [
            {n: texts.page(n).text[:1_500] for n in left[start : start + 40]}
            for start in range(0, len(left), 40)
        ]
        assert split.calls_of(texts, left) == was
        assert split.calls_of(texts, left, None) == was
        assert [list(call) for call in split.calls_of(texts, left)] == [
            left[start : start + 40] for start in range(0, len(left), 40)
        ]
    finally:
        texts.close()
    assert (MAX_PAGES_PER_CALL, split.MODEL_PAGE_CHARS) == (40, 1_500)


# --- A model with a threshold: every request is under it -----------------------------------------


@pytest.mark.parametrize("name", sorted(documents()))
@pytest.mark.parametrize("threshold", [10_000, HAIKU_LIKE])
def test_every_window_of_a_model_with_a_threshold_makes_a_request_under_it(
    tmp_path: Path, name: str, threshold: int
) -> None:
    texts = store(tmp_path, documents()[name])
    try:
        pages = list(range(1, len(texts) + 1))
        for _kind, instructions, tool in CALLS[1:]:  # the split has its own calls
            room = ask.text_room(model(threshold), instructions=instructions, tool=tool)
            found = ask.windows(texts, pages, max_bytes=room)
            for window in found:
                block = ask.window_block(window)
                assert request_bytes(instructions, tool, block) <= threshold * 90 // 100
            # Whole pages, in order, none left out, each window moving on.
            assert found[0].pages[0] == 1 and found[-1].pages[-1] == pages[-1]
            assert all(w.pages == tuple(range(w.pages[0], w.pages[-1] + 1)) for w in found)
            assert all(b.pages[0] > a.pages[0] for a, b in itertools.pairwise(found))
            assert {n for w in found for n in w.pages} == set(pages)
    finally:
        texts.close()


def test_an_english_window_is_smaller_under_the_threshold_and_still_overlaps(
    tmp_path: Path,
) -> None:
    """What the ceiling costs: a long form is read in more windows. One page is still repeated
    between a window and the next."""
    line = "The borrower agrees to the terms set out in this section of the agreement.\n"
    texts = store(tmp_path, [line * 250 for _ in range(12)])  # 19,000 characters a page
    try:
        pages = list(range(1, 13))
        spec = FORMS["general_form"]
        tool = extract.TOOLS["general_form"]
        room = ask.text_room(model(HAIKU_LIKE), instructions=extract.instructions(spec), tool=tool)
        assert room is not None and 80_000 < room < 90_000
        one_price = ask.windows(texts, pages)
        held = ask.windows(texts, pages, max_bytes=room)
        assert [w.pages for w in one_price] == [(1, 2, 3, 4, 5, 6), (6, 7, 8, 9, 10, 11), (11, 12)]
        assert [w.pages for w in held] == [(1, 2, 3, 4), (4, 5, 6, 7), (7, 8, 9, 10), (10, 11, 12)]
        assert not any(w.cut for w in held)
    finally:
        texts.close()


def test_a_page_that_alone_is_over_the_ceiling_is_cut_at_a_whole_character_and_named(
    tmp_path: Path,
) -> None:
    """A page of 20,000 characters is under the page limit and can still weigh 80,000 bytes.
    For a small threshold it is cut to what fits, as a page over the page limit is cut, and
    named in `cut`, which is what makes the step record `page_text_truncated`."""
    big = "日本語😀" * 5_000  # 20,000 characters, 65,000 bytes
    texts = store(tmp_path, ["before", big, "after"])
    try:
        room = 30_000
        found = ask.windows(texts, [1, 2, 3], max_bytes=room)
        assert [w.pages for w in found] == [(1,), (1, 2), (2, 3)] or all(
            len(ask.window_block(w).encode("utf-8")) <= room for w in found
        )
        for window in found:
            assert len(ask.window_block(window).encode("utf-8")) <= room
        cut = [body for w in found for n, body in zip(w.pages, w.bodies, strict=True) if n == 2]
        assert cut and all(big.startswith(body) and body != big for body in cut)
        # Cut where a character ends: what is kept decodes, and is not one byte short of more.
        assert all(body.encode("utf-8").decode("utf-8") == body for body in cut)
        assert all(2 in w.cut for w in found if 2 in w.pages)
        assert not any(1 in w.cut or 3 in w.cut for w in found)
        # With no ceiling the page is whole, and nothing is cut.
        assert [w.cut for w in ask.windows(texts, [1, 2, 3])] == [()]
    finally:
        texts.close()


def test_the_page_limit_still_cuts_first(tmp_path: Path) -> None:
    texts = store(tmp_path, ["x" * 25_000])
    try:
        [window] = ask.windows(texts, [1], max_bytes=50_000)
        assert window.cut == (1,) and len(window.bodies[0]) == 20_000
    finally:
        texts.close()


@pytest.mark.parametrize("threshold", [10_000, HAIKU_LIKE])
def test_the_splits_calls_for_a_model_with_a_threshold_are_under_it(
    tmp_path: Path, threshold: int
) -> None:
    heavy = ["Untitled " + "日本語😀é" * 900 for _ in range(90)]  # 1,500 shown: about 3,900 bytes
    light = [f"Untitled page {n}\n" + "plain words " * 200 for n in range(90)]
    for bodies in (heavy, light):
        texts = store(tmp_path, bodies)
        try:
            left = list(range(1, len(bodies) + 1))
            room = ask.text_room(model(threshold), instructions=split.INSTRUCTIONS, tool=split.TOOL)
            calls = split.calls_of(texts, left, room)
            assert [n for call in calls for n in call] == left  # every page once, in order
            for shown in calls:
                assert 1 <= len(shown) <= MAX_PAGES_PER_CALL
                block = ask.frame(list(shown.items()))
                assert request_bytes(split.INSTRUCTIONS, split.TOOL, block) <= threshold * 90 // 100
                for number, body in shown.items():
                    assert texts.page(number).text[:1_500].startswith(body)
        finally:
            texts.close()


def test_english_pages_are_split_forty_a_call_under_a_real_threshold_too(tmp_path: Path) -> None:
    """Forty pages of 1,500 plain characters are about 62,000 bytes: under the ceiling of a
    threshold of 100,000, so such a document is batched as it always was."""
    texts = store(tmp_path, [f"Untitled page {n}\n" + "plain words " * 200 for n in range(90)])
    try:
        left = list(range(1, 91))
        room = ask.text_room(model(HAIKU_LIKE), instructions=split.INSTRUCTIONS, tool=split.TOOL)
        assert split.calls_of(texts, left, room) == split.calls_of(texts, left)
    finally:
        texts.close()


# --- Through the steps ----------------------------------------------------------------------------


@pytest.fixture
def w(step6_db: Db) -> Iterator[World]:
    yield World(db=step6_db, storage=FakeStorage(), queue=FakeQueue())


@pytest.fixture
def engines() -> Iterator[list[Any]]:
    made: list[Any] = []
    yield made
    for engine in made:
        engine.dispose()


@contextmanager
def the_tenants_model(w: World, *, strict: bool, long_prompt: int | None) -> Iterator[None]:
    """The test catalog's ingest model with other request settings, for one test; put back
    afterwards (the database is shared by every test of the session)."""
    was = w.db.rows(
        "SELECT strict_tools, long_prompt_tokens FROM assay.ai_models WHERE id = %s",
        TEST_INGEST_MODEL,
    )
    w.db.execute(
        "UPDATE assay.ai_models SET strict_tools = %s, long_prompt_tokens = %s WHERE id = %s",
        strict,
        long_prompt,
        TEST_INGEST_MODEL,
    )
    try:
        yield
    finally:
        w.db.execute(
            "UPDATE assay.ai_models SET strict_tools = %s, long_prompt_tokens = %s WHERE id = %s",
            was[0][0],
            was[0][1],
            TEST_INGEST_MODEL,
        )


def long_form() -> bytes:
    first = package()[0] + ["Page 1 of 3"]
    second = [
        *note(),
        "Section 2",
        "Employer: Example Employer, Inc.",
        *[f"Statement {n}: nothing to add here." for n in range(20)],
        "Page 2 of 3",
    ]
    third = [*note(), *[f"Declaration {n}: nothing to add here." for n in range(60)], "Page 3 of 3"]
    return pdf([first, second, third])


@requires_db
def test_a_step_sizes_its_calls_by_the_tenants_models_threshold(
    w: World, tmp_path: Path, engines: list[Any]
) -> None:
    """The same three-page form: one call for a model with one price, and more than one for a
    model whose threshold leaves room for less than the form. Every request to that model is
    under the share of its threshold, and nothing is flagged for it."""
    doc_id, b, job = start(w, long_form())
    models = reads_the_package()
    deps = deps_for(w, job, b.tenant_id, tmp_path, engines, models=models)
    assert worker_run.run(job, deps) == "continue"
    assert [tuple(c.pages) for c in models.of("record_loan_application")] == [(1, 2, 3)]
    assert detail(w, doc_id, "extract")["review"] == []

    with the_tenants_model(w, strict=True, long_prompt=10_000):
        doc_id, b, job = start(w, long_form())
        models = reads_the_package()
        deps = deps_for(w, job, b.tenant_id, tmp_path, engines, models=models)
        assert worker_run.run(job, deps) == "continue"
        calls = models.of("record_loan_application")
        assert len(calls) > 1 and {n for c in calls for n in c.pages} == {1, 2, 3}
        for call in models.calls:
            size = request_bytes(call.system.removeprefix(ask.DATA_RULES), call.tool, call.text)
            assert size <= 9_000
        # Whole pages in each window: nothing was cut, so nothing is flagged.
        assert detail(w, doc_id, "extract")["review"] == []


@requires_db
def test_a_page_cut_for_the_ceiling_is_flagged_as_a_cut_page_is(
    w: World, tmp_path: Path, engines: list[Any]
) -> None:
    """One page that alone does not fit under the model's ceiling: the step reads what fits
    and records `page_text_truncated`, the reason a page over the page limit has."""
    filler = [f"Declaration {n}: nothing at all to add to this line here." for n in range(52)]

    def one_long_page() -> bytes:
        return pdf([package()[0] + filler])  # a new document each time

    with the_tenants_model(w, strict=True, long_prompt=10_000):
        doc_id, b, job = start(w, one_long_page())
        models = reads_the_package()
        deps = deps_for(w, job, b.tenant_id, tmp_path, engines, models=models)
        assert worker_run.run(job, deps) == "continue"
        [call] = models.of("record_loan_application")
        assert (
            request_bytes(call.system.removeprefix(ask.DATA_RULES), call.tool, call.text) <= 9_000
        )
        assert "page_text_truncated" in detail(w, doc_id, "extract")["review"]
    # The same page, a model with one price: read whole, and not flagged.
    doc_id, b, job = start(w, one_long_page())
    deps = deps_for(w, job, b.tenant_id, tmp_path, engines, models=reads_the_package())
    assert worker_run.run(job, deps) == "continue"
    assert "page_text_truncated" not in detail(w, doc_id, "extract")["review"]


def untitled_page() -> bytes:
    """One page no rule places, so the split step asks the model. A new document each time."""
    return pdf([[*note(), "An untitled page of general terms."]])


@requires_db
def test_a_reply_above_the_threshold_is_said_at_error_in_numbers(
    w: World, tmp_path: Path, engines: list[Any], caplog: pytest.LogCaptureFixture
) -> None:
    """It cannot happen by construction. If Bedrock ever counts more input tokens than the
    model's threshold, the worker says so: the step, the two numbers, and nothing else."""

    def far_too_many(call: Any) -> Any:
        return tool_call(
            {
                "pages": [
                    {"page": n, "form_type": "general_form", "confidence": 0.9, "evidence": ""}
                    for n in call.pages
                ]
            },
            tokens_in=10_001,
            tokens_out=10,
        )

    with the_tenants_model(w, strict=True, long_prompt=10_000):
        _doc_id, b, job = start(w, untitled_page())
        models = FakeModels(answers={"assign_pages_with_evidence": far_too_many})
        deps = deps_for(w, job, b.tenant_id, tmp_path, engines, models=models)
        with caplog.at_level(logging.INFO, logger="assay.worker"):
            assert worker_run.run(job, deps) == "continue"
    said = [r for r in caplog.records if r.getMessage() == ask.ABOVE_LONG_PROMPT]
    assert ask.ABOVE_LONG_PROMPT == "a call was billed above the model's long-prompt threshold"
    [line] = said
    assert line.levelno == logging.ERROR
    assert (line.step, line.input_tokens, line.long_prompt_tokens) == ("split", 10_001, 10_000)  # type: ignore[attr-defined]
    # Numbers and a step's name: no document, no tenant, no text.
    extras = set(vars(line)) - set(vars(logging.LogRecord("", 0, "", 0, "", None, None)))
    assert extras - {"taskName", "message", "asctime"} == {
        "step",
        "input_tokens",
        "long_prompt_tokens",
    }


@requires_db
def test_a_reply_at_or_under_the_threshold_and_any_reply_of_a_one_price_model_says_nothing(
    w: World, tmp_path: Path, engines: list[Any], caplog: pytest.LogCaptureFixture
) -> None:
    def many(call: Any) -> Any:
        return tool_call(
            {
                "pages": [
                    {"page": n, "form_type": "general_form", "confidence": 0.9, "evidence": ""}
                    for n in call.pages
                ]
            },
            tokens_in=10_000,
            tokens_out=10,
        )

    with caplog.at_level(logging.INFO, logger="assay.worker"):
        with the_tenants_model(w, strict=True, long_prompt=10_000):
            _doc_id, b, job = start(w, untitled_page())
            models = FakeModels(answers={"assign_pages_with_evidence": many})
            deps = deps_for(w, job, b.tenant_id, tmp_path, engines, models=models)
            assert worker_run.run(job, deps) == "continue"
        # A model with one price, whatever Bedrock counts.
        _doc_id, b, job = start(w, untitled_page())
        models = FakeModels(answers={"assign_pages_with_evidence": many})
        deps = deps_for(w, job, b.tenant_id, tmp_path, engines, models=models)
        assert worker_run.run(job, deps) == "continue"
    assert not [r for r in caplog.records if r.getMessage() == ask.ABOVE_LONG_PROMPT]
