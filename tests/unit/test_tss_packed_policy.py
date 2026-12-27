"""The storage service logs how full STS says a session's packed policy is (2026-12-27).

A session's inline policy and its tags are packed together, and STS refuses a session whose
packed size is over its limit. The cases bucket's tag is a fourth tag on every session, so
the "storage context issued" line now carries STS's own figure, `PackedPolicySize`: a whole
number of percent, and nothing else of the answer.
"""

from __future__ import annotations

import logging
from typing import Any

import pytest

from assay_tss import handler as tss_handler
from assay_tss.service import PACKED_POLICY_PERCENT, Resolver
from tests.unit.test_tss_service import (
    SETTINGS,
    TENANT_A,
    FakeReader,
    FakeSts,
    event,
    good_body,
    profile,
)


class Sts(FakeSts):
    def __init__(self, packed: object) -> None:
        super().__init__()
        self.packed = packed

    def assume_role(self, **kwargs: Any) -> dict[str, Any]:
        answer = super().assume_role(**kwargs)
        if self.packed is not None:
            answer["PackedPolicySize"] = self.packed
        return answer


def issued(caplog: pytest.LogCaptureFixture, packed: object) -> dict[str, Any]:
    subject = Resolver(SETTINGS, FakeReader(profile(TENANT_A)), Sts(packed))  # type: ignore[arg-type]
    caplog.clear()
    with caplog.at_level(logging.INFO):
        response = tss_handler.handle(event(good_body()), SETTINGS, subject)
    assert response["statusCode"] == 200
    [record] = [r for r in caplog.records if r.getMessage() == "storage context issued"]
    return record.__dict__


def test_the_issued_line_says_how_full_the_sessions_packed_policy_is(
    caplog: pytest.LogCaptureFixture,
) -> None:
    line = issued(caplog, 43)
    assert line[PACKED_POLICY_PERCENT] == 43
    assert PACKED_POLICY_PERCENT == "packed_policy_percent"


@pytest.mark.parametrize("answer", [None, "43", 43.5, True, [43], {"percent": 43}])
def test_anything_but_a_whole_number_from_sts_is_not_logged(
    caplog: pytest.LogCaptureFixture, answer: object
) -> None:
    assert PACKED_POLICY_PERCENT not in issued(caplog, answer)


def test_the_figure_is_not_in_what_the_caller_is_sent(caplog: pytest.LogCaptureFixture) -> None:
    subject = Resolver(SETTINGS, FakeReader(profile(TENANT_A)), Sts(43))  # type: ignore[arg-type]
    response = tss_handler.handle(event(good_body()), SETTINGS, subject)
    assert "packed" not in response["body"].lower()
