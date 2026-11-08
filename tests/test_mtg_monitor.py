"""Compact shade monitoring compares whole common support and retains losses."""
from copy import deepcopy

import pytest

from custom_components.adaptive_solar.const import MEASUREMENT_CONTRACT
from scripts.monitor_mtg_shade import ARMS, monitor


def inputs():
    plan = {"schema": "mtg-shade-monitor-plan-v1", "as_of": "2026-11-08T12:00:00+00:00", "tasks": [
        {"cutoff": "2026-11-08T09:00:00+00:00", "start": "2026-11-08T09:00:00+00:00",
         "end": "2026-11-08T10:00:00+00:00", "inverter_id": "dc"}]}
    points = [{"start": "2026-11-08T09:00:00+00:00", "end": "2026-11-08T10:00:00+00:00", "power_w": 1000}]
    event = {"received_at": "2026-11-08T08:59:00+00:00", "sequence": 1, "event_id": "original",
        "payload": {"issued_at": "2026-11-08T08:58:59+00:00", "site": {"inverters": [{"id": "dc"}]},
            "mtg_shade": {"inverter_id": "dc", "arms": {
                name: {"points": deepcopy(points), "windows": {"total": 0}, "decision": {"accepted": False}}
                for name in ARMS}}}}
    intervals = [{"start": "2026-11-08T09:00:00+00:00", "end": "2026-11-08T09:30:00+00:00",
                  "energy_kwh": .5, "observed_at": "2026-11-08T09:30:00+00:00", "inverter_id": "dc",
                  "measurement_contract": MEASUREMENT_CONTRACT, "continuity_id": "before"},
                 {"start": "2026-11-08T09:31:00+00:00", "end": "2026-11-08T10:00:00+00:00",
                  "energy_kwh": 29 / 60, "observed_at": "2026-11-08T10:00:00+00:00", "inverter_id": "dc",
                  "measurement_contract": MEASUREMENT_CONTRACT, "continuity_id": "after", "boundary_reason": "recovery"}]
    return plan, [event], {"captured_at": plan["as_of"], "intervals": intervals}


def test_partial_support_retains_native_energy_duration_and_freezes_tables():
    plan, events, measured = inputs()
    before = deepcopy((plan, events, measured))
    report = monitor(plan, events, measured)
    row = report["rows"][0]
    assert row["status"] == "partial_support"
    assert row["primary_support_eligible"]
    assert row["measured_seconds"] == 3540
    assert row["missing_seconds"] == 60
    assert row["coverage"] == pytest.approx(59 / 60)
    assert row["actual_kwh"] == pytest.approx(59 / 60)
    assert row["arms"]["output_mtg"]["power_mae_w"] == pytest.approx(0)
    assert report["comparisons"]["output_raw"] == {"wins": 0, "losses": 0, "ties": 1}
    assert (plan, events, measured) == before


def test_loss_is_reported_and_native_crossing_delta_is_not_split():
    plan, events, measured = inputs()
    events[0]["payload"]["mtg_shade"]["arms"]["output_mtg"]["points"][0]["power_w"] = 500
    row = monitor(plan, events, measured)
    assert row["comparisons"]["output_raw"]["losses"] == 1
    measured["intervals"][0]["start"] = "2026-11-08T08:59:00+00:00"
    row = monitor(plan, events, measured)["rows"][0]
    assert not row["primary_support_eligible"]
    assert row["actual_kwh"] == pytest.approx(29 / 60)
    assert row["measured_seconds"] == 29 * 60


def test_latest_forecast_without_mtg_does_not_rescue_old_success():
    plan, events, measured = inputs()
    newer = deepcopy(events[0])
    newer.update(received_at="2026-11-08T09:00:00+00:00", sequence=2)
    newer["payload"].pop("mtg_shade")
    report = monitor(plan, [*events, newer], measured)
    assert report["paired_tasks"] == 0
    assert report["rows"][0]["status"] == "latest_forecast_has_no_mtg_arms"


def test_future_measurement_capture_cannot_backdate_availability():
    plan, events, measured = inputs()
    measured["captured_at"] = "2026-11-08T12:00:01+00:00"
    with pytest.raises(ValueError, match="captured after"):
        monitor(plan, events, measured)


def test_future_origins_remain_in_planned_denominator_without_scoring():
    plan, events, measured = inputs()
    plan["tasks"][0].update(cutoff="2026-11-09T09:00:00+00:00", start="2026-11-09T09:00:00+00:00",
                             end="2026-11-09T10:00:00+00:00")
    result = monitor(plan, events, measured)
    assert result["planned_tasks"] == 1
    assert result["paired_tasks"] == 0
    assert result["rows"][0]["status"] == "origin_not_reached"
