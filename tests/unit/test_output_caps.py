"""The caps on output tokens (owner, 2026-12-04).

- Every step's cap is 8,192, for every model: the split's since stage 3b, the signers and
  extract steps' since this change (4,096 before). A model that thinks spends output tokens
  on it, and thinking counts toward the cap.
- The probe's one call and the seed's test call have 1,024 (200 before): room to think
  before a short answer.
- What the larger cap adds to a call's reservation is the cap's other 4,096 tokens at the
  model's price out, and nothing else.
- A reply cut at its cap is what it was: `test_worker_stage3.py` holds that it is asked once
  more and then flagged ("cut off at the token cap").
"""

from __future__ import annotations

from decimal import Decimal
from pathlib import Path

import pytest

from assay_workers.worker import extract, probe, signers, split
from assay_workers.worker.budget import worst_case
from tests.unit.test_seed_script import seed

ROOT = Path(__file__).resolve().parents[2]
STEPS = (split, signers, extract)


def test_every_step_caps_its_output_at_8192_for_every_model() -> None:
    assert [step.MAX_OUTPUT_TOKENS for step in STEPS] == [8_192, 8_192, 8_192]
    for step in STEPS:
        source = Path(str(step.__file__)).read_text(encoding="utf-8")
        # One cap a step, a constant: no model's name and no setting of a model decides it.
        assert source.count("max_tokens=MAX_OUTPUT_TOKENS") == 1, step.__name__
        assert source.count("MAX_OUTPUT_TOKENS = ") == 1, step.__name__
        assert "max_tokens=" not in source.replace("max_tokens=MAX_OUTPUT_TOKENS", ""), (
            step.__name__
        )


def test_the_probes_call_and_the_seeds_test_call_have_room_to_think() -> None:
    assert probe.PROBE_MAX_TOKENS == 1_024
    assert seed().TEST_MAX_TOKENS == 1_024
    source = (ROOT / "workers/assay_workers/worker/probe.py").read_text(encoding="utf-8")
    assert source.count("max_tokens=PROBE_MAX_TOKENS") == 1
    script = (ROOT / "scripts/seed.py").read_text(encoding="utf-8")
    assert script.count("max_tokens=TEST_MAX_TOKENS") == 1


@pytest.mark.parametrize(
    ("price_in", "price_out", "more"),
    [
        # Made-up prices of the kinds a catalog holds, US dollars a million tokens.
        ("1.10", "5.50", "0.022528"),
        ("3.30", "16.50", "0.067584"),
        ("5.50", "27.50", "0.112640"),
        ("0.11", "0.55", "0.002253"),
        ("2.20", "11.00", "0.045056"),
    ],
)
def test_the_larger_cap_adds_its_other_half_at_the_price_out_and_nothing_else(
    price_in: str, price_out: str, more: str
) -> None:
    for input_bytes in (4_439, 123_293):
        before, after = (
            worst_case(
                input_bytes=input_bytes,
                max_output_tokens=cap,
                price_in=Decimal(price_in),
                price_out=Decimal(price_out),
            )
            for cap in (4_096, 8_192)
        )
        # Whatever the size of the input. (Each reservation is rounded up to the sixth place.)
        assert abs((after - before) - Decimal(more)) <= Decimal("0.000001"), input_bytes


def test_a_full_call_on_the_dearest_model_still_fits_under_a_cap_of_three_dollars() -> None:
    """The largest request a step sends (120,000 characters of text), at the highest prices of
    the kinds above, with two calls in flight: both reservations fit under 3 dollars."""
    one = worst_case(
        input_bytes=123_293,
        max_output_tokens=extract.MAX_OUTPUT_TOKENS,
        price_in=Decimal("5.50"),
        price_out=Decimal("27.50"),
    )
    assert one == Decimal("0.914656")
    assert 2 * one < Decimal(3)
