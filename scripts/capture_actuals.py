#!/usr/bin/env python3
"""Read-only HA Recorder actuals capture, with explicit quality evidence.

Verified against HA 2026.10.3 recorder/websocket_api.py and statistics.py:
* recorder/statistics_during_period, period=hour, types=[change], units.energy=kWh
* native WebSocket start/end timestamps are UNIX MILLISECONDS; the internal
  Python statistics function returns seconds before the WS adapter multiplies.
* change is interval energy; cumulative sum is never treated as interval energy.

Private mapping below ignored data/:
{"mappings": [{"inverter_id": "roof", "statistic_ids": ["sensor.PRIVATE"]}]}
Several statistic_ids require explicit aggregation, physical measurement
boundary and private boundary evidence, plus identical complete intervals.
Each statistic may be assigned to only one scope.

Optional private quality file:
{"schema_version": 1, "validated": true,
 "provenance": {"source": "verified evidence reference", "validated_at": "...+00:00"},
 "intervals": [{"inverter_id": "roof", "start": "...+00:00", "end": "...+00:00",
                "quality": "valid", "complete_coverage": true,
                "curtailed": false, "counter_reset": false}]}
A quality interval asserts evidence over its ENTIRE duration. Mask truth cannot
be established from the hourly statistics themselves. Unknown coverage,
curtailment or resets never become accepted labels. No mask means raw-only.
Positive release requires the complete hour; negative evidence invalidates
every indivisible Recorder hour it overlaps, at its own quality revision.

Raw responses and masks are retained separately from derived normalization.
Later Recorder corrections remain separate captures. Conflicting revisions
require an explicit archive selection, never implicit last-wins replacement.
"""
from __future__ import annotations

import argparse
import asyncio
from bisect import bisect_left, bisect_right
from datetime import UTC, datetime, timedelta
import fcntl
from fractions import Fraction
import json
import math
import os
from pathlib import Path
import stat
import sys
from urllib.parse import urlsplit, urlunsplit
import uuid

import aiohttp

ROOT = Path(__file__).resolve().parents[1]
if str(ROOT) not in sys.path:
    sys.path.insert(0, str(ROOT))

from scripts.replay_paths import validate_append_output  # noqa: E402

COMMAND = "recorder/statistics_during_period"
ENERGY_FACTORS = {"Wh": 0.001, "kWh": 1.0, "MWh": 1000.0}
# HA EnergyConverter units describe metadata dimensions, not response scaling.
ENERGY_UNITS = frozenset({"J", "kJ", "MJ", "GJ", "mWh", "Wh", "kWh", "MWh", "GWh", "TWh", "cal", "kcal", "Mcal", "Gcal", "thm"})
MAX_DAYS = 32
BOUNDARIES = {"ac_inverter_output", "dc_charge_controller_output", "mixed_output_generation_sum"}
HOURLY_AGGREGATIONS = {"independent_outputs", "shared_output_prelimited"}
BOUNDARY_FIELDS = {"hourly_aggregation", "measurement_boundary", "measurement_boundary_evidence"}
INVALIDATING_QUALITY_REASONS = frozenset({"unverified_measurement_coverage", "unknown_curtailment",
                                        "curtailed", "unknown_counter_reset", "counter_reset"})


class CaptureError(ValueError):
    """A sanitized error safe to print without identifiers or credentials."""


def energy_metadata(meta) -> bool:
    """Validate native/archived units without converting requested changes."""
    if not meta or meta.get("has_sum") is not True or meta.get("unit_class") != "energy":
        return False
    stored = [meta[key] for key in ("statistics_unit_of_measurement", "unit_of_measurement") if key in meta]
    display = [meta["display_unit_of_measurement"]] if "display_unit_of_measurement" in meta else []
    return bool(stored) and all(isinstance(unit, str) and unit in ENERGY_UNITS for unit in stored + display) and len(set(stored)) == 1


def utc(value) -> datetime:
    try:
        parsed = datetime.fromisoformat(value) if isinstance(value, str) else value
        if not isinstance(parsed, datetime) or parsed.tzinfo is None or parsed.utcoffset() is None:
            raise ValueError
        return parsed.astimezone(UTC)
    except (TypeError, ValueError, OverflowError) as exc:
        raise CaptureError("Timestamps must be aware ISO-8601 values") from exc


def target_bounds(start, end) -> tuple[datetime, datetime]:
    start, end = utc(start), utc(end)
    if any(value.minute or value.second or value.microsecond for value in (start, end)):
        raise CaptureError("Targets must use complete UTC hour boundaries")
    if not start < end <= start + timedelta(days=MAX_DAYS, hours=1):
        raise CaptureError("Target range must be positive and at most 32 days plus one DST hour")
    return start, end


def parse_mapping(payload) -> tuple[dict, ...]:
    if not isinstance(payload, dict) or set(payload) != {"mappings"} or not isinstance(payload["mappings"], list) or not payload["mappings"]:
        raise CaptureError("Mapping requires a nonempty mappings list")
    groups, scopes, identifiers = [], set(), set()
    for row in payload["mappings"]:
        if not isinstance(row, dict) or set(row) - BOUNDARY_FIELDS != {"inverter_id", "statistic_ids"}:
            raise CaptureError("Each mapping requires inverter_id and statistic_ids")
        scope, ids = row["inverter_id"], row["statistic_ids"]
        if not isinstance(scope, str) or not scope.strip() or scope != scope.strip() or scope in scopes:
            raise CaptureError("Inverter scopes must be unique nonempty strings")
        if not isinstance(ids, list) or not ids or any(not isinstance(key, str) or not key.strip() or key != key.strip() for key in ids):
            raise CaptureError("statistic_ids must be nonempty strings")
        if len(set(ids)) != len(ids) or identifiers.intersection(ids):
            raise CaptureError("A statistic may be assigned only once")
        if len(ids) > 1 and not BOUNDARY_FIELDS <= row.keys():
            raise CaptureError("Multiple statistics require aggregation, boundary and provenance declarations")
        if "hourly_aggregation" in row and (not isinstance(row["hourly_aggregation"], str)
                or row["hourly_aggregation"] not in HOURLY_AGGREGATIONS):
            raise CaptureError("Unknown hourly aggregation declaration")
        if "measurement_boundary" in row and (not isinstance(row["measurement_boundary"], str)
                or row["measurement_boundary"] not in BOUNDARIES):
            raise CaptureError("Mapping requires a canonical measurement boundary")
        if "measurement_boundary_evidence" in row and ("measurement_boundary" not in row
                or not isinstance(row["measurement_boundary_evidence"], str)
                or not row["measurement_boundary_evidence"].strip()):
            raise CaptureError("Mapping requires nonempty boundary provenance")
        groups.append({**row, "statistic_ids": list(ids)})
        scopes.add(scope)
        identifiers.update(ids)
    return tuple(groups)


def parse_quality(payload, *, normalized_at: datetime) -> tuple[list[dict], dict | None]:
    if payload is None:
        return [], None
    if not isinstance(payload, dict) or set(payload) != {"schema_version", "validated", "provenance", "intervals"}:
        raise CaptureError("Malformed quality evidence envelope")
    provenance = payload["provenance"]
    if type(payload["schema_version"]) is not int or payload["schema_version"] != 1 or payload["validated"] is not True:
        raise CaptureError("Quality evidence must be explicitly validated")
    if not isinstance(provenance, dict) or set(provenance) != {"source", "validated_at"} or not isinstance(provenance["source"], str) or not provenance["source"].strip():
        raise CaptureError("Quality evidence needs a source and validation timestamp")
    validated = utc(provenance["validated_at"])
    if validated > normalized_at:
        raise CaptureError("Quality evidence validation lies in the future")
    if not isinstance(payload["intervals"], list):
        raise CaptureError("Quality intervals must be a list")
    parsed = []
    for row in payload["intervals"]:
        if not isinstance(row, dict) or set(row) != {"inverter_id", "start", "end", "quality", "complete_coverage", "curtailed", "counter_reset"}:
            raise CaptureError("Quality intervals require explicit coverage, curtailment and reset evidence")
        if not isinstance(row["inverter_id"], str) or not row["inverter_id"].strip() or not isinstance(row["quality"], str) or row["quality"] not in {"valid", "invalid", "unknown"}:
            raise CaptureError("Invalid quality interval scope or status")
        if type(row["complete_coverage"]) is not bool or any(value is not None and type(value) is not bool for value in (row["curtailed"], row["counter_reset"])):
            raise CaptureError("Quality flags must be explicit booleans or unknown")
        start, end = utc(row["start"]), utc(row["end"])
        if not start < end <= validated:
            raise CaptureError("Quality evidence must follow its complete measured interval")
        if any(old["inverter_id"] == row["inverter_id"] and start < old["end"] and old["start"] < end for old in parsed):
            raise CaptureError("Quality masks must not overlap for the same inverter")
        parsed.append({**row, "start": start, "end": end})
    return parsed, {**provenance, "validated_at": validated.isoformat()}


def _quality_rejections(mask) -> set[str]:
    """Reject known invalid or uncertain support without assuming a good hour."""
    reasons = set()
    if mask["quality"] != "valid" or mask["complete_coverage"] is not True:
        reasons.add("unverified_measurement_coverage")
    if mask["curtailed"] is None:
        reasons.add("unknown_curtailment")
    elif mask["curtailed"]:
        reasons.add("curtailed")
    if mask["counter_reset"] is None:
        reasons.add("unknown_counter_reset")
    elif mask["counter_reset"]:
        reasons.add("counter_reset")
    return reasons


def _finite(value) -> bool:
    try:
        return not isinstance(value, bool) and isinstance(value, (float, int)) and math.isfinite(value)
    except OverflowError:
        return False


def _json_safe(value):
    """JSON cannot represent NaN/Infinity: preserve them as explicit nulls."""
    if isinstance(value, float) and not math.isfinite(value):
        return None
    if isinstance(value, dict):
        return {key: _json_safe(item) for key, item in value.items()}
    if isinstance(value, list):
        return [_json_safe(item) for item in value]
    return value


def _request(mappings, start, end, unit="kWh") -> dict:
    return {"id": 2, "type": COMMAND, "statistic_ids": sorted({key for row in mappings for key in row["statistic_ids"]}),
            "start_time": (start - timedelta(hours=1)).isoformat(), "end_time": end.isoformat(),
            "period": "hour", "types": ["change"], "units": {"energy": unit}}


def build_raw_capture(metadata, statistics, mappings, start, end, retrieved_at) -> dict:
    """Archive only the selected statistics, preserving original protocol units."""
    mappings = parse_mapping({"mappings": list(mappings)})
    start, end = target_bounds(start, end)
    received = utc(retrieved_at)
    if not isinstance(metadata, list) or not isinstance(statistics, dict):
        raise CaptureError("Recorder metadata and statistics have unexpected shapes")
    selected = {key for mapping in mappings for key in mapping["statistic_ids"]}
    raw = {"request": _request(mappings, start, end), "target_start": start.isoformat(), "target_end": end.isoformat(),
           "mappings": list(mappings), "timestamp_unit": "milliseconds",
           "metadata": [row for row in metadata if isinstance(row, dict) and isinstance(row.get("statistic_id"), str) and row["statistic_id"] in selected],
           "statistics": {key: value for key, value in statistics.items() if key in selected}}
    return {"schema_version": 1, "kind": "ha_actuals", "capture_id": str(uuid.uuid4()), "retrieved_at": received.isoformat(), "raw": _json_safe(raw)}


def normalize_capture(capture, quality=None, *, normalized_at=None) -> dict:
    """Derive ActualRecord dictionaries only from explicit whole-interval evidence.

    The requested extra predecessor hour prevents a change spanning a missing
    Recorder row from being assigned to one later hour. This check alone does
    not establish measurement coverage, so validated quality is also required.
    """
    if not isinstance(capture, dict) or type(capture.get("schema_version")) is not int or capture.get("schema_version") != 1 or capture.get("kind") != "ha_actuals":
        raise CaptureError("Unsupported actual capture schema")
    received = utc(capture.get("retrieved_at"))
    normalized = utc(normalized_at or datetime.now(UTC))
    if normalized < received:
        raise CaptureError("Normalization cannot precede capture receipt")
    raw = capture.get("raw")
    if not isinstance(raw, dict) or raw.get("timestamp_unit") != "milliseconds":
        raise CaptureError("Native Recorder WebSocket timestamps must use milliseconds")
    start, end = target_bounds(raw.get("target_start"), raw.get("target_end"))
    mappings = parse_mapping({"mappings": raw.get("mappings")})
    request = raw.get("request")
    if not isinstance(request, dict):
        raise CaptureError("Missing Recorder request provenance")
    unit = request.get("units", {}).get("energy") if isinstance(request.get("units"), dict) else None
    if not isinstance(unit, str) or unit not in ENERGY_FACTORS or request != _request(mappings, start, end, unit):
        raise CaptureError("Recorder request must explicitly select hourly energy change")
    masks, provenance = parse_quality(quality, normalized_at=normalized)
    metadata, statistics = raw.get("metadata"), raw.get("statistics")
    if not isinstance(metadata, list) or not isinstance(statistics, dict):
        raise CaptureError("Malformed Recorder capture content")
    metadata_by_id = {}
    for row in metadata:
        if not isinstance(row, dict) or not isinstance(row.get("statistic_id"), str) or row["statistic_id"] in metadata_by_id:
            raise CaptureError("Duplicate or malformed Recorder metadata")
        metadata_by_id[row["statistic_id"]] = row
    indexed = {}
    for statistic_id in request["statistic_ids"]:
        rows = statistics.get(statistic_id)
        if rows is None:
            indexed[statistic_id] = {}
            continue
        if not isinstance(rows, list):
            raise CaptureError("Recorder statistic rows must be a list")
        series = {}
        for row in rows:
            if not isinstance(row, dict) or not _finite(row.get("start")) or not _finite(row.get("end")):
                raise CaptureError("Recorder timestamps must be finite native millisecond values")
            try:
                a, b = (datetime.fromtimestamp(row[key] / 1000, UTC) for key in ("start", "end"))
            except (ValueError, OSError, OverflowError) as exc:
                raise CaptureError("Recorder timestamp is invalid") from exc
            if a.minute or a.second or a.microsecond or b - a != timedelta(hours=1) or not start - timedelta(hours=1) <= a < end:
                raise CaptureError("Recorder rows must match requested complete UTC hours")
            if a in series:
                raise CaptureError("Recorder returned duplicate hourly rows")
            series[a] = row
        indexed[statistic_id] = series
    records, excluded = [], []
    hour = start
    while hour < end:
        stop = hour + timedelta(hours=1)
        for mapping in mappings:
            scope = mapping["inverter_id"]
            reasons = set()
            values = []
            if stop > received:
                reasons.add("future_or_unfinished_at_receipt")
            for key in mapping["statistic_ids"]:
                meta, series = metadata_by_id.get(key), indexed[key]
                if not energy_metadata(meta):
                    reasons.add("unverified_energy_metadata")
                row, previous = series.get(hour), series.get(hour - timedelta(hours=1))
                if row is None:
                    reasons.add("missing_statistic_hour")
                else:
                    change = row.get("change")
                    if not _finite(change) or change < 0:
                        reasons.add("invalid_or_negative_change")
                    else:
                        values.append(change * ENERGY_FACTORS[unit])
                if previous is None or not _finite(previous.get("change")) or previous["change"] < 0:
                    reasons.add("missing_or_invalid_predecessor")
            overlapping = [mask for mask in masks if mask["inverter_id"] == scope
                           and mask["start"] < stop and hour < mask["end"]]
            if not any(mask["start"] <= hour and stop <= mask["end"] for mask in overlapping):
                reasons.add("missing_quality_evidence")
            for mask in overlapping:
                # Recorder energy is indivisible: one invalid covered part is
                # enough to invalidate the hour, without inventing its energy.
                reasons.update(_quality_rejections(mask))
            if not reasons - {"curtailed"}:
                energy = sum(values)
                if not math.isfinite(energy) or not math.isfinite(energy * 1000):
                    reasons.add("nonfinite_aggregate_energy")
            if reasons:
                excluded.append({"inverter_id": scope, "start": hour.isoformat(), "end": stop.isoformat(), "reasons": sorted(reasons)})
            else:
                observed = max(received, utc(provenance["validated_at"]))
                records.append({"start": hour.isoformat(), "end": stop.isoformat(), "inverter_id": scope, "power_w": energy * 1000, "observed_at": observed.isoformat(), "curtailed": False})
        hour = stop
    return {**capture, "quality": quality, "normalized_at": normalized.isoformat(),
            "normalization": {"records": records, "excluded": excluded, "quality_provenance": provenance}}


def actual_records_from_captures(captures, *, as_of=None) -> list[dict]:
    """Keep source-revision time separate from evidence availability.

    Raw errors are known at receipt, quality errors only when their evidence is
    known. A late quality check never makes an old raw response a newer source
    revision. For identical accepted values, advance raw receipt and positive
    quality revision independently. Their combined availability bounds
    observed_at; neither a reread nor a late check backdates the evidence.
    A partial negative mask invalidates the whole hour at its quality revision;
    missing evidence or a partial positive mask alone never advances that axis.
    Finite, complete queried raw hours are compared at their raw receipt even
    without positive quality. Conflicting values require explicit selection
    before any qualified label is exposed; raw-only hours never create labels.
    Explicit invalid or changed predecessor values can contradict an earlier
    accepted hour, but unqualified predecessor support never creates a label
    or advances a positive raw revision.
    Fully qualified curtailment-only exclusions become neutral observations,
    including in historical captures. Their raw power is used internally only
    to detect source revisions; exported power is always null. A neutral
    observation never supersedes an energy label or resolves its quality conflict.
    """
    selected = {}
    selected_receipts = {}
    selected_quality = {}
    selected_values = {}
    selected_origins = {}
    qualified_raw_values = {}
    target_raw_values = {}
    invalid_revisions = {}
    predecessors = {}
    negative_quality = {}
    scope_boundaries = {}
    cutoff = utc(as_of) if as_of is not None else None
    for capture in captures:
        if not isinstance(capture, dict) or "normalized_at" not in capture or "normalization" not in capture:
            raise CaptureError("Actual capture must contain explicit normalization")
        verified = normalize_capture(capture, capture.get("quality"), normalized_at=capture["normalized_at"])
        if verified["normalization"] != capture["normalization"]:
            raise CaptureError("Actual records differ from raw capture and quality evidence")
        received = utc(capture["retrieved_at"])
        raw_values = {}
        if cutoff is None or received <= cutoff:
            for mapping in verified["raw"]["mappings"]:
                boundary = mapping.get("measurement_boundary")
                if boundary is not None and scope_boundaries.setdefault(mapping["inverter_id"], boundary) != boundary:
                    raise CaptureError("Conflicting measurement boundaries require explicit archive selection or separate inverter scopes")
            for key, power in _predecessor_revisions(verified):
                predecessors.setdefault(key, []).append((received, power))
            raw_values = dict(_raw_hour_revisions(verified, targets=True))
            for key, power in raw_values.items():
                if power is None:
                    invalid_revisions.setdefault(key, []).append(received)
                else:
                    target_raw_values.setdefault(key, set()).add(power)
        quality_provenance = verified["normalization"]["quality_provenance"]
        quality_validated = utc(quality_provenance["validated_at"]) if quality_provenance else None
        quality_known = max(received, quality_validated) if quality_validated else received
        if quality_validated is not None and (cutoff is None or quality_known <= cutoff):
            # Quality files may cover hours/scopes outside this raw query.
            # Retain their own revisions; apply them only to accepted archive
            # hours after all captures are known, independently of input order.
            for mask in capture["quality"]["intervals"]:
                if _quality_rejections(mask):
                    negative_quality.setdefault(mask["inverter_id"], []).append(
                        (utc(mask["start"]), utc(mask["end"]), quality_validated,
                         _quality_rejections(mask)))
        quality_reasons = INVALIDATING_QUALITY_REASONS | {"missing_quality_evidence"}
        for excluded in verified["normalization"]["excluded"]:
            reasons = set(excluded["reasons"])
            key = (excluded["inverter_id"], excluded["start"], excluded["end"])
            if reasons - quality_reasons and (cutoff is None or received <= cutoff):
                invalid_revisions.setdefault(key, []).append(received)
        for row in [*verified["normalization"]["records"], *_curtailed_records(verified)]:
            if cutoff is not None and utc(row["observed_at"]) > cutoff:
                continue
            key = (row["inverter_id"], row["start"], row["end"])
            # Raw revisions are independent of which control/quality status is
            # preferred below. Never discard their evidence on a status switch.
            values = qualified_raw_values.setdefault(key, set())
            raw_value = raw_values[key]
            values.add(raw_value)
            if len(values) > 1:
                raise CaptureError("Conflicting actual revisions require explicit archive selection")
            record_quality = quality_validated or utc(row["observed_at"])
            origin = (received, record_quality, float(row["power_w"]).hex())
            previous = selected.get(key)
            if previous is not None and row["curtailed"] != previous["curtailed"]:
                # Preserve the existing positive-label/negative-mask contract:
                # a newer negative revision still requires explicit resolution.
                if row["curtailed"]:
                    continue
                selected[key] = dict(row)
                selected_values[key] = raw_value
                selected_origins[key] = origin
                selected_receipts[key] = received
                selected_quality[key] = record_quality
                continue
            if previous is not None:
                if raw_value != selected_values[key] or row["curtailed"] != previous["curtailed"]:
                    raise CaptureError("Conflicting actual revisions require explicit archive selection")
                selected_receipts[key] = max(selected_receipts[key], received)
                selected_quality[key] = max(selected_quality[key], record_quality)
                preferred = row if origin > selected_origins[key] else previous
                selected_origins[key] = max(selected_origins[key], origin)
                selected[key] = {**preferred, "observed_at": max(
                    utc(previous["observed_at"]), utc(row["observed_at"])
                ).isoformat()}
            else:
                selected[key] = dict(row)
                selected_values[key] = raw_value
                selected_origins[key] = origin
                selected_receipts[key] = received
                selected_quality[key] = record_quality
    invalid_quality = _quality_invalidations(selected, negative_quality)
    for key, row in selected.items():
        if any(power != selected_values[key] for power in target_raw_values.get(key, ())):
            raise CaptureError("Conflicting actual revisions require explicit archive selection")
        if (any(stamp >= selected_receipts[key] for stamp in invalid_revisions.get(key, ()))
                or any(stamp >= selected_receipts[key] and (power is None or power != selected_values[key])
                       for stamp, power in predecessors.get(key, ()))
                or key in invalid_quality and invalid_quality[key] >= selected_quality[key]):
            raise CaptureError("A later invalid actual revision conflicts with an accepted interval")
    return [{**selected[key], "power_w": None} if selected[key]["curtailed"] else selected[key]
            for key in sorted(selected)]


def _curtailed_records(verified):
    """Retain only complete, raw-valid hours whose sole exclusion is curtailment.

    Stored normalization stays unchanged. Its exact revalidation above proves
    the metadata, predecessor, whole-hour quality and reset gates. Retain real
    raw means solely for revision comparison, never as evaluation energy.
    """
    excluded = [row for row in verified["normalization"]["excluded"] if row["reasons"] == ["curtailed"]]
    if not excluded:
        return []
    raw = verified["raw"]
    mappings = {row["inverter_id"]: row["statistic_ids"] for row in raw["mappings"]}
    needed = {key for row in excluded for key in mappings[row["inverter_id"]]}
    changes = {key: {row["start"]: row.get("change") for row in raw["statistics"][key]}
               for key in needed}
    factor = ENERGY_FACTORS[raw["request"]["units"]["energy"]]
    observed = max(utc(verified["retrieved_at"]), utc(verified["normalization"]["quality_provenance"]["validated_at"]))
    return [{**{key: row[key] for key in ("inverter_id", "start", "end")},
             "power_w": sum(changes[key][utc(row["start"]).timestamp() * 1000] * factor
                            for key in mappings[row["inverter_id"]]) * 1000,
             "observed_at": observed.isoformat(), "curtailed": True} for row in excluded]


def _predecessor_revisions(verified):
    """Read only explicit native predecessor values already validated above.

    HA resolves the preceding sum separately even at a query's first row;
    change=None is invalid data, not a missing query-context placeholder.
    A missing row or incomplete aggregate alone asserts no contradiction.
    """
    return _raw_hour_revisions(verified, targets=False)


def _raw_hour_revisions(verified, *, targets):
    """Read comparable raw aggregates, without releasing or requalifying labels.

    Target revisions retain all available finite values; predecessor context
    keeps its separate receipt-ordered invalidation/recovery contract.
    Missing members or unverified units provide no comparable aggregate.
    """
    raw = verified["raw"]
    start, end = utc(raw["target_start"]), utc(raw["target_end"])
    if not targets:
        start, end = start - timedelta(hours=1), start
    received = utc(verified["retrieved_at"])
    metadata = {row["statistic_id"]: row for row in raw["metadata"]}
    factor = ENERGY_FACTORS[raw["request"]["units"]["energy"]]
    indexed = {key: {row["start"]: row for row in (raw["statistics"].get(key) or ())}
               for key in raw["request"]["statistic_ids"]}
    result = []
    while start < end:
        stop = start + timedelta(hours=1)
        if stop > received:
            break
        timestamp = start.timestamp() * 1000
        for mapping in raw["mappings"]:
            values, originals, complete, invalid = [], [], True, False
            for statistic in mapping["statistic_ids"]:
                row = indexed[statistic].get(timestamp)
                if row is None:
                    complete = False
                    continue
                change = row.get("change")
                if not _finite(change) or change < 0:
                    invalid = True
                else:
                    values.append(change * factor)
                    originals.append(change)
                if not energy_metadata(metadata.get(statistic)):
                    complete = False
            if invalid:
                power = None
            elif complete:
                power = sum(values) * 1000
                if not math.isfinite(power):
                    power = None
                else:
                    power = _canonical_raw_power(originals, raw["request"]["units"]["energy"])
            else:
                continue
            result.append(((mapping["inverter_id"], start.isoformat(), stop.isoformat()), power))
        start = stop
    return result


def _canonical_raw_power(changes, unit):
    """Compare exact archived decimal operands; never round stored float labels.

    Rational decimal arithmetic avoids a precision limit for long or widely
    separated sums. A different original decimal remains a real revision.
    """
    return sum(Fraction(str(value)) for value in changes) * Fraction(str(ENERGY_FACTORS[unit])) * 1000


def _quality_invalidations(selected, negative_quality):
    """Index only accepted whole hours; never manufacture out-of-query labels."""
    by_scope = {}
    for key in sorted(selected):
        by_scope.setdefault(key[0], []).append(key)
    invalid = {}
    for scope, masks in negative_quality.items():
        keys = by_scope.get(scope, ())
        if not keys:
            continue
        starts, ends = [utc(key[1]) for key in keys], [utc(key[2]) for key in keys]
        for start, end, revision, reasons in masks:
            # Exact boundary contact does not overlap an indivisible hour.
            first, stop = bisect_right(ends, start), bisect_left(starts, end)
            for position in range(first, stop):
                key = keys[position]
                if selected[key]["curtailed"] and reasons == {"curtailed"}:
                    # Consistent negative control evidence cannot invalidate
                    # its own neutral observation; every other defect can.
                    continue
                invalid[key] = max(invalid[key], revision) if key in invalid else revision
    return invalid


def websocket_url(ha_url: str) -> str:
    try:
        parsed = urlsplit(ha_url)
        if parsed.scheme not in {"http", "https", "ws", "wss"} or not parsed.hostname or parsed.username or parsed.password or parsed.query or parsed.fragment:
            raise ValueError
        _ = parsed.port
        path = parsed.path.rstrip("/")
        if not path.endswith("/api/websocket"):
            path += "/api/websocket"
        return urlunsplit(("wss" if parsed.scheme in {"https", "wss"} else "ws", parsed.netloc, path, "", ""))
    except (ValueError, TypeError) as exc:
        raise CaptureError("HA_URL must be a base URL without credentials or query") from exc


async def capture_actuals(ha_url, token, mappings, start, end, *, timeout=30, session=None) -> dict:
    """Fetch only metadata and hourly change; never mutate HA state or statistics."""
    if not isinstance(token, str) or not token.strip():
        raise CaptureError("HA_TOKEN is required")
    if not _finite(timeout) or not 0 < timeout <= 120:
        raise CaptureError("Timeout must be between zero and 120 seconds")
    mappings = parse_mapping({"mappings": list(mappings)})
    start, end = target_bounds(start, end)
    if end > datetime.now(UTC):
        raise CaptureError("Actual capture target must already have ended")
    url = websocket_url(ha_url)

    async def request(client):
        async with asyncio.timeout(timeout):
            async with client.ws_connect(url, max_msg_size=8 * 1024 * 1024) as ws:
                hello = await ws.receive_json()
                if not isinstance(hello, dict) or hello.get("type") != "auth_required":
                    raise CaptureError("Unexpected HA authentication handshake")
                await ws.send_json({"type": "auth", "access_token": token})
                auth = await ws.receive_json()
                if not isinstance(auth, dict) or auth.get("type") != "auth_ok":
                    raise CaptureError("HA authentication failed")
                async def command(payload):
                    await ws.send_json(payload)
                    response = await ws.receive_json()
                    received = datetime.now(UTC)
                    if not isinstance(response, dict) or response.get("type") != "result" or type(response.get("id")) is not int or response["id"] != payload["id"] or response.get("success") is not True or "result" not in response:
                        raise CaptureError("HA read-only Recorder request failed")
                    return response["result"], received
                metadata, _ = await command({"id": 1, "type": "recorder/list_statistic_ids", "statistic_type": "sum"})
                statistics, received = await command(_request(mappings, start, end))
                capture = build_raw_capture(metadata, statistics, mappings, start, end, received)
                encoded = json.dumps(capture, ensure_ascii=False, allow_nan=False)
                if token in encoded or ha_url in encoded:
                    raise CaptureError("Response contained private connection credentials")
                return capture
    try:
        if session is not None:
            return await request(session)
        async with aiohttp.ClientSession(timeout=aiohttp.ClientTimeout(total=timeout)) as client:
            return await request(client)
    except CaptureError:
        raise
    except (aiohttp.ClientError, TimeoutError, ValueError, TypeError, OverflowError) as exc:
        raise CaptureError("HA actual capture transport failed or exceeded its deadline") from exc


def _validate_output(output, inputs=(), *, descriptor=None, protected_identities=()):
    try:
        return validate_append_output(output, inputs, descriptor=descriptor, protected_identities=protected_identities)
    except ValueError as exc:
        raise CaptureError("Actual capture output must be separate from inputs, programs and hardlink aliases") from exc


def append_capture(output: Path, capture: dict, *, inputs=(), protected_identities=()) -> None:
    protected = _validate_output(output, inputs, protected_identities=protected_identities)
    encoded = (json.dumps(capture, ensure_ascii=False, allow_nan=False) + "\n").encode()
    output.parent.mkdir(parents=True, exist_ok=True)
    descriptor = os.open(output, os.O_RDWR | os.O_APPEND | os.O_CREAT | os.O_NOFOLLOW | os.O_NONBLOCK, 0o600)
    try:
        try:
            fcntl.flock(descriptor, fcntl.LOCK_EX | fcntl.LOCK_NB)
        except BlockingIOError as exc:
            raise CaptureError("Actual capture output is locked by another writer") from exc
        metadata = os.fstat(descriptor)
        if not stat.S_ISREG(metadata.st_mode):
            raise CaptureError("Actual capture output must be a regular file")
        if metadata.st_size and os.pread(descriptor, 1, metadata.st_size - 1) != b"\n":
            raise CaptureError("Existing actual capture ends with an incomplete record")
        _validate_output(output, inputs, descriptor=descriptor, protected_identities=protected)
        position = 0
        while position < len(encoded):
            count = os.write(descriptor, encoded[position:])
            if count <= 0:
                raise CaptureError("Actual capture append was incomplete")
            position += count
        os.fsync(descriptor)
    finally:
        os.close(descriptor)


def _private_path(path: Path) -> Path:
    resolved = path.resolve()
    if not resolved.is_relative_to((ROOT / "data").resolve()):
        raise CaptureError("Private configuration, quality and output must stay below ignored data/")
    return resolved


def main() -> int:
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--config", type=Path, required=True)
    parser.add_argument("--quality", type=Path)
    parser.add_argument("--start", required=True, help="Aware ISO timestamp, complete UTC hour")
    parser.add_argument("--end", required=True, help="Exclusive aware ISO timestamp, complete UTC hour")
    parser.add_argument("--output", type=Path, required=True)
    parser.add_argument("--timeout", type=float, default=30)
    args = parser.parse_args()
    try:
        config = _private_path(args.config)
        # Pin parent aliases before capture; retain the leaf for symlink checks.
        output = args.output.parent.resolve() / args.output.name
        _private_path(output)
        quality_path = _private_path(args.quality) if args.quality else None
        for source in (config, quality_path):
            if source is not None and (source == output or source.exists() and output.exists() and os.path.samefile(source, output)):
                raise CaptureError("Actual capture output must differ from every input")
        inputs = (config, quality_path)
        protected = _validate_output(output, inputs)
        mappings = parse_mapping(json.loads(config.read_text(encoding="utf-8")))
        quality = json.loads(quality_path.read_text(encoding="utf-8")) if quality_path else None
        capture = asyncio.run(capture_actuals(os.environ.get("HA_URL", ""), os.environ.get("HA_TOKEN", ""), mappings, args.start, args.end, timeout=args.timeout))
        normalized = normalize_capture(capture, quality)
        encoded = json.dumps(normalized, ensure_ascii=False, allow_nan=False)
        token = os.environ.get("HA_TOKEN", "")
        if token and token in encoded:
            raise CaptureError("Private credentials must not occur in capture or quality evidence")
        _private_path(output)
        append_capture(output, normalized, inputs=inputs, protected_identities=protected)
    except (CaptureError, OSError, json.JSONDecodeError) as exc:
        print(str(exc) if isinstance(exc, CaptureError) else "Actual capture input/output failed", file=sys.stderr)
        return 2
    result = normalized["normalization"]
    print(f"Actual capture appended: {len(result['records'])} accepted, {len(result['excluded'])} excluded intervals")
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
