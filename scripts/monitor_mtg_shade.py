#!/usr/bin/env python3
"""Describe three frozen shade arms on whole native measured support, read-only."""
from __future__ import annotations

import argparse
from collections import Counter
from datetime import timedelta
import hashlib
import json
import math
from pathlib import Path
import sys

if __package__ in (None, ""):
    sys.path.insert(0, str(Path(__file__).resolve().parents[1]))

from custom_components.adaptive_solar.core.measurement import MeasurementIndex, blocks, expand_interval
from custom_components.adaptive_solar.const import MAX_PARTIAL_MEASUREMENT_GAP_SECONDS
from custom_components.adaptive_solar.core.archive import canonical_bytes
from custom_components.adaptive_solar.core.models import SiteConfig, finite_number
from custom_components.adaptive_solar.core.replay import timestamp
from custom_components.adaptive_solar.snapshots import config_fingerprints
from scripts.compare_satellite_nowcast import forecast_events, latest_received_event, read_json
from scripts.replay_paths import write_output

ARMS = ("no_profile", "output_raw", "output_mtg")


def _prediction(points, support):
    """Integrate only forecast means; native measured deltas are never split."""
    cells = sorted((timestamp(p["start"]), timestamp(p["end"]), finite_number(p["power_w"], "power", 0))
                   for p in points)
    if any(end <= start for start, end, _ in cells) or any(
            left[1] > right[0] for left, right in zip(cells, cells[1:])):
        raise ValueError("ambiguous forecast interval support")
    energy = 0.0
    weighted_errors = []
    for start, end, actual_w in support:
        delta_energy = 0.0
        cursor = start
        for a, b, power in cells:
            if b <= cursor or a >= end:
                continue
            if a > cursor or b <= a:
                return None
            stop = min(b, end)
            seconds = (stop - cursor).total_seconds()
            delta_energy += power * seconds / 3600000
            cursor = stop
            if cursor == end:
                break
        if cursor != end:
            return None
        seconds = (end - start).total_seconds()
        if seconds <= 0:
            raise ValueError("invalid native measurement support")
        energy += delta_energy
        weighted_errors.append((delta_energy * 3600000 / seconds - actual_w, seconds))
    duration = sum(seconds for _, seconds in weighted_errors)
    if not duration:
        return None
    return {"forecast_kwh": energy,
            "power_mae_w": sum(abs(error) * seconds for error, seconds in weighted_errors) / duration,
            "power_rmse_w": math.sqrt(sum(error * error * seconds for error, seconds in weighted_errors) / duration)}


def _sha256(value):
    return isinstance(value, str) and len(value) == 64 and all(char in "0123456789abcdef" for char in value)


def _measurement_identity(part, expected):
    """Original source pins bind physical labels; absent pins are not invented."""
    if "source_binding" not in part:
        return "unknown", "missing_interval_source_binding"
    binding = part["source_binding"]
    if not isinstance(binding, dict):
        return "contradictory", "invalid_interval_source_binding"
    if any(binding[key] != value or key == "schema" and type(binding[key]) is not int
           for key, value in expected.items() if key in binding):
        return "contradictory", "contradictory_interval_source_binding"
    if set(binding) != set(expected):
        return "unknown", "incomplete_or_unsupported_interval_source_binding"
    return "matched", None


def _metadata_stage(value, stage):
    """Reject explicit contradictory IDs without inventing absent metadata."""
    if isinstance(value, dict):
        if "inverter_id" in value and value["inverter_id"] != stage:
            raise ValueError("contradictory MTG metadata stage")
        for item in value.values():
            _metadata_stage(item, stage)
    elif isinstance(value, list):
        for item in value:
            _metadata_stage(item, stage)


def _arm_points(arm, stage):
    """Native arms are stage-scoped; foreign points never supply target support."""
    if (not isinstance(arm, dict) or not isinstance(arm.get("points"), list)
            or not isinstance(arm.get("windows"), dict)
            or "decision" not in arm or arm["decision"] is not None and not isinstance(arm["decision"], dict)):
        raise ValueError("invalid MTG arm")
    _metadata_stage({key: value for key, value in arm.items() if key != "points"}, stage)
    if "table" in arm:
        table = arm["table"]
        if not isinstance(table, dict):
            raise ValueError("invalid MTG arm table")
        for key in ("inverters", "released", "unqualified_legacy"):
            if key in table and (not isinstance(table[key], dict) or set(table[key]) - {stage}):
                raise ValueError("contradictory MTG table stage")
    selected = []
    for point in arm["points"]:
        identity = point.get("inverter_id") if isinstance(point, dict) else None
        if not isinstance(identity, str) or not identity.strip() or identity != identity.strip():
            raise ValueError("MTG arm points require explicit stage IDs")
        if identity == stage:
            selected.append(point)
    return selected


def _support_duration(parts):
    return sum((b - a for a, b, _ in parts), timedelta())


def _common_native_support(index, available, arm_points):
    """Select measured blocks by their common whole-delta support, never errors."""
    def contained(a, b, block):
        return any(left <= a and b <= right for left, right in block.support)

    native = [(a, b, part) for a, b, part in index.rows
              if not index.conflicts.overlaps(a, b) and any(contained(a, b, block) for block in available)]
    common, missing = [], []
    missing_by_arm = Counter(dict.fromkeys(ARMS, 0))
    for a, b, part in native:
        actual = part["energy_kwh"] * 3600000 / (b - a).total_seconds()
        absent = [name for name in ARMS if _prediction(arm_points[name], [(a, b, actual)]) is None]
        if absent:
            missing.append((a, b, part))
            missing_by_arm.update(absent)
        else:
            common.append((a, b, part))
    candidates = [[part for part in common if contained(part[0], part[1], block)] for block in available]
    selected = min((parts for parts in candidates if parts),
                   key=lambda parts: (-_support_duration(parts), parts[0][0]),
                   default=[])
    return selected, {
        "forecast_unpaired_deltas": len(missing),
        "forecast_unpaired_seconds": _support_duration(missing).total_seconds(),
        "forecast_unpaired_kwh": sum(part["energy_kwh"] for _, _, part in missing),
        "forecast_missing_by_arm": dict(missing_by_arm),
        "unselected_common_seconds": (_support_duration(common) - _support_duration(selected)).total_seconds(),
    }


def _summary(rows):
    """Task-weighted descriptive energy errors, never a statistical acceptance."""
    comparisons = {}
    for reference in ("no_profile", "output_raw"):
        differences = [abs(row["arms"]["output_mtg"]["energy_bias_kwh"])
                       - abs(row["arms"][reference]["energy_bias_kwh"]) for row in rows]
        comparisons[reference] = {"wins": sum(value < -1e-9 for value in differences),
                                  "losses": sum(value > 1e-9 for value in differences),
                                  "ties": sum(abs(value) <= 1e-9 for value in differences)}
    scores = {}
    duration = sum(row["measured_seconds"] for row in rows)
    for name in ARMS:
        errors = [row["arms"][name]["energy_bias_kwh"] for row in rows]
        scores[name] = {
            "task_energy_mae_kwh": sum(map(abs, errors)) / len(errors) if errors else None,
            "task_energy_bias_kwh": sum(errors) / len(errors) if errors else None,
            "task_energy_rmse_kwh": math.sqrt(sum(error ** 2 for error in errors) / len(errors)) if errors else None,
            "power_mae_w": sum(row["arms"][name]["power_mae_w"] * row["measured_seconds"]
                               for row in rows) / duration if duration else None,
            "power_rmse_w": math.sqrt(sum(row["arms"][name]["power_rmse_w"] ** 2 * row["measured_seconds"]
                                         for row in rows) / duration) if duration else None,
        }
    return {"paired_tasks": len(rows), "measured_seconds": duration, "comparisons": comparisons, "scores": scores}


def monitor(plan, events, measured):
    """Fixed origins in one selected source, identical whole support for all arms."""
    if plan.get("schema") != "mtg-shade-monitor-plan-v1":
        raise ValueError("unsupported MTG monitoring plan")
    as_of, captured = timestamp(plan["as_of"]), timestamp(measured["captured_at"])
    if captured > as_of:
        raise ValueError("measurements were captured after report cutoff")
    measured_rows = {}
    for row in measured["intervals"]:
        for part in expand_interval(row):
            start, end = timestamp(part["start"]), timestamp(part["end"])
            if end <= start or timestamp(part["observed_at"]) < end:
                raise ValueError("invalid native measurement interval")
            finite_number(part["energy_kwh"], "energy", 0)
            measured_rows.setdefault(part["inverter_id"], []).append((start, end, part))
    rows, failures = [], Counter()
    for task in plan["tasks"]:
        cutoff, start, end = (timestamp(task[key]) for key in ("cutoff", "start", "end"))
        stage = task["inverter_id"]
        if (start < cutoff or end <= start or not isinstance(stage, str)
                or not stage.strip() or stage != stage.strip()):
            raise ValueError("invalid fixed forecast task")
        planned_identity = task.get("history_fingerprint")
        if planned_identity is not None and not _sha256(planned_identity):
            raise ValueError("invalid planned physical history fingerprint")
        if cutoff > as_of:
            rows.append({**task, "status": "origin_not_reached", "arms": {}})
            failures["origin_not_reached"] += 1
            continue
        # CLI events are already source-selected. Select its latest attempt
        # before inspecting stage/configuration, never rescue a removed stage.
        candidates = [event for event in events if timestamp(event["received_at"]) <= cutoff]
        event = latest_received_event(candidates)
        row = {**task, "status": "missing_forecast", "arms": {}}
        rows.append(row)
        if event is None:
            failures[row["status"]] += 1
            continue
        payload = event["payload"]
        mtg = payload.get("mtg_shade")
        row.update(event_id=event["event_id"], issued_at=payload["issued_at"], received_at=event["received_at"])
        site = SiteConfig.from_dict(payload["site"])
        physical_identity = config_fingerprints(site)[1]
        row["forecast_history_fingerprint"] = physical_identity
        inverter = next((inv for inv in site.inverters if inv.id == stage), None)
        software = payload.get("software")
        producer = software.get("source_sha256") if isinstance(software, dict) else None
        if inverter is None:
            row["status"] = "latest_forecast_has_no_target_stage"
        elif not isinstance(mtg, dict) or mtg.get("inverter_id") != stage or set(mtg.get("arms", {})) != set(ARMS):
            row["status"] = "latest_forecast_has_no_mtg_arms"
        elif planned_identity is None:
            row["status"] = "unknown_planned_measurement_identity"
        elif planned_identity != physical_identity:
            row["status"] = "contradictory_forecast_measurement_identity"
        elif not inverter.energy_entity_id or not _sha256(producer):
            row["status"] = "unknown_forecast_measurement_identity"
        elif end > as_of:
            row["status"] = "target_not_finished"
        elif stage not in measured_rows:
            row["status"] = "missing_measurements"
        else:
            if "configuration" in mtg:
                if not isinstance(mtg["configuration"], dict):
                    raise ValueError("invalid MTG configuration metadata")
                _metadata_stage(mtg["configuration"], stage)
            if any(key in mtg and mtg[key] != value for key, value in (
                    ("output_type", inverter.output_type), ("measurement_boundary", inverter.measurement_boundary))):
                raise ValueError("contradictory MTG output boundary")
            arm_points = {name: _arm_points(mtg["arms"][name], stage) for name in ARMS}
            row["foreign_arm_points"] = {name: len(mtg["arms"][name]["points"]) - len(points)
                                         for name, points in arm_points.items()}
            expected = {"schema": 1, "energy_entity_id": inverter.energy_entity_id,
                        "config_sha256": hashlib.sha256(canonical_bytes(payload["site"])).hexdigest(),
                        "producer_sha256": producer}
            bound, source_bound, identity_counts, identity_reasons = [], [], Counter(), set()
            rejected_energy = 0
            for a, b, part in measured_rows[stage]:
                # Preserve the index's original future/conflict diagnostics.
                # Future or unrelated pins cannot invalidate this task's past.
                if b <= start or a >= end or timestamp(part["observed_at"]) > as_of:
                    bound.append((a, b, part))
                    source_bound.append((a, b, part))
                    continue
                identity, reason = _measurement_identity(part, expected)
                identity_counts[identity] += 1
                if reason:
                    identity_reasons.add(reason)
                if identity == "matched":
                    source_bound.append((a, b, part))
                    limit = inverter.output_cap_w * 1.1 * (b - a).total_seconds() / 3600000
                    if part["energy_kwh"] > limit:
                        rejected_energy += 1
                    else:
                        bound.append((a, b, part))
            row.update(measurement_identity_counts=dict(identity_counts),
                       measurement_identity_reasons=sorted(identity_reasons),
                       measurement_energy_rejections=rejected_energy)
            index = MeasurementIndex(bound, as_of)
            if rejected_energy:
                # An implausible same-source revision/overlap must not rescue
                # an older valid duplicate when the bad whole delta is removed.
                index.conflicts = MeasurementIndex(source_bound, as_of).conflicts
            available, reasons = blocks(index, start, end)
            reasons.update(identity_reasons)
            if rejected_energy:
                reasons.add("energy_above_bound_output_cap")
            native, forecast_missing = _common_native_support(index, available, arm_points)
            row.update(forecast_missing)
            if forecast_missing["forecast_unpaired_deltas"]:
                reasons.add("missing_common_forecast_support")
            if not native:
                status = ("contradictory_measurement_identity" if identity_counts["contradictory"] else
                          "unknown_measurement_identity" if identity_counts["unknown"] else
                          "implausible_measurements" if rejected_energy else
                          "missing_common_forecast_support" if forecast_missing["forecast_unpaired_deltas"] else
                          "no_whole_valid_measurements")
                row.update(status=status, measurement_reasons=sorted(reasons))
            else:
                # Use whole original pieces, never a mean clipped to task bounds.
                support = [(a, b, part["energy_kwh"] * 3600000 / (b - a).total_seconds()) for a, b, part in native]
                duration_delta = _support_duration(support)
                duration = duration_delta.total_seconds()
                coverage = duration_delta / (end - start)
                actual = sum(part["energy_kwh"] for _, _, part in native)
                scores = {name: _prediction(arm_points[name], support) for name in ARMS}
                if any(value is None for value in scores.values()):
                    raise ValueError("common whole-delta forecast support changed")
                gap = max(((right[0] - left[1]).total_seconds() for left, right in zip(native, native[1:])), default=0)
                if gap > MAX_PARTIAL_MEASUREMENT_GAP_SECONDS:
                    reasons.add("common_forecast_gap_exceeded")
                complete = duration_delta == end - start
                row.update(status="complete" if complete else "partial_support", coverage=coverage,
                    measured_seconds=duration, missing_seconds=(end - start - duration_delta).total_seconds(),
                    actual_kwh=actual, measurement_reasons=sorted(reasons), common_max_gap_seconds=gap,
                    primary_support_eligible=(end - start).total_seconds() >= 1800
                                            and coverage >= .92 and (native[0][0] - start).total_seconds() <= 180
                                            and (end - native[-1][1]).total_seconds() <= 180
                                            and gap <= MAX_PARTIAL_MEASUREMENT_GAP_SECONDS,
                    arms={name: {**value, "energy_bias_kwh": value["forecast_kwh"] - actual}
                          for name, value in scores.items()},
                    frozen_windows={name: mtg["arms"][name]["windows"] for name in ARMS},
                    decisions={name: mtg["arms"][name]["decision"] for name in ARMS})
        failures[row["status"]] += 1
    paired = [row for row in rows if row["arms"]]
    groups = {"complete": [row for row in paired if row["status"] == "complete"],
              "primary": [row for row in paired if row["primary_support_eligible"]],
              "partial": [row for row in paired if row["status"] == "partial_support"]}
    return {"schema": "mtg-shade-monitor-v1", "as_of": plan["as_of"], "planned_tasks": len(rows),
            "paired_tasks": len(paired), "status_counts": dict(failures),
            "support_groups": {name: _summary(group) for name, group in groups.items()},
            "rows": rows, "statistical_acceptance": "not_evaluated",
            "qualification": "native_whole_delta_diagnosis_not_independent_source_certification",
            "warning": "Complete and partial partition paired tasks; primary overlaps both. Scores are task-weighted descriptive diagnostics. "
                       "Each power error compares whole native-delta means once, duration-weighted. "
                       "Identity counts describe expanded available input rows in the task; missing pins are not inferred. "
                       "Overlapping origins are not independent."}


def main(argv=None):
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("plan", type=Path)
    parser.add_argument("--forecast-originals", type=Path, required=True)
    parser.add_argument("--source", required=True)
    parser.add_argument("--measurements", type=Path, required=True)
    parser.add_argument("--output", type=Path, required=True)
    args = parser.parse_args(argv)
    try:
        report = monitor(read_json(args.plan), forecast_events(args.forecast_originals, args.source),
                         read_json(args.measurements))
        write_output(json.dumps(report, ensure_ascii=False, indent=2) + "\n", args.output,
                     args.forecast_originals, (args.plan, args.measurements))
    except (OSError, ValueError, KeyError, TypeError):
        print("MTG monitoring input validation failed.", file=sys.stderr)
        return 2
    print(json.dumps({"planned_tasks": report["planned_tasks"], "paired_tasks": report["paired_tasks"]}))
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
