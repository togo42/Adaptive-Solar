"""Gap support survives native history packing, UTC/DST and quality boundaries."""
from copy import deepcopy
from datetime import UTC, datetime, timedelta
import json
from zoneinfo import ZoneInfo

from freezegun import freeze_time
import pytest

from custom_components.adaptive_solar.coordinator import join_training
from custom_components.adaptive_solar.core.learning import ResidualLearner, _aligned_duration, _target_hours, _weights
from tests.storage_helpers import seed_store
from tests.test_actual_quality import quality_case, rehash, run_case
from tests.test_measurement_gap_tolerance import START, forecast, interrupted_counter, rich_forecast
from tests.test_meter_quality import coordinator


@pytest.mark.parametrize("kind", ["unavailable", "reset", "curtailment", "source_change"])
async def test_native_coalescing_and_restore_keep_partial_original_support(hass, kind):
    instance, restored = coordinator(hass), coordinator(hass)
    rows = interrupted_counter(START, kind)
    instance.archive = [forecast()]
    for row in rows:
        instance._append_interval(row)
    before = json.loads(json.dumps(instance.intervals))
    expected, = join_training(instance.archive, instance.intervals)
    assert expected.features["measurement_coverage_fraction"] < 1
    with freeze_time(START + timedelta(hours=3)):
        seed_store(restored._store, instance._stored())
        await restored.async_restore()
    assert restored.intervals == before
    assert join_training(restored.archive, restored.intervals) == [expected]
    assert restored.tracker.anchors == {} and restored.tracker.pending == {}
    assert sum(row["energy_kwh"] for row in restored.intervals) == pytest.approx(sum(row["energy_kwh"] for row in rows))
    await instance.async_close()
    await restored.async_close()


@pytest.mark.parametrize("date,hours", [("2026-03-29", 23), ("2026-10-25", 25)])
def test_both_dst_days_keep_real_unique_seconds_and_all_other_hours(date, hours):
    local = datetime.fromisoformat(date).replace(tzinfo=ZoneInfo("Europe/Berlin"))
    start = local.astimezone(UTC)
    end = (local + timedelta(days=1)).astimezone(UTC)
    assert (end - start).total_seconds() == hours * 3600
    targets, rows = [], []
    for hour in range(hours):
        cursor = start + timedelta(hours=hour)
        targets.append(rich_forecast(cursor))
        # One real two-minute outage in the transition hour only.
        rows.extend(interrupted_counter(cursor, "unavailable" if hour == 2 else "none"))
    samples = join_training(targets, rows)
    assert len(samples) == hours
    assert sum(_weights(samples)) == hours * 3600 - 120
    assert _target_hours(samples) == hours - 1
    assert all(_aligned_duration(row) for row in samples)
    report = ResidualLearner(timezone_name="Europe/Berlin").fit(samples, end + timedelta(hours=1)).status["i"]
    assert report["issues"] == hours and report["rejected_rows"] == 0
    assert report["unique_target_hours"] == hours - 1
    assert sum(sample.actual_w * sum((b - a).total_seconds() for a, b in sample.measurement_support)
               / 3_600_000 for sample in samples) == pytest.approx(hours - 120 / 3600)
    if hours == 25:
        repeated = [sample.start.astimezone(ZoneInfo("Europe/Berlin")) for sample in samples
                    if sample.start.astimezone(ZoneInfo("Europe/Berlin")).hour == 2]
        assert len(repeated) == 2 and {stamp.fold for stamp in repeated} == {0, 1}


@pytest.mark.parametrize("gap", [1, 60, 120])
def test_partial_learning_support_does_not_release_a_complete_recorder_hour(gap):
    case = quality_case()
    event = case[0][2]
    event["payload"]["start"] = (datetime.fromisoformat(event["payload"]["start"]) + timedelta(seconds=gap)).isoformat()
    rehash(event)
    original = deepcopy(case)
    report = run_case(case)
    first, second = report["hours"]
    assert first["covered_seconds"] == 3600 - gap
    assert not first["coverage_complete"] and not first["qualified"]
    assert "incomplete_interval_coverage" in first["reasons"]
    assert second["qualified"]
    assert all(mask["start"] != first["start"] for mask in report["quality"]["intervals"])
    assert report["energy_source"] == "unchanged_recorder_hourly_change"
    assert case == original
