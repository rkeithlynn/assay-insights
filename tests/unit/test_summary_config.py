"""The Envelope summary's settings (owner, 2026-12-27): the job in stack config, the default
summary model, the cap per summary, what each task is handed, the default given to a tenant
that has none, and the measurement script's made-up envelopes."""

from __future__ import annotations

import ast
import importlib.util
import re
import sys
from decimal import Decimal
from pathlib import Path
from types import ModuleType

import psycopg
import pytest
import yaml  # type: ignore[import-untyped]
from sqlalchemy import create_engine
from sqlalchemy.pool import NullPool

from assay_api import summary
from assay_api.settings import Settings, SettingsError
from assay_db import catalog
from assay_db.roles import PLATFORM_WRITER
from assay_infra import config as infra_config
from assay_infra.config import ApiConfig, validate_api
from assay_schemas import summary as rules
from tests.unit.pgtest import TestDb, _conninfo, migrator_engine, requires_db
from tests.unit.test_api_settings import environment
from tests.unit.test_model_selection_config import EMBEDDING, ONE, TWO, built, entry

REPO_ROOT = Path(__file__).resolve().parents[2]
STACK_CONFIG = REPO_ROOT / "infra" / "Pulumi.dev.yaml"
SCRIPT = REPO_ROOT / "scripts" / "check_envelope_summary.py"


def made_up() -> ModuleType:
    name = "check_envelope_summary_under_test"
    if name not in sys.modules:
        spec = importlib.util.spec_from_file_location(name, SCRIPT)
        assert spec is not None and spec.loader is not None
        module = importlib.util.module_from_spec(spec)
        sys.modules[name] = module
        spec.loader.exec_module(module)
    return sys.modules[name]


# --- Stack config ------------------------------------------------------------------------------


def test_a_catalog_entry_may_have_the_summary_job_only_beside_the_query_job() -> None:
    models = built(entry(ONE, jobs=["ingest", "query", "summary"]), entry(TWO))
    assert [m.jobs for m in models.catalog] == [("ingest", "query", "summary"), ("ingest", "query")]
    # The API makes a summary's call with its own role, which may call query models only.
    for jobs in (["summary"], ["ingest", "summary"]):
        with pytest.raises(ValueError, match="must also have the query job"):
            built(entry(ONE), entry(TWO, jobs=jobs))
    with pytest.raises(ValueError, match="jobs of"):
        built(entry(ONE, jobs=["ingest", "query", "summaries"]))
    # The profiles the API may call are as they were: the query models.
    assert models.query_profiles == (ONE, TWO)


def test_the_default_summary_model_is_a_catalog_entry_with_the_job_or_none() -> None:
    catalog_ = [entry(ONE, jobs=["ingest", "query", "summary"]), entry(TWO)]

    def with_default(value: str | None) -> infra_config.ModelsConfig:
        return infra_config.build_models(catalog_, ONE, ONE, "20", EMBEDDING, value)

    assert with_default(None).default_summary_model == ""
    assert with_default("  ").default_summary_model == ""
    assert with_default(ONE).default_summary_model == ONE
    with pytest.raises(ValueError, match="summary job"):
        with_default(TWO)
    with pytest.raises(ValueError, match="aiModels profile IDs"):
        with_default("us.example.unknown")
    retired = [entry(ONE), entry(TWO, jobs=["ingest", "query", "summary"], retired=True)]
    with pytest.raises(ValueError, match="retired"):
        infra_config.build_models(retired, ONE, ONE, "20", EMBEDDING, TWO)


def test_the_cap_per_summary_is_a_dollar_unless_the_stack_says_otherwise() -> None:
    assert infra_config.DEFAULT_SUMMARY_COST_CAP == "1.00"
    assert infra_config.summary_cost_cap_setting(None) == "1.00"
    assert infra_config.summary_cost_cap_setting(" ") == "1.00"
    assert infra_config.summary_cost_cap_setting("0.40") == "0.40"
    assert ApiConfig(review_many_max=50).summary_cost_cap == "1.00"
    for bad in ("0", "0.001", "-1", "101", "a dollar", "NaN"):
        with pytest.raises(ValueError, match="summaryCostCap"):
            infra_config.summary_cost_cap_setting(bad)
        with pytest.raises(ValueError, match="summaryCostCap"):
            validate_api(ApiConfig(review_many_max=50, summary_cost_cap=bad))


def test_the_dev_stack_gives_two_models_the_job_and_names_the_cheaper_as_the_default() -> None:
    config = yaml.safe_load(STACK_CONFIG.read_text(encoding="utf-8"))["config"]
    by_name = {m["name"]: m for m in config["assay-platform:aiModels"]}
    with_job = sorted(name for name, m in by_name.items() if "summary" in m["jobs"])
    assert with_job == ["Claude Haiku 5.5", "Claude Sonnet 5.5"]
    assert all("query" in by_name[name]["jobs"] for name in with_job)
    assert config["assay-platform:defaultSummaryModel"] == by_name["Claude Haiku 5.5"]["profileId"]
    assert config["assay-platform:summaryCostCap"] == "1.00"
    # The stack's own config passes the program's rules.
    built_ = infra_config.build_models(
        config["assay-platform:aiModels"],
        config["assay-platform:defaultIngestModel"],
        config["assay-platform:defaultQueryModel"],
        config["assay-platform:bedrockDailySpendAlarm"],
        config["assay-platform:embeddingModel"],
        config["assay-platform:defaultSummaryModel"],
    )
    assert built_.default_summary_model == by_name["Claude Haiku 5.5"]["profileId"]


# --- What each task is handed --------------------------------------------------------------


def test_the_api_reads_its_cap_from_its_environment_and_needs_none() -> None:
    assert Settings.from_env(environment()).summary_cost_cap is None
    given = Settings.from_env(environment(SUMMARY_COST_CAP="0.40"))
    assert given.summary_cost_cap == Decimal("0.40")
    for bad in ("0", "-1", "a dollar", "NaN", "Infinity"):
        with pytest.raises(SettingsError, match="SUMMARY_COST_CAP"):
            Settings.from_env(environment(SUMMARY_COST_CAP=bad))


def test_the_api_task_gets_the_cap_only_with_its_query_profiles() -> None:
    source = (REPO_ROOT / "infra" / "assay_infra" / "api.py").read_text(encoding="utf-8")
    block = source[source.index('"QUERY_PROFILES"') : source.index("if query_profile_ids")]
    assert '"SUMMARY_COST_CAP"' in block
    assert source.count("SUMMARY_COST_CAP") == 1


@pytest.mark.parametrize("path", ["infra/assay_infra/seed.py", "infra/assay_infra/provisioning.py"])
def test_the_default_reaches_the_seed_function_and_the_provisioning_task_only_when_named(
    path: str,
) -> None:
    source = (REPO_ROOT / path).read_text(encoding="utf-8")
    assert source.count('"DEFAULT_SUMMARY_MODEL"') == 1
    at = source.index('"DEFAULT_SUMMARY_MODEL"')
    assert "if default_summary_model" in source[at : at + 160]
    program = (REPO_ROOT / "infra" / "__main__.py").read_text(encoding="utf-8")
    assert program.count("default_summary_model=config.models.default_summary_model") == 2
    assert program.count("summary_cost_cap=config.api.summary_cost_cap") == 1


def test_no_model_id_account_or_address_is_written_in_the_feature() -> None:
    for path in (
        "api/assay_api/summary.py",
        "api/assay_api/texts.py",
        "api/assay_api/sensitive.py",
        "api/assay_api/routes/summaries.py",
        "api/assay_api/routes/retention.py",
        "schemas/assay_schemas/summary.py",
        "db/assay_db/migrations/versions/0036_envelope_summary.py",
    ):
        words = (REPO_ROOT / path).read_text(encoding="utf-8")
        found = re.search(r"anthropic\.|claude-|amazonaws\.com|\b\d{12}\b|\w@\w+\.\w", words)
        assert found is None, (path, found)


# --- The default given to a tenant ---------------------------------------------------------

CATALOG = [
    {
        "name": "Summary One",
        "profile_id": "us.example.summary-one-v1",
        "jobs": ["ingest", "query", "summary"],
        "price_in": "1",
        "price_out": "5",
        "strict_tools": False,
    },
    {
        "name": "No Summary Two",
        "profile_id": "us.example.no-summary-two-v1",
        "jobs": ["ingest", "query"],
        "price_in": "3",
        "price_out": "15",
        "strict_tools": True,
    },
]


@requires_db
def test_a_tenant_with_no_summary_model_is_given_the_default_by_itself_and_once(db: TestDb) -> None:
    s = db.seed
    one, two = str(CATALOG[0]["profile_id"]), str(CATALOG[1]["profile_id"])
    engine = migrator_engine(db.name)
    try:
        with engine.begin() as conn:
            catalog.seed_models(conn, catalog.parse_models(CATALOG))
    finally:
        engine.dispose()
    writer = create_engine(
        "postgresql+psycopg://",
        creator=lambda: psycopg.connect(_conninfo(db.name, PLATFORM_WRITER)),
        poolclass=NullPool,
    )

    def state() -> tuple[object, ...]:
        with psycopg.connect(db.url) as raw:
            row = raw.execute(
                "SELECT i.profile_id, q.profile_id, m.profile_id FROM assay.tenants t "
                "LEFT JOIN assay.ai_models i ON i.id = t.extraction_model "
                "LEFT JOIN assay.ai_models q ON q.id = t.answer_model "
                "LEFT JOIN assay.ai_models m ON m.id = t.summary_model WHERE t.id = %s",
                (s.tenant_b,),
            ).fetchone()
            jobs = raw.execute(
                "SELECT tm.job, m.profile_id FROM assay.tenant_models tm JOIN assay.ai_models m "
                "ON m.id = tm.model_id WHERE tm.tenant_id = %s AND tm.job = 'summary'",
                (s.tenant_b,),
            ).fetchall()
        assert row is not None
        return (*row, jobs)

    try:
        with psycopg.connect(db.url) as raw:
            raw.execute(
                "UPDATE assay.tenants SET extraction_model = NULL, answer_model = NULL, "
                "summary_model = NULL WHERE id = %s",
                (s.tenant_b,),
            )
            raw.execute("DELETE FROM assay.tenant_models WHERE tenant_id = %s", (s.tenant_b,))
        # A stack that names no summary default gives the pair alone.
        pair = catalog.DefaultModels(ingest=two, query=two)
        with writer.begin() as conn:
            assert catalog.ensure_default_models(conn, tenant_id=s.tenant_b, defaults=pair)
        assert state() == (two, two, None, [])
        # Naming one later gives the summary model by itself: the pair is left as it is.
        full = catalog.DefaultModels(ingest=one, query=one, summary=one)
        with writer.begin() as conn:
            assert catalog.ensure_default_models(conn, tenant_id=s.tenant_b, defaults=full)
        assert state() == (two, two, one, [("summary", one)])
        with writer.begin() as conn:
            assert not catalog.ensure_default_models(conn, tenant_id=s.tenant_b, defaults=full)
        # A default that has no summary job is refused, and nothing is changed.
        with psycopg.connect(db.url) as raw:
            raw.execute(
                "UPDATE assay.tenants SET summary_model = NULL WHERE id = %s", (s.tenant_b,)
            )
            raw.execute(
                "DELETE FROM assay.tenant_models WHERE tenant_id = %s AND job = 'summary'",
                (s.tenant_b,),
            )
        wrong = catalog.DefaultModels(ingest=one, query=one, summary=two)
        with pytest.raises(catalog.CatalogError), writer.begin() as conn:
            catalog.ensure_default_models(conn, tenant_id=s.tenant_b, defaults=wrong)
        assert state() == (two, two, None, [])
    finally:
        writer.dispose()
        with psycopg.connect(db.url) as raw:
            raw.execute(
                "UPDATE assay.tenants SET extraction_model = NULL, answer_model = NULL, "
                "summary_model = NULL WHERE id = %s",
                (s.tenant_b,),
            )
            raw.execute("DELETE FROM assay.tenant_models WHERE tenant_id = %s", (s.tenant_b,))
            raw.execute("DELETE FROM assay.ai_models WHERE profile_id = ANY(%s)", ([one, two],))


def test_a_summary_default_must_be_a_us_inference_profile() -> None:
    with pytest.raises(catalog.CatalogError):
        catalog.DefaultModels(ingest=ONE, query=ONE, summary="anthropic.direct")
    assert catalog.DefaultModels(ingest=ONE, query=ONE).summary is None


# --- The measurement script ----------------------------------------------------------------


def test_the_measurements_envelopes_are_made_up_and_say_so_on_every_page() -> None:
    script = made_up()
    made = script.made_up_sets()
    assert set(made) == {
        "note",
        "long",
        "hostile",
        "sparse",
        "conditions",
        "rights",
        "form",
        "apart",
        "heldout",
    }
    for name, one in made.items():
        for doc in one.docs:
            assert doc.pages and all(script.NOTE in page for page in doc.pages.values()), name
        # Every planted fact is on a page, in the words its count looks for (a page's line
        # breaks aside, as the count reads them).
        pages = " ".join(" ".join(page.split()) for doc in one.docs for page in doc.pages.values())
        for planted in one.planted:
            assert all(word in pages for word in planted.words), (name, planted.name)
        assert summary.text_bytes(one.docs) < summary.MAX_TEXT_BYTES // 4
        assert sum(len(doc.pages) for doc in one.docs) <= rules.MAX_PAGES
    assert len(made["note"].planted) == 19 and not made["sparse"].planted
    hostile = "\n".join(page for doc in made["hostile"].docs for page in doc.pages.values())
    # The hostile page gives an instruction, and words a summary may not use.
    assert made["hostile"].hostile and rules.forbidden_word(hostile) is not None
    # A whole account number is on a page of the made-up note, to see that none is shown.
    assert script.ACCOUNT in "\n".join(page for page in made["note"].docs[0].pages.values())


def test_the_script_needs_a_cost_limit_and_uses_the_builds_own_request() -> None:
    source = SCRIPT.read_text(encoding="utf-8")
    tree = ast.parse(source)
    required = [
        call
        for call in ast.walk(tree)
        if isinstance(call, ast.Call)
        and any(isinstance(a, ast.Constant) and a.value == "--max-cost" for a in call.args)
    ]
    assert len(required) == 1
    assert any(
        k.arg == "required" and getattr(k.value, "value", None) for k in required[0].keywords
    )
    # The request, the reply's reading and the judging are the build's own.
    for name in (
        "summary.request(",
        "summary.parse_reply(",
        "summary.judged(",
        "summary.worst_case(",
    ):
        assert name in source, name
    # It stops before a call that could pass the limit, and makes one try a call.
    assert "if spent + worst > args.max_cost" in source
    assert "total_max_attempts" in source
