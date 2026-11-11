"""Queried Recorder revisions conflict independently of positive quality."""
from copy import deepcopy
from datetime import timedelta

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
    ids = [f"sensor.member{index}" for index in range(len(parts))]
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
