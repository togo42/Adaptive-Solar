"""Bind empirical bounds to the published training-only fit, never future labels.

Real sklearn fits with synthetic concept variation isolate model identity; these
tests establish neither physical source quality nor future prediction coverage.
"""
from dataclasses import replace
from datetime import UTC, datetime, timedelta
import json

import numpy as np
import pytest

from custom_components.adaptive_solar.core.learning import LEAD_BIN_NAMES, ResidualLearner, lead_bin
from custom_components.adaptive_solar.core.models import TrainingSample

EPOCH = datetime(2026, 4, 1, tzinfo=UTC)
CAP = 2000
LEADS = (3, 12, 36, 72, 156)


def samples(lead, *, count=28, regime="nwp", delayed=False):
    holdout_days = max(4, count // 5)
    training_days = count - 2 * holdout_days
    rows = []
    for day in range(count):
        for hour in range(6, 18):
            start = EPOCH + timedelta(days=day, hours=hour)
            end = start + timedelta(hours=1)
            features = {
                "baseline_w": 1000, "sun_elevation_deg": 45,
                "sun_azimuth_sin": 0, "sun_azimuth_cos": -1,
                "day_of_year_sin": 0, "day_of_year_cos": 1,
                "temperature_c": 20, "wind_m_s": 2, "cloud_cover_pct": 10,
                "lead_hours": lead, "output_cap_w": CAP, "beam_shade_factor": 1,
            }
            if regime == "ghi":
                features.update(ghi_regime=1, ghi_nowcast_gain=0.8, ghi_observation_age_seconds=30)
            actual = (600 if day < training_days // 2 else 800) if day < training_days else 700
            observed = end + timedelta(minutes=5)
            if delayed and training_days // 2 <= day < training_days:
                observed = EPOCH + timedelta(days=count - 1, hours=23)
            rows.append(TrainingSample(start + timedelta(minutes=30) - timedelta(hours=lead),
                                       start, end, observed, "wr", 1000, actual, features))
    return rows


def fit(rows, *, count=28, regime="nwp"):
    learner = ResidualLearner(output_caps={"wr": CAP}).fit(rows, EPOCH + timedelta(days=count))
    report = learner.status["wr"]["regimes"][regime]
    assert report["state"] == "active"
    name = LEAD_BIN_NAMES[lead_bin(rows[0].features["lead_hours"])]
    assert report["lead_bins"][name]["state"] == "active"
    return learner, report["lead_bins"][name]


def calibration_rows(rows, *, count=28):
    return [row for row in rows if row.start >= EPOCH + timedelta(days=count - max(4, count // 5))]


def error_quantile(learner, rows):
    # Independent equal-target/duration oracle; each supplied target is unique
    # and nonoverlapping. Duplicate origins must not enter this denominator.
    errors = sorted((abs(row.actual_w - learner.predict("wr", row.features, row.baseline_w, CAP).power_w),
                     (row.end - row.start).total_seconds()) for row in rows)
    threshold = 0.9 * sum(duration for _, duration in errors)
    cumulative = 0
    for error, duration in errors:
        cumulative += duration
        if cumulative >= threshold:
            return error
    raise AssertionError("empty calibration oracle")


@pytest.mark.parametrize("regime", ["nwp", "ghi"])
@pytest.mark.parametrize("lead", LEADS)
def test_delayed_training_labels_leave_active_point_model_without_a_borrowed_radius(regime, lead):
    rows = samples(lead, regime=regime, delayed=True)
    rows = [replace(row, actual_w=600) if row.start >= EPOCH + timedelta(days=18) else row for row in rows]
    learner, report = fit(rows, regime=regime)
    prediction = learner.predict("wr", rows[-1].features, 1000, CAP)
    assert prediction.power_w == pytest.approx(666.6392457471009)
    assert prediction.status == "residual_no_uncertainty"
    assert prediction.lower_w is prediction.upper_w is None
    assert report["calibration_radius_w"] is None
    assert report["calibration_unique_intervals"] == report["calibration_target_hours"] == report["calibration_target_days"] == 0


@pytest.mark.parametrize("regime", ["nwp", "ghi"])
@pytest.mark.parametrize("count,expected_hours,expected_days", [(28, 48, 4), (50, 120, 10)])
def test_remaining_calibration_uses_exact_published_model_quantile(regime, count, expected_hours, expected_days):
    rows = samples(156, count=count, regime=regime)
    learner, report = fit(rows, count=count, regime=regime)
    training = [row for row in rows if row.start.date().isoformat() < learner.status["wr"]["validation_start"]]
    cutoff = max(row.observed_at for row in training)
    eligible = [row for row in calibration_rows(rows, count=count) if row.issued_at >= cutoff]
    assert len(eligible) == expected_hours
    assert report["calibration_target_hours"] == expected_hours
    assert report["calibration_target_days"] == expected_days
    assert report["calibration_radius_w"] == pytest.approx(error_quantile(learner, eligible))
    assert report["calibration_radius_w"] == pytest.approx(33.36075425289914)
    assert learner.predict("wr", rows[-1].features, 1000, CAP).status == "residual_empirical_calibration"


@pytest.mark.parametrize("regime", ["nwp", "ghi"])
@pytest.mark.parametrize("offset_us,expected_hours", [(0, 60), (1, 59)])
def test_full_training_label_receipt_equality_is_inclusive(regime, offset_us, expected_hours):
    rows = samples(36, regime=regime)
    first_issue = calibration_rows(rows)[0].issued_at
    receipt = first_issue + timedelta(microseconds=offset_us)
    rows = [replace(row, observed_at=receipt) if EPOCH + timedelta(days=9) <= row.start < EPOCH + timedelta(days=18)
            else row for row in rows]
    learner, report = fit(rows, regime=regime)
    eligible = [row for row in calibration_rows(rows) if row.issued_at >= receipt]
    assert report["calibration_target_hours"] == expected_hours
    assert report["calibration_radius_w"] == pytest.approx(error_quantile(learner, eligible))


def test_cutoff_includes_all_regime_training_lead_bins_not_only_the_calibrated_bin():
    rows = samples(3)
    other = [replace(row, issued_at=row.issued_at - timedelta(hours=9),
                     features={**row.features, "lead_hours": 12},
                     observed_at=EPOCH + timedelta(days=27, hours=23)
                     if EPOCH + timedelta(days=9) <= row.start < EPOCH + timedelta(days=18)
                     else row.observed_at) for row in rows]
    learner, report = fit(rows + other)
    assert report["calibration_target_hours"] == 0
    assert learner.status["wr"]["lead_bins"]["6-24h"]["calibration_target_hours"] == 0
    assert learner.predict("wr", rows[-1].features, 1000, CAP).status == "residual_no_uncertainty"


def test_first_origin_is_not_replaced_by_a_later_available_origin_or_duplicate_votes():
    rows = samples(156)
    later = [replace(row, issued_at=row.issued_at + timedelta(hours=24),
                     features={**row.features, "lead_hours": 132}) for row in rows]
    learner, report = fit(rows + later)
    assert report["calibration_unique_intervals"] == report["calibration_target_hours"] == 48
    # The 12 excluded first-day targets all have a later, available 132-h issue.
    # Deliberately keep the original deterministic first-origin policy anyway.
    duplicate, duplicated_report = fit((rows + later) * 3)
    assert duplicated_report == report
    assert duplicate.predict("wr", rows[-1].features, 1000, CAP) == learner.predict("wr", rows[-1].features, 1000, CAP)


def test_calibration_quantile_weights_measured_duration_not_row_counts():
    rows = samples(3)
    changed = []
    for row in rows:
        if row.start < EPOCH + timedelta(days=23):
            changed.append(row)
        elif row.start.hour < 16:
            changed.append(replace(row, actual_w=700))
        else:
            changed.append(replace(row, end=row.start + timedelta(minutes=30),
                                   issued_at=row.issued_at - timedelta(minutes=15), actual_w=1000))
    learner, report = fit(changed)
    calibration = calibration_rows(changed)
    errors = [abs(row.actual_w - learner.predict("wr", row.features, 1000, CAP).power_w) for row in calibration]
    assert len(calibration) == 60 and report["calibration_target_hours"] == 55
    assert report["calibration_radius_w"] == pytest.approx(error_quantile(learner, calibration))
    assert report["calibration_radius_w"] < np.quantile(errors, 0.9) - 200


@pytest.mark.parametrize("regime", ["nwp", "ghi"])
@pytest.mark.parametrize("clip,expected_radius", [("upper", 100), ("lower", 50)])
def test_radius_errors_use_the_same_output_cap_and_zero_clips_as_predict(regime, clip, expected_radius):
    rows = samples(3, regime=regime)
    if clip == "upper":
        rows = [replace(row, baseline_w=1800, actual_w={600: 2000, 800: 2200, 700: 2100}[row.actual_w],
                        features={**row.features, "baseline_w": 1800}) for row in rows]
    else:
        rows = [replace(row, baseline_w=100, actual_w=50, features={**row.features, "baseline_w": 100})
                if row.start >= EPOCH + timedelta(days=23) else row for row in rows]
    learner, report = fit(rows, regime=regime)
    calibration = calibration_rows(rows)
    prediction = learner.predict("wr", calibration[0].features, calibration[0].baseline_w, CAP)
    assert prediction.power_w == (CAP if clip == "upper" else 0)
    assert report["calibration_radius_w"] == pytest.approx(expected_radius)
    assert report["calibration_radius_w"] == pytest.approx(error_quantile(learner, calibration))
    if clip == "upper":
        assert prediction.upper_w == CAP
    else:
        assert prediction.lower_w == 0


@pytest.mark.parametrize("regime", ["nwp", "ghi"])
def test_insufficient_remaining_calibration_days_do_not_disable_the_point_model(regime):
    rows = samples(156, regime=regime)
    # The first two selected calibration days predate complete label receipt:
    # 36 hours survive, but only three days (the unchanged threshold is four).
    receipt = EPOCH + timedelta(days=18, hours=7)
    rows = [replace(row, observed_at=receipt) if EPOCH + timedelta(days=9) <= row.start < EPOCH + timedelta(days=18)
            else row for row in rows]
    learner, report = fit(rows, regime=regime)
    assert report["calibration_target_hours"] == 36
    assert report["calibration_target_days"] == 3
    assert report["calibration_radius_w"] is None
    assert learner.predict("wr", rows[-1].features, 1000, CAP).status == "residual_no_uncertainty"


@pytest.mark.parametrize("regime", ["nwp", "ghi"])
def test_remaining_calibration_hours_are_rechecked_after_the_issue_cut(regime):
    rows = [row for row in samples(156, regime=regime)
            if row.start < EPOCH + timedelta(days=23) or row.start.hour < 12]
    learner, report = fit(rows, regime=regime)
    assert report["calibration_target_days"] == 4
    assert report["calibration_target_hours"] == 24
    assert report["calibration_radius_w"] is None
    assert learner.predict("wr", rows[-1].features, 1000, CAP).status == "residual_no_uncertainty"


@pytest.mark.parametrize("regime", ["nwp", "ghi"])
def test_only_calibration_labels_change_radius_not_point_fit_or_validation(regime):
    rows = samples(3, regime=regime)
    clean, clean_report = fit(rows, regime=regime)
    changed = [replace(row, actual_w=600) if row.start >= EPOCH + timedelta(days=23) else row for row in rows]
    learner, report = fit(changed, regime=regime)
    assert report["calibration_radius_w"] != clean_report["calibration_radius_w"]
    for key in ("physics_validation_mae_w", "residual_validation_mae_w", "validation_daily_win_fraction"):
        assert learner.status["wr"]["regimes"][regime][key] == clean.status["wr"]["regimes"][regime][key]
    assert learner.predict("wr", rows[-1].features, 1000, CAP).power_w == clean.predict("wr", rows[-1].features, 1000, CAP).power_w


@pytest.mark.parametrize("regime", ["nwp", "ghi"])
def test_calibration_phase_changes_cannot_fit_or_activate_the_published_model(regime):
    rows = samples(3, regime=regime)
    clean, report = fit(rows, regime=regime)
    changed = [replace(row, actual_w=600, features={**row.features, "beam_shade_factor": 0.5})
               if row.start >= EPOCH + timedelta(days=23) else row for row in rows]
    learner, changed_report = fit(changed, regime=regime)
    assert report["calibration_radius_w"] is not None and changed_report["calibration_radius_w"] is None
    assert changed_report["calibration_target_hours"] == 0
    for key in ("physics_validation_mae_w", "residual_validation_mae_w", "validation_daily_win_fraction"):
        assert learner.status["wr"]["regimes"][regime][key] == clean.status["wr"]["regimes"][regime][key]
    assert learner.predict("wr", rows[-1].features, 1000, CAP).power_w == clean.predict("wr", rows[-1].features, 1000, CAP).power_w
    assert learner.predict("wr", changed[-1].features, 1000, CAP).status == "physics_unvalidated_shade_baseline"


def test_conservative_receipt_cut_keeps_excluded_training_phase_labels_in_its_scope():
    rows = samples(3, count=50)
    rows = [replace(row, features={**row.features, "beam_shade_factor": 1 if row.start < EPOCH + timedelta(days=15) else 0.5},
                    observed_at=EPOCH + timedelta(days=49, hours=23) if row.start == rows[0].start else row.observed_at)
            for row in rows]
    learner, report = fit(rows, count=50)
    assert learner.status["wr"]["rejected_rows"] == 15 * 12
    assert report["calibration_target_hours"] == 0
    assert learner.predict("wr", rows[-1].features, 1000, CAP).status == "residual_no_uncertainty"


@pytest.mark.parametrize("delayed", [False, True])
def test_original_export_rebuilds_the_same_training_only_model_and_calibration(delayed, tmp_path):
    from custom_components.adaptive_solar.archive_export import json_value, replay_events, software_provenance
    from custom_components.adaptive_solar.core.archive import ArchiveJournal
    from custom_components.adaptive_solar.core.engine import ForecastEngine
    from custom_components.adaptive_solar.core.models import InverterConfig, SiteConfig, StringConfig
    from custom_components.adaptive_solar.core.replay import replay_forecast, reconstruct_state, _inputs
    from custom_components.adaptive_solar.weather import parse_forecast
    from tests.test_weather import payload as weather_payload

    rows = samples(3.5, delayed=delayed)
    cutoff = EPOCH + timedelta(days=28)
    issued = cutoff + timedelta(hours=8)
    config = SiteConfig(52, 13, "UTC", (StringConfig("s", "wr", 2, 30, 180),), (InverterConfig("wr", 2),))
    learner, report = fit(rows)
    raw = weather_payload(start=issued + timedelta(hours=2), count=3)
    weather = parse_forecast(raw, "best_match", issued, config)
    result = ForecastEngine(config).forecast((weather,), issued, learner=learner)
    learned = [point for point in result.points if point.features["lead_hours"] == 3.5]
    assert len(learned) == 1 and learned[0].power_w != learned[0].baseline_w
    assert (learned[0].lower_w is None) is delayed
    assert (report["calibration_radius_w"] is None) is delayed
    journal = ArchiveJournal(tmp_path / "journal")
    original = journal.append("weather_response", {"model": "best_match", "status": "available", "raw_response": raw}, issued)
    payload = {"site": config.to_dict(), "weather": json_value((weather,)), "observations": [],
               "issued_at": issued.isoformat(), "result": json_value(result), "software": software_provenance(),
               "weather_receipt_ids": {"best_match": original["event_id"]}}
    state = {"fit_as_of": cutoff.isoformat(), "fit_samples": json_value(rows), "learner_available": True,
             "shading": {"schema": 3, "inverters": {}, "released": {}}, "history_revision": 1}
    for kind, value, received, event_id in replay_events(payload, state, issued + timedelta(seconds=1)):
        journal.append(kind, json.loads(value), received, event_id)
    events = journal.page(limit=100)["events"]
    frozen = reconstruct_state(events[-1], events)
    assert frozen == state
    rebuilt = _inputs(payload, frozen).learner
    assert rebuilt.status == learner.status
    assert rebuilt.predict("wr", rows[-1].features, 1000, CAP) == learner.predict("wr", rows[-1].features, 1000, CAP)
    replay = replay_forecast(events[-1], events)
    assert replay["baseline"]["accepted"] and replay["baseline"]["max_error_w"] == 0
