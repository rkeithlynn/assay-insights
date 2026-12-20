"""What a question's hits become before a model sees them (owner, 2026-12-20): the hits of
one page are one passage, a document gives at most two, the index is read a page at a time,
and a request's stored answers are read together on one client. No database: pure code and
stand-ins."""

from __future__ import annotations

import datetime as dt
import threading
import uuid
from collections.abc import Mapping
from typing import Any

import pytest
from pydantic import SecretStr

from assay_api import query
from assay_api.routes.chat import S3ChatLog
from assay_tss.models import Credentials, StorageAccess, StorageContext

DOC_A, DOC_B, DOC_C = (uuid.UUID(int=n) for n in (1, 2, 3))
PAGE = (
    "This agreement is made between the lender and the borrower named below. "
    "The borrower promises to pay the principal with interest in monthly payments. "
    "A late charge applies to any payment received more than ten days after it is due."
)


def piece(
    doc: uuid.UUID, chunk: int, page: int, start: int, end: int, text: str = PAGE
) -> query.Hit:
    return query.Hit(doc, 1, chunk, page, text[start:end], char_start=start, char_end=end)


# --- One page, one passage --------------------------------------------------------------------


def test_two_overlapping_chunks_of_one_page_are_one_passage_with_the_overlap_written_once() -> None:
    first, second = piece(DOC_A, 0, 1, 0, 120), piece(DOC_A, 1, 1, 90, len(PAGE))
    [passage] = query.merged([second, first])
    assert passage.text == PAGE
    assert (passage.document_id, passage.page, passage.chunks) == (DOC_A, 1, (0, 1))
    # Sent apart, as before, the thirty characters both chunks hold went to the model twice.
    assert len(first.text) + len(second.text) == len(PAGE) + 30


def test_chunks_that_do_not_touch_keep_all_their_text_with_a_gap_between() -> None:
    first, second = piece(DOC_A, 0, 1, 0, 40), piece(DOC_A, 3, 1, 100, 160)
    [passage] = query.merged([first, second])
    assert passage.text == PAGE[0:40] + query.GAP + PAGE[100:160]


def test_a_chunk_inside_another_adds_nothing() -> None:
    whole, inside = piece(DOC_A, 0, 1, 0, 200), piece(DOC_A, 1, 1, 50, 120)
    [passage] = query.merged([inside, whole])
    assert passage.text == PAGE[0:200]


@pytest.mark.parametrize(
    "second",
    [
        query.Hit(DOC_A, 1, 1, 1, "Words whose place in the page is not known."),
        # A row whose positions do not fit its text: nothing is cut on its word.
        query.Hit(DOC_A, 1, 1, 1, "Short text.", char_start=20, char_end=400),
    ],
)
def test_a_chunk_whose_place_is_not_known_is_never_cut(second: query.Hit) -> None:
    first = piece(DOC_A, 0, 1, 0, 120)
    [passage] = query.merged([first, second])
    assert first.text in passage.text and second.text in passage.text
    assert query.GAP in passage.text


def test_nothing_of_a_hits_text_is_lost_but_an_overlap() -> None:
    """Every character of the page that some chunk held is in the passage, once."""
    hits = [piece(DOC_A, n, 1, start, start + 70) for n, start in enumerate((0, 50, 100))]
    [passage] = query.merged(hits)
    assert passage.text == PAGE[0:170]


def test_a_passage_takes_at_most_three_chunks_the_nearest() -> None:
    hits = [piece(DOC_A, n, 1, n * 20, n * 20 + 30) for n in range(6)]
    [passage] = query.merged(hits)
    assert passage.chunks == (0, 1, 2)
    assert len(passage.chunks) == query.MAX_CHUNKS_PER_PASSAGE


# --- At most two passages a document, twelve in all -------------------------------------------


def test_a_document_gives_at_most_two_passages_and_the_next_document_is_reached() -> None:
    hits = [piece(DOC_A, page, page, 0, 50) for page in (1, 2, 3, 4)]
    hits.append(piece(DOC_B, 0, 1, 0, 50))
    passages = query.merged(hits)
    assert [(p.document_id, p.page) for p in passages] == [(DOC_A, 1), (DOC_A, 2), (DOC_B, 1)]
    assert query.MAX_PASSAGES_PER_DOCUMENT == 2


def test_passages_keep_the_order_of_their_nearest_hits() -> None:
    hits = [
        piece(DOC_B, 0, 4, 0, 50),
        piece(DOC_A, 0, 1, 0, 50),
        piece(DOC_B, 1, 4, 40, 90),
        piece(DOC_C, 0, 2, 0, 50),
    ]
    assert [(p.document_id, p.page) for p in query.merged(hits)] == [
        (DOC_B, 4),
        (DOC_A, 1),
        (DOC_C, 2),
    ]


def test_there_are_at_most_twelve_passages_and_no_page_is_among_them_twice() -> None:
    hits = []
    for n in range(1, 40):
        doc = uuid.UUID(int=100 + n)
        hits += [piece(doc, 0, 1, 0, 60), piece(doc, 1, 1, 40, 100), piece(doc, 2, 2, 0, 60)]
    passages = query.merged(hits)
    assert len(passages) == query.MAX_PASSAGES == 12
    assert len({(p.document_id, p.page) for p in passages}) == 12


def test_no_hits_give_no_passages() -> None:
    assert query.merged([]) == []


def test_merging_takes_time_in_proportion_to_the_hits() -> None:
    hits = [piece(uuid.UUID(int=n % 50 + 1), n, n % 7 + 1, 0, 80) for n in range(20_000)]
    started = dt.datetime.now(dt.UTC)
    assert len(query.merged(hits)) == query.MAX_PASSAGES
    assert (dt.datetime.now(dt.UTC) - started).total_seconds() < 5


# --- Why hits were dropped --------------------------------------------------------------------


def test_the_drop_counts_are_codes_and_numbers() -> None:
    dropped = [
        query.Dropped(query.EARLIER_ATTEMPT, DOC_A, 1, 0),
        query.Dropped(query.NOT_READY, DOC_B, 1, 0),
        query.Dropped(query.EARLIER_ATTEMPT, DOC_A, 2, 0),
        query.Dropped(query.MALFORMED, None, None, None),
    ]
    assert query.drop_counts(dropped) == {
        query.NOT_READY: 1,
        query.EARLIER_ATTEMPT: 2,
        query.MALFORMED: 1,
    }
    assert query.drop_counts([]) == {}


# --- The index is read a page at a time -------------------------------------------------------


def context(access: StorageAccess = StorageAccess.READ) -> StorageContext:
    return StorageContext(
        tenant_id=uuid.UUID(int=9),
        access=access,
        source_identity="api/test",
        region="aa-test-1",
        bucket="bucket-of-the-test",
        kms_key_arn="arn:aws:kms:aa-test-1:000000000000:key/test",
        vector_bucket="vectors-of-the-test",
        vector_index="documents",
        face_collection="faces-of-the-test",
        credentials=Credentials(
            access_key_id="AKIDTEST",
            secret_access_key=SecretStr("secret"),
            session_token=SecretStr("token"),
            expiration=dt.datetime(2100, 1, 1, tzinfo=dt.UTC),
        ),
    )


class PagedIndex:
    """S3 Vectors as AWS describes it: at most a page of hits a request, and a token for
    the next."""

    def __init__(self, held: int, page: int = query.HITS_PER_PAGE) -> None:
        self.held, self.page = held, page
        self.requests: list[dict[str, Any]] = []

    def query_vectors(self, **asked: Any) -> Mapping[str, Any]:
        self.requests.append(asked)
        start = int(asked.get("nextToken") or 0)
        most = min(self.held, asked["topK"])
        end = min(most, start + self.page)
        reply: dict[str, Any] = {"vectors": [{"key": str(n)} for n in range(start, end)]}
        if end < most:
            reply["nextToken"] = str(end)
        return reply


def index_over(client: PagedIndex, monkeypatch: pytest.MonkeyPatch) -> query.S3VectorIndex:
    class Session:
        def client(self, service: str, region_name: str) -> PagedIndex:
            assert service == "s3vectors"
            return client

    monkeypatch.setattr(StorageContext, "session", lambda self: Session())
    return query.S3VectorIndex()


def test_the_first_question_to_the_index_is_one_request(monkeypatch: pytest.MonkeyPatch) -> None:
    client = PagedIndex(held=5_000)
    hits = index_over(client, monkeypatch).query(context(), [0.1, 0.2], query.TOP_K)
    assert len(hits) == query.TOP_K == 100
    assert len(client.requests) == 1
    assert client.requests[0]["topK"] == 100 and "nextToken" not in client.requests[0]
    assert client.requests[0]["returnMetadata"] is True


def test_the_larger_question_follows_the_pages_and_stops_at_what_it_asked_for(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    client = PagedIndex(held=5_000)
    hits = index_over(client, monkeypatch).query(context(), [0.1], query.TOP_K_MORE)
    assert [h["key"] for h in hits] == [str(n) for n in range(query.TOP_K_MORE)]
    assert [r.get("nextToken") for r in client.requests] == [None, "100", "200"]
    assert all(r["topK"] == query.TOP_K_MORE == 300 for r in client.requests)


def test_an_index_with_fewer_vectors_is_asked_no_further(monkeypatch: pytest.MonkeyPatch) -> None:
    client = PagedIndex(held=130)
    hits = index_over(client, monkeypatch).query(context(), [0.1], query.TOP_K_MORE)
    assert len(hits) == 130 and len(client.requests) == 2


def test_an_index_that_never_stops_handing_out_pages_is_asked_a_bounded_number_of_times(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    client = PagedIndex(held=5_000, page=1)
    hits = index_over(client, monkeypatch).query(context(), [0.1], query.TOP_K_MORE)
    assert len(client.requests) == query.TOP_K_MORE // query.HITS_PER_PAGE + 2 == 5
    assert len(hits) == 5


# --- A request's stored answers are read together, on one client ------------------------------


class Bucket:
    def __init__(self, objects: dict[str, bytes]) -> None:
        self.objects = objects
        self.threads: set[int] = set()
        self.both = threading.Barrier(2, timeout=10)
        self.waited = 0

    def get_object(self, Bucket: str, Key: str) -> dict[str, Any]:
        self.threads.add(threading.get_ident())
        if Key.endswith("wait"):
            # Two reads must be under way at once for either to go on.
            self.both.wait()
            self.waited += 1
        if Key not in self.objects:
            raise KeyError("NoSuchKey")
        return {"Body": _Body(self.objects[Key])}

    def put_object(self, **stored: Any) -> None:
        self.objects[stored["Key"]] = stored["Body"]


class _Body:
    def __init__(self, data: bytes) -> None:
        self.data = data

    def read(self) -> bytes:
        return self.data


class CountingLog(S3ChatLog):
    def __init__(self, bucket: Bucket) -> None:
        self.bucket, self.clients = bucket, 0

    def client(self, ctx: StorageContext) -> Any:
        self.clients += 1
        return self.bucket


def test_the_earlier_answers_are_read_on_one_client_and_come_back_in_their_order() -> None:
    bucket = Bucket({f"chat/c/{n}.json": str(n).encode() for n in range(5)})
    chat_log = CountingLog(bucket)
    wanted = [f"chat/c/{n}.json" for n in (3, 0, 4)]
    assert chat_log.get_many(context(), wanted) == [b"3", b"0", b"4"]
    assert chat_log.clients == 1


def test_they_are_read_together_not_one_after_the_other() -> None:
    bucket = Bucket({"chat/c/a-wait": b"a", "chat/c/b-wait": b"b"})
    chat_log = CountingLog(bucket)
    # Each read waits until the other has begun: one after the other would never finish.
    assert chat_log.get_many(context(), ["chat/c/a-wait", "chat/c/b-wait"]) == [b"a", b"b"]
    assert bucket.waited == 2 and len(bucket.threads) == 2


def test_an_object_that_cannot_be_read_is_nothing_and_the_others_are_still_read(
    caplog: pytest.LogCaptureFixture,
) -> None:
    bucket = Bucket({"chat/c/1.json": b"one", "chat/c/3.json": b"three"})
    chat_log = CountingLog(bucket)
    wanted = ["chat/c/1.json", "chat/c/2.json", "chat/c/3.json"]
    assert chat_log.get_many(context(), wanted) == [b"one", None, b"three"]
    # The error is logged by its kind: no key, and nothing of an object.
    [record] = [r for r in caplog.records if r.getMessage() == "a chat log could not be read"]
    assert record.__dict__["error"] == "KeyError"
    assert "chat/c/2.json" not in repr(record.__dict__)


def test_no_keys_make_no_client() -> None:
    chat_log = CountingLog(Bucket({}))
    assert chat_log.get_many(context(), []) == []
    assert chat_log.clients == 0


def test_the_write_is_under_chat_with_a_chat_context_only() -> None:
    bucket = Bucket({})
    chat_log = CountingLog(bucket)
    chat_log.put(context(StorageAccess.CHAT), "chat/c/9.json", b"{}")
    assert bucket.objects == {"chat/c/9.json": b"{}"}
    with pytest.raises(ValueError, match="CHAT context"):
        chat_log.put(context(StorageAccess.READ), "chat/c/9.json", b"{}")
    with pytest.raises(ValueError, match="CHAT context"):
        chat_log.put(context(StorageAccess.CHAT), "originals/x.pdf", b"{}")
