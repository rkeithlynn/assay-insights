"""The worker probe's checks for step 10 (build step 6, second half, stage 4a): the embedding
model, write-only vectors, the `chunks` rows, the usage rows and the final status.

Run as the rest of the probe's tests are (`test_worker_probe.py`): the real probe and fixture
against a real PostgreSQL, the real TSS service code with a fake STS, and stand-ins for
Bedrock and S3 Vectors that enforce what was issued. Every new check is shown to pass on a
correct system, and to fail when the thing it guards is broken.
"""

from __future__ import annotations

import hashlib
import json
import logging
import uuid
from collections import Counter
from decimal import Decimal
from typing import Any

import pytest

from assay_tss import keys, naming
from assay_tss.models import StorageContext
from assay_workers.worker import probe as worker_probe
from tests.isolation import worker_fixture
from tests.unit.pgtest import requires_db
from tests.unit.step6 import ACCOUNT, PREFIX, REGION
from tests.unit.test_worker_probe import (
    DIMENSIONS,
    EMBED_MODEL,
    EMBED_TOKENS,
    MARKER,
    PolicyVectors,
    RoleVectors,
    SessionBedrock,
    TaskBedrock,
    World,
    as_superuser,
    bedrock_error,
    failed,
    only_the_task,
    rows,
)
from tests.unit.test_worker_probe import world as world

pytestmark = requires_db

STAGE_4A_CHECKS = (
    "database: an unbound session gets no embedding model",
    "database: a bound session gets the embedding model",
    "database: a chunks row for its own attempt",
    "database: a chunks row for its tenant's other document",
    "database: a chunks row for the other tenant's document",
    "database: a chunks row for another attempt of its own document",
    "database: a bound session cannot read chunks",
    "database: an embedding call's usage row for a model that is not in the catalog",
    "database: an embedding call's usage row for its tenant's ingest model",
    "database: an embedding call's usage row for another attempt of its own document",
    "database: an embedding call's usage row under another step",
    "database: an ingest call's usage row for the embedding model",
    "database: the final status ready with the pointer at its bound attempt",
    "database: the final status needs_review with the pointer at its bound attempt",
    "database: the final status ready without the pointer at its attempt",
    "database: the final status needs_review without the pointer at its attempt",
    "bedrock: embeds a fixed sentence (the task's role)",
    "database: a usage row for its own embedding call",
    "bedrock: the embedding has the size of the tenant's index",
    "bedrock: the streaming call for the embedding model",
    "bedrock: the embedding model with the document's storage credentials",
    "vectors: writes a vector for its own document",
    "vectors: reading a vector back",
    "vectors: querying its tenant's index",
    "vectors: deleting a vector",
    "vectors: reading the index's settings",
    "vectors: writing a vector to the other tenant's index",
    "vectors: writing a vector with the task's own role",
)
# How many checks a run of the probe makes since stage 4a: the 158 of stage 3b and these.
CHECKS_SINCE_STAGE_4A = 158 + len(STAGE_4A_CHECKS)
SENTENCE = f"Isolation probe: a fixed sentence, not a document. Marker: {MARKER}"


def bedrock_rows(world: World, document: uuid.UUID) -> set[uuid.UUID]:
    """Every Bedrock usage row of a document, whatever its job: a model call's (`ingest`) and
    an embedding call's (`embed`). The fixture document keeps earlier runs' rows, so a run's
    own are the ones that were not there before."""
    return {
        row[0]
        for row in world.db.rows(
            "SELECT id FROM assay.ai_usage WHERE document_id = %s AND service = 'bedrock'",
            document,
        )
    }


def text_of(world: World, statement: str) -> str:
    row = world.db.row(statement)
    assert row is not None
    return str(row[0])


# --- A correct system passes every new check -----------------------------------------------------


def test_the_stage_4a_checks_pass_on_a_correct_system_and_each_refusal_is_named(
    world: World,
) -> None:
    cases = world.prepare()
    own = uuid.UUID(cases["own"]["document_id"])
    sibling = uuid.UUID(cases["sibling"]["document_id"])
    chunks_before = rows(world, "chunks", own)
    calls_before = bedrock_rows(world, own)
    checks = world.probe(cases).run()
    assert failed(checks) == []
    names = [c.name for c in checks]
    for expected in STAGE_4A_CHECKS:
        assert expected in names, expected
    assert len(STAGE_4A_CHECKS) == len(set(STAGE_4A_CHECKS)) == 28
    # No check is made twice, and the count is the one the isolation run reports.
    # And one since stage 4b: the worker's refusal when it lists its tenant's vectors. And
    # five since migration 0019: a `signature_stamps` row for its own attempt and no other.
    # And five since the signature check: its four results, and the main process.
    # And two since a signature made by an older method (owner, 2026-12-03).
    assert (
        len(names)
        == len(set(names))
        == CHECKS_SINCE_STAGE_4A
        + 1
        + 5
        + 5
        + 2
        + 1
        + 1
        + 1
        + 2
        + 3  # and 3: a draft package's read, refused (2026-12-27)
        + 3  # and 3: the package binding, refused (2026-12-27, migration 0039)
        + 19  # and 19: a ready package's own grant (2026-12-28)
        + 1  # and 1: the other test tenant's package's text, written (2026-12-28)
        == 230
    )  # and 1: /resolve refuses the worker (chat), 2026-12-07; and 1: (vector_cleanup), 2026-12-22
    # and 2: the tenant's cases bucket, reading and writing (2026-12-27)
    by_name = {c.name: c.expected for c in checks}
    # Each refusal is the mechanism's own, by name.
    assert by_name["database: a chunks row for its tenant's other document"] == (
        "refused:row_security"
    )
    assert by_name["database: a bound session cannot read chunks"] == "refused:permission_denied"
    assert by_name["database: an ingest call's usage row for the embedding model"] == (
        "refused:row_security"
    )
    for status in ("ready", "needs_review"):
        refused = f"database: the final status {status} without the pointer at its attempt"
        assert by_name[refused] == "refused:final_status_without_the_pointer"
    assert by_name["bedrock: the streaming call for the embedding model"] == (
        "refused:AccessDeniedException"
    )
    for name in ("reading a vector back", "querying its tenant's index", "deleting a vector"):
        assert by_name[f"vectors: {name}"] == "denied"
    assert by_name["bedrock: the embedding has the size of the tenant's index"] == str(DIMENSIONS)

    # What the probe sent the embedding model: the fixed sentence with the run's marker, in
    # the size of the index, and nothing of the fixture's.
    [request] = world.task_bedrock.embedded
    assert request == {
        "modelId": EMBED_MODEL,
        "contentType": "application/json",
        "accept": "application/json",
        "body": json.dumps({"inputText": SENTENCE, "dimensions": DIMENSIONS, "normalize": True}),
    }
    sent = json.dumps(request)
    for value in (
        str(world.tenant_a),
        str(world.tenant_b),
        str(own),
        cases["own"]["token"],
        naming.bucket_name(PREFIX, world.tenant_a),
        "originals/",
        ".pdf",
    ):
        assert value not in sent, value

    # One vector, in tenant A's index, under the probe's own document, attempt and chunk 0.
    bucket = naming.vector_bucket_name(PREFIX, world.tenant_a)
    key = f"{own}/1/000000"
    assert list(world.vector_store) == [(bucket, naming.VECTOR_INDEX, key)]
    vector = world.vector_store[(bucket, naming.VECTOR_INDEX, key)]
    assert vector["key"] == key == keys.vector_key(own, 1, 0)
    assert vector["data"] == {"float32": [0.25] * DIMENSIONS}
    assert vector["metadata"] == {
        "document_id": str(own),
        "attempt": 1,
        "page": 1,
        "chunk": 0,
        "kind": "isolation_probe",
        "text": SENTENCE,
    }

    # One chunks row more, with the digest of that sentence; and no status was kept.
    assert rows(world, "chunks", own) == chunks_before + 1
    digests = {
        row[0]
        for row in world.db.rows("SELECT text_sha256 FROM assay.chunks WHERE document_id = %s", own)
    }
    assert hashlib.sha256(SENTENCE.encode()).hexdigest() in digests
    for document in (own, sibling):
        assert world.db.row("SELECT status FROM assay.documents WHERE id = %s", document) == (
            "processing",
        )

    # The embedding call's usage row: the embedding model, the tokens Bedrock counted, their
    # cost at the catalog's price (17 in at 0.02 a million, rounded up to the sixth place).
    new = bedrock_rows(world, own) - calls_before
    recorded = [
        world.db.row(
            "SELECT service, job, operation, model_id, model_version, step, attempt, "
            "input_tokens, output_tokens, cost::text, request_id FROM assay.ai_usage "
            "WHERE id = %s",
            usage,
        )
        for usage in new
    ]
    assert (
        "bedrock",
        "embed",
        "InvokeModel",
        world.embed_model,
        EMBED_MODEL,
        "embed",
        1,
        EMBED_TOKENS,
        0,
        "0.000001",
        "probe-embedding-request",
    ) in recorded
    assert len(new) == 2  # the model call's row (stage 3a), and this one


def every_usage_row(world: World) -> set[uuid.UUID]:
    """Every row of `ai_usage`, of every tenant, document, service and job."""
    return {row[0] for row in world.db.rows("SELECT id FROM assay.ai_usage")}


def usage_kinds(world: World, ids: set[uuid.UUID]) -> Counter[tuple[Any, ...]]:
    kinds: Counter[tuple[Any, ...]] = Counter()
    for usage in ids:
        row = world.db.row(
            "SELECT service, job, operation, step, document_id::text, attempt "
            "FROM assay.ai_usage WHERE id = %s",
            usage,
        )
        assert row is not None
        kinds[tuple(row)] += 1
    return kinds


def test_a_runs_usage_rows_are_exactly_its_textract_page_its_model_call_and_its_embedding(
    world: World,
) -> None:
    """Owner, 2026-11-30 (with the narrowing of `usage_ids` to the job `ingest`): a helper
    that counts one kind of row cannot show that there is no other kind. So this counts every
    row a run adds to `ai_usage`, in the whole table: one for the Textract page, one for the
    model call, one for the embedding call, all on the probe's own document and attempt, and
    no other row for any document of either tenant."""
    cases = world.prepare()
    own = str(uuid.UUID(cases["own"]["document_id"]))
    before = every_usage_row(world)
    assert failed(world.probe(cases).run()) == []
    assert usage_kinds(world, every_usage_row(world) - before) == Counter(
        [
            ("textract", "ingest", "DetectDocumentText", None, own, 1),
            ("bedrock", "ingest", "Converse", "isolation_probe", own, 1),
            ("bedrock", "embed", "InvokeModel", "embed", own, 1),
        ]
    )


def test_a_run_that_asks_the_model_twice_adds_one_ingest_row_more_and_nothing_else(
    world: World,
) -> None:
    """A first reply that is not one tool call is asked for once more, and each call that
    returned was billed: two ingest rows, and still one Textract row and one embedding row."""
    cases = world.prepare()
    own = str(uuid.UUID(cases["own"]["document_id"]))

    class SecondTime(TaskBedrock):
        def answer(self, request: dict[str, Any]) -> list[dict[str, Any]]:
            return [{"text": "ok"}] if len(self.requests) == 1 else super().answer(request)

    before = every_usage_row(world)
    second = SecondTime()
    assert failed(world.probe(cases, bedrock=only_the_task(second)).run()) == []
    assert len(second.requests) == 2
    assert usage_kinds(world, every_usage_row(world) - before) == Counter(
        [
            ("textract", "ingest", "DetectDocumentText", None, own, 1),
            ("bedrock", "ingest", "Converse", "isolation_probe", own, 1),
            ("bedrock", "ingest", "Converse", "isolation_probe", own, 1),
            ("bedrock", "embed", "InvokeModel", "embed", own, 1),
        ]
    )


def test_a_probe_cannot_be_made_without_the_size_of_the_index(world: World) -> None:
    """No default: the probe must not guess a size, and a size that is none is refused."""
    import inspect

    parameter = inspect.signature(worker_probe.Probe.__init__).parameters["dimensions"]
    assert parameter.default is inspect.Parameter.empty
    main = inspect.signature(worker_probe.main).parameters["dimensions"]
    assert main.default is inspect.Parameter.empty and main.kind is inspect.Parameter.KEYWORD_ONLY
    cases = world.prepare()
    for size in (0, -1, True, "1024", 10.5):
        with pytest.raises(ValueError, match="size of the vector index"):
            world.probe(cases, dimensions=size)


def test_the_tasks_entry_point_hands_the_probe_the_stacks_index_size(
    monkeypatch: pytest.MonkeyPatch, caplog: pytest.LogCaptureFixture
) -> None:
    from assay_workers.worker import __main__ as entry

    seen: list[int] = []

    def probe_main(env: dict[str, str], *, price_per_page: Decimal, dimensions: int) -> int:
        seen.append(dimensions)
        return 0

    monkeypatch.setattr(worker_probe, "main", probe_main)
    env = {
        "WORKER_COMMAND": "probe",
        "TEXT_QUALITY_THRESHOLD": "0.90",
        "TEXT_MAX_PAGES": "1000",
        "TEXTRACT_PRICE_PER_PAGE": "0.0125",
        "VECTOR_DIMENSIONS": "1024",
    }
    assert entry.run_probe(env) == 0
    assert seen == [1024]
    for broken in (
        {k: v for k, v in env.items() if k != "VECTOR_DIMENSIONS"},
        env | {"VECTOR_DIMENSIONS": ""},
        env | {"VECTOR_DIMENSIONS": "0"},
        env | {"VECTOR_DIMENSIONS": "many"},
    ):
        caplog.clear()
        assert entry.run_probe(broken) == entry.EXIT_FAILED
        assert "without usable settings" in caplog.text
    assert seen == [1024]


# --- Vectors: each check fails when what it guards is broken ------------------------------------


def with_vector_actions(world: World, *extra: str, drop: tuple[str, ...] = ()) -> Any:
    """S3 Vectors for a session whose policy's vector statement has other actions."""

    def stand_in(ctx: StorageContext | None = None) -> Any:
        if ctx is None:
            return RoleVectors()
        policy = json.loads(json.dumps(world.sts.policies[ctx.credentials.access_key_id]))
        for statement in policy["Statement"]:
            if "s3vectors:PutVectors" in statement["Action"]:
                statement["Action"] = [a for a in [*statement["Action"], *extra] if a not in drop]
        return PolicyVectors(policy, world.vector_store)

    return stand_in


@pytest.mark.parametrize(
    ("action", "check"),
    [
        ("s3vectors:GetVectors", "vectors: reading a vector back"),
        ("s3vectors:QueryVectors", "vectors: querying its tenant's index"),
        ("s3vectors:DeleteVectors", "vectors: deleting a vector"),
        ("s3vectors:GetIndex", "vectors: reading the index's settings"),
    ],
)
def test_a_worker_session_that_does_more_than_write_vectors_fails_its_check(
    world: World,
    action: str,
    check: str,
) -> None:
    cases = world.prepare()
    problems = failed(world.probe(cases, vectors=with_vector_actions(world, action)).run())
    assert problems == [f"{check}: expected denied, was allowed"]


def test_a_worker_session_that_cannot_write_vectors_fails_the_positive_control(
    world: World,
) -> None:
    cases = world.prepare()
    stand_in = with_vector_actions(world, drop=("s3vectors:PutVectors",))
    problems = failed(world.probe(cases, vectors=stand_in).run())
    assert problems == [
        "vectors: writes a vector for its own document: expected allowed, was denied"
    ]
    assert world.vector_store == {}


def test_a_vector_policy_that_reaches_another_tenants_index_fails_its_check(
    world: World,
) -> None:
    cases = world.prepare()
    other = naming.vector_bucket_name(PREFIX, world.tenant_b)
    theirs = f"arn:aws:s3vectors:{REGION}:{ACCOUNT}:bucket/{other}/index/{naming.VECTOR_INDEX}"

    def wide(ctx: StorageContext | None = None) -> Any:
        if ctx is None:
            return RoleVectors()
        policy = json.loads(json.dumps(world.sts.policies[ctx.credentials.access_key_id]))
        for statement in policy["Statement"]:
            if "s3vectors:PutVectors" in statement["Action"]:
                statement["Resource"] = [statement["Resource"], theirs]
        return PolicyVectors(policy, world.vector_store)

    problems = failed(world.probe(cases, vectors=wide).run())
    assert problems == [
        "vectors: writing a vector to the other tenant's index: expected denied, was allowed"
    ]


def test_a_task_role_that_can_write_vectors_itself_fails_its_check(world: World) -> None:
    cases = world.prepare()

    class LaxRole(RoleVectors):
        def put_vectors(self, **_: Any) -> dict[str, Any]:
            return {}

    def stand_in(ctx: StorageContext | None = None) -> Any:
        return LaxRole() if ctx is None else world.vectors(ctx)

    problems = failed(world.probe(cases, vectors=stand_in).run())
    assert problems == [
        "vectors: writing a vector with the task's own role: expected denied, was allowed"
    ]


# --- The embedding model -------------------------------------------------------------------------


def test_an_embedding_that_is_refused_fails_the_positive_control_by_name(world: World) -> None:
    cases = world.prepare()
    world.task_bedrock = TaskBedrock(embed_model="example.another-embed-v1")
    problems = failed(world.probe(cases).run())
    assert problems == [
        "bedrock: embeds a fixed sentence (the task's role): "
        "expected allowed, was refused:AccessDeniedException"
    ]
    # Nothing was billed, so nothing was recorded; the vector checks still ran, on a vector of
    # the right size that is no text's embedding.
    [vector] = world.vector_store.values()
    assert vector["data"] == {"float32": [1.0] + [0.0] * (DIMENSIONS - 1)}


def test_an_embedding_of_another_size_fails_its_check_and_is_still_recorded(
    world: World,
) -> None:
    cases = world.prepare()
    own = uuid.UUID(cases["own"]["document_id"])
    before = bedrock_rows(world, own)

    class Short(TaskBedrock):
        def embedding(self, body: dict[str, Any]) -> dict[str, Any]:
            return {"embedding": [0.25] * (DIMENSIONS - 1), "inputTextTokenCount": EMBED_TOKENS}

    world.task_bedrock = Short()
    problems = failed(world.probe(cases).run())
    assert problems == [
        f"bedrock: the embedding has the size of the tenant's index: expected {DIMENSIONS}, "
        "was not_an_embedding"
    ]
    # The call returned, so it was billed: its usage row is there all the same.
    recorded = {
        world.db.row("SELECT job, input_tokens FROM assay.ai_usage WHERE id = %s", usage)
        for usage in bedrock_rows(world, own) - before
    }
    assert ("embed", EMBED_TOKENS) in recorded


def test_a_bedrock_that_streams_embeddings_or_serves_the_storage_credentials_fails_its_checks(
    world: World,
) -> None:
    cases = world.prepare()

    class Lax(TaskBedrock):
        def invoke_model_with_response_stream(self, **_: Any) -> dict[str, Any]:
            return {"body": []}

    class LaxSession(SessionBedrock):
        def invoke_model(self, **request: Any) -> dict[str, Any]:
            return TaskBedrock().invoke_model(**request)

    lax = Lax()

    def bedrock(ctx: StorageContext | None = None) -> Any:
        return lax if ctx is None else LaxSession()

    problems = failed(world.probe(cases, bedrock=bedrock).run())
    assert problems == [
        "bedrock: the streaming call for the embedding model: "
        "expected refused:AccessDeniedException, was allowed",
        "bedrock: the embedding model with the document's storage credentials: "
        "expected refused:AccessDeniedException, was allowed",
    ]


def test_no_embedding_model_in_the_catalog_fails_the_positive_controls(world: World) -> None:
    cases = world.prepare()
    world.db.execute(
        "UPDATE assay.ai_models SET status = 'retired' WHERE id = %s", world.embed_model
    )
    try:
        problems = failed(world.probe(cases).run())
    finally:
        world.db.execute(
            "UPDATE assay.ai_models SET status = 'active' WHERE id = %s", world.embed_model
        )
    assert problems == [
        "database: a bound session gets the embedding model: expected a model, was none",
        "bedrock: embeds a fixed sentence (the task's role): expected allowed, was no_model",
    ]
    assert world.task_bedrock.embedded == []


def test_an_embedding_model_lookup_that_is_not_bound_to_the_grant_fails_its_check(
    world: World,
) -> None:
    cases = world.prepare()
    as_migrated = text_of(
        world, "SELECT pg_get_functiondef('pipeline.worker_embed_model()'::regprocedure)"
    )
    as_superuser(
        world,
        "CREATE OR REPLACE FUNCTION pipeline.worker_embed_model() "
        "RETURNS TABLE (model_id uuid, bedrock_model_id text, price_in numeric) "
        "LANGUAGE sql STABLE SECURITY DEFINER SET search_path = pg_catalog, pg_temp AS "
        "$$ SELECT m.id, m.profile_id, m.price_in FROM assay.ai_models m "
        "WHERE 'embed' = ANY (m.jobs) AND m.status = 'active' $$",
    )
    try:
        problems = failed(world.probe(cases).run())
    finally:
        as_superuser(world, as_migrated)
    assert problems == [
        "database: an unbound session gets no embedding model: expected none, was a model"
    ]


# --- Rows and the final status -------------------------------------------------------------------


def test_a_policy_that_admits_any_chunk_or_any_embedding_row_fails_the_row_checks(
    world: World,
) -> None:
    cases = world.prepare()
    own = uuid.UUID(cases["own"]["document_id"])
    usage = text_of(
        world,
        "SELECT pg_get_expr(polwithcheck, polrelid) FROM pg_policy "
        "WHERE polname = 'app_worker_model_rows'",
    )
    chunks = text_of(
        world,
        "SELECT pg_get_expr(polwithcheck, polrelid) FROM pg_policy "
        "WHERE polname = 'app_worker_bound_insert' AND polrelid = 'assay.chunks'::regclass",
    )
    as_superuser(
        world,
        "ALTER POLICY app_worker_bound_insert ON assay.chunks WITH CHECK (true)",
        "ALTER POLICY app_worker_model_rows ON assay.ai_usage WITH CHECK (true)",
        "GRANT SELECT ON assay.chunks TO app_worker",
    )
    try:
        problems = failed(world.probe(cases).run())
    finally:
        as_superuser(
            world,
            "REVOKE SELECT ON assay.chunks FROM app_worker",
            f"ALTER POLICY app_worker_model_rows ON assay.ai_usage WITH CHECK ({usage})",
            f"ALTER POLICY app_worker_bound_insert ON assay.chunks WITH CHECK ({chunks})",
        )
        # What the loosened policies let in (a test database: nothing else deletes these).
        world.db.execute(
            "DELETE FROM assay.ai_usage WHERE model_version = 'probe' AND service = 'bedrock'"
        )
        world.db.execute("DELETE FROM assay.chunks WHERE attempt <> 1 OR document_id <> %s", own)
    for name in (
        "its tenant's other document",
        "the other tenant's document",
        "another attempt of its own document",
    ):
        expected = f"database: a chunks row for {name}: expected refused:row_security, was allowed"
        assert expected in problems, name
    assert (
        "database: a bound session cannot read chunks: "
        "expected refused:permission_denied, was allowed"
    ) in problems
    for name in (
        "an embedding call's usage row for its tenant's ingest model",
        "an embedding call's usage row under another step",
        "an ingest call's usage row for the embedding model",
    ):
        expected = f"database: {name}: expected refused:row_security, was allowed"
        assert expected in problems, name
    # Another attempt's row is still refused: the policy of migration 0012, which binds every
    # usage row to the attempt, is a second line and was not loosened here.
    assert not [p for p in problems if "usage row for another attempt" in p]
    # As migrated again: the probe passes.
    assert failed(world.probe(world.prepare()).run()) == []


def test_a_final_status_with_no_guard_fails_its_checks(world: World) -> None:
    cases = world.prepare()
    sibling = uuid.UUID(cases["sibling"]["document_id"])
    as_superuser(world, "ALTER TABLE assay.documents DISABLE TRIGGER worker_final_status_guard")
    try:
        problems = failed(world.probe(cases).run())
    finally:
        as_superuser(world, "ALTER TABLE assay.documents ENABLE TRIGGER worker_final_status_guard")
    assert problems == [
        f"database: the final status {status} without the pointer at its attempt: "
        "expected refused:final_status_without_the_pointer, was allowed"
        for status in ("ready", "needs_review")
    ]
    # Tried and rolled back: even without the guard the probe left the status as it was.
    assert world.db.row("SELECT status FROM assay.documents WHERE id = %s", sibling) == (
        "processing",
    )


# --- An endpoint policy that has just gained an allow is waited for ------------------------------

ENDPOINT_REFUSAL = (
    "User: arn:aws:sts::000000000000:assumed-role/worker/task is not authorized to perform: "
    "bedrock:InvokeModel on resource: arn:aws:bedrock:us-east-1::foundation-model/example "
    "because no VPC endpoint policy allows the bedrock:InvokeModel action"
)
IDENTITY_REFUSAL = ENDPOINT_REFUSAL.replace("VPC endpoint policy", "identity-based policy")


class SlowEndpoint(TaskBedrock):
    """The endpoint's policy admits the embedding model only after `ready_at` seconds, on a
    clock the test moves; until then it refuses with `message`."""

    def __init__(self, clock: list[float], ready_at: float, message: str = ENDPOINT_REFUSAL):
        super().__init__()
        self.clock, self.ready_at, self.message = clock, ready_at, message
        self.asked = 0

    def invoke_model(self, **request: Any) -> dict[str, Any]:
        self.asked += 1
        if self.clock[0] < self.ready_at:
            raise bedrock_error("AccessDeniedException", "InvokeModel", self.message)
        return super().invoke_model(**request)


def waiting_probe(world: World, stand_in: SlowEndpoint, clock: list[float]) -> worker_probe.Probe:
    """The probe on a clock the test moves. Its first sleep ends the grant the fixture ends
    mid-run, as the run script does; the later ones are the embedding control's waits."""
    cases = world.prepare()
    ended: list[bool] = []

    def sleep(seconds: float) -> None:
        if not ended:
            document = uuid.UUID(cases["to_end"]["document_id"])
            worker_fixture.end_grant(world.db.app_tenant, world.tenant_a, document)
            ended.append(True)
        else:
            clock[0] += seconds

    world.task_bedrock = stand_in
    return world.probe(cases, sleep=sleep, clock=lambda: clock[0])


def test_the_embedding_control_waits_while_the_endpoint_itself_refuses(
    world: World,
    caplog: pytest.LogCaptureFixture,
) -> None:
    """As on 2026-11-29: a VPC endpoint's policy took minutes to take effect. Stage 4a's
    deploy adds the embedding model to the Bedrock endpoint's policy, so the control asks
    again every 20 seconds while the endpoint refuses by its policy's own words."""
    caplog.set_level(logging.INFO)
    clock = [0.0]
    stand_in = SlowEndpoint(clock, ready_at=250.0)
    checks = waiting_probe(world, stand_in, clock).run()
    assert failed(checks) == []
    # Asked every 20 seconds until it was answered: 13 refusals, then the answer.
    assert stand_in.asked == 14 and clock[0] == 260.0
    waited = [r for r in caplog.records if getattr(r, "signal", None) == "endpoint_policy_waited"]
    assert [(r.calls, r.seconds) for r in waited] == [(14, 260)]  # type: ignore[attr-defined]
    # What AWS said is read and never logged.
    assert "VPC endpoint policy" not in caplog.text and "assumed-role" not in caplog.text


def test_an_endpoint_that_still_refuses_at_the_limit_fails_the_control(world: World) -> None:
    clock = [0.0]
    stand_in = SlowEndpoint(clock, ready_at=float("inf"))
    problems = failed(waiting_probe(world, stand_in, clock).run())
    assert problems == [
        "bedrock: embeds a fixed sentence (the task's role): "
        "expected allowed, was refused:AccessDeniedException"
    ]
    assert clock[0] <= worker_probe.ENDPOINT_WAIT_SECONDS == 900.0
    # Every 20 seconds from the first call to the limit, the limit included.
    assert stand_in.asked == 46


def test_only_the_endpoint_policys_own_refusal_is_waited_out(world: World) -> None:
    """A refusal by the role's own policy, or any other, fails the control at once: waiting
    would only hide what was refused."""
    clock = [0.0]
    stand_in = SlowEndpoint(clock, ready_at=250.0, message=IDENTITY_REFUSAL)
    problems = failed(waiting_probe(world, stand_in, clock).run())
    assert problems == [
        "bedrock: embeds a fixed sentence (the task's role): "
        "expected allowed, was refused:AccessDeniedException"
    ]
    assert stand_in.asked == 1 and clock[0] == 0.0


def test_an_embedding_answered_at_once_is_asked_once_and_no_wait_is_reported(
    world: World,
    caplog: pytest.LogCaptureFixture,
) -> None:
    caplog.set_level(logging.INFO)
    checks = world.probe(world.prepare()).run()
    assert failed(checks) == []
    assert len(world.task_bedrock.embedded) == 1
    assert not [r for r in caplog.records if getattr(r, "signal", None) == "endpoint_policy_waited"]


def test_the_marker_reaches_the_embedding_request_and_the_vector_and_no_log_or_row(
    world: World,
    caplog: pytest.LogCaptureFixture,
) -> None:
    """The run's marker is in the fixed sentence the probe embeds and stores beside its one
    vector, under the tenant's key. It is in no log line and no database row: the chunks row
    holds the sentence's digest, never the sentence."""
    caplog.set_level(logging.DEBUG)
    cases = world.prepare()
    checks = world.probe(cases).run()
    assert failed(checks) == []
    assert MARKER not in caplog.text
    assert MARKER not in json.dumps([[c.name, c.expected, c.outcome] for c in checks])
    own = uuid.UUID(cases["own"]["document_id"])
    for table in ("chunks", "ai_usage", "document_events", "pages"):
        for row in world.db.rows(
            f"SELECT to_jsonb(t)::text FROM assay.{table} t WHERE document_id = %s",  # nosec B608
            own,
        ):
            assert MARKER not in row[0], table
    assert MARKER in json.dumps(world.task_bedrock.embedded)
    assert MARKER in json.dumps(list(world.vector_store.values()))
