"""Queried Recorder revisions conflict independently of positive quality."""
from copy import deepcopy
from datetime import timedelta
from itertools import permutations
import json

import pytest

from scripts import capture_actuals as actuals
from tests.test_capture_actuals import START, capture, mask

STOP = START + timedelta(hours=1)
FIRST = STOP + timedelta(hours=1)
LATER = STOP + timedelta(hours=2)
QUALITY = STOP + timedelta(hours=4)


def revision(value=1, *, received=FIRST, quality="positive"):
    raw = capture(start=START, end=STOP, received=received)
    raw["raw"]["statistics"]["sensor.energy"][1]["change"] = value
    evidence = mask(start=START, end=STOP)
    normalized = max(received, actuals.utc(evidence["provenance"]["validated_at"]))
    if quality == "missing":
        evidence = None
    elif quality == "late":
        evidence["provenance"]["validated_at"] = QUALITY.isoformat()
        normalized = QUALITY
    elif quality == "unknown":
        evidence["intervals"][0]["quality"] = "unknown"
    elif quality == "partial":
        evidence["intervals"][0]["start"] = (START + timedelta(minutes=10)).isoformat()
    return actuals.normalize_capture(raw, evidence, normalized_at=normalized)


@pytest.mark.parametrize("quality", ["missing", "late", "unknown", "partial"])
@pytest.mark.parametrize("reverse", [False, True])
def test_changed_target_conflicts_at_raw_receipt_before_positive_quality(quality, reverse):
    old, changed = revision(), revision(0.9, received=LATER, quality=quality)
    sequence = [changed, old] if reverse else [old, changed]
    before = actuals.actual_records_from_captures(sequence, as_of=LATER - timedelta(microseconds=1))
    assert len(before) == 1 and before[0]["power_w"] == 1000
    with pytest.raises(actuals.CaptureError, match="Conflicting actual revisions"):
        actuals.actual_records_from_captures(sequence, as_of=LATER)


@pytest.mark.parametrize("quality", ["missing", "late", "partial"])
@pytest.mark.parametrize("reverse", [False, True])
def test_older_unqualified_target_cannot_disappear_behind_newer_positive_revision(quality, reverse):
    older = revision(0.9, quality=quality)
    newer = revision(received=LATER)
    sequence = [newer, older] if reverse else [older, newer]
    assert actuals.actual_records_from_captures(sequence, as_of=LATER - timedelta(microseconds=1)) == []
    with pytest.raises(actuals.CaptureError, match="explicit archive selection"):
        actuals.actual_records_from_captures(sequence, as_of=LATER)


@pytest.mark.parametrize("quality", ["missing", "late", "partial"])
def test_explicit_capture_selection_never_promotes_unqualified_raw(quality):
    old, changed = revision(), revision(0.9, received=LATER, quality=quality)
    assert actuals.actual_records_from_captures([old], as_of=LATER) == old["normalization"]["records"]
    assert actuals.actual_records_from_captures([changed], as_of=LATER) == []
    if quality == "late":
        assert actuals.actual_records_from_captures([changed], as_of=QUALITY)[0]["power_w"] == 900
    else:
        assert actuals.actual_records_from_captures([changed]) == []


def test_conflicting_raw_only_captures_remain_unqualified_without_labels():
    assert actuals.actual_records_from_captures([
        revision(1, quality="missing"), revision(0.9, received=LATER, quality="missing")]) == []


def test_late_quality_of_old_raw_does_not_hide_available_changed_target():
    old = revision(quality="late")
    changed = revision(0.9, received=LATER, quality="missing")
    for sequence in ([old, changed], [changed, old]):
        assert actuals.actual_records_from_captures(sequence, as_of=QUALITY - timedelta(microseconds=1)) == []
        with pytest.raises(actuals.CaptureError, match="explicit archive selection"):
            actuals.actual_records_from_captures(sequence, as_of=QUALITY)


def test_identical_unqualified_reread_does_not_advance_positive_availability():
    old, same = revision(), revision(received=LATER, quality="missing")
    for sequence in ([old, same], [same, old]):
        assert actuals.actual_records_from_captures(sequence) == old["normalization"]["records"]


@pytest.mark.parametrize("value", [None, -1, True, float("nan"), float("inf")])
def test_invalid_raw_target_keeps_existing_receipt_ordered_recovery(value):
    old = revision()
    invalid = revision(value, received=LATER, quality="missing")
    recovered = revision(received=QUALITY)
    for sequence in ([old, invalid, recovered], [recovered, invalid, old]):
        with pytest.raises(actuals.CaptureError, match="later invalid actual revision"):
            actuals.actual_records_from_captures(sequence, as_of=LATER)
        rows = actuals.actual_records_from_captures(sequence, as_of=QUALITY)
        assert rows == recovered["normalization"]["records"]


@pytest.mark.parametrize("missing", ["row", "series", "change", "metadata"])
def test_missing_raw_target_context_cannot_supply_a_comparable_value(missing):
    earlier = revision(0.9, quality="missing")
    raw = earlier["raw"]
    if missing == "row":
        raw["statistics"]["sensor.energy"].pop(1)
    elif missing == "series":
        raw["statistics"]["sensor.energy"] = None
    elif missing == "change":
        raw["statistics"]["sensor.energy"][1].pop("change")
    else:
        raw["metadata"] = []
    earlier = actuals.normalize_capture(earlier, quality=None, normalized_at=earlier["normalized_at"])
    newer = revision(received=LATER)
    assert actuals.actual_records_from_captures([earlier, newer]) == newer["normalization"]["records"]


def aggregate(parts, *, incomplete=False, verified_metadata=True):
    candidate = revision(received=LATER, quality="missing")
    raw = candidate["raw"]
    original = raw["statistics"].pop("sensor.energy")
    ids = [f"sensor.member{index:04}" for index in range(len(parts))]
    raw["statistics"] = {key: deepcopy(original) for key in ids}
    raw["metadata"] = [{**raw["metadata"][0], "statistic_id": key} for key in ids]
    raw["mappings"][0].update(statistic_ids=ids, hourly_aggregation="independent_outputs",
        measurement_boundary="ac_inverter_output", measurement_boundary_evidence="independent synthetic output fixture")
    raw["request"]["statistic_ids"] = ids
    for key, value in zip(ids, parts):
        for row in raw["statistics"][key]:
            row["change"] = value
    if incomplete:
        raw["statistics"][ids[-1]].pop(1)
    if not verified_metadata:
        raw["metadata"][-1]["has_sum"] = False
    return actuals.normalize_capture(candidate, quality=None, normalized_at=candidate["normalized_at"])


@pytest.mark.parametrize("parts,conflict", [([0.4, 0.6], False), ([0.4, 0.5], True)])
def test_compare_complete_aggregate_not_its_individual_members(parts, conflict):
    sequence = [revision(), aggregate(parts)]
    if conflict:
        with pytest.raises(actuals.CaptureError, match="explicit archive selection"):
            actuals.actual_records_from_captures(sequence)
    else:
        assert actuals.actual_records_from_captures(sequence) == sequence[0]["normalization"]["records"]


@pytest.mark.parametrize("incomplete,verified_metadata", [(True, True), (False, False)])
def test_incomplete_or_unverified_aggregate_is_not_a_finite_revision(incomplete, verified_metadata):
    raw_only = aggregate([0.4, 0.5], incomplete=incomplete, verified_metadata=verified_metadata)
    assert actuals._raw_hour_revisions(raw_only, targets=True) == []
    # It remains an invalid later raw read, not an invented 0.4/0.9 kWh label.
    with pytest.raises(actuals.CaptureError, match="later invalid actual revision"):
        actuals.actual_records_from_captures([revision(), raw_only])


@pytest.mark.parametrize("unit,value", [("kWh", 1), ("Wh", 1000), ("MWh", 0.001)])
def test_comparable_raw_values_respect_explicit_request_units(unit, value):
    old = revision()
    raw = capture(start=START, end=STOP, value=value, unit=unit, received=LATER)
    raw["raw"]["request"]["units"]["energy"] = unit
    same = actuals.normalize_capture(raw, quality=None, normalized_at=LATER)
    assert actuals.actual_records_from_captures([old, same]) == old["normalization"]["records"]


def test_other_inverter_raw_values_cannot_conflict_with_selected_scope():
    old, other = revision(), revision(0.9, received=LATER, quality="missing")
    other["raw"]["mappings"][0]["inverter_id"] = "other"
    other = actuals.normalize_capture(other, quality=None, normalized_at=LATER)
    assert actuals.actual_records_from_captures([old, other]) == old["normalization"]["records"]


def test_unfinished_raw_hour_is_not_a_finite_contradicting_target():
    incomplete = revision(0.9, received=START + timedelta(minutes=30), quality="missing")
    good = revision()
    assert actuals.actual_records_from_captures([incomplete, good]) == good["normalization"]["records"]


def test_neutral_control_observation_also_requires_raw_revision_selection():
    raw = capture(start=START, end=STOP, received=FIRST)
    neutral = actuals.normalize_capture(raw, mask(start=START, end=STOP, curtailed=True), normalized_at=FIRST)
    assert actuals.actual_records_from_captures([neutral])[0]["power_w"] is None
    changed = revision(0.9, received=LATER, quality="missing")
    for sequence in ([neutral, changed], [changed, neutral]):
        with pytest.raises(actuals.CaptureError, match="explicit archive selection"):
            actuals.actual_records_from_captures(sequence)


def test_identical_raw_only_reread_cannot_recover_a_negative_raw_revision():
    good, invalid = revision(), revision(None, received=LATER, quality="missing")
    same = revision(received=QUALITY, quality="missing")
    for sequence in ([good, invalid, same], [same, invalid, good]):
        with pytest.raises(actuals.CaptureError, match="later invalid actual revision"):
            actuals.actual_records_from_captures(sequence)


def test_explicit_zero_is_a_real_conflicting_value_not_missing_energy():
    zero = revision(0, received=LATER, quality="missing")
    assert actuals.actual_records_from_captures([zero]) == []
    with pytest.raises(actuals.CaptureError, match="explicit archive selection"):
        actuals.actual_records_from_captures([revision(), zero])


@pytest.mark.parametrize("mode", ["power_overflow", "unit_factor_overflow", "sum_overflow"])
def test_raw_aggregate_overflow_invalidates_at_receipt_without_quality_and_allows_recovery(mode):
    old = revision()
    if mode == "sum_overflow":
        invalid = aggregate([1e308, 1e308])
    else:
        invalid = revision(1e308, received=LATER, quality="missing")
        if mode == "unit_factor_overflow":
            invalid["raw"]["request"]["units"]["energy"] = "MWh"
            invalid = actuals.normalize_capture(invalid, quality=None, normalized_at=LATER)
    assert invalid["normalization"]["records"] == []
    recovered = revision(received=QUALITY)
    for sequence in ([old, invalid, recovered], [recovered, invalid, old]):
        assert actuals.actual_records_from_captures(sequence, as_of=LATER - timedelta(microseconds=1)) == old["normalization"]["records"]
        with pytest.raises(actuals.CaptureError, match="later invalid actual revision"):
            actuals.actual_records_from_captures(sequence, as_of=LATER)
        assert actuals.actual_records_from_captures(sequence, as_of=QUALITY) == recovered["normalization"]["records"]


def unit_revision(parts, unit, *, received=FIRST, quality="positive", curtailed=False):
    """Keep original decimal operands and explicit Recorder response unit."""
    candidate = revision(received=received, quality=quality)
    raw = candidate["raw"]
    template = raw["statistics"].pop("sensor.energy")
    ids = [f"sensor.member{index:04}" for index in range(len(parts))]
    raw["statistics"] = {key: deepcopy(template) for key in ids}
    raw["metadata"] = [{**raw["metadata"][0], "statistic_id": key,
                        "statistics_unit_of_measurement": unit} for key in ids]
    raw["mappings"][0]["statistic_ids"] = ids
    if len(parts) > 1:
        raw["mappings"][0].update(hourly_aggregation="independent_outputs",
            measurement_boundary="ac_inverter_output", measurement_boundary_evidence="independent synthetic outputs")
    raw["request"]["statistic_ids"] = ids
    raw["request"]["units"]["energy"] = unit
    for key, value in zip(ids, parts):
        for row in raw["statistics"][key]:
            row["change"] = value
    evidence = candidate["quality"]
    if evidence is not None:
        evidence["intervals"][0]["curtailed"] = curtailed
        if quality == "positive":
            evidence["provenance"]["validated_at"] = received.isoformat()
    return actuals.normalize_capture(candidate, evidence, normalized_at=candidate["normalized_at"])


@pytest.mark.parametrize("parts,unit", [([700], "Wh"), ([0.0007], "MWh"), ([0.2, 0.5], "kWh"),
                                        ([200, 500], "Wh"), ([0.0002, 0.0005], "MWh"),
                                        ([0.0007] * 1000, "kWh")])
@pytest.mark.parametrize("quality", ["positive", "missing"])
@pytest.mark.parametrize("reverse", [False, True])
def test_decimal_equivalent_raw_units_and_sums_are_not_revisions(parts, unit, quality, reverse):
    old = unit_revision([0.7], "kWh")
    same = unit_revision(parts, unit, received=LATER, quality=quality)
    originals = [same, old] if reverse else [old, same]
    frozen = json.dumps(originals, sort_keys=True)
    rows = actuals.actual_records_from_captures(originals)
    assert len(rows) == 1 and rows[0]["power_w"] == pytest.approx(700)
    assert rows[0]["observed_at"] == (LATER if quality == "positive" else FIRST).isoformat()
    assert json.dumps(originals, sort_keys=True) == frozen  # No archive/normalization rewrite.


@pytest.mark.parametrize("unit,value", [("Wh", 700), ("MWh", 0.0007)])
@pytest.mark.parametrize("reverse", [False, True])
def test_neutral_marker_revisions_use_same_exact_decimal_comparison(unit, value, reverse):
    old = unit_revision([0.7], "kWh", curtailed=True)
    same = unit_revision([value], unit, received=LATER, curtailed=True)
    originals = [same, old] if reverse else [old, same]
    rows = actuals.actual_records_from_captures(originals)
    assert len(rows) == 1 and rows[0]["curtailed"] is True and rows[0]["power_w"] is None
    assert rows[0]["observed_at"] == LATER.isoformat()


@pytest.mark.parametrize("order", list(permutations(range(3))))
def test_equivalent_units_keep_neutral_to_positive_quality_requalification(order):
    originals = [unit_revision([0.7], "kWh", curtailed=True),
                 unit_revision([700], "Wh", received=LATER, curtailed=True),
                 unit_revision([0.0007], "MWh", received=QUALITY)]
    rows = actuals.actual_records_from_captures(originals[index] for index in order)
    assert len(rows) == 1 and rows[0]["curtailed"] is False
    assert rows[0]["power_w"] == pytest.approx(700) and rows[0]["observed_at"] == QUALITY.isoformat()


@pytest.mark.parametrize("unit,value", [("Wh", 700), ("MWh", 0.0007)])
def test_equivalent_predecessor_units_neither_conflict_nor_requalify_target(unit, value):
    old = unit_revision([0.7], "kWh")
    raw = capture(start=STOP, end=STOP + timedelta(hours=1), value=value, unit=unit, received=LATER)
    raw["raw"]["request"]["units"]["energy"] = unit
    predecessor = actuals.normalize_capture(raw, quality=None, normalized_at=LATER)
    for originals in ([old, predecessor], [predecessor, old]):
        assert actuals.actual_records_from_captures(originals) == old["normalization"]["records"]


@pytest.mark.parametrize("unit,value", [("kWh", 0.7000000000000001), ("Wh", 700.0000000000001),
                                        ("MWh", 0.0007000000000000001)])
@pytest.mark.parametrize("quality", ["positive", "missing"])
def test_different_original_decimal_is_a_real_revision_even_one_float_step(unit, value, quality):
    old = unit_revision([0.7], "kWh")
    changed = unit_revision([value], unit, received=LATER, quality=quality)
    for originals in ([old, changed], [changed, old]):
        assert actuals.actual_records_from_captures(originals, as_of=LATER - timedelta(microseconds=1)) == old["normalization"]["records"]
        with pytest.raises(actuals.CaptureError, match="explicit archive selection"):
            actuals.actual_records_from_captures(originals, as_of=LATER)


@pytest.mark.parametrize("parts", list(permutations([0.1, 0.2, 0.4])))
def test_member_order_cannot_change_exact_decimal_total(parts):
    originals = [unit_revision([0.7], "kWh"), unit_revision(parts, "kWh", received=LATER)]
    assert len(actuals.actual_records_from_captures(originals)) == 1


@pytest.mark.parametrize("order", list(permutations(range(3))))
def test_close_but_distinct_original_decimals_cannot_form_a_tolerance_chain(order):
    originals = [unit_revision([value], "kWh", received=FIRST + index * timedelta(hours=1))
                 for index, value in enumerate([0.7, 0.7000000000000001, 0.7000000000000002])]
    with pytest.raises(actuals.CaptureError, match="explicit archive selection"):
        actuals.actual_records_from_captures(originals[index] for index in order)


def test_widely_separated_finite_members_are_not_rounded_by_comparison_context():
    old = unit_revision([1e100], "kWh")
    changed = unit_revision([1e100, 1e-100], "kWh", received=LATER)
    assert old["normalization"]["records"][0]["power_w"] == changed["normalization"]["records"][0]["power_w"]
    with pytest.raises(actuals.CaptureError, match="explicit archive selection"):
        actuals.actual_records_from_captures([old, changed])


@pytest.mark.parametrize("unit,value", [("kWh", 0.7000000000000001), ("Wh", 700.0000000000001),
                                        ("MWh", 0.0007000000000000001)])
def test_distinct_predecessor_decimal_remains_invalidating_until_new_qualified_target(unit, value):
    old = unit_revision([0.7], "kWh")
    raw = capture(start=STOP, end=STOP + timedelta(hours=1), value=value, unit=unit, received=LATER)
    raw["raw"]["request"]["units"]["energy"] = unit
    predecessor = actuals.normalize_capture(raw, quality=None, normalized_at=LATER)
    recovered = unit_revision([0.7], "kWh", received=QUALITY)
    for originals in ([old, predecessor, recovered], [recovered, predecessor, old]):
        with pytest.raises(actuals.CaptureError, match="later invalid actual revision"):
            actuals.actual_records_from_captures(originals, as_of=LATER)
        assert actuals.actual_records_from_captures(originals, as_of=QUALITY) == recovered["normalization"]["records"]


def test_distinct_decimal_neutral_markers_are_not_collapsed_to_equal_null_power():
    old = unit_revision([0.7], "kWh", curtailed=True)
    changed = unit_revision([700.0000000000001], "Wh", received=LATER, curtailed=True)
    with pytest.raises(actuals.CaptureError, match="explicit archive selection"):
        actuals.actual_records_from_captures([old, changed])


@pytest.mark.parametrize("same_times", [False, True])
def test_equivalent_unit_records_have_identical_derived_bytes_for_every_permutation(same_times):
    originals = [unit_revision([0.7], "kWh"),
                 unit_revision([700], "Wh", received=FIRST if same_times else LATER),
                 unit_revision([0.0007], "MWh", received=FIRST if same_times else QUALITY)]
    frozen = json.dumps(originals, sort_keys=True)
    outputs = [json.dumps(actuals.actual_records_from_captures(sequence), sort_keys=True)
               for sequence in permutations(originals)]
    assert len(set(outputs)) == 1
    rows = json.loads(outputs[0])
    expected_origin = max(originals, key=lambda item: (actuals.utc(item["retrieved_at"]),
        actuals.utc(item["quality"]["provenance"]["validated_at"]),
        float(item["normalization"]["records"][0]["power_w"]).hex()))
    assert rows[0]["power_w"] == expected_origin["normalization"]["records"][0]["power_w"]
    assert rows[0]["observed_at"] == (FIRST if same_times else QUALITY).isoformat()
    assert json.dumps(originals, sort_keys=True) == frozen


def test_equivalent_unit_status_requalification_has_identical_derived_bytes_for_every_permutation():
    originals = [unit_revision([0.7], "kWh", curtailed=True),
                 unit_revision([700], "Wh", received=LATER, curtailed=True),
                 unit_revision([0.0007], "MWh", received=QUALITY)]
    outputs = [json.dumps(actuals.actual_records_from_captures(sequence), sort_keys=True)
               for sequence in permutations(originals)]
    assert len(set(outputs)) == 1
    assert json.loads(outputs[0]) == originals[2]["normalization"]["records"]


def test_signed_zero_units_remain_equivalent_and_output_selection_is_stable():
    originals = [unit_revision([-0.0], "kWh"), unit_revision([0], "Wh", received=LATER)]
    assert actuals.actual_records_from_captures(originals) == actuals.actual_records_from_captures(reversed(originals))
    assert actuals.actual_records_from_captures(originals)[0]["power_w"] == 0


def test_original_record_tiebreak_does_not_pair_independent_receipt_and_quality_maxima():
    old_raw_late_quality = unit_revision([0.7], "kWh", quality="late")
    newer_raw_early_quality = unit_revision([700], "Wh", received=LATER)
    middle_quality = LATER + timedelta(minutes=30)
    actual_preferred = unit_revision([0.0007], "MWh", received=LATER)
    actual_preferred["quality"]["provenance"]["validated_at"] = middle_quality.isoformat()
    actual_preferred = actuals.normalize_capture(actual_preferred, actual_preferred["quality"], normalized_at=middle_quality)
    originals = [old_raw_late_quality, newer_raw_early_quality, actual_preferred]
    frozen = json.dumps(originals, sort_keys=True)
    outputs = [json.dumps(actuals.actual_records_from_captures(sequence), sort_keys=True)
               for sequence in permutations(originals)]
    assert len(set(outputs)) == 1
    row, = json.loads(outputs[0])
    assert row["power_w"] == actual_preferred["normalization"]["records"][0]["power_w"]
    assert row["observed_at"] == QUALITY.isoformat()
    assert json.dumps(originals, sort_keys=True) == frozen
