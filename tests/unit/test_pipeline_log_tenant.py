"""A pipeline function's log line names its tenant where the function's log shows it (owner,
2026-12-22).

A Lambda function's JSON log format leaves out a field named `tenant_id`: the runtime client
keeps that name for itself. Seen in dev on 2026-12-22, when the sweeper's first stale-vector
counts came with no tenant; and the steps function's lines have always had their
`document_id` and never their `tenant_id`. So every such line names its tenant under
`tenant` as well. `tenant_id` stays on the record, as every existing test reads it.
"""

from __future__ import annotations

import logging
import re
import uuid
from pathlib import Path
from typing import Any, cast

import pytest

from assay_schemas.pipeline import IngestJob
from assay_tss import keys
from assay_workers import runtime, stale_vectors, starter

REPO_ROOT = Path(__file__).resolve().parents[2]
PIPELINE = REPO_ROOT / "workers" / "assay_workers"
TENANT = uuid.UUID("aaaaaaaa-0000-4000-8000-000000000001")
# The Lambda runtime client's own names, of which a log line's extra fields may be none
# (`_RESERVED_FIELDS` in its log formatter, read at the version in the images): the one
# that matters here.
RESERVED_BY_THE_RUNTIME = "tenant_id"


def test_the_fields_name_the_tenant_under_both_keys_and_add_nothing_of_it() -> None:
    assert runtime.TENANT_KEY == "tenant"
    assert runtime.TENANT_KEY != RESERVED_BY_THE_RUNTIME
    assert runtime.tenant_fields(TENANT) == {"tenant_id": str(TENANT), "tenant": str(TENANT)}
    assert runtime.tenant_fields(TENANT, document_id="d", error="code") == {
        "tenant_id": str(TENANT),
        "tenant": str(TENANT),
        "document_id": "d",
        "error": "code",
    }
    # The stale-vector lines' key (Head 15) is the same one.
    assert stale_vectors.TENANT_KEY is runtime.TENANT_KEY


def test_what_the_functions_log_keeps_of_a_line_still_names_its_tenant() -> None:
    """As the function's log formatter treats a line's extra fields: a reserved name goes."""
    fields = runtime.tenant_fields(TENANT, document_id="d")
    shown = {key: value for key, value in fields.items() if key != RESERVED_BY_THE_RUNTIME}
    assert shown == {"tenant": str(TENANT), "document_id": "d"}


def test_a_real_line_of_a_pipeline_function_carries_both(
    caplog: pytest.LogCaptureFixture,
) -> None:
    """The starter's refusal of the reserved document ID: it logs and returns before it needs
    a database or a state machine."""
    job = IngestJob(tenant_id=TENANT, document_id=keys.RESERVED_DOCUMENT_ID)
    caplog.set_level(logging.WARNING)
    caplog.clear()
    assert starter.start_one(job, cast(Any, None)) == "refused_reserved"
    [record] = caplog.records
    assert record.__dict__["tenant"] == record.__dict__["tenant_id"] == str(TENANT)


def test_no_pipeline_function_names_a_tenant_in_a_log_line_by_hand() -> None:
    """Every line goes through `tenant_fields`. What is left that writes `"tenant_id": str(`
    is the helper itself, the database setting's parameter, and the state machine's input,
    which is no log line."""
    by_hand = {}
    for path in sorted(PIPELINE.glob("*.py")):
        found = len(re.findall(r'"tenant_id"\]?\s*[:=]\s*str\(', path.read_text("utf-8")))
        if found:
            by_hand[path.name] = found
    assert by_hand == {"runtime.py": 2, "starter.py": 1}
    using = {
        path.name
        for path in PIPELINE.glob("*.py")
        if "tenant_fields(" in path.read_text("utf-8") and path.name != "runtime.py"
    }
    assert using == {
        "cases.py",  # since temporary packages (2026-12-27): verdicts for cases buckets
        "companion_data.py",
        "package_reads.py",  # since 2026-12-27: the sweeper's start of a ready package's read
        "record_retention.py",  # since 2026-12-28: a draft's commentary or summary, removed
        "scan.py",
        "stale_vectors.py",
        "starter.py",
        "steps.py",
        "sweeper.py",
    }
