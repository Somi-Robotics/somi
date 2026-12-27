import pytest

from somi.contracts import Evaluation, evaluate, require_all


def test_no_self_report_or_empty_evidence_can_pass():
    assert evaluate({"completed": True}).status == "unverified"
    assert evaluate({}, require_all).status == "unverified"
    assert evaluate({"released": None}, require_all).status == "unverified"
    assert evaluate({"released": False}, require_all) == Evaluation("failed", ("released",))
    assert evaluate({"released": True}, require_all) == Evaluation("passed")
    with pytest.raises(ValueError):
        Evaluation("passed", ("failed",))


def test_custom_evaluator_receives_read_only_snapshot():
    checks = {"contact": False}

    def mutate(snapshot):
        snapshot["contact"] = True
        return Evaluation("passed")

    assert evaluate(checks, mutate).reasons == ("evaluator_error",)
    assert checks == {"contact": False}
    assert evaluate(checks, lambda _: None).status == "unverified"
    assert evaluate(checks, lambda _: Evaluation("unverified", ("occluded",))).reasons == (
        "occluded",
    )
