"""Independent learner input gates; synthetic tests do not prove forecast skill."""
from dataclasses import replace
from datetime import timedelta

import pytest

from custom_components.adaptive_solar.core.early_bias import EarlyBiasShadow
from custom_components.adaptive_solar.core.learning import ResidualLearner, _valid_output_cap
from tests.test_learning import EPOCH, synthetic_days


@pytest.mark.parametrize("configured", [None, 0, -1, True, float("inf"), float("nan")])
def test_missing_feature_cap_never_becomes_an_unbounded_training_cap(configured):
    assert _valid_output_cap({}, configured) is None


def test_legacy_samples_need_a_finite_configured_or_archived_output_cap():
    sample = synthetic_days(count=1)[0]
    legacy = replace(sample, features={k: v for k, v in sample.features.items() if k != "output_cap_w"})
    details = {}
    rejected = ResidualLearner().fit([legacy], EPOCH + timedelta(days=50), diagnostics=details)
    assert rejected.status["wr"]["issues"] == 0
    assert details["wr"]["items"][0]["reasons"] == ["invalid_output_cap"]
    assert ResidualLearner(output_caps={"wr": 2000}).fit([legacy], EPOCH + timedelta(days=50)).status["wr"]["issues"] == 1
    too_high = replace(legacy, actual_w=2200.01)
    assert ResidualLearner(output_caps={"wr": 2000}).fit([too_high], EPOCH + timedelta(days=50)).status["wr"]["issues"] == 0
    assert EarlyBiasShadow().fit([legacy], EPOCH + timedelta(days=50)).status == {}


def test_active_prediction_rejects_a_feature_cap_different_from_the_live_cap():
    learner = ResidualLearner().fit(synthetic_days(), EPOCH + timedelta(days=50))
    sample = synthetic_days(first=50, count=1)[0]
    assert learner.predict("wr", sample.features, sample.baseline_w, 2000).status.startswith("residual")
    for cap in (1000, 2500):
        prediction = learner.predict("wr", sample.features, sample.baseline_w, cap)
        assert prediction.status == "physics_invalid_features"
        assert prediction.power_w == min(sample.baseline_w, cap)
        assert prediction.lower_w is prediction.upper_w is None


@pytest.mark.parametrize("left,right,shift,declared,accepted", [
    (0, 180, 0, 180, True), (180, 0, 0, 180, True), (100, 180, 0, 180, True),
    (144, 144, 0, 144, True), (0, 0, 1, 0, False), (0, 0, 7200, 0, False),
    (0, 250, 0, 0, False), (0, 250, 0, 180, False), (0, 180, 1, 180, False),
])
def test_original_target_lead_and_both_missing_edges_are_checked_together(left, right, shift, declared, accepted):
    original = synthetic_days(count=1)[0]
    sample = replace(original, start=original.start + timedelta(seconds=left),
                     end=original.end - timedelta(seconds=right),
                     features={**original.features, "target_duration_seconds": 3600,
                               "measurement_coverage_fraction": (3600 - left - right) / 3600,
                               "measurement_edge_fraction": declared / 3600,
                               "measurement_edge_seconds": declared,
                               "lead_hours": original.features["lead_hours"] + shift / 3600})
    fitted = ResidualLearner().fit([sample], EPOCH + timedelta(days=50))
    assert fitted.status["wr"]["issues"] == int(accepted)
    assert bool(EarlyBiasShadow().fit([sample], EPOCH + timedelta(days=50)).status) is accepted


def test_omitted_edge_metadata_cannot_hide_unmeasured_outer_support():
    original = synthetic_days(count=1)[0]
    sample = replace(original, end=original.end - timedelta(seconds=250),
                     features={**original.features, "target_duration_seconds": 3600,
                               "measurement_coverage_fraction": 3350 / 3600})
    assert ResidualLearner().fit([sample], EPOCH + timedelta(days=50)).status["wr"]["rejected_rows"] == 1


@pytest.mark.parametrize("mode,reason", [("late_issue", "issued_after_target_start"),
                                        ("unfinished_target", "target_not_yet_completed")])
def test_original_cell_time_boundaries_remain_causal_with_missing_edges(mode, reason):
    original = synthetic_days(count=1)[0]
    left, right = (180, 0) if mode == "late_issue" else (0, 180)
    issued = original.start + timedelta(seconds=60) if mode == "late_issue" else original.issued_at
    start, end = original.start + timedelta(seconds=left), original.end - timedelta(seconds=right)
    sample = replace(original, issued_at=issued, start=start, end=end, observed_at=end,
                     features={**original.features, "target_duration_seconds": 3600,
                               "measurement_coverage_fraction": .95, "measurement_edge_seconds": 180,
                               "measurement_edge_fraction": .05,
                               "lead_hours": ((original.start + timedelta(minutes=30)) - issued).total_seconds() / 3600})
    details = {}
    ResidualLearner().fit([sample], end, diagnostics=details)
    assert details["wr"]["items"][0]["reasons"] == [reason]
