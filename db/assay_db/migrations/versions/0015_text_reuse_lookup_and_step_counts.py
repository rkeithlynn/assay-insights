"""The worker's lookup of an earlier attempt's text, a column of its own for a text step's
version, the fields version required by the pointer's guard, and the master step view's
counts for steps 6 to 8 (build step 6, second half, stage 3b).

1. **`document_events.text_version_id`** (owner, 2026-11-29). The S3 version ID of the text
   object a text step wrote or reused, in a column of its own. A check holds it to a text
   step's result: it is empty on every other event (`step = 'text'`, `status = 'continue'`,
   and never an empty string). The worker's text step sets it with its event; the event's
   `detail` keeps the same value, as before. Events written before this revision have none:
   `migrator` sees no rows, so nothing is copied, and a document processed before stage 3b
   has its text read afresh once.

2. **`pipeline.worker_text_version()`** (owner, 2026-11-29), owned by `pipeline_lookup` like
   its siblings. For the live grant the session presented, it answers with one value: the
   text version of the latest **earlier** attempt of the bound document whose `text` step
   passed. Nothing else: no attempt number, no other document, nothing for a session with no
   live grant, and never the attempt in progress.

   The worker's text step uses it to reuse stored text on a retry ("Process again"), and pays
   no Textract again. It covers an attempt that failed after its text step, which the content
   pointer does not (the pointer moves at `extract`). `app_worker` still reads neither
   `documents.content_attempt` nor `documents.text_version_id`, nor this column, nor any
   event's `detail`.

   **What `pipeline_lookup` gains: SELECT on two columns of `document_events`, `status` and
   `text_version_id`.** It already reads `tenant_id`, `document_id` and `step` (0008) and
   `attempt` (0011) of that table, under its read policy of 0008. **It does not read
   `detail`** (which also holds who opened a PDF): the owner refused that grant, and the
   column above is what replaces it.

   `app_worker` gains EXECUTE on the function.

3. **The pointer's guard requires the fields version** (owner, 2026-11-29). Since stage 3b
   the content pointer is moved by `extract`, which sets the attempt, the text version and
   the fields version together. When `app_worker` sets any of the three, the fields version
   must now be there, as the text version has had to be since 0012: not NULL and not empty.
   (0014 let it stay NULL, because stage 2's text step still moved the pointer without it.)

4. **The master step view.** `platform.ingestion_events_v` gains eight integer columns at
   the end, each for the events of steps 6 to 8 only, and each shown only if the stored
   value is a plain whole number (the review count: only if the stored value is a list):
   `parts` (split), `signers` and `signing_events` (signers), `fields` and `fields_flagged`
   (extract), `model_calls`, `model_retries` and `review_reasons` (all three). Counts only
   (owner's decision 10): no form type, no field name, no value, no review code, and not the
   new column. A read widening for `platform_reader`.

No new role, table or policy. `app_tenant` already has table-level SELECT, INSERT and UPDATE
on `document_events`, and `app_worker` table-level INSERT, which cover the new column;
`app_worker` cannot read it. Nothing is granted to `platform_writer`, `platform_view_owner`,
`tss` or `audit_writer`.

Revision ID: 0015
Revises: 0014
Create Date: 2026-11-29 21:00:00.000000
"""

from __future__ import annotations

from collections.abc import Sequence

import sqlalchemy as sa
from alembic import op

revision: str = "0015"
down_revision: str | None = "0014"
branch_labels: str | Sequence[str] | None = None
depends_on: str | Sequence[str] | None = None

# Frozen with this revision on purpose. Role names match assay_db.roles.
OWNER = "pipeline_lookup"
WORKER = "app_worker"
VIEW_OWNER = "platform_view_owner"
READER = "platform_reader"

# 1. A text step's version, in a column of its own.
EVENTS = "document_events"
VERSION_COLUMN = "text_version_id"
VERSION_CHECK = (
    "text_version_id IS NULL OR (step = 'text' AND status = 'continue' AND text_version_id <> '')"
)

# 2. What worker_text_version() reads beyond pipeline_lookup's grants so far. Not `detail`.
LOOKUP_COLUMNS = "status, text_version_id"

# The same live-grant lookup as bound_tenant() and its siblings. `e.attempt < g.attempt`:
# an earlier attempt only, never the one in progress.
WORKER_TEXT_VERSION = """
CREATE FUNCTION pipeline.worker_text_version() RETURNS TABLE (version_id text)
LANGUAGE sql
STABLE
SECURITY DEFINER
SET search_path = pg_catalog, pg_temp
AS $$
    SELECT e.text_version_id
    FROM assay.worker_grants g
    JOIN assay.documents d ON d.tenant_id = g.tenant_id AND d.id = g.document_id
    JOIN assay.document_events e
      ON e.tenant_id = g.tenant_id AND e.document_id = g.document_id
    WHERE g.token_hash = encode(sha256(convert_to(
              split_part(current_setting('app.worker_grant', true), ':', 3), 'UTF8')), 'hex')
      AND g.document_id::text = split_part(current_setting('app.worker_grant', true), ':', 1)
      AND g.attempt::text = split_part(current_setting('app.worker_grant', true), ':', 2)
      AND g.ended_at IS NULL
      AND g.expires_at > now()
      AND d.attempt = g.attempt
      AND e.step = 'text'
      AND e.status = 'continue'
      AND e.attempt < g.attempt
      AND e.text_version_id IS NOT NULL
    ORDER BY e.attempt DESC
    LIMIT 1
$$
"""
FUNCTION = "pipeline.worker_text_version()"

# 3. The guard as migration 0014 left it. Fixed text of this module.
GUARD_FUNCTION = "assay.worker_content_pointer_guard()"
GUARD_0014 = f"""
CREATE OR REPLACE FUNCTION assay.worker_content_pointer_guard() RETURNS trigger
LANGUAGE plpgsql
SET search_path = pg_catalog, pg_temp
AS $$
BEGIN
    IF current_user = '{WORKER}' THEN
        IF NEW.content_attempt IS DISTINCT FROM pipeline.bound_attempt()
           OR NEW.text_version_id IS NULL OR NEW.text_version_id = ''
           OR NEW.fields_version_id = ''
        THEN
            RAISE EXCEPTION 'the content pointer may only be set for the bound attempt'
                USING ERRCODE = '42501';
        END IF;
    END IF;
    RETURN NEW;
END
$$
"""
# The same guard, with the fields version required as the text version is.
GUARD_0015 = GUARD_0014.replace(
    "OR NEW.fields_version_id = ''",
    "OR NEW.fields_version_id IS NULL OR NEW.fields_version_id = ''",
)
if GUARD_0015 == GUARD_0014:
    raise RuntimeError("the guard of 0014 no longer reads as this revision expects")

# 4. The view as migration 0013 left it. Fixed text of this module.
VIEW_0013 = """
CREATE VIEW platform.ingestion_events_v WITH (security_barrier = true) AS
SELECT
    e.document_id,
    e.tenant_id,
    e.step,
    e.status,
    e.at,
    e.detail ->> 'error' AS error_code,
    CASE
        WHEN e.detail ->> 'error_type' ~ '^[A-Za-z0-9_.]{1,64}$'
        THEN e.detail ->> 'error_type'
    END AS error_type,
    CASE WHEN e.step = 'text' AND e.detail ->> 'pages' ~ '^[0-9]{1,7}$' THEN (e.detail ->> 'pages')::integer END AS pages,
    CASE WHEN e.step = 'text' AND e.detail ->> 'pages_native' ~ '^[0-9]{1,7}$' THEN (e.detail ->> 'pages_native')::integer END AS pages_native,
    CASE WHEN e.step = 'text' AND e.detail ->> 'pages_ocr' ~ '^[0-9]{1,7}$' THEN (e.detail ->> 'pages_ocr')::integer END AS pages_ocr,
    CASE WHEN e.step = 'text' AND e.detail ->> 'pages_unread' ~ '^[0-9]{1,7}$' THEN (e.detail ->> 'pages_unread')::integer END AS pages_unread,
    CASE WHEN e.step = 'inspect' AND e.detail ->> 'page_limit' ~ '^[0-9]{1,7}$' THEN (e.detail ->> 'page_limit')::integer END AS page_limit
FROM assay.document_events e
WHERE e.step <> 'viewed'
"""

# (the column, the steps whose events have it): each a count the step's event holds under
# the column's own name.
STEP_COUNTS = (
    ("parts", ("split",)),
    ("signers", ("signers",)),
    ("signing_events", ("signers",)),
    ("fields", ("extract",)),
    ("fields_flagged", ("extract",)),
    ("model_calls", ("split", "signers", "extract")),
    ("model_retries", ("split", "signers", "extract")),
)
MODEL_STEPS = "'split', 'signers', 'extract'"


def _count(column: str, steps: tuple[str, ...]) -> str:
    names = ", ".join(f"'{step}'" for step in steps)
    return (
        f"CASE WHEN e.step IN ({names}) AND e.detail ->> '{column}' ~ '^[0-9]{{1,7}}$' "
        f"THEN (e.detail ->> '{column}')::integer END AS {column}"
    )


# How many reasons for review the step recorded: a number, never the codes.
REVIEW_REASONS = (
    f"CASE WHEN e.step IN ({MODEL_STEPS}) AND jsonb_typeof(e.detail -> 'review') = 'array' "
    "THEN jsonb_array_length(e.detail -> 'review') END AS review_reasons"
)
NEW_COLUMNS = ",\n    ".join([*(_count(c, s) for c, s in STEP_COUNTS), REVIEW_REASONS])
# The view of 0013 with the eight counts added at the end.
VIEW_0015 = VIEW_0013.replace(
    "END AS page_limit\n", "END AS page_limit,\n    " + NEW_COLUMNS + "\n"
)
if VIEW_0015 == VIEW_0013:
    raise RuntimeError("the view of 0013 no longer ends as this revision expects")


def _replace_view(view: str) -> None:
    """As migrations 0009, 0012 and 0013 did it: the same owner, the same one SELECT grant,
    nothing for PUBLIC. `migrator` holds SET, not INHERIT, on the owner, so it switches only
    to drop."""
    op.execute(f"SET ROLE {VIEW_OWNER}")
    op.execute("DROP VIEW platform.ingestion_events_v")
    op.execute("RESET ROLE")
    op.execute(view)
    op.execute("REVOKE ALL ON platform.ingestion_events_v FROM PUBLIC")
    op.execute(f"GRANT SELECT ON platform.ingestion_events_v TO {READER}")
    op.execute(f"ALTER VIEW platform.ingestion_events_v OWNER TO {VIEW_OWNER}")


def upgrade() -> None:
    # 1. A text step's version, in a column of its own.
    op.add_column(EVENTS, sa.Column(VERSION_COLUMN, sa.Text(), nullable=True), schema="assay")
    op.create_check_constraint(
        op.f(f"ck_{EVENTS}_{VERSION_COLUMN}"), EVENTS, VERSION_CHECK, schema="assay"
    )

    # 2. The worker's lookup of an earlier attempt's text version.
    op.execute(f"GRANT SELECT ({LOOKUP_COLUMNS}) ON assay.{EVENTS} TO {OWNER}")
    op.execute(WORKER_TEXT_VERSION)
    op.execute(f"REVOKE ALL ON FUNCTION {FUNCTION} FROM PUBLIC")
    op.execute(f"GRANT EXECUTE ON FUNCTION {FUNCTION} TO {WORKER}")
    op.execute(f"ALTER FUNCTION {FUNCTION} OWNER TO {OWNER}")

    # 3. The guard requires the fields version. The trigger and its columns stay as they are:
    #    only the function's body changes.
    op.execute(GUARD_0015)
    op.execute(f"REVOKE ALL ON FUNCTION {GUARD_FUNCTION} FROM PUBLIC")

    # 4. The master step view's counts for steps 6 to 8.
    _replace_view(VIEW_0015)


def downgrade() -> None:
    _replace_view(VIEW_0013)

    op.execute(GUARD_0014)
    op.execute(f"REVOKE ALL ON FUNCTION {GUARD_FUNCTION} FROM PUBLIC")

    # The function belongs to pipeline_lookup; migrator holds SET, not INHERIT, on that role.
    op.execute(f"SET ROLE {OWNER}")
    op.execute(f"DROP FUNCTION IF EXISTS {FUNCTION}")
    op.execute("RESET ROLE")
    op.execute(f"REVOKE SELECT ({LOOKUP_COLUMNS}) ON assay.{EVENTS} FROM {OWNER}")  # noqa: S608  # nosec B608

    # `migrator` sees no rows: nothing is deleted. The versions stay in each event's `detail`.
    op.drop_constraint(op.f(f"ck_{EVENTS}_{VERSION_COLUMN}"), EVENTS, schema="assay", type_="check")
    op.drop_column(EVENTS, VERSION_COLUMN, schema="assay")
