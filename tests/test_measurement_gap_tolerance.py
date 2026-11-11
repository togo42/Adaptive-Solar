"""Partial native target support never invents a counter delta across a hole."""
from copy import deepcopy
from dataclasses import replace
from datetime import UTC, datetime, timedelta

import pytest

from custom_components.adaptive_solar.const import MEASUREMENT_CONTRACT
from custom_components.adaptive_solar.coordinator import EnergyIntervalTracker, join_training
from custom_components.adaptive_solar.core.learning import ResidualLearner, _aligned_duration, _target_hours, _weights
from custom_components.adaptive_solar.core.measurement import MeasuredBlock, MeasurementIndex, blocks, can_follow


START = datetime(2026, 6, 1, 10, tzinfo=UTC)


def native(start, end, *, power=1000, phase="phase-a", boundary=None):
    return {"inverter_id": "i", "start": start.isoformat(), "end": end.isoformat(),
            "observed_at": end.isoformat(), "energy_kwh": power * (end - start).total_seconds() / 3_600_000,
            "measurement_contract": MEASUREMENT_CONTRACT, "continuity_id": phase,
            "boundary_reason": boundary}


def forecast(start=START, *, seconds=3600):
    return {"inverter_id": "i", "issued_at": (start - timedelta(hours=1)).isoformat(),
            "start": start.isoformat(), "end": (start + timedelta(seconds=seconds)).isoformat(),
            "baseline_w": 2000, "features": {"baseline_w": 2000, "lead_hours": 1.5}}


def index(rows, *, as_of=None):
    return MeasurementIndex([(datetime.fromisoformat(row["start"]), datetime.fromisoformat(row["end"]), row)
                             for row in rows], as_of)


@pytest.mark.parametrize("gap", [0.01, 1, 60, 120, 288])
def test_short_gap_keeps_both_native_sides_without_inventing_energy_or_time(gap):
    middle, end = START + timedelta(minutes=30), START + timedelta(hours=1)
    rows = [native(START, middle, power=600),
            native(middle + timedelta(seconds=gap), end, power=1500, phase="phase-b",
                   boundary="invalid_or_unavailable_counter")]
    before = deepcopy(rows)
    sample, = join_training([forecast()], rows)
    duration = 3600 - gap
    assert sample.start == START and sample.end == end
    assert sample.measurement_support == ((START, middle), (middle + timedelta(seconds=gap), end))
    assert sample.features["measurement_coverage_fraction"] == pytest.approx(duration / 3600)
    assert sample.features["measurement_gap_seconds"] == pytest.approx(gap)
    assert sample.actual_w * duration / 3_600_000 == pytest.approx(sum(row["energy_kwh"] for row in rows))
    assert sum(_weights([sample] * 3)) == pytest.approx(duration)
    assert _target_hours([sample] * 3) == 0
    assert _aligned_duration(sample)
    assert rows == before


@pytest.mark.parametrize("seconds,gap,edge,accepted", [(3600, 288, 0, True), (3600, 288.001, 0, False),
                                                       (1800, 144, 0, True), (1800, 144.001, 0, False),
                                                       (3600, 60, 180, True), (3600, 60, 180.001, False)])
def test_coverage_and_edge_limits_apply_together_to_partial_support(seconds, gap, edge, accepted):
    middle, end = START + timedelta(seconds=seconds / 2), START + timedelta(seconds=seconds)
    rows = [native(START + timedelta(seconds=edge), middle),
            native(middle + timedelta(seconds=gap), end)]
    samples = join_training([forecast(seconds=seconds)], rows)
    assert bool(samples) is accepted
    if accepted:
        assert _aligned_duration(samples[0])


def test_many_short_holes_count_real_total_missing_time_instead_of_timestamp_budget():
    rows = [native(START + timedelta(seconds=60 * minute), START + timedelta(seconds=60 * minute + 59))
            for minute in range(60)]
    sample, = join_training([forecast()], rows)
    assert sample.features["measurement_gap_seconds"] == 59
    assert sample.features["measurement_edge_seconds"] == 1
    assert sample.features["measurement_coverage_fraction"] == pytest.approx(3540 / 3600)
    assert sum(_weights([sample])) == 3540
    assert sample.actual_w == pytest.approx(1000)


def interrupted_counter(start, kind):
    tracker, rows = EnergyIntervalTracker(), []
    for minute in range(61):
        stamp, value, safe = start + timedelta(minutes=minute), 10 + minute / 60, True
        if minute == 30:
            if kind == "source_change":
                tracker.invalidate("i", "energy_unit_changed")
            elif kind == "unavailable":
                value = None
            elif kind == "curtailment":
                safe = False
        if kind == "reset" and minute >= 30:
            value = (minute - 30) / 60
        row = tracker.record("i", stamp, value, safe, 5000)
        if row is not None:
            rows.append(row)
    return rows


@pytest.mark.parametrize("kind,missing", [("unavailable", 120), ("reset", 60),
                                           ("curtailment", 120), ("source_change", 60)])
def test_recovery_keeps_valid_whole_deltas_on_both_sides_not_the_interruption(kind, missing):
    rows = interrupted_counter(START, kind)
    before = deepcopy(rows)
    sample, = join_training([forecast()], rows)
    duration = 3600 - missing
    assert len({row["continuity_id"] for row in rows}) == 2
    assert sample.measurement_support == tuple((datetime.fromisoformat(row["start"]), datetime.fromisoformat(row["end"]))
                                                for row in rows)
    gaps = [(right[0] - left[1]).total_seconds()
            for left, right in zip(sample.measurement_support, sample.measurement_support[1:])]
    assert [gap for gap in gaps if gap] == [missing]
    candidates, _ = blocks(index(rows), START, START + timedelta(hours=1))
    assert max(candidates, key=lambda block: block.duration).lineage is None
    assert sample.features["measurement_gap_seconds"] == missing
    assert sum(_weights([sample])) == duration
    assert sample.actual_w == pytest.approx(1000)
    assert sample.actual_w * duration / 3_600_000 == pytest.approx(sum(row["energy_kwh"] for row in rows))
    assert rows == before


def rich_forecast(start=START):
    from tests.test_learning import synthetic_days

    row = forecast(start)
    row["features"] = {**synthetic_days(count=1)[0].features, **row["features"], "output_cap_w": 5000}
    return row


@pytest.mark.parametrize("kind", ["unavailable", "reset", "curtailment", "source_change"])
def test_join_to_fit_uses_only_valid_deltas_after_each_real_interruption(kind):
    rows = interrupted_counter(START, kind)
    sample, = join_training([rich_forecast()], rows, output_caps={"i": 5000})
    assert _aligned_duration(sample)
    learner = ResidualLearner(output_caps={"i": 5000}).fit([sample], START + timedelta(hours=2))
    report = learner.status["i"]
    assert report["issues"] == 1 and report["rejected_rows"] == 0
    assert report["unique_target_hours"] == 0
    assert report["state"] == "insufficient_history"
    # A genuinely curtailed label still fails independently of gap tolerance.
    blocked = ResidualLearner(output_caps={"i": 5000}).fit([replace(sample, curtailed=True)],
                                                         START + timedelta(hours=2))
    assert blocked.status["i"]["issues"] == 0
    assert blocked.status["i"]["rejected_rows"] == 1


@pytest.mark.parametrize("gap,accepted", [(288, True), (288.001, False)])
def test_long_original_targets_do_not_expand_the_maximum_single_internal_gap(gap, accepted):
    middle, end = START + timedelta(minutes=90), START + timedelta(hours=3)
    rows = [native(START, middle), native(middle + timedelta(seconds=gap), end)]
    samples = join_training([forecast(seconds=10800)], rows)
    assert bool(samples) is accepted
    # Test the learner's independent gate even when bypassing the Join.
    candidate, = join_training([forecast(seconds=10800)],
                              [rows[0], native(middle + timedelta(seconds=288), end)])
    support = ((START, middle), (middle + timedelta(seconds=gap), end))
    forged = replace(candidate, measurement_support=support,
                     features={**candidate.features, "measurement_gap_seconds": gap,
                               "measurement_coverage_fraction": (10800 - gap) / 10800})
    assert _aligned_duration(forged) is accepted


@pytest.mark.parametrize("gap,edge,accepted", [(288, 0, True), (288.001, 0, False),
                                             (120, 168, True), (120, 168.001, False),
                                             (60, 180, True), (60, 180.001, False)])
def test_fit_rechecks_coverage_and_edges_without_trusting_a_previous_join(gap, edge, accepted):
    middle, end = START + timedelta(minutes=30), START + timedelta(hours=1)
    sample, = join_training([rich_forecast()], [native(START, middle), native(middle + timedelta(seconds=60), end)])
    duration = 3600 - edge - gap
    altered = replace(sample, start=START + timedelta(seconds=edge),
                      measurement_support=((START + timedelta(seconds=edge), middle),
                                           (middle + timedelta(seconds=gap), end)),
                      features={**sample.features, "measurement_gap_seconds": gap,
                                "measurement_edge_seconds": edge, "measurement_edge_fraction": edge / 3600,
                                "measurement_coverage_fraction": duration / 3600})
    assert _aligned_duration(altered) is accepted
    report = ResidualLearner().fit([altered], end + timedelta(hours=1)).status["i"]
    assert report["issues"] == int(accepted)
    assert report["rejected_rows"] == int(not accepted)


def test_join_to_fit_can_activate_with_real_partial_support_without_fabricated_hours():
    from tests.test_learning import EPOCH, synthetic_days

    targets, measurements = [], []
    original = synthetic_days()
    for number, row in enumerate(original):
        targets.append({"inverter_id": "i", "issued_at": row.issued_at.isoformat(),
                        "start": row.start.isoformat(), "end": row.end.isoformat(),
                        "baseline_w": row.baseline_w, "features": dict(row.features)})
        middle = row.start + timedelta(minutes=30)
        measurements.extend([native(row.start, middle, power=row.actual_w, phase=f"before-{number}"),
                             native(middle + timedelta(minutes=2), row.end, power=row.actual_w,
                                    phase=f"after-{number}", boundary="invalid_or_unavailable_counter")])
    samples = join_training(targets, measurements, as_of=EPOCH + timedelta(days=50))
    assert len(samples) == 600 and all(_aligned_duration(row) for row in samples)
    assert _target_hours(samples) == 580
    assert sum(_weights(samples)) == pytest.approx(580 * 3600)
    fitted = ResidualLearner(output_caps={"i": 2000}).fit(samples, EPOCH + timedelta(days=50))
    report = fitted.status["i"]
    assert report["state"] == "active"
    assert report["issues"] == 600 and report["rejected_rows"] == 0
    assert report["unique_target_hours"] == 580
    assert report["train_end"] < report["validation_start"]
    assert report["validation_end"] < report["calibration_start"]


def test_conflict_excludes_whole_affected_native_deltas_not_other_pieces_or_targets():
    end, middle = START + timedelta(hours=1), START + timedelta(minutes=30)
    rows = [native(START, middle - timedelta(minutes=1)),
            native(middle - timedelta(minutes=1), middle),
            native(middle, end)]
    conflict = {**rows[1], "energy_kwh": rows[1]["energy_kwh"] + .001}
    rows.extend([conflict, native(end, end + timedelta(hours=1))])
    samples = join_training([forecast(), forecast(end)], rows)
    assert len(samples) == 2
    partial, complete = samples
    assert partial.features["measurement_gap_seconds"] == 60
    assert partial.measurement_support == ((START, middle - timedelta(minutes=1)), (middle, end))
    assert partial.actual_w == pytest.approx(1000)
    assert complete.start == end and complete.features["measurement_coverage_fraction"] == 1


def test_crossing_delta_is_removed_whole_not_trimmed_to_its_small_conflicting_region():
    middle, end = START + timedelta(minutes=30), START + timedelta(hours=1)
    rows = [native(START, end), native(middle, middle + timedelta(seconds=1), power=1500)]
    assert join_training([forecast()], rows) == []


def test_future_contradiction_does_not_remove_earlier_available_support():
    end, middle = START + timedelta(hours=1), START + timedelta(minutes=30)
    rows = [native(START, middle), native(middle, end)]
    contradiction = {**rows[0], "energy_kwh": .6, "observed_at": (end + timedelta(hours=1)).isoformat()}
    assert len(join_training([forecast()], [*rows, contradiction], as_of=end)) == 1
    assert join_training([forecast()], [*rows, contradiction], as_of=end + timedelta(hours=1)) == []


def test_native_source_binding_contradiction_cannot_hide_as_an_exact_duplicate():
    end = START + timedelta(hours=1)
    row = native(START, end)
    conflicting = {**row, "source_binding": {"energy_entity_id": "sensor.other"}}
    assert join_training([forecast()], [row, conflicting]) == []


def test_source_binding_counterevidence_excludes_only_its_whole_delta_before_fit():
    middle, end = START + timedelta(minutes=30), START + timedelta(hours=1)
    pieces = [native(START, middle - timedelta(minutes=1)),
              native(middle - timedelta(minutes=1), middle), native(middle, end)]
    contradictory = {**pieces[1], "source_binding": {"energy_entity_id": "sensor.other"}}
    before = deepcopy(pieces)
    sample, = join_training([rich_forecast()], [*pieces, contradictory])
    assert sample.measurement_support == ((START, middle - timedelta(minutes=1)), (middle, end))
    assert sample.features["measurement_gap_seconds"] == 60
    assert sample.actual_w * 3540 / 3_600_000 == pytest.approx(pieces[0]["energy_kwh"] + pieces[2]["energy_kwh"])
    report = ResidualLearner().fit([sample], end + timedelta(hours=1)).status["i"]
    assert report["issues"] == 1 and report["rejected_rows"] == 0
    assert pieces == before


def binding():
    return {"schema": 1, "energy_entity_id": "sensor.original_energy",
            "config_sha256": "a" * 64, "producer_sha256": "b" * 64}


@pytest.mark.parametrize("difference", ["energy_entity_id", "config_sha256", "producer_sha256", "schema",
                                       "missing_producer", "extra_field", "unbound"])
@pytest.mark.parametrize("same_phase", [False, True])
@pytest.mark.parametrize("gap", [0, 60])
def test_different_declared_source_bindings_never_blend_in_a_target(difference, same_phase, gap):
    middle, end = START + timedelta(minutes=30), START + timedelta(hours=1)
    left = {**native(START, middle), "source_binding": binding()}
    right = {**native(middle + timedelta(seconds=gap), end, phase="phase-a" if same_phase else "phase-b"),
             "source_binding": binding()}
    if difference == "unbound":
        right.pop("source_binding")
    elif difference == "missing_producer":
        right["source_binding"].pop("producer_sha256")
    else:
        right["source_binding"][difference] = {
            "energy_entity_id": "sensor.different_energy", "config_sha256": "c" * 64,
            "producer_sha256": "d" * 64, "schema": 2, "extra_field": "different-declaration",
        }[difference]
    before = deepcopy([left, right])
    diagnostics = {}
    assert join_training([rich_forecast()], [left, right], diagnostics=diagnostics) == []
    assert diagnostics["i"]["rejection_reasons"]["incompatible_measurement_source_bindings"] == 1
    assert [left, right] == before


def test_minimal_declared_energy_sources_do_not_blend_as_in_independent_reviewer_case():
    middle, end = START + timedelta(minutes=30), START + timedelta(hours=1)
    rows = [{**native(START, middle, phase="before"),
             "source_binding": {"energy_entity_id": "sensor.before_source"}},
            {**native(middle + timedelta(minutes=1), end, phase="after"),
             "source_binding": {"energy_entity_id": "sensor.after_source"}}]
    assert join_training([forecast()], rows) == []


@pytest.mark.parametrize("gap", [0, 60])
def test_matching_complete_source_pins_preserve_recovery_support_and_fit(gap):
    middle, end = START + timedelta(minutes=30), START + timedelta(hours=1)
    pin = binding()
    rows = [{**native(START, middle), "source_binding": pin},
            {**native(middle + timedelta(seconds=gap), end, phase="recovered",
                      boundary="invalid_or_unavailable_counter"),
             "source_binding": dict(reversed(list(pin.items())))}]
    before = deepcopy(rows)
    sample, = join_training([rich_forecast()], rows)
    assert _aligned_duration(sample)
    assert sample.features["measurement_gap_seconds"] == gap
    report = ResidualLearner().fit([sample], end + timedelta(hours=1)).status["i"]
    assert report["issues"] == 1 and report["rejected_rows"] == 0
    assert rows == before


def test_source_switch_does_not_globally_discard_independent_valid_same_source_pieces():
    near_end, end = START + timedelta(minutes=58), START + timedelta(hours=1)
    pin_a, pin_b = binding(), {**binding(), "energy_entity_id": "sensor.different_energy"}
    rows = [{**native(START, near_end), "source_binding": pin_a},
            {**native(near_end, near_end + timedelta(minutes=1), power=4000, phase="source-b"), "source_binding": pin_b},
            {**native(near_end + timedelta(minutes=1), end, phase="source-a-recovered"), "source_binding": pin_a},
            {**native(end, end + timedelta(hours=1), phase="independent-b"), "source_binding": pin_b}]
    before = deepcopy(rows)
    partial, complete = join_training([rich_forecast(), rich_forecast(end)], rows)
    assert partial.measurement_support == ((START, near_end), (near_end + timedelta(minutes=1), end))
    assert partial.features["measurement_gap_seconds"] == 60
    assert partial.actual_w * 3540 / 3_600_000 == pytest.approx(rows[0]["energy_kwh"] + rows[2]["energy_kwh"])
    assert complete.features["measurement_coverage_fraction"] == 1
    report = ResidualLearner().fit([partial, complete], end + timedelta(hours=2)).status["i"]
    assert report["issues"] == 2 and report["rejected_rows"] == 0
    assert rows == before


def test_shifted_endpoint_window_cannot_bypass_explicit_source_pins_even_in_same_reported_phase():
    start = START + timedelta(minutes=2)
    middle, end = start + timedelta(minutes=30), start + timedelta(hours=1)
    rows = [{**native(start, middle), "source_binding": binding()},
            {**native(middle, end), "source_binding": {**binding(), "energy_entity_id": "sensor.other_energy"}}]
    assert join_training([rich_forecast(), rich_forecast(START + timedelta(hours=1))], rows) == []


@pytest.mark.parametrize("invalid", [[], True, "source", {}, {"energy_entity_id": []},
                                     {"energy_entity_id": "sensor.energy", "schema": float("nan")}])
def test_malformed_explicit_source_binding_excludes_only_its_own_original_delta(invalid):
    near_end, end = START + timedelta(minutes=58), START + timedelta(hours=1)
    rows = [native(START, near_end),
            {**native(near_end, near_end + timedelta(minutes=1)), "source_binding": invalid},
            native(near_end + timedelta(minutes=1), end, phase="recovered")]
    sample, = join_training([rich_forecast()], rows)
    assert sample.features["measurement_gap_seconds"] == 60
    assert sample.actual_w == pytest.approx(1000)


@pytest.mark.parametrize("reverse", [False, True])
def test_duplicates_and_input_order_do_not_multiply_partial_support(reverse):
    middle, end = START + timedelta(minutes=30), START + timedelta(hours=1)
    rows = [native(START, middle), native(middle + timedelta(minutes=1), end, phase="phase-b")]
    expected = join_training([forecast()], rows)
    duplicated = [rows[0], rows[1], deepcopy(rows[0]), deepcopy(rows[1])]
    assert join_training([forecast()] * 2, duplicated[::-1] if reverse else duplicated) == expected


def test_late_native_piece_adds_only_its_real_support_at_the_actual_receipt():
    last, end = START + timedelta(minutes=59), START + timedelta(hours=1)
    receipt = end + timedelta(hours=1)
    rows = [native(START, last), {**native(last, end), "observed_at": receipt.isoformat()}]
    before, = join_training([forecast()], rows, as_of=receipt - timedelta(microseconds=1))
    after, = join_training([forecast()], rows, as_of=receipt)
    assert before.end == last and before.observed_at == last
    assert before.features["measurement_coverage_fraction"] == pytest.approx(59 / 60)
    assert after.end == end and after.observed_at == receipt
    assert after.features["measurement_coverage_fraction"] == 1


def test_legacy_gap_does_not_acquire_native_provenance():
    rows = [native(START, START + timedelta(minutes=30)),
            native(START + timedelta(minutes=31), START + timedelta(hours=1))]
    for row in rows:
        for key in ("measurement_contract", "continuity_id", "boundary_reason"):
            row.pop(key)
    assert join_training([forecast()], rows) == []


def test_support_union_does_not_claim_a_new_continuous_counter_phase():
    middle, end = START + timedelta(minutes=30), START + timedelta(hours=1)
    rows = [native(START, middle), native(middle + timedelta(minutes=1), end, phase="phase-b")]
    candidates, _ = blocks(index(rows), START, end)
    selected = max(candidates, key=lambda block: block.duration)
    assert selected.lineage is None
    assert selected.duration == 3540 and selected.gap_seconds == 60


def test_target_gap_tolerance_does_not_relax_counter_continuity_or_endpoint_windows():
    middle = START + timedelta(minutes=30)
    block = MeasuredBlock(START, middle, .5, middle, ((START, middle),), "phase-a")
    assert can_follow(block, middle + timedelta(milliseconds=10), "phase-a")
    assert not can_follow(block, middle, "phase-b")
    assert not can_follow(block, middle + timedelta(seconds=60), "phase-a")
