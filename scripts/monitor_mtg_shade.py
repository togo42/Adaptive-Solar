#!/usr/bin/env python3
"""Describe three frozen shade arms on whole native measured support, read-only."""
from __future__ import annotations

import argparse
from collections import Counter
import json
import math
from pathlib import Path
import sys

if __package__ in (None, ""):
    sys.path.insert(0, str(Path(__file__).resolve().parents[1]))

from custom_components.adaptive_solar.core.measurement import MeasurementIndex, blocks, expand_interval
from custom_components.adaptive_solar.core.models import finite_number
from custom_components.adaptive_solar.core.replay import timestamp
from scripts.compare_satellite_nowcast import forecast_events, read_json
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
        cursor = start
        for a, b, power in cells:
            if b <= cursor or a >= end:
                continue
            if a > cursor or b <= a:
                return None
            stop = min(b, end)
            seconds = (stop - cursor).total_seconds()
            energy += power * seconds / 3600000
            weighted_errors.append((power - actual_w, seconds))
            cursor = stop
            if cursor == end:
                break
        if cursor != end:
            return None
    duration = sum(seconds for _, seconds in weighted_errors)
    return {"forecast_kwh": energy,
            "power_mae_w": sum(abs(error) * seconds for error, seconds in weighted_errors) / duration,
            "power_rmse_w": math.sqrt(sum(error * error * seconds for error, seconds in weighted_errors) / duration)}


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
    """Fixed origins, latest actual attempt, identical whole support for all arms."""
    if plan.get("schema") != "mtg-shade-monitor-plan-v1":
        raise ValueError("unsupported MTG monitoring plan")
    as_of, captured = timestamp(plan["as_of"]), timestamp(measured["captured_at"])
    if captured > as_of:
        raise ValueError("measurements were captured after report cutoff")
    indexes = {}
    for row in measured["intervals"]:
        for part in expand_interval(row):
            start, end = timestamp(part["start"]), timestamp(part["end"])
            if end <= start or timestamp(part["observed_at"]) < end:
                raise ValueError("invalid native measurement interval")
            finite_number(part["energy_kwh"], "energy", 0)
            indexes.setdefault(part["inverter_id"], []).append((start, end, part))
    indexes = {stage: MeasurementIndex(rows, as_of) for stage, rows in indexes.items()}
    rows, failures = [], Counter()
    for task in plan["tasks"]:
        cutoff, start, end = (timestamp(task[key]) for key in ("cutoff", "start", "end"))
        stage = task["inverter_id"]
        if start < cutoff or end <= start:
            raise ValueError("invalid fixed forecast task")
        if cutoff > as_of:
            rows.append({**task, "status": "origin_not_reached", "arms": {}})
            failures["origin_not_reached"] += 1
            continue
        candidates = [event for event in events if timestamp(event["received_at"]) <= cutoff
                      and any(inv["id"] == stage for inv in event["payload"]["site"]["inverters"])]
        event = max(candidates, key=lambda value: (timestamp(value["received_at"]), value["sequence"]), default=None)
        row = {**task, "status": "missing_forecast", "arms": {}}
        rows.append(row)
        if event is None:
            failures[row["status"]] += 1
            continue
        payload = event["payload"]
        mtg = payload.get("mtg_shade")
        row.update(event_id=event["event_id"], issued_at=payload["issued_at"], received_at=event["received_at"])
        if not isinstance(mtg, dict) or mtg.get("inverter_id") != stage or set(mtg.get("arms", {})) != set(ARMS):
            row["status"] = "latest_forecast_has_no_mtg_arms"
        elif end > as_of:
            row["status"] = "target_not_finished"
        elif stage not in indexes:
            row["status"] = "missing_measurements"
        else:
            available, reasons = blocks(indexes[stage], start, end)
            block = max(available, key=lambda value: (value.duration, -value.start.timestamp()), default=None)
            if block is None:
                row.update(status="no_whole_valid_measurements", measurement_reasons=sorted(reasons))
            else:
                # Use whole original pieces, never a mean clipped to task bounds.
                native = [(a, b, part) for a, b, part in indexes[stage].rows
                          if any(sa <= a and b <= sb for sa, sb in block.support)
                          and not indexes[stage].conflicts.overlaps(a, b)]
                support = [(a, b, part["energy_kwh"] * 3600000 / (b - a).total_seconds()) for a, b, part in native]
                duration = sum((b - a).total_seconds() for a, b, _ in support)
                coverage = duration / (end - start).total_seconds()
                actual = sum(part["energy_kwh"] for _, _, part in native)
                scores = {name: _prediction(mtg["arms"][name]["points"], support) if support else None for name in ARMS}
                if not support or any(value is None for value in scores.values()):
                    row["status"] = "missing_common_forecast_support"
                else:
                    complete = duration == (end - start).total_seconds()
                    row.update(status="complete" if complete else "partial_support", coverage=coverage,
                        measured_seconds=duration, missing_seconds=(end - start).total_seconds() - duration,
                        actual_kwh=actual, measurement_reasons=sorted(reasons),
                        primary_support_eligible=(end - start).total_seconds() >= 1800
                                                and coverage >= .92 and (block.start - start).total_seconds() <= 180
                                                and (end - block.end).total_seconds() <= 180,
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
                       "Power errors use native piece means, not instantaneous power; overlapping origins are not independent."}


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
