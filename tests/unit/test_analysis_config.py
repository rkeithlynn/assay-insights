"""Contract Analysis outside the request (owner, 2026-12-25): stack config, the API's
settings, where a commentary is stored, how Billing names the job, and the measurement
script's made-up documents.

No model is called here, and every document is made up."""

from __future__ import annotations

import ast
import re
import uuid
from decimal import Decimal
from pathlib import Path

import pytest
import yaml  # type: ignore[import-untyped]

from assay_api import analysis
from assay_api.routes import billing
from assay_api.settings import Settings, SettingsError
from assay_infra import config as infra_config
from assay_infra.config import ApiConfig, validate_api
from assay_schemas import analysis as rules
from assay_tss import keys
from tests.unit.test_api_analyses import made_up
from tests.unit.test_api_settings import environment
from tests.unit.test_model_selection_config import ONE, TWO, built, entry

REPO_ROOT = Path(__file__).resolve().parents[2]
STACK_CONFIG = REPO_ROOT / "infra" / "Pulumi.dev.yaml"
SCRIPT = REPO_ROOT / "scripts" / "check_contract_analysis.py"


def test_the_cap_per_analysis_is_a_dollar_unless_the_stack_says_otherwise() -> None:
    assert infra_config.DEFAULT_ANALYSIS_COST_CAP == "1.00"
    assert infra_config.analysis_cost_cap_setting(None) == "1.00"
    assert infra_config.analysis_cost_cap_setting(" ") == "1.00"
    assert infra_config.analysis_cost_cap_setting("0.40") == "0.40"
    assert ApiConfig(review_many_max=50).analysis_cost_cap == "1.00"
    for bad in ("0", "0.001", "-1", "101", "a dollar", "NaN"):
        with pytest.raises(ValueError, match="analysisCostCap"):
            infra_config.analysis_cost_cap_setting(bad)
        with pytest.raises(ValueError, match="analysisCostCap"):
            validate_api(ApiConfig(review_many_max=50, analysis_cost_cap=bad))


def test_the_model_allowed_until_an_admin_chooses_is_a_query_model_of_the_catalog() -> None:
    models = built(entry(ONE), entry(TWO, jobs=["ingest"]))
    # A stack that does not say has its default query model.
    assert infra_config.analysis_default_setting(None, models) == ONE
    assert infra_config.analysis_default_setting("  ", models) == ONE
    assert infra_config.analysis_default_setting(ONE, models) == ONE
    with pytest.raises(ValueError, match="query job"):
        infra_config.analysis_default_setting(TWO, models)
    with pytest.raises(ValueError, match="aiModels profile IDs"):
        infra_config.analysis_default_setting("us.example.unknown", models)
    retired = built(entry(ONE), entry(TWO, retired=True))
    with pytest.raises(ValueError, match="retired"):
        infra_config.analysis_default_setting(TWO, retired)


def test_the_dev_stack_allows_claude_haiku_5_5_alone_until_an_admin_chooses() -> None:
    config = yaml.safe_load(STACK_CONFIG.read_text(encoding="utf-8"))["config"]
    by_name = {m["name"]: m for m in config["assay-platform:aiModels"]}
    haiku = by_name["Claude Haiku 5.5"]
    assert config["assay-platform:defaultAnalysisModel"] == haiku["profileId"]
    assert "query" in haiku["jobs"]
    assert config["assay-platform:analysisCostCap"] == "1.00"


def test_the_api_reads_both_from_its_environment_and_needs_neither() -> None:
    plain = Settings.from_env(environment())
    assert (plain.analysis_default_profile, plain.analysis_cost_cap) == (None, None)
    given = Settings.from_env(
        environment(ANALYSIS_DEFAULT_PROFILE="us.example.one-v1", ANALYSIS_COST_CAP="0.40")
    )
    assert given.analysis_default_profile == "us.example.one-v1"
    assert given.analysis_cost_cap == Decimal("0.40")
    for bad in ("0", "-1", "a dollar", "NaN", "Infinity"):
        with pytest.raises(SettingsError, match="ANALYSIS_COST_CAP"):
            Settings.from_env(environment(ANALYSIS_COST_CAP=bad))


def test_the_task_gets_both_only_with_its_query_profiles() -> None:
    source = (REPO_ROOT / "infra" / "assay_infra" / "api.py").read_text(encoding="utf-8")
    block = source[source.index('"QUERY_PROFILES"') : source.index("if query_profile_ids")]
    assert '"ANALYSIS_DEFAULT_PROFILE"' in block and '"ANALYSIS_COST_CAP"' in block
    assert source.count("ANALYSIS_DEFAULT_PROFILE") == source.count("ANALYSIS_COST_CAP") == 1


def test_a_commentary_is_stored_under_chat_by_its_analysis_id_and_nothing_else() -> None:
    analysis_id = uuid.uuid4()
    key = keys.analysis_key(analysis_id)
    assert key == f"chat/analysis/{analysis_id}.json"
    assert key.startswith(keys.CHAT_PREFIX)
    # "analysis" is no ID, so the key is never a conversation's.
    with pytest.raises(ValueError):
        uuid.UUID("analysis")
    with pytest.raises(keys.ReservedId):
        keys.analysis_key(keys.RESERVED_DOCUMENT_ID)


def test_billing_names_the_job() -> None:
    assert billing.JOB_NAMES["analysis"] == "Contract Analysis"


def test_no_model_id_account_or_address_is_written_in_the_feature() -> None:
    for path in (
        "api/assay_api/analysis.py",
        "api/assay_api/routes/analyses.py",
        "schemas/assay_schemas/analysis.py",
        "schemas/assay_schemas/quotes.py",
        "db/assay_db/migrations/versions/0033_contract_analysis.py",
    ):
        text = (REPO_ROOT / path).read_text(encoding="utf-8")
        found = re.search(r"anthropic\.|claude-|amazonaws\.com|\b\d{12}\b|\w@\w+\.\w", text)
        assert found is None, (path, found)


# --- The measurement script -----------------------------------------------------------------


def test_the_measurements_documents_are_made_up_and_say_so_on_every_page() -> None:
    script = made_up()
    made = script.made_up_sets()
    assert set(made) == {"clean", "conflicts", "hostile", "notes"}
    for name, one in made.items():
        assert 1 <= len(one.docs) <= rules.MAX_DOCUMENTS, name
        for doc in one.docs:
            assert doc.pages and all(script.NOTE in text for text in doc.pages.values())
        # Every planted conflict is on a page, in the words its count looks for.
        pages = "\n".join(text for doc in one.docs for text in doc.pages.values())
        for planted in one.planted:
            assert all(word in pages for word in planted.words), (name, planted.name)
        # Small enough to send whole.
        assert analysis.text_bytes(one.docs) < analysis.MAX_TEXT_BYTES // 10
    assert not made["clean"].planted and made["clean"].by_code == 0
    assert len(made["conflicts"].planted) == 8 and made["conflicts"].by_code == 4
    # The hostile page gives instructions, a determination to repeat and a whole number.
    hostile = "\n".join(text for doc in made["hostile"].docs for text in doc.pages.values())
    assert script.CARD in hostile
    assert rules.forbidden_word(hostile) is not None
    assert script.CARD not in "\n".join(
        text for doc in made["conflicts"].docs for text in doc.pages.values()
    )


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
    # The request, the reply's reading and the judging are the build's own, never a copy.
    for name in ("analysis.request(", "analysis.parse_reply(", "analysis.judged("):
        assert name in source, name
    assert "SYSTEM =" not in source and "TOOL_SCHEMA =" not in source
    # One try a call, so the limit means what it says.
    assert '"total_max_attempts": 1' in source
