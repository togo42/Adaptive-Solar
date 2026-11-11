"""Measured support and conservative original-forecast integration.

Independently valid native pieces may support a partially measured target, even
across a tracked interruption. This does not join their counter lineages or add
energy/duration in the missing span. Opaque old rows remain exact-only.
"""
from __future__ import annotations

from dataclasses import dataclass
from datetime import datetime
from bisect import bisect_left
import json
import math

from ..const import (MAX_MEASUREMENT_GAP_SECONDS_PER_HOUR,
                     MAX_MEASUREMENT_SINGLE_GAP_SECONDS, MEASUREMENT_CONTRACT,
                     MAX_MEASUREMENT_PARTS_PER_ROW, MAX_PARTIAL_MEASUREMENT_GAP_SECONDS)
from .models import finite_number, utc_time


@dataclass(frozen=True)
class MeasuredBlock:
    start: datetime
    end: datetime
    energy: float
    observed: datetime
    support: tuple[tuple[datetime, datetime], ...]
    lineage: str | tuple[str, bytes] | None = None
    gap_seconds: float = 0.0

    @property
    def duration(self):
        return sum((b - a).total_seconds() for a, b in self.support)


def _source_binding(row):
    """Exact declared-source cohort, never a physical qualification.

    None is an unpinned native cohort, not a wildcard for a known binding. Keep
    schema/config/producer and any additional declared fields in the identity.
    Minimal historical declarations with just an energy entity remain distinct
    from complete pins; no missing pin is inferred. False excludes malformed
    explicit declarations locally, without rejecting independent valid rows.
    """
    binding = row.get("source_binding")
    if binding is None:
        return None
    if (not isinstance(binding, dict) or not isinstance(binding.get("energy_entity_id"), str)
            or not binding["energy_entity_id"].strip()):
        return False
    try:
        return json.dumps(binding, sort_keys=True, separators=(",", ":"), allow_nan=False).encode()
    except (TypeError, ValueError):
        return False


def continuity(row):
    """Internal phase identity includes explicit source pins, not invented IDs."""
    if row.get("measurement_contract") != MEASUREMENT_CONTRACT:
        return None
    value = row.get("continuity_id")
    source = _source_binding(row)
    if not isinstance(value, str) or not value or source is False:
        return None
    return value if source is None else (value, source)


def expand_interval(row, *, cap_w=None):
    """Recover only genuine recorded delta endpoints from a coalesced row."""
    if ("curtailment_measurement_contract" in row
            and row["curtailment_measurement_contract"] != "non-restored-control-v1"):
        raise ValueError("unsupported curtailment measurement contract")
    parts = row.get("measurement_parts")
    if parts is None:
        return [row]
    if (continuity(row) is None or not isinstance(parts, (list, tuple))
            or not 1 <= len(parts) <= MAX_MEASUREMENT_PARTS_PER_ROW):
        raise ValueError("invalid original measurement parts")
    declared = row.get("energy_kwh")
    if isinstance(declared, bool) or not isinstance(declared, (int, float)) or not math.isfinite(declared) or declared < 0:
        raise ValueError("invalid coalesced measurement energy")
    previous = utc_time(datetime.fromisoformat(row["start"]))
    observed, total, result = None, 0.0, []
    metadata = {key: value for key, value in row.items() if key != "measurement_parts"}
    for index, part in enumerate(parts):
        if not isinstance(part, (list, tuple)) or len(part) != 4:
            raise ValueError("invalid original measurement part")
        start, end, receipt = (utc_time(datetime.fromisoformat(value)) for value in part[:3])
        energy = part[3]
        duration = (end - start).total_seconds()
        if (start != previous or not 0 < duration <= 3600 or receipt < end
                or isinstance(energy, bool) or not isinstance(energy, (float, int)) or not math.isfinite(energy)
                or energy < 0 or cap_w is not None and energy > cap_w * 1.1 * duration / 3600000):
            raise ValueError("invalid original measurement part timing/energy")
        result.append({**metadata, "start": start.isoformat(), "end": end.isoformat(),
                       "observed_at": receipt.isoformat(), "energy_kwh": energy,
                       "boundary_reason": row.get("boundary_reason") if index == 0 else None})
        previous, observed, total = end, max(observed, receipt) if observed is not None else receipt, total + energy
    if (previous != utc_time(datetime.fromisoformat(row["end"]))
            or observed != utc_time(datetime.fromisoformat(row["observed_at"]))
            or not math.isclose(total, row["energy_kwh"], rel_tol=1e-9, abs_tol=1e-9)):
        raise ValueError("original measurement parts do not match the coalesced row")
    return result


def can_follow(block, start, lineage, *, budget_seconds=MAX_MEASUREMENT_GAP_SECONDS_PER_HOUR):
    gap = (start - block.end).total_seconds()
    if gap == 0:
        # Explicitly different monitored phases must never be rejoined, even
        # when timestamp rounding makes their boundary appear identical.
        return block.lineage == lineage
    return (0 < gap <= MAX_MEASUREMENT_SINGLE_GAP_SECONDS
            and lineage is not None and lineage == block.lineage
            and block.gap_seconds + gap <= budget_seconds)


class _SpanIndex:
    """Existence of a half-open overlap in O(log n), including left crossings."""

    def __init__(self, spans):
        self.starts, self.prefix_ends = [], []
        maximum = None
        for start, end in sorted(spans):
            maximum = max(maximum, end) if maximum is not None else end
            self.starts.append(start)
            self.prefix_ends.append(maximum)

    def overlaps(self, start, end):
        position = bisect_left(self.starts, end) - 1
        return position >= 0 and self.prefix_ends[position] > start


class MeasurementIndex:
    """One availability-filtered interval/conflict index per inverter and join.

    Deduplication and the prefix-end sweep see every available interval before
    target clipping. Their overlap regions therefore also protect target edges,
    while future receipts and conflicts outside a target cannot invalidate it.
    """

    def __init__(self, measured, as_of):
        available, conflicts, unfinalized, future = {}, [], [], []
        for start, end, row in measured:
            observed = utc_time(datetime.fromisoformat(row["observed_at"]))
            if observed < end:
                unfinalized.append((start, end))
                continue
            if as_of is not None and observed > as_of:
                future.append((start, end))
                continue
            signature = (row["energy_kwh"], row.get("curtailment_measurement_contract"),
                         continuity(row), row.get("boundary_reason"), row.get("source_binding"))
            previous = available.get((start, end))
            if previous is not None:
                if previous[0] != signature:
                    conflicts.append((start, end))
                if previous[1] <= observed:
                    continue
            available[start, end] = signature, observed, row
        self.rows = [(start, end, row) for (start, end), (_, _, row) in sorted(available.items())]
        self.starts = [start for start, _, _ in self.rows]
        self.prefix_ends = []
        maximum = None
        for start, end, _ in self.rows:
            if maximum is not None and start < maximum:
                conflicts.append((start, min(end, maximum)))
            maximum = max(maximum, end) if maximum is not None else end
            self.prefix_ends.append(maximum)
        self.conflicts = _SpanIndex(conflicts)
        self.unfinalized = _SpanIndex(unfinalized)
        self.future = _SpanIndex(future)


def blocks(index, a, b):
    """Choose whole, conflict-free pieces without filling a target's holes.

    Native v2 rows already exclude the unmeasured reset/invalid/curtailed delta.
    A new phase therefore does not invalidate independent pieces on either side.
    Coverage, missing edges and minimum duration are checked by the caller.
    Legacy rows still require a single uninterrupted, conflict-free target.
    """
    reasons = set()
    conflicting = index.conflicts.overlaps(a, b)
    if conflicting:
        reasons.add("overlapping_measurements")
    if index.unfinalized.overlaps(a, b):
        reasons.add("no_finalized_measurements")
    if index.future.overlaps(a, b):
        reasons.add("observation_not_yet_available")
    first, stop = bisect_left(index.starts, a), bisect_left(index.starts, b)
    if first and index.prefix_ends[first - 1] > a:
        reasons.add("measurement_crosses_target_boundary")
    result, native = [], {}
    for position in range(first, stop):
        start, end, row = index.rows[position]
        if end > b:
            reasons.add("measurement_crosses_target_boundary")
            continue
        energy, observed = row["energy_kwh"], utc_time(datetime.fromisoformat(row["observed_at"]))
        source = _source_binding(row)
        if source is False:
            reasons.add("invalid_measurement_source_binding")
            continue
        lineage, boundary = continuity(row), row.get("boundary_reason")
        # Exclude the WHOLE original delta if any of its support conflicts,
        # including an overlap beyond the target edge. Never trim its energy.
        if index.conflicts.overlaps(start, end) or conflicting and lineage is None:
            continue
        if lineage is not None:
            native.setdefault(source, []).append(MeasuredBlock(start, end, energy, observed, ((start, end),), lineage))
        if (result and boundary is None and can_follow(result[-1], start, lineage,
                budget_seconds=MAX_MEASUREMENT_GAP_SECONDS_PER_HOUR * (b - a).total_seconds() / 3600)):
            previous = result.pop()
            gap = (start - previous.end).total_seconds()
            support = previous.support
            if gap == 0:
                support = (*support[:-1], (support[-1][0], end))
            else:
                support = (*support, (start, end))
            result.append(MeasuredBlock(previous.start, end, previous.energy + energy,
                                        max(previous.observed, observed), support, lineage,
                                        previous.gap_seconds + gap))
        else:
            if result:
                reasons.add("internal_measurement_gap")
            result.append(MeasuredBlock(start, end, energy, observed, ((start, end),), lineage))
    if len(native) > 1:
        reasons.add("incompatible_measurement_source_bindings")
    for cohort in native.values():
        if len(cohort) < 2:
            continue
        support = tuple(span for part in cohort for span in part.support)
        gaps = [(right.start - left.end).total_seconds() for left, right in zip(cohort, cohort[1:])]
        # This is a support union, NOT a new continuity claim. Retain the strict
        # can_follow rule for actual lineage and shifted endpoint windows.
        if max(gaps) <= MAX_PARTIAL_MEASUREMENT_GAP_SECONDS:
            result.append(MeasuredBlock(cohort[0].start, cohort[-1].end,
                                        sum(part.energy for part in cohort),
                                        max(part.observed for part in cohort), support,
                                        gap_seconds=sum(gaps)))
    if not result and conflicting:
        return [], {"overlapping_measurements"}
    return result, reasons or (set() if result else {"no_whole_measurement_inside_target"})


def integrate_original(rows, support):
    """Integrate archived cell means/features over measured support only.

    Caller groups a genuine common issue and checks prospective provenance.
    Overlapping/conflicting source cells, incompatible feature schemas and
    missing forecast coverage fail closed; source energy is never measured.
    """
    unique = {}
    for row in rows:
        key = row["start"], row["end"]
        if key in unique and unique[key] != row:
            return None
        unique[key] = row
    cells = sorted((utc_time(datetime.fromisoformat(row["start"])),
                    utc_time(datetime.fromisoformat(row["end"])), row) for row in unique.values())
    used, schema, total = [], None, 0.0
    for a, b in support:
        cursor = a
        for start, end, row in cells:
            if end <= a or start >= b:
                continue
            left, right = max(start, a), min(end, b)
            if left != cursor or right <= left:
                return None
            features = row["features"]
            if schema is None:
                schema = set(features)
            if set(features) != schema or any(isinstance(v, bool) or not isinstance(v, (float, int))
                                               or not math.isfinite(v) for v in features.values()):
                return None
            try:
                finite_number(row["baseline_w"], "original baseline_w", 0, 1e9)
            except (KeyError, ValueError, OverflowError):
                return None
            seconds = (right - left).total_seconds()
            used.append((seconds, row))
            total += seconds
            cursor = right
        if cursor != b:
            return None
    if not total:
        return None
    features = {key: sum(seconds * row["features"][key] for seconds, row in used) / total for key in schema}
    # A degree value is cyclic: 359 and 1 degrees average toward north.
    # Keep the original vector means; only derive the redundant degree value.
    azimuth_vector = {"sun_azimuth_sin", "sun_azimuth_cos"}
    if schema & (azimuth_vector | {"sun_azimuth_deg"}):
        if schema & azimuth_vector:
            if not azimuth_vector <= schema:
                return None
            sine, cosine = features["sun_azimuth_sin"], features["sun_azimuth_cos"]
        else:
            sine = sum(seconds * math.sin(math.radians(row["features"]["sun_azimuth_deg"]))
                       for seconds, row in used) / total
            cosine = sum(seconds * math.cos(math.radians(row["features"]["sun_azimuth_deg"]))
                         for seconds, row in used) / total
        if math.hypot(sine, cosine) <= 1e-12:
            return None
        if "sun_azimuth_deg" in schema:
            features["sun_azimuth_deg"] = round(math.degrees(math.atan2(sine, cosine)) % 360, 9) % 360
    baseline = sum(seconds * row["baseline_w"] for seconds, row in used) / total
    features["baseline_w"] = baseline
    return baseline, features
