"""A reason code's meaning never changes once rows are stored under it (owner, 2026-12-04).

Until the deploy of that day the signature check answered `signature_not_confirmed`, under
"made by an older method that is not checked", for three cases: a signature that did not
hold with the certificate it carries, one whose test raised an error, and a signer's digest
of a kind that is not judged. Each has a code of its own now. Documents processed before
keep the old code, and it reads as it read."""

from __future__ import annotations

import ast
import inspect

from assay_schemas.signing import SIGNATURE_STATE_WHYS, signature_why
from assay_workers.sandbox import jobs, runner

OLD, NEW = "signature_not_confirmed", "digest_kind_not_checked"


def test_the_old_code_is_still_shown_for_the_rows_that_have_it() -> None:
    assert OLD in SIGNATURE_STATE_WHYS["older_method"]
    assert signature_why("older_method", OLD) == OLD
    # It is a code the runner still takes: an attempt already stored validates as it did.
    stored = {"result": "older_method", "signatures": 1, "why": OLD}
    assert runner.SignatureCheck.model_validate(stored).why == OLD
    # Under no other state, as before.
    for state in ("modified", "unchecked", "not_modified", "unchanged_sha1", "none"):
        assert signature_why(state, OLD) is None


def test_the_check_no_longer_answers_the_old_code() -> None:
    """Read from the source of the sandbox's jobs: the old code's name is defined, is listed
    among the older method's codes, and is returned by nothing."""
    tree = ast.parse(inspect.getsource(jobs))
    returned = {
        node.id
        for found in ast.walk(tree)
        if isinstance(found, ast.Return) and found.value is not None
        for node in ast.walk(found.value)
        if isinstance(node, ast.Name) and node.id.startswith("WHY_")
    }
    assert "WHY_DIGEST_KIND_NOT_CHECKED" in returned
    assert "WHY_SHA1_SIGNATURE_DOES_NOT_HOLD" in returned
    assert "WHY_SIGNATURE_CHECK_FAILED" in returned
    assert "WHY_SIGNATURE_NOT_CONFIRMED" not in returned
    # And no string of that name is written anywhere else in the module.
    strings = [
        node.value
        for node in ast.walk(tree)
        if isinstance(node, ast.Constant) and node.value == OLD
    ]
    assert len(strings) == 1


def test_the_new_code_goes_with_the_older_method_and_with_no_review() -> None:
    assert (jobs.WHY_SIGNATURE_NOT_CONFIRMED, jobs.WHY_DIGEST_KIND_NOT_CHECKED) == (OLD, NEW)
    assert NEW in jobs.OLDER_METHOD_WHYS and NEW in runner.SIGNATURE_OLDER_METHOD_WHYS
    assert signature_why("older_method", NEW) == NEW
    for state in ("modified", "unchecked", "not_modified", "unchanged_sha1", "none"):
        assert signature_why(state, NEW) is None
    for word in ("valid", "trusted", "verified", "time", "date", "when"):
        assert word not in NEW
