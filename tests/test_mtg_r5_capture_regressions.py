"""R5: retain qualified curtailment exclusions, never manufacture measured energy."""
from copy import deepcopy
from datetime import UTC, datetime, timedelta
from itertools import permutations
import json
from pathlib import Path
import subprocess
import sys
from unittest.mock import AsyncMock
from zoneinfo import ZoneInfo

import pytest

from custom_components.adaptive_solar.core.evaluation import (
    ActualRecord, EvaluationWindow, ForecastRecord, evaluate_forecasts,
)
from scripts import capture_actuals as capture

START = datetime(2026, 6, 1, tzinfo=UTC)
HOUR = timedelta(hours=1)
ROOT = Path(__file__).resolve().parents[1]


def actual_capture(start=START, hours=1, *, curtailed=True, received=None,
                   validated=None, change=1.0):
    end = start + hours * HOUR
    received = received or end + HOUR
    validated = validated or received
    rows = [{"start": (start + i * HOUR).timestamp() * 1000,
             "end": (start + (i + 1) * HOUR).timestamp() * 1000, "change": change}
            for i in range(-1, hours)]
    raw = capture.build_raw_capture(
        [{"statistic_id": "sensor.synthetic_energy", "has_sum": True,
          "unit_class": "energy", "statistics_unit_of_measurement": "kWh"}],
        {"sensor.synthetic_energy": rows},
        ({"inverter_id": "roof", "statistic_ids": ["sensor.synthetic_energy"]},),
        start, end, received)
    quality = {"schema_version": 1, "validated": True,
               "provenance": {"source": "synthetic fully qualified meter/control log",
                              "validated_at": validated.isoformat()},
               "intervals": [{"inverter_id": "roof", "start": start.isoformat(),
                              "end": end.isoformat(), "quality": "valid",
                              "complete_coverage": True, "curtailed": curtailed,
                              "counter_reset": False}]}
    return capture.normalize_capture(raw, quality, normalized_at=max(received, validated))


def renormalize(value):
    return capture.normalize_capture(value, value["quality"], normalized_at=value["normalized_at"])


def series_case():
    """32 predeclared full days, first 20 hours on each of two days curtailed."""
    end = START + timedelta(days=32)
    original = actual_capture(hours=768, curtailed=False)
    masks = []
    for day in range(32):
        left = START + timedelta(days=day)
        for first, last, curtailed in ((0, 20, True), (20, 24, False)) if day < 2 else ((0, 24, False),):
            masks.append({**original["quality"]["intervals"][0],
                          "start": (left + first * HOUR).isoformat(),
                          "end": (left + last * HOUR).isoformat(), "curtailed": curtailed})
    original["quality"]["intervals"] = masks
    original = renormalize(original)
    windows, forecasts = [], []
    for day in range(32):
        midnight = START + timedelta(days=day)
        cutoff = midnight - timedelta(hours=6)
        for hour in range(24):
            left = midnight + hour * HOUR
            window = EvaluationWindow(cutoff, left, left + HOUR, "roof")
            windows.append(window.to_dict())
            for source in ("adaptive", "helios", "open_meteo"):
                forecasts.append(ForecastRecord(source, cutoff, left, left + HOUR,
                                               "roof", 1000).to_dict())
    payload = {"as_of": (end + 2 * HOUR).isoformat(), "sources": ["adaptive", "helios", "open_meteo"],
               "windows": windows, "forecasts": forecasts}
    return original, payload


def evaluate_cli(directory, payload, original=None):
    directory.mkdir(parents=True, exist_ok=True)
    input_path, output = directory / "input.json", directory / "report.json"
    input_path.write_text(json.dumps(payload))
    args = [sys.executable, str(ROOT / "scripts/evaluate.py"), str(input_path), "--output", str(output)]
    if original is not None:
        archive = directory / "capture.jsonl"
        archive.write_text(json.dumps(original) + "\n")
        args += ["--actual-captures", str(archive)]
    run = subprocess.run(args, capture_output=True, text=True, timeout=30)
    assert run.returncode == 0, run.stderr
    return json.loads(output.read_text())


def test_capture_to_evaluate_cli_matches_explicit_curtailment_32_days(tmp_path, monkeypatch):
    original, payload = series_case()
    snapshot = deepcopy(original)
    # Exercise the real capture CLI entry point with a synthetic transport only.
    # No HA URL/token, socket, deployment, or private installation is involved.
    private = tmp_path / "data"
    private.mkdir()
    config, quality, archive = (private / name for name in ("mapping.json", "quality.json", "actuals.jsonl"))
    config.write_text(json.dumps({"mappings": original["raw"]["mappings"]}))
    quality.write_text(json.dumps(original["quality"]))
    monkeypatch.setattr(capture, "ROOT", tmp_path)
    monkeypatch.setattr(capture, "capture_actuals", AsyncMock(return_value=deepcopy(original)))
    monkeypatch.setattr(sys, "argv", ["capture_actuals", "--config", str(config), "--quality", str(quality),
                                     "--start", original["raw"]["target_start"], "--end", original["raw"]["target_end"],
                                     "--output", str(archive)])
    assert capture.main() == 0
    emitted = json.loads(archive.read_text())
    assert emitted["raw"] == original["raw"]
    assert emitted["normalization"] == original["normalization"]
    marked = deepcopy(original["normalization"]["records"])
    for excluded in original["normalization"]["excluded"]:
        assert excluded["reasons"] == ["curtailed"]
        marked.append({key: excluded[key] for key in ("inverter_id", "start", "end")} |
                      {"power_w": None, "curtailed": True, "observed_at": original["retrieved_at"]})
    before = evaluate_cli(tmp_path / "lost", payload | {"actuals": original["normalization"]["records"]})
    manual = evaluate_cli(tmp_path / "manual", payload | {"actuals": marked})
    imported = evaluate_cli(tmp_path / "capture", payload, emitted)
    assert before["paired_intervals"] == 728
    assert before["excluded"] == {"missing_actual": 40}
    assert before["coverage"] == pytest.approx(728 / 768)
    assert not before["comparison_eligible"]
    assert manual["excluded"] == {"curtailed": 40}
    assert manual["eligible_intervals"] == 728
    assert manual["coverage"] == 1
    assert manual["complete_daily_target_days"] == 30
    assert manual["strata"]["roof|day_1_at_18:00"]["complete_target_days"] == 30
    assert len(manual["strata"]["roof|day_1_at_18:00"]["expected_pairs"]) == 32
    assert manual["comparison_eligible"]
    assert manual["statistical_acceptance"] == "not_evaluated"
    assert imported == manual
    assert original == snapshot


@pytest.mark.parametrize("late_axis", ["received", "validated"])
def test_marker_availability_and_historical_excluded_shape(late_axis):
    kwargs = {late_axis: START + 4 * HOUR}
    original = actual_capture(**kwargs)
    before = deepcopy(original)
    assert original["normalization"]["records"] == []
    assert set(original["normalization"]["excluded"][0]) == {"inverter_id", "start", "end", "reasons"}
    assert capture.actual_records_from_captures([original], as_of=START + 3 * HOUR) == []
    rows = capture.actual_records_from_captures([original], as_of=START + 4 * HOUR)
    assert len(rows) == 1
    assert rows[0]["observed_at"] == (START + 4 * HOUR).isoformat()
    assert rows[0]["curtailed"] is True and rows[0]["power_w"] is None
    assert ActualRecord.from_dict(rows[0]).curtailed
    assert original == before


@pytest.mark.parametrize("defect", ["coverage", "unknown_quality", "reset", "unknown_reset",
                                  "unknown_curtailment", "missing_quality", "partial_mask",
                                  "missing_hour", "missing_predecessor", "invalid_change",
                                  "invalid_metadata", "unfinished", "aggregate_overflow"])
def test_other_defects_never_become_denominator_exclusions(defect):
    value = actual_capture()
    quality = value["quality"]
    row = quality["intervals"][0]
    statistics = value["raw"]["statistics"]["sensor.synthetic_energy"]
    if defect == "coverage":
        row["complete_coverage"] = False
    elif defect == "unknown_quality":
        row["quality"] = "unknown"
    elif defect == "reset":
        row["counter_reset"] = True
    elif defect == "unknown_reset":
        row["counter_reset"] = None
    elif defect == "unknown_curtailment":
        row["curtailed"] = None
    elif defect == "missing_quality":
        value["quality"] = None
    elif defect == "partial_mask":
        row["start"] = (START + timedelta(minutes=1)).isoformat()
    elif defect == "missing_hour":
        statistics.pop(1)
    elif defect == "missing_predecessor":
        statistics.pop(0)
    elif defect == "invalid_change":
        statistics[1]["change"] = -1
    elif defect == "invalid_metadata":
        value["raw"]["metadata"][0]["has_sum"] = False
    elif defect == "unfinished":
        value["retrieved_at"] = (START + timedelta(minutes=30)).isoformat()
    elif defect == "aggregate_overflow":
        statistics[1]["change"] = 1e308
    normalized = renormalize(value)
    records = capture.actual_records_from_captures([normalized])
    assert records == []
    report = evaluate_forecasts([], [ActualRecord.from_dict(row) for row in records],
                                [EvaluationWindow(START, START, START + HOUR, "roof")],
                                as_of=START + 3 * HOUR)
    assert report["eligible_intervals"] == 1
    assert report["excluded"] == {"missing_actual": 1}


def test_future_quality_and_tampered_exclusion_remain_errors():
    value = actual_capture()
    value["quality"]["provenance"]["validated_at"] = (START + 9 * HOUR).isoformat()
    with pytest.raises(capture.CaptureError, match="future"):
        capture.actual_records_from_captures([value])
    value = actual_capture()
    value["normalization"]["excluded"][0]["reasons"] = ["missing_quality_evidence"]
    with pytest.raises(capture.CaptureError, match="differ"):
        capture.actual_records_from_captures([value])


@pytest.mark.parametrize("defect", ["duplicate_hour", "overlapping_quality"])
def test_ambiguous_originals_are_not_neutralized(defect):
    value = actual_capture()
    if defect == "duplicate_hour":
        value["raw"]["statistics"]["sensor.synthetic_energy"].append(
            deepcopy(value["raw"]["statistics"]["sensor.synthetic_energy"][-1]))
    else:
        value["quality"]["intervals"].append(deepcopy(value["quality"]["intervals"][0]))
    with pytest.raises(capture.CaptureError, match="duplicate|overlap"):
        capture.actual_records_from_captures([value])


@pytest.mark.parametrize("reverse", [False, True])
@pytest.mark.parametrize("change", [None, 2.0])
def test_unqualified_predecessor_counterevidence_still_revokes_marker(reverse, change):
    first = actual_capture()
    later = actual_capture(START + HOUR, received=START + 4 * HOUR)
    later["raw"]["statistics"]["sensor.synthetic_energy"][0]["change"] = change
    later["quality"] = None
    later = renormalize(later)
    sequence = [first, later][:: -1 if reverse else 1]
    assert len(capture.actual_records_from_captures(sequence, as_of=START + 3 * HOUR)) == 1
    with pytest.raises(capture.CaptureError, match="later invalid actual revision"):
        capture.actual_records_from_captures(sequence)


@pytest.mark.parametrize("reverse", [False, True])
def test_neutral_marker_never_hides_positive_quality_conflict(reverse):
    positive = actual_capture(curtailed=False)
    negative = actual_capture(received=START + 3 * HOUR)
    sequence = [positive, negative][:: -1 if reverse else 1]
    with pytest.raises(capture.CaptureError, match="later invalid actual revision"):
        capture.actual_records_from_captures(sequence)
    requalified = actual_capture(curtailed=False, received=START + 4 * HOUR)
    rows = capture.actual_records_from_captures([*sequence, requalified])
    assert len(rows) == 1 and rows[0]["curtailed"] is False
    assert rows[0]["power_w"] == 1000


def test_manual_actual_api_uses_explicit_curtailment_availability_not_null_as_zero():
    window = EvaluationWindow(START, START, START + HOUR, "roof")
    marker = ActualRecord(START, START + HOUR, "roof", None, START + 3 * HOUR, True)
    future = evaluate_forecasts([], [marker], [window], as_of=START + 2 * HOUR)
    known = evaluate_forecasts([], [marker], [window], as_of=START + 3 * HOUR)
    null_only = ActualRecord(START, START + HOUR, "roof", None, START + HOUR)
    missing = evaluate_forecasts([], [null_only], [window], as_of=START + 3 * HOUR)
    assert future["excluded"] == missing["excluded"] == {"missing_actual": 1}
    assert known["excluded"] == {"curtailed": 1}
    assert known["eligible_intervals"] == 0
    assert known["scores"]["adaptive"]["overall"]["actual_energy_kwh"] is None


@pytest.mark.parametrize("reverse", [False, True])
def test_marker_raw_revisions_and_later_invalid_quality_remain_conflicts(reverse):
    first = actual_capture()
    changed = actual_capture(change=2, received=START + 3 * HOUR)
    captures = [first, changed][:: -1 if reverse else 1]
    with pytest.raises(capture.CaptureError, match="Conflicting actual revisions"):
        capture.actual_records_from_captures(captures)
    invalid = actual_capture(received=START + 3 * HOUR)
    invalid["quality"]["intervals"][0]["counter_reset"] = True
    invalid = renormalize(invalid)
    captures = [first, invalid][:: -1 if reverse else 1]
    assert len(capture.actual_records_from_captures(captures, as_of=START + 2 * HOUR)) == 1
    with pytest.raises(capture.CaptureError, match="later invalid actual revision"):
        capture.actual_records_from_captures(captures)


@pytest.mark.parametrize("day, hours", [(datetime(2026, 3, 29), 23), (datetime(2026, 10, 25), 25)])
def test_curtailed_dst_days_keep_actual_absolute_hours(day, hours):
    tz = ZoneInfo("Europe/Berlin")
    start = day.replace(tzinfo=tz).astimezone(UTC)
    value = actual_capture(start, hours)
    rows = capture.actual_records_from_captures([value, deepcopy(value)])
    assert len(rows) == hours
    assert len({row["start"] for row in rows}) == hours
    windows = [EvaluationWindow(start, capture.utc(row["start"]), capture.utc(row["end"]), "roof") for row in rows]
    report = evaluate_forecasts([], [ActualRecord.from_dict(row) for row in rows], windows,
                                as_of=capture.utc(value["normalized_at"]))
    assert report["excluded"] == {"curtailed": hours}
    assert report["paired_intervals"] == 0
    assert report["complete_daily_target_days"] == 0
    assert not report["comparison_eligible"]


@pytest.mark.parametrize("order", list(permutations(range(3))))
@pytest.mark.parametrize("statuses", [(True, True, False), (False, False, True)])
@pytest.mark.parametrize("scope", ["roof", "second_output"])
def test_raw_conflict_is_independent_of_all_status_order_and_scope_preferences(order, statuses, scope):
    originals = [actual_capture(change=energy, curtailed=curtailed, received=START + (i + 2) * HOUR)
                 for i, (energy, curtailed) in enumerate(zip((1, 2, 2), statuses))]
    for value in originals:
        value["raw"]["mappings"][0]["inverter_id"] = scope
        value["quality"]["intervals"][0]["inverter_id"] = scope
    originals = [renormalize(value) for value in originals]
    frozen = deepcopy(originals)
    with pytest.raises(capture.CaptureError, match="Conflicting actual revisions"):
        capture.actual_records_from_captures(originals[i] for i in order)
    assert originals == frozen


@pytest.mark.parametrize("order", list(permutations(range(3))))
@pytest.mark.parametrize("energy", [0.0, 1.25])
def test_same_raw_value_requalification_is_a_noop_for_every_permutation(order, energy):
    originals = [actual_capture(change=energy, curtailed=curtailed, received=START + (i + 2) * HOUR)
                 for i, curtailed in enumerate((True, True, False))]
    rows = capture.actual_records_from_captures(originals[i] for i in order)
    assert len(rows) == 1
    assert rows[0]["power_w"] == energy * 1000 and rows[0]["curtailed"] is False
    assert rows[0]["observed_at"] == (START + 4 * HOUR).isoformat()


@pytest.mark.parametrize("reverse", [False, True])
@pytest.mark.parametrize("late_axis", ["received", "validated"])
@pytest.mark.parametrize("first_curtailed", [False, True])
def test_changed_raw_conflicts_at_receipt_while_positive_label_waits_for_both_axes(reverse, late_axis, first_curtailed):
    first = actual_capture(curtailed=first_curtailed)
    kwargs = {"received": START + 3 * HOUR, "validated": START + 3 * HOUR}
    kwargs[late_axis] = START + 6 * HOUR
    second = actual_capture(change=2, curtailed=not first_curtailed, **kwargs)
    originals = [first, second][::-1] if reverse else [first, second]
    frozen = deepcopy(originals)
    raw_known = capture.utc(second["retrieved_at"])
    label_known = max(raw_known, capture.utc(second["quality"]["provenance"]["validated_at"]))
    before = capture.actual_records_from_captures(originals, as_of=raw_known - timedelta(microseconds=1))
    assert len(before) == 1 and before[0]["curtailed"] is first_curtailed
    assert before[0]["power_w"] == (None if first_curtailed else 1000)
    for cutoff in {raw_known, label_known}:
        with pytest.raises(capture.CaptureError, match="Conflicting actual revisions"):
            capture.actual_records_from_captures(originals, as_of=cutoff)
    # Explicit selection of the new raw alone cannot expose its energy or
    # neutral marker before BOTH raw receipt and quality availability.
    assert capture.actual_records_from_captures([second], as_of=label_known - timedelta(microseconds=1)) == []
    selected, = capture.actual_records_from_captures([second], as_of=label_known)
    assert selected["observed_at"] == label_known.isoformat()
    assert selected["curtailed"] is not first_curtailed
    assert selected["power_w"] == (2000 if first_curtailed else None)
    assert originals == frozen


def test_different_scope_or_hour_is_not_a_raw_revision_conflict():
    first = actual_capture()
    other_scope = actual_capture(change=2, curtailed=False)
    other_scope["raw"]["mappings"][0]["inverter_id"] = "second_output"
    other_scope["quality"]["intervals"][0]["inverter_id"] = "second_output"
    other_scope = renormalize(other_scope)
    other_hour = actual_capture(START + HOUR, change=1, curtailed=False)
    rows = capture.actual_records_from_captures([first, other_scope, other_hour])
    assert len(rows) == 3
    assert {(row["inverter_id"], row["curtailed"], row["power_w"]) for row in rows} == {
        ("roof", True, None), ("second_output", False, 2000), ("roof", False, 1000)}


@pytest.mark.parametrize("order", list(permutations(range(3))))
@pytest.mark.parametrize("existing_output", [False, True])
def test_evaluate_cli_rejects_changed_raw_status_transition_without_publishing(tmp_path, order, existing_output):
    original, payload = series_case()
    revised = deepcopy(original)
    revised["retrieved_at"] = (capture.utc(original["retrieved_at"]) + HOUR).isoformat()
    revised["normalized_at"] = revised["retrieved_at"]
    revised["quality"]["provenance"]["validated_at"] = revised["retrieved_at"]
    for mask in revised["quality"]["intervals"]:
        mask["curtailed"] = False
    changed_starts = {capture.utc(row["start"]).timestamp() * 1000
                      for row in original["normalization"]["excluded"]}
    for row in revised["raw"]["statistics"]["sensor.synthetic_energy"]:
        if row["start"] in changed_starts:
            row["change"] = 2
    middle = deepcopy(revised)
    middle["quality"]["intervals"] = deepcopy(original["quality"]["intervals"])
    middle = renormalize(middle)
    revised["retrieved_at"] = (capture.utc(revised["retrieved_at"]) + HOUR).isoformat()
    revised["normalized_at"] = revised["retrieved_at"]
    revised["quality"]["provenance"]["validated_at"] = revised["retrieved_at"]
    revised = renormalize(revised)
    payload["as_of"] = revised["retrieved_at"]
    originals = [original, middle, revised]
    archive, input_path, output = (tmp_path / name for name in ("actuals.jsonl", "input.json", "report.json"))
    archive.write_text("".join(json.dumps(originals[i]) + "\n" for i in order))
    input_path.write_text(json.dumps(payload))
    previous_report = b'{"previous_unrelated_report":"retain unchanged"}\n'
    if existing_output:
        output.write_bytes(previous_report)
    frozen = archive.read_bytes(), input_path.read_bytes()
    args = [sys.executable, str(ROOT / "scripts/evaluate.py"), str(input_path),
            "--actual-captures", str(archive), "--output", str(output)]
    run = subprocess.run(args, capture_output=True, text=True, timeout=30)
    assert run.returncode == 2, run.stdout + run.stderr
    assert "Conflicting actual revisions" in run.stderr
    assert (archive.read_bytes(), input_path.read_bytes()) == frozen
    assert output.read_bytes() == previous_report if existing_output else not output.exists()
