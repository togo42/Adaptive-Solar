"""R5: duration-scaled endpoint budgets without fabricated measured support."""
from copy import deepcopy
from dataclasses import replace
from datetime import UTC, datetime, timedelta

from freezegun import freeze_time
import pytest

from custom_components.adaptive_solar.coordinator import join_training
from custom_components.adaptive_solar.core.learning import ResidualLearner, _aligned_duration, _weights
from tests.storage_helpers import seed_store
from tests.test_learning import synthetic_days
from tests.test_measurement_gap_tolerance import binding, native
from tests.test_measurement_lineage import forecast_cells
from tests.test_meter_quality import coordinator


START = datetime(2026, 6, 1, 10, 7, tzinfo=UTC)


def inputs(*, seconds=4200, gaps=(.9,) * 6, start=START):
    """Early gaps precede the first >=1h endpoint; no delta is split."""
    ends = [100 * (index + 1) for index in range(len(gaps) + 1)]
    while ends[-1] < 3200:
        ends.append(min(3200, ends[-1] + 800))
    ends.extend((3500, seconds))
    rows, previous = [], 0
    for index, end in enumerate(ends):
        gap = gaps[index - 1] if 0 < index <= len(gaps) else 0
        rows.append({**native(start + timedelta(seconds=previous + gap), start + timedelta(seconds=end), phase="a" * 32),
                     "source_binding": binding()})
        previous = end
    cells = forecast_cells(start.replace(minute=0), count=2)
    for cell in cells:
        cell["features"] = {**{key: value for key, value in synthetic_days(count=1)[0].features.items()
                              if key != "output_cap_w"}, **cell["features"]}
    return cells, rows


def endpoints(cells, rows, **kwargs):
    return [sample for sample in join_training(cells, rows, **kwargs)
            if sample.features.get("measurement_endpoint_window")]


@pytest.mark.parametrize("gaps", [(.9,) * 6, (1,) * 5 + (.8,)])
def test_4200_second_window_accepts_more_than_five_seconds_only_at_final_budget(gaps):
    cells, rows = inputs(gaps=gaps)
    before = deepcopy((cells, rows))
    sample, = endpoints(cells, rows)
    support = tuple((datetime.fromisoformat(row["start"]), datetime.fromisoformat(row["end"])) for row in rows)
    measured_seconds = sum((end - start).total_seconds() for start, end in support)
    assert sample.start == START and sample.end == START + timedelta(seconds=4200)
    assert sample.measurement_support == support
    assert sample.features["target_duration_seconds"] == 4200
    assert 5 < sample.features["measurement_gap_seconds"] <= 5.8
    assert sample.features["measurement_gap_seconds"] == pytest.approx(sum(gaps))
    assert sample.features["measurement_coverage_fraction"] == pytest.approx(measured_seconds / 4200)
    assert sum(_weights([sample, sample])) == pytest.approx(measured_seconds)
    assert sample.actual_w * measured_seconds / 3600000 == pytest.approx(sum(row["energy_kwh"] for row in rows))
    expected_baseline = sum((min(end, datetime.fromisoformat(cell["end"]))
                             - max(start, datetime.fromisoformat(cell["start"]))).total_seconds() * cell["baseline_w"]
                            for start, end in support for cell in cells
                            if start < datetime.fromisoformat(cell["end"]) and end > datetime.fromisoformat(cell["start"]))
    assert sample.baseline_w == pytest.approx(expected_baseline / measured_seconds)
    assert _aligned_duration(sample)
    assert (cells, rows) == before


@pytest.mark.parametrize("seconds,gaps,accepted", [
    (4200, (1,) * 5 + (.84,), False),  # 5.84 > 5 * 4200 / 3600, but <6.25.
    (4500, (1,) * 6 + (.25,), True),
    (4500.000001, (), False),
    (3600, (1,) * 5, True),
    (3600, (1,) * 5 + (.000001,), False),
    (3599, (), False),
    (4200, (1,) * 7, False),
])
def test_final_duration_budget_single_gap_and_75_minute_limits(seconds, gaps, accepted):
    cells, rows = inputs(seconds=seconds, gaps=gaps)
    result = endpoints(cells, rows)
    assert bool(result) is accepted
    if accepted:
        assert result[0].start == START
        assert result[0].end == START + timedelta(seconds=seconds)
        assert result[0].features["measurement_gap_seconds"] == sum(gaps)


@pytest.mark.parametrize("gaps,last_gap", [((1,) * 6, .250001), ((), 1.000001)])
def test_hard_budget_or_single_gap_excess_at_last_piece_cannot_form_a_window(gaps, last_gap):
    cells, rows = inputs(seconds=4500, gaps=gaps)
    rows[-1]["start"] = (datetime.fromisoformat(rows[-1]["start"]) + timedelta(seconds=last_gap)).isoformat()
    rows[-1]["energy_kwh"] -= 1000 * last_gap / 3600000
    assert endpoints(cells, rows) == []


@pytest.mark.parametrize("change", ["lineage", "boundary", "generation", "energy_source", "producer", "legacy", "conflict"])
def test_scaled_budget_never_rejoins_a_different_or_invalid_measurement_phase(change):
    cells, rows = inputs()
    if change == "lineage":
        rows[-3]["continuity_id"] = "new-phase"
    elif change == "boundary":
        rows[-3]["boundary_reason"] = "counter_reset"
    elif change in ("generation", "energy_source", "producer"):
        key = {"generation": "generation", "energy_source": "energy_entity_id", "producer": "producer_sha256"}[change]
        rows[-3]["source_binding"][key] = "different"
    elif change == "legacy":
        rows[-3].pop("measurement_contract")
    else:
        rows.append({**rows[-3], "energy_kwh": rows[-3]["energy_kwh"] + .01})
    assert endpoints(cells, rows) == []


def test_late_final_report_keeps_real_availability_and_future_conflicts_stay_future():
    cells, rows = inputs()
    receipt = START + timedelta(hours=2)
    rows[-1]["observed_at"] = receipt.isoformat()
    assert endpoints(cells, rows, as_of=receipt - timedelta(microseconds=1)) == []
    sample, = endpoints(cells, rows, as_of=receipt)
    assert sample.observed_at == receipt
    contradiction = {**rows[-3], "energy_kwh": .9, "observed_at": (receipt + timedelta(seconds=1)).isoformat()}
    assert endpoints(cells, [*rows, contradiction], as_of=receipt) == [sample]
    assert endpoints(cells, [*rows, contradiction], as_of=receipt + timedelta(seconds=1)) == []


@pytest.mark.parametrize("change", ["issue", "regime", "shade", "forecast_gap", "partial"])
def test_longer_endpoint_does_not_blend_incompatible_original_forecasts(change):
    cells, rows = inputs()
    if change == "issue":
        cells[-1]["issued_at"] = (START - timedelta(hours=3)).isoformat()
    elif change == "regime":
        cells[-1]["features"].update(ghi_regime=1, ghi_nowcast_gain=1, ghi_observation_age_seconds=1)
    elif change == "shade":
        cells[-1]["features"]["beam_shade_factor"] = .5
    elif change == "forecast_gap":
        cells[-1]["start"] = (datetime.fromisoformat(cells[-1]["start"]) + timedelta(seconds=1)).isoformat()
    else:
        cells[-1]["features"]["source_partial_at_issue"] = 1
    assert endpoints(cells, rows) == []


@pytest.mark.parametrize("failure", ["forecast", "budget"])
def test_failed_first_temporal_window_is_consumed_not_shifted_toward_a_better_sample(failure):
    cells, rows = inputs(gaps=(1,) * 5 + ((.84,) if failure == "budget" else (.4,)))
    if failure == "forecast":
        # Invalid first original cell, otherwise valid final source: a sliding
        # suffix would hide this failure and produce a different first window.
        cells[0]["features"]["source_partial_at_issue"] = 1
    for a, b in ((4200, 5100), (5100, 6000), (6000, 6900), (6900, 7800)):
        rows.append({**native(START + timedelta(seconds=a), START + timedelta(seconds=b)), "source_binding": binding()})
    extra = forecast_cells(START.replace(minute=0), count=3)[-1]
    extra["issued_at"] = cells[0]["issued_at"]
    extra["features"] = {**cells[-1]["features"], **extra["features"]}
    result = endpoints([*cells, extra], rows)
    assert [(sample.start, sample.end) for sample in result] == [
        (START + timedelta(seconds=4200), START + timedelta(seconds=7800))]


@pytest.mark.parametrize("stamp", ["2026-03-29T01:07:00+01:00", "2026-10-25T02:07:00+02:00", "2026-10-25T02:07:00+01:00"])
def test_long_gapped_endpoint_uses_utc_elapsed_time_at_both_dst_changes(stamp):
    start = datetime.fromisoformat(stamp).astimezone(UTC)
    cells, rows = inputs(start=start)
    sample, = endpoints(cells, rows)
    assert sample.start == start and sample.end == start + timedelta(seconds=4200)
    assert sample.features["measurement_gap_seconds"] == pytest.approx(5.4)


@pytest.mark.parametrize("cap", [3500, 5000])
def test_endpoint_learner_retains_configured_output_cap_and_real_support(cap):
    cells, rows = inputs()
    sample, = endpoints(cells, rows, output_caps={"i": cap})
    assert sample.features["output_cap_w"] == cap
    fit_time = sample.end + timedelta(days=1)
    report = ResidualLearner(output_caps={"i": cap}).fit([sample], fit_time).status["i"]
    assert report["issues"] == 1 and report["rejected_rows"] == 0
    excessive = replace(sample, actual_w=cap * 1.1 + 1)
    blocked = ResidualLearner(output_caps={"i": cap}).fit([excessive], fit_time).status["i"]
    assert blocked["issues"] == 0 and blocked["rejected_rows"] == 1


async def test_native_store_restore_preserves_gapped_endpoint_and_never_restores_tracker_anchors(hass):
    cells, rows = inputs()
    instance, restored = coordinator(hass), coordinator(hass)
    try:
        for row in rows:
            instance._append_interval(row)
        instance.archive = cells
        expected, = endpoints(instance.archive, instance.intervals)
        with freeze_time(START + timedelta(hours=3), real_asyncio=True):
            seed_store(restored._store, instance._stored())
            await restored.async_restore()
        assert endpoints(restored.archive, restored.intervals) == [expected]
        assert sum(row["energy_kwh"] for row in restored.intervals) == pytest.approx(sum(row["energy_kwh"] for row in rows))
        assert not restored.tracker.anchors and not restored.tracker.lineage
        with freeze_time(START + timedelta(hours=3), real_asyncio=True):
            await restored._async_update_data()
        assert restored.learner_status["i"]["issues"] == 1
        assert restored.learner_status["i"]["rejected_rows"] == 0
        assert restored.resource_diagnostics["accepted_unique_measured_hours"]["i"] == pytest.approx((4200 - 5.4) / 3600)
    finally:
        await restored.async_close()
        await instance.async_close()
