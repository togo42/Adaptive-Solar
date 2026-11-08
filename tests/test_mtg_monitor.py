"""Compact shade monitoring compares whole common support and retains losses."""
from copy import deepcopy
from datetime import timedelta
import json

import pytest

from custom_components.adaptive_solar.const import MEASUREMENT_CONTRACT
from custom_components.adaptive_solar.core.archive import ArchiveJournal, ArchiveStore
from custom_components.adaptive_solar.core.replay import timestamp
from scripts.monitor_mtg_shade import ARMS, main, monitor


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
    assert report["support_groups"]["partial"]["comparisons"]["output_raw"] == {"wins": 0, "losses": 0, "ties": 1}
    assert report["support_groups"]["primary"]["paired_tasks"] == 1
    assert report["support_groups"]["complete"]["paired_tasks"] == 0
    assert (plan, events, measured) == before


def test_loss_is_reported_and_native_crossing_delta_is_not_split():
    plan, events, measured = inputs()
    events[0]["payload"]["mtg_shade"]["arms"]["output_mtg"]["points"][0]["power_w"] = 500
    row = monitor(plan, events, measured)
    assert row["support_groups"]["partial"]["comparisons"]["output_raw"]["losses"] == 1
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


@pytest.mark.parametrize("coalesced", [False, True])
def test_future_native_receipt_is_not_scored_even_in_an_earlier_capture(coalesced):
    plan, events, measured = inputs()
    part = measured["intervals"][0]
    part["observed_at"] = "2026-11-08T12:00:01+00:00"
    if coalesced:
        part["measurement_parts"] = [[part[key] for key in ("start", "end", "observed_at", "energy_kwh")]]
    row = monitor(plan, events, measured)["rows"][0]
    assert "observation_not_yet_available" in row["measurement_reasons"]
    assert row["measured_seconds"] == 29 * 60
    assert row["actual_kwh"] == pytest.approx(29 / 60)
    assert not row["primary_support_eligible"]


@pytest.mark.parametrize("gap,eligible", [(288, True), (289, False)])
def test_restday_primary_support_respects_absolute_single_gap_budget(gap, eligible):
    plan, events, measured = inputs()
    start = timestamp(plan["tasks"][0]["start"])
    end = start + timedelta(hours=3)
    plan["tasks"][0]["end"] = end.isoformat()
    for arm in events[0]["payload"]["mtg_shade"]["arms"].values():
        arm["points"][0]["end"] = end.isoformat()
    prototype = measured["intervals"][0]
    measured["intervals"] = []
    for a, stop, phase in ((start, start + timedelta(hours=1), "before"),
                           (start + timedelta(hours=1, seconds=gap), end, "after")):
        while a < stop:
            b = min(a + timedelta(minutes=1), stop)
            measured["intervals"].append({**prototype, "start": a.isoformat(), "end": b.isoformat(),
                "observed_at": b.isoformat(), "energy_kwh": (b - a).total_seconds() / 3600,
                "continuity_id": phase})
            a = b
    row = monitor(plan, events, measured)["rows"][0]
    assert row["primary_support_eligible"] is eligible
    assert row["missing_seconds"] >= gap
    if eligible:
        assert row["measured_seconds"] == 10800 - gap
        assert row["actual_kwh"] == pytest.approx((10800 - gap) / 3600)


def test_complete_primary_partial_counters_keep_symmetric_losses_and_gains_separate():
    plan, events, measured = inputs()
    # Three distinct target windows: complete win, eligible partial loss and
    # low-coverage partial win. Missing energy is not invented in any group.
    start = timestamp(plan["tasks"][0]["start"])
    end = start + timedelta(hours=3)
    plan["as_of"] = measured["captured_at"] = end.isoformat()
    task = plan["tasks"][0]
    plan["tasks"] = [{**task, "start": (start + timedelta(hours=i)).isoformat(),
                      "end": (start + timedelta(hours=i + 1)).isoformat()} for i in range(3)]
    prototype = measured["intervals"][0]
    measured["intervals"] = []
    for i, minutes in enumerate((60, 59, 30)):
        a = start + timedelta(hours=i)
        b = a + timedelta(minutes=minutes)
        measured["intervals"].append({**prototype, "start": a.isoformat(), "end": b.isoformat(),
                                       "observed_at": b.isoformat(), "energy_kwh": minutes / 60})
    for name, arm in events[0]["payload"]["mtg_shade"]["arms"].items():
        powers = (1000, 500, 1000) if name == "output_mtg" else (500, 1000, 500)
        arm["points"] = [{"start": task["start"], "end": task["end"], "power_w": power}
                         for task, power in zip(plan["tasks"], powers)]
    report = monitor(plan, events, measured)
    assert report["paired_tasks"] == 3
    assert "comparisons" not in report  # No mixed-support headline win count.
    expected = {"complete": (1, 1, 0), "primary": (2, 1, 1), "partial": (2, 1, 1)}
    for group, (paired, wins, losses) in expected.items():
        summary = report["support_groups"][group]
        assert summary["paired_tasks"] == paired
        for reference in ("no_profile", "output_raw"):
            assert summary["comparisons"][reference] == {"wins": wins, "losses": losses, "ties": 0}
    partial = report["support_groups"]["partial"]
    assert partial["scores"]["output_mtg"]["task_energy_mae_kwh"] == pytest.approx(59 / 240)
    assert partial["scores"]["output_raw"]["task_energy_mae_kwh"] == pytest.approx(.125)
    assert report["statistical_acceptance"] == "not_evaluated"


@pytest.mark.parametrize("minutes,eligible", [(29, False), (30, True)])
def test_primary_support_requires_minimum_original_target_duration(minutes, eligible):
    plan, events, measured = inputs()
    end = timestamp(plan["tasks"][0]["start"]) + timedelta(minutes=minutes)
    plan["tasks"][0]["end"] = end.isoformat()
    part = measured["intervals"][0]
    measured["intervals"] = [{**part, "end": end.isoformat(), "observed_at": end.isoformat(),
                              "energy_kwh": minutes / 60}]
    result = monitor(plan, events, measured)
    assert result["rows"][0]["status"] == "complete"
    assert result["rows"][0]["primary_support_eligible"] is eligible


def test_cli_reads_real_hash_originals_and_publishes_separate_partial_scores(tmp_path, monkeypatch):
    plan, events, measured = inputs()
    journal = ArchiveJournal(tmp_path / "journal")
    journal.append("forecast_issued", events[0]["payload"], timestamp(events[0]["received_at"]), "original")
    store = ArchiveStore(tmp_path / "archive")
    store.ingest_page("test", journal.page())
    originals = tmp_path / "archive/originals"
    before = {path: path.read_bytes() for path in originals.rglob("*.gz")}
    monkeypatch.setattr(ArchiveStore, "__init__", lambda *_: pytest.fail("Monitor must not open a writable archive"))
    plan_path, measured_path, output = (tmp_path / name for name in ("plan.json", "measurements.json", "report.json"))
    plan_path.write_text(json.dumps(plan))
    measured_path.write_text(json.dumps(measured))
    assert main([str(plan_path), "--forecast-originals", str(originals), "--source", "test",
                 "--measurements", str(measured_path), "--output", str(output)]) == 0
    result = json.loads(output.read_text())
    assert result["support_groups"]["complete"]["paired_tasks"] == 0
    assert result["support_groups"]["partial"]["paired_tasks"] == 1
    assert result["rows"][0]["actual_kwh"] == pytest.approx(59 / 60)
    assert before == {path: path.read_bytes() for path in originals.rglob("*.gz")}
