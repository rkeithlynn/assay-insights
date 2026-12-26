"""Migration 0035 (owner, 2026-12-26): four more finding codes and one more subject.

Contract Analysis gains checks of an audit trail and of a machine-readable zone, and a fixed
code for text addressed to the reader. The database holds a finding's code and what it
concerns as fixed words, so the two checks of `analysis_findings` grow.

- The lists the revision freezes are the models' and the schemas'; what it adds is exactly
  four codes and one subject, after those of `0033`.
- The tenant role writes a finding of each new code and of the new subject; a word of
  neither list is still refused.
- **The migration changes two checks and nothing else**: no table, column, grant, policy,
  function, trigger or view. It goes down and up cleanly.
- **A downgrade is refused while a finding holds a new code**, also for the role that runs
  migrations, which sees no tenant's rows: a check is validated against the rows there are
  without asking any policy.
"""

from __future__ import annotations

import importlib.util
import uuid
from pathlib import Path
from types import ModuleType

import psycopg
import pytest
from psycopg import errors

from assay_db import models
from assay_db.roles import APP_TENANT, MIGRATOR
from assay_schemas import analysis as rules
from tests.unit.pgtest import (
    TestDb,
    _bootstrap_as_master,
    _conninfo,
    _create_database,
    _drop_database,
    _migrate,
    as_role,
    requires_db,
)
from tests.unit.test_db_migration_0033 import EVIDENCE, FINDING, analysis, forget, model
from tests.unit.test_db_migration_0033 import revision as revision_0033
from tests.unit.test_db_stage4a import state

pytestmark = requires_db

REVISION = (
    Path(__file__).resolve().parents[2]
    / "db/assay_db/migrations/versions/0035_analysis_finding_codes.py"
)
NEW_CODES = (
    ("text_addressed_to_reader", "other", "concern", "model"),
    ("signers_share_email", "signing", "concern", "code"),
    ("signer_differs_from_applicant", "signing", "conflict", "code"),
    ("check_digits_do_not_match", "identity_document", "concern", "code"),
    ("dates_out_of_order", "signing", "concern", "code"),
)


def revision() -> ModuleType:
    spec = importlib.util.spec_from_file_location("revision_0035", REVISION)
    assert spec is not None and spec.loader is not None
    module = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(module)
    return module


def test_the_frozen_lists_are_the_models_and_the_schemas_and_grow_those_of_0033() -> None:
    frozen, before = revision(), revision_0033()
    assert frozen.CODES == models.ANALYSIS_FINDING_CODES == rules.FINDING_CODES
    assert frozen.SUBJECTS == models.ANALYSIS_SUBJECTS == rules.SUBJECTS
    # What 0033 froze is what this revision goes back to, word for word and in order.
    assert frozen.CODES_0033 == before.CODES and frozen.SUBJECTS_0033 == before.SUBJECTS
    assert frozen.CODES[: len(before.CODES)] == before.CODES
    assert frozen.SUBJECTS[: len(before.SUBJECTS)] == before.SUBJECTS
    assert frozen.NEW_CODES == (
        "text_addressed_to_reader",
        "signers_share_email",
        "signer_differs_from_applicant",
        "check_digits_do_not_match",
    )
    assert frozen.NEW_SUBJECTS == ("signing",)
    assert (frozen.revision, frozen.down_revision) == ("0035", "0034")


@pytest.mark.parametrize("values", NEW_CODES, ids=[v[0] + "/" + v[1] for v in NEW_CODES])
def test_the_tenant_role_writes_a_finding_of_each_new_code_and_subject(
    db: TestDb, values: tuple[str, ...]
) -> None:
    s = db.seed
    model_id = model(db)
    try:
        with as_role(db, APP_TENANT, s.tenant_a) as conn:
            analysis_id = analysis(conn, db, model_id)
            conn.execute(FINDING, (s.tenant_a, analysis_id, 2, *values, EVIDENCE))
            assert conn.execute(
                "SELECT code, subject FROM assay.analysis_findings "
                "WHERE analysis_id = %s AND seq = 2",
                (analysis_id,),
            ).fetchone() == (values[0], values[1])
    finally:
        forget(db, model_id)


@pytest.mark.parametrize(
    "values",
    [
        ("signers_share_ip_address", "signing", "concern", "code"),
        ("text_addressed_to_reader", "the reader", "concern", "model"),
        ("TEXT_ADDRESSED_TO_READER", "other", "concern", "model"),
        ("signers_share_email", "signers", "concern", "code"),
    ],
)
def test_a_word_of_neither_list_is_still_refused(db: TestDb, values: tuple[str, ...]) -> None:
    s = db.seed
    model_id = model(db)
    try:
        with as_role(db, APP_TENANT, s.tenant_a) as conn:
            analysis_id = analysis(conn, db, model_id)
            with pytest.raises(errors.CheckViolation):
                conn.execute(FINDING, (s.tenant_a, analysis_id, 2, *values, EVIDENCE))
    finally:
        forget(db, model_id)


def test_migration_0035_changes_two_checks_and_nothing_else_and_goes_down_and_up() -> None:
    frozen = revision()
    name = f"assay_test_{uuid.uuid4().hex[:12]}"
    _create_database(name)
    try:
        _bootstrap_as_master(name)
        _migrate(name, "0034")
        before = state(name)
        _migrate(name, "0035")
        after = state(name)

        changed = {key for key in before if before[key] != after[key]}
        assert changed == {"constraints"}
        gone: dict[str, str] = dict(set(before["constraints"]) - set(after["constraints"]))  # type: ignore[arg-type]
        gained: dict[str, str] = dict(set(after["constraints"]) - set(before["constraints"]))  # type: ignore[arg-type]
        assert set(gone) == set(gained) == {frozen.CODE_CHECK, frozen.SUBJECT_CHECK}
        for code in frozen.NEW_CODES:
            assert f"'{code}'" in gained[frozen.CODE_CHECK]
            assert f"'{code}'" not in gone[frozen.CODE_CHECK]
        for code in frozen.CODES_0033:
            assert (
                f"'{code}'" in gained[frozen.CODE_CHECK] and f"'{code}'" in gone[frozen.CODE_CHECK]
            )
        assert "'signing'" in gained[frozen.SUBJECT_CHECK]
        assert "'signing'" not in gone[frozen.SUBJECT_CHECK]

        _migrate(name, "0034", down=True)
        assert state(name) == before
        _migrate(name, "0035")
        assert state(name) == after
    finally:
        _drop_database(name)


def test_the_shorter_list_is_refused_while_a_finding_holds_a_new_code(db: TestDb) -> None:
    """What a downgrade does, tried as the role that runs migrations, inside a transaction
    that is rolled back. `migrator` sees no tenant's row (forced row-level security), and
    the check is validated against the rows there are all the same."""
    frozen = revision()
    s = db.seed
    model_id = model(db)
    analysis_id: uuid.UUID | None = None
    try:
        with psycopg.connect(_conninfo(db.name, APP_TENANT)) as conn:
            conn.execute("SELECT set_config('app.tenant_id', %s, true)", (str(s.tenant_a),))
            analysis_id = analysis(conn, db, model_id)
            conn.execute(
                FINDING,
                (
                    s.tenant_a,
                    analysis_id,
                    2,
                    "signers_share_email",
                    "signing",
                    "concern",
                    "code",
                    EVIDENCE,
                ),
            )
            conn.commit()
        with as_role(db, MIGRATOR) as conn:
            seen = conn.execute("SELECT count(*) FROM assay.analysis_findings").fetchone()
            assert seen == (0,)
            conn.execute(f"ALTER TABLE assay.analysis_findings DROP CONSTRAINT {frozen.CODE_CHECK}")
            with pytest.raises(errors.CheckViolation):
                conn.execute(
                    f"ALTER TABLE assay.analysis_findings ADD CONSTRAINT {frozen.CODE_CHECK} "
                    f"CHECK ({frozen._one_of('code', frozen.CODES_0033)})"
                )
        with as_role(db, MIGRATOR) as conn:
            conn.execute(
                f"ALTER TABLE assay.analysis_findings DROP CONSTRAINT {frozen.SUBJECT_CHECK}"
            )
            with pytest.raises(errors.CheckViolation):
                conn.execute(
                    f"ALTER TABLE assay.analysis_findings ADD CONSTRAINT {frozen.SUBJECT_CHECK} "
                    f"CHECK ({frozen._one_of('subject', frozen.SUBJECTS_0033)})"
                )
        # Nothing was changed: both checks are as the revision left them.
        with psycopg.connect(db.url) as conn:
            kept: dict[str, str] = dict(
                conn.execute(
                    "SELECT conname, pg_get_constraintdef(oid) FROM pg_constraint "
                    "WHERE conname = ANY(%s)",
                    ([frozen.CODE_CHECK, frozen.SUBJECT_CHECK],),
                ).fetchall()
            )
        assert "'signers_share_email'" in kept[frozen.CODE_CHECK]
        assert "'signing'" in kept[frozen.SUBJECT_CHECK]
    finally:
        # The test's own rows, taken away as the database's superuser: no role of the
        # product may delete one.
        with psycopg.connect(db.url) as conn:
            for table in ("analysis_findings", "analysis_documents"):
                conn.execute(
                    f"DELETE FROM assay.{table} WHERE analysis_id = %s",
                    (analysis_id,),
                )
            conn.execute("DELETE FROM assay.analyses WHERE id = %s", (analysis_id,))
        forget(db, model_id)
