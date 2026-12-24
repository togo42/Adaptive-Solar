"""HA coordination, prospective feature archive and measured energy intervals."""
from __future__ import annotations

import asyncio
from copy import deepcopy
from dataclasses import dataclass, replace
from datetime import UTC, datetime, time, timedelta
from zoneinfo import ZoneInfo
from bisect import bisect_left, bisect_right
from collections import Counter, defaultdict
import json
import hashlib
import logging
import math
import os
from threading import get_ident
from time import perf_counter
from pathlib import Path
from typing import Any, Mapping
from uuid import uuid4
from urllib.parse import quote, unquote

from homeassistant.const import EVENT_HOMEASSISTANT_FINAL_WRITE
from homeassistant.core import CoreState, callback
from homeassistant.helpers.event import async_call_later, async_track_state_change_event, async_track_state_report_event
from homeassistant.helpers.storage import Store
from homeassistant.helpers.update_coordinator import DataUpdateCoordinator, UpdateFailed
from homeassistant.util.json import load_json
from homeassistant.util.async_ import run_callback_threadsafe

from . import history_delta
from .const import (
    COUNTER_PLAUSIBILITY_WINDOW_SECONDS, COUNTER_PENDING_WAIT_SECONDS, MEASUREMENT_CONTRACT, DOMAIN, MAX_ARCHIVE_ROWS, MAX_ENERGY_GAP_SECONDS, MAX_TRAINING_ROWS,
    MAX_MEASUREMENT_GAP_SECONDS_PER_HOUR, MAX_MEASUREMENT_SINGLE_GAP_SECONDS, MAX_PARTIAL_MEASUREMENT_GAP_SECONDS,
    RETENTION_DAYS, SENSOR_MAX_AGE_SECONDS, UPDATE_SECONDS, MAX_MEASUREMENT_PARTS, MAX_MEASUREMENT_PARTS_PER_ROW,
    MEASUREMENT_DETAIL_SECONDS,
)
from .core.engine import ForecastEngine, shade_reference_powers
from .core.comparison_archive import ComparisonArchive
from .core.early_bias import EarlyBiasShadow
from .core.fit_cache import FitCache
from .core.learning import (MAX_MEASUREMENT_EDGE_SECONDS, MIN_MEASUREMENT_COVERAGE,
                            MIN_TRAINING_SECONDS, ResidualLearner, _input_rejection,
                            _valid_output_cap, _valid_shade_factor, _vector, feature_regime,
                            ghi_feature_values, lead_bin)
from .core.measurement import MeasurementIndex, MeasuredBlock, blocks as measured_blocks, can_follow, continuity, expand_interval, integrate_original
from .core.models import ForecastPoint, Observation, SiteConfig, TrainingSample, midpoint_lead_hours, utc_time
from .core.nowcast import PowerObservationHistory
from .core.rejection import RejectionDetails, detail_time
from .core.training_cache import JoinCache, JoinState, closed_prefix
from .core.physics import clear_sky_ghi, solar_position
from .core.shade_learning import evaluate_mtg_shade_step, evaluate_shade_step
from .core.mtg_shade import (
    MAX_RAW_FALLBACK, MAX_SATELLITE_AGE, MTG_MODEL, MTG_MODEL_SOURCE_SHA256, MTG_FIT_END,
    MTGSnapshot, read_mtg_handoff,
)
from .core.shading import (
    BEAM_SHADE_STORE_KEY, BeamShadeTable, feature_solar_angles, shade_factors_compatible,
)
from .core.archive import canonical_bytes
from .archive_export import ArchiveExport, CONF_ARCHIVE_EXPORT, json_value, replay_events, software_provenance
from .diagnostic_export import CONF_SOURCE_REPORT_PROFILE, FULL, calculate_night_plan
from .weather import WeatherError
from .snapshots import config_fingerprints, make_snapshot, provenance, validate_snapshot
from .mtg_options import CONF_MTG_SHADE, validate_mtg_options

_LOGGER = logging.getLogger(__name__)

# Independent of site geometry and the HA Store's serialization version. Bump
# when archived baseline/feature semantics change; measurements are independent.
LEARNING_FEATURE_CONTRACT = "beam-shade-table-v1"
CURTAILMENT_MEASUREMENT_CONTRACT = "non-restored-control-v1"


def _fit_time_rejection(row: TrainingSample, as_of: datetime, output_caps: Mapping[str, float]) -> str | None:
    if row.observed_at > as_of:
        return "observation_not_yet_available"
    # A qualified source cell can extend up to one allowed edge past the
    # measured support. Reuse the learner gate for rows close to that boundary.
    if (as_of - row.end).total_seconds() > MAX_MEASUREMENT_EDGE_SECONDS:
        return None
    reason = _input_rejection(row, as_of, _vector(row.features), _valid_shade_factor(row.features),
                              _valid_output_cap(row.features, output_caps.get(row.inverter_id)))
    return reason if reason == "target_not_yet_completed" else None


def state_number(state, now: datetime, kind: str, *, max_age: int = SENSOR_MAX_AGE_SECONDS,
                 reported_at: datetime | None = None) -> float | None:
    """Read fresh finite HA values with explicit units; no assumed W/kWh."""
    if state is None or state.state in ("unknown", "unavailable"):
        return None
    if state.attributes.get("restored"):
        return None
    if isinstance(state.state, bool):
        return None
    if kind == "irradiance":
        max_age = min(max_age, 300)
    stamp = reported_at or getattr(state, "last_reported", None) or state.last_updated
    if stamp.tzinfo is None or not 0 <= (now - stamp).total_seconds() <= max_age:
        return None
    try:
        value = float(state.state)
    except (TypeError, ValueError):
        return None
    if not math.isfinite(value):
        return None
    unit = state.attributes.get("unit_of_measurement")
    if not isinstance(unit, str):
        return None
    factors = {
        "power": {"W": 1, "kW": 1000, "MW": 1000000},
        "energy": {"Wh": 0.001, "kWh": 1, "MWh": 1000},
        "wind": {"m/s": 1, "km/h": 1 / 3.6, "mph": 0.44704, "kn": 0.514444444},
        "irradiance": {"W/m²": 1, "W/m2": 1, "kW/m²": 1000, "kW/m2": 1000},
    }
    if kind == "temperature":
        if unit == "°C":
            result = value
        elif unit == "°F":
            result = (value - 32) * 5 / 9
        elif unit == "K":
            result = value - 273.15
        else:
            return None
        return result if -100 <= result <= 70 else None
    if unit not in factors.get(kind, {}):
        return None
    result = value * factors[kind][unit]
    if not math.isfinite(result) or result < 0 or (kind == "wind" and result > 150) or (kind == "irradiance" and result > 1600):
        return None
    return result


class EnergyIntervalTracker:
    """Only uninterrupted non-curtailed meter differences form training labels.

    Anchors are deliberately never restored after a restart. There is no evidence
    of availability/curtailment during downtime. Whole cross-hour deltas remain
    stored, but only support targets containing them without an invented split.
    """

    def __init__(self) -> None:
        self.anchors: dict[str, tuple[datetime, float]] = {}
        self.pending: dict[str, tuple[datetime, float]] = {}
        self.dirty: set[str] = set()
        self.events: dict[str, Counter] = defaultdict(Counter)
        self.last_outcome: dict[str, str] = {}
        self.lineage: dict[str, str] = {}
        self.boundary_reason: dict[str, str] = {}

    def _break(self, inverter_id: str, reason: str) -> None:
        self.lineage[inverter_id] = uuid4().hex
        self.boundary_reason[inverter_id] = reason

    def note(self, inverter_id: str, outcome: str) -> None:
        """Transient event counts explain gating; they are never measured hours."""
        self.events[inverter_id][outcome] += 1
        self.last_outcome[inverter_id] = outcome

    def invalidate(self, inverter_id: str, reason: str = "curtailment_invalidated") -> None:
        self.pending.pop(inverter_id, None)
        self.dirty.add(inverter_id)
        self._break(inverter_id, reason)
        self.note(inverter_id, reason)

    def record(self, inverter_id: str, time: datetime, energy_kwh: float | None, safe: bool, cap_w: float, *, observed_at: datetime | None = None) -> dict | None:
        previous = self.anchors.get(inverter_id)
        latest = self.pending.get(inverter_id, previous)
        # Delayed or duplicate states cannot revise the measurement lineage or
        # consume a pending availability/curtailment invalidation.
        if latest is not None and time <= latest[0]:
            self.note(inverter_id, "nonforward_timestamp")
            return None
        dirty = inverter_id in self.dirty
        self.dirty.discard(inverter_id)
        if energy_kwh is None or not safe:
            self.anchors.pop(inverter_id, None)
            self.pending.pop(inverter_id, None)
            self.dirty.add(inverter_id)
            reason = "blocked_curtailment" if not safe else "invalid_or_unavailable_counter"
            self._break(inverter_id, reason)
            self.note(inverter_id, reason)
            return None
        if previous is None or dirty:
            self.anchors[inverter_id] = (time, energy_kwh)
            self.pending.pop(inverter_id, None)
            if inverter_id not in self.lineage:
                self._break(inverter_id, "restart_or_initial_anchor")
            self.note(inverter_id, "anchor_after_invalidation" if dirty else "initial_anchor")
            return None
        start, before = previous
        duration = (time - start).total_seconds()
        delta = energy_kwh - before
        reset = energy_kwh < latest[1]
        if duration > MAX_ENERGY_GAP_SECONDS or (time - latest[0]).total_seconds() > MAX_ENERGY_GAP_SECONDS or reset:
            reason = ("counter_reset" if reset else "counter_aggregation_timeout"
                      if inverter_id in self.pending and duration > COUNTER_PENDING_WAIT_SECONDS
                      else "measurement_gap")
            self.anchors[inverter_id] = (time, energy_kwh)
            self.pending.pop(inverter_id, None)
            self._break(inverter_id, reason)
            self.note(inverter_id, reason)
            return None
        power = delta * 3600000 / duration
        # Small quantisation tolerance; gross unit mistakes/resets fail closed.
        if power > cap_w * 1.1:
            # Rounding can publish a small energy step milliseconds after an
            # otherwise valid report. Keep the original endpoint temporarily,
            # without emitting energy, and validate the WHOLE delta against a
            # subsequent genuine report. Never clip energy or invent its time.
            # Both time and deferred energy are bounded; large jumps fail now.
            if (duration < COUNTER_PLAUSIBILITY_WINDOW_SECONDS
                    and delta <= cap_w * 1.1 * COUNTER_PLAUSIBILITY_WINDOW_SECONDS / 3600000):
                self.pending[inverter_id] = (time, energy_kwh)
                self.note(inverter_id, "deferred_power_check")
                return None
            self.anchors[inverter_id] = (time, energy_kwh)
            self.pending.pop(inverter_id, None)
            self._break(inverter_id, "power_above_output_cap")
            self.note(inverter_id, "power_above_output_cap")
            return None
        if inverter_id in self.pending:
            self.note(inverter_id, "accepted_deferred_delta")
        self.anchors[inverter_id] = (time, energy_kwh)
        self.pending.pop(inverter_id, None)
        self.note(inverter_id, "accepted_zero_delta" if delta == 0 else "accepted_positive_delta")
        return {"inverter_id": inverter_id, "start": start.isoformat(), "end": time.isoformat(), "observed_at": (observed_at or time).isoformat(), "energy_kwh": delta,
                "measurement_contract": MEASUREMENT_CONTRACT, "continuity_id": self.lineage[inverter_id],
                "boundary_reason": self.boundary_reason.pop(inverter_id, None)}


def lead_bucket(issued_at: datetime, start: datetime, end: datetime) -> int:
    """Exactly the same midpoint lead and boundaries used by the learner."""
    return lead_bin(midpoint_lead_hours(issued_at, start, end))


def _merged_spans(spans):
    """Duration union, so neither origins nor overlapping cells multiply time."""
    merged = []
    for start, end in sorted(set(spans)):
        if merged and start <= merged[-1][1]:
            merged[-1] = (merged[-1][0], max(end, merged[-1][1]))
        else:
            merged.append((start, end))
    return merged


def _unique_seconds(spans) -> float:
    return sum((end - start).total_seconds() for start, end in _merged_spans(spans))


def _paired_forecast_origins(rows, *, slots, forecast_days):
    """Keep common temporal edge origins of adjacent original forecast cells.

    Selection uses only prospective issue/target times and the declared regime.
    Returning whole row pairs preserves an actually issued curve; independent
    per-cell representatives can otherwise delete every common short origin.
    """
    issues = defaultdict(dict)
    for row in rows:
        regime = feature_regime(row["features"])
        if (regime is None or row["features"].get("source_partial_at_issue", 0) != 0
                or row["baseline_w"] <= 0 or row["features"].get("sun_elevation_deg", 0) <= 0):
            continue
        start, end = utc_time(datetime.fromisoformat(row["start"])), utc_time(datetime.fromisoformat(row["end"]))
        issued = utc_time(datetime.fromisoformat(row["issued_at"]))
        if issued <= start:
            issues[row["inverter_id"], issued, regime][start, end] = row
    edges = {}
    centers = (3, 15, 36, 72, (96 + max(96, forecast_days * 24)) / 2)
    for (inverter, issued, regime), cells in issues.items():
        ordered = sorted(cells.items())
        for ((start, end), left), ((next_start, next_end), right) in zip(ordered, ordered[1:]):
            if end != next_start:
                continue
            bucket = lead_bucket(issued, start, end)
            key = inverter, start, end, next_end, regime, bucket
            previous = edges.get(key)
            candidate = issued, left, right
            center = 1.5 if regime == "ghi" and bucket == 0 else centers[bucket]
            def distance(value):
                return abs(midpoint_lead_hours(value[0], start, end) - center), -value[0].timestamp()
            if previous is None:
                edges[key] = candidate, candidate, candidate
            else:
                earliest, latest, middle = previous
                edges[key] = (candidate if issued < earliest[0] else earliest,
                              candidate if issued > latest[0] else latest,
                              candidate if distance(candidate) < distance(middle) else middle)
    selected = {}
    for earliest, latest, middle in edges.values():
        for _, left, right in ((middle,) if slots == 1 else (earliest, latest)):
            for row in (left, right):
                key = row["inverter_id"], row["start"], row["end"], row["issued_at"], feature_regime(row["features"])
                selected[key] = row
    return list(selected.values())


def _measurement_block(index, a, b):
    """Longest qualified block; gap seconds are never measured support."""
    candidates, reasons = measured_blocks(index, a, b)
    return (max(candidates, key=lambda block: (block.duration, -block.start.timestamp()))
            if candidates else None), reasons


def _endpoint_training(archive, measurement_indexes, existing, as_of, shading, output_caps, pending):
    """Additional disjoint hourly windows bounded by genuine meter reports.

    Only v2 monitored lineages qualify. A frozen common issue must cover every
    measured piece; a cell mean may be integrated, a measured delta never split.
    Window selection uses timestamps alone, before looking at forecast errors.
    """
    occupied = defaultdict(list)
    for sample in existing:
        occupied[sample.inverter_id].append((sample.start, sample.end))
    occupied_starts = {}
    for inverter, spans in occupied.items():
        merged = _merged_spans(spans)
        occupied[inverter] = merged
        occupied_starts[inverter] = [start for start, _ in merged]
    sources = defaultdict(list)
    for row in archive:
        sources[row["inverter_id"]].append((utc_time(datetime.fromisoformat(row["start"])),
                                             utc_time(datetime.fromisoformat(row["end"])), row))
    for values in sources.values():
        values.sort(key=lambda item: item[0])
    result = []
    for inverter, index in measurement_indexes.items():
        current = pending.get(inverter)
        source_index, active_sources = 0, []
        source_rows = sources[inverter]
        for start, end, row in index.rows:
            # A bad interval excludes only its own indivisible support. Reset
            # the candidate at that boundary instead of disabling the entire
            # inverter's otherwise independent endpoint windows.
            if continuity(row) is None or index.conflicts.overlaps(start, end):
                current = None
                continue
            lineage = continuity(row)
            observed = utc_time(datetime.fromisoformat(row["observed_at"]))
            # The final endpoint is not known yet. An incremental duration
            # budget would reject early gaps even when the first >=1h window
            # later qualifies. Bound construction by the maximum 75min budget,
            # then check the actual duration before considering any forecasts.
            if current is None or row.get("boundary_reason") is not None or not can_follow(
                    current, start, lineage, budget_seconds=MAX_MEASUREMENT_GAP_SECONDS_PER_HOUR * 4500 / 3600):
                current = MeasuredBlock(start, end, row["energy_kwh"], observed, ((start, end),), lineage)
            else:
                gap = (start - current.end).total_seconds()
                current = MeasuredBlock(current.start, end, current.energy + row["energy_kwh"],
                                        max(current.observed, observed), (*current.support, (start, end)),
                                        lineage, current.gap_seconds + gap)
            elapsed = (current.end - current.start).total_seconds()
            if elapsed < 3600:
                continue
            candidate, current = current, None
            if (elapsed > 4500 or candidate.duration < 3600 * MIN_MEASUREMENT_COVERAGE
                    or candidate.gap_seconds > MAX_MEASUREMENT_GAP_SECONDS_PER_HOUR * elapsed / 3600):
                continue
            position = bisect_left(occupied_starts.get(inverter, []), candidate.end) - 1
            if position >= 0 and occupied[inverter][position][1] > candidate.start:
                continue
            while source_index < len(source_rows) and source_rows[source_index][0] < candidate.end:
                active_sources.append(source_rows[source_index])
                source_index += 1
            active_sources = [part for part in active_sources if part[1] > candidate.start]
            support_ends = [b for _, b in candidate.support]
            forecasts = defaultdict(list)
            for source_start, source_end, source in active_sources:
                # Ignore cells wholly inside a timestamp gap BEFORE checking
                # their issue, regime or features. Only positive measured
                # overlap contributes; binary search avoids a support rescan.
                position = bisect_right(support_ends, source_start)
                if position < len(candidate.support) and candidate.support[position][0] < source_end:
                    forecasts[source["issued_at"], feature_regime(source["features"])].append(source)
            accepted = []
            for (issued_text, regime), relevant in forecasts.items():
                issued = utc_time(datetime.fromisoformat(issued_text))
                if regime is None or issued > candidate.start:
                    continue
                valid = True
                for source in relevant:
                    feat = source["features"]
                    if (issued > utc_time(datetime.fromisoformat(source["start"]))
                            or feat.get("source_partial_at_issue", 0) != 0):
                        valid = False
                        break
                    factor = feat.get("beam_shade_factor", 1.0)
                    if isinstance(factor, bool) or not isinstance(factor, (int, float)) or not 0 <= factor <= 1:
                        valid = False
                        break
                    if shading is not None:
                        angles = feature_solar_angles(feat)
                        current_factor = shading.transmittance(inverter, *angles, as_of=as_of) if angles is not None else 1.0
                        if ((angles is None and shading.filled_bins(inverter, as_of=as_of) > 0)
                                or not shade_factors_compatible(factor, current_factor)):
                            valid = False
                            break
                integrated = integrate_original(relevant, candidate.support) if valid else None
                if integrated is None:
                    continue
                baseline, features = integrated
                # Regime is categorical. Averaging must never manufacture it.
                if feature_regime(features) != regime:
                    continue
                factors = [source["features"].get("beam_shade_factor", 1.0) for source in relevant]
                if factors and not shade_factors_compatible(min(factors), max(factors)):
                    continue
                features.update(lead_hours=midpoint_lead_hours(issued, candidate.start, candidate.end),
                                target_duration_seconds=elapsed,
                                measurement_coverage_fraction=candidate.duration / elapsed,
                                measurement_edge_fraction=0.0, measurement_edge_seconds=0.0,
                                measurement_gap_seconds=candidate.gap_seconds,
                                measurement_endpoint_window=1.0)
                if output_caps is not None and inverter in output_caps:
                    features.setdefault("output_cap_w", float(output_caps[inverter]))
                accepted.append(TrainingSample(issued, candidate.start, candidate.end, candidate.observed,
                                               inverter, baseline, candidate.energy * 3600000 / candidate.duration,
                                               features, measurement_support=candidate.support))
            if accepted:
                result.extend(accepted)
        pending[inverter] = current
    return result


def join_training(archive: list[dict], intervals: list[dict], *, diagnostics: dict | None = None,
                  as_of: datetime | None = None, shading: BeamShadeTable | None = None,
                  output_caps: Mapping[str, float] | None = None,
                  rejection_details: dict | None = None, _cache: JoinCache | None = None,
                  _restore_caps: Mapping[str, float] | None = None) -> list[TrainingSample]:
    """Join the longest eligible measured block to each forecast cell.

    Coverage >=92%, each edge missing <=180 seconds, and target cells >=30
    minutes are fixed before evaluation. V2 monitored lineages allow bounded
    timestamp gaps, excluded from energy and measured duration. Opaque legacy
    pieces remain exact-only. Early fragments cannot hide a longer valid later
    block; no boundary interpolation or internal gap filling.

    Optional diagnostics count unique original target cells, not forecast
    origins/regimes. Labels received after as_of are excluded before deduping;
    future targets are pending at as_of. Reasons may overlap
    (e.g. missing coverage AND an excessive edge); they are not sample counts.
    A valid cross-hour measurement may support a larger original target cell,
    but may never be clipped to fill an hourly boundary.

    A complete hour needs >=3312 measured seconds, with <=180 missing seconds
    at either edge. MAX_ENERGY_GAP_SECONDS limits a counter delta, not these
    separate alignment gates. Multiple origins reuse the same block selection.
    Disjoint endpoint windows can additionally integrate a genuine common
    archived forecast issue over exactly their measured support.
    """
    state = JoinState()
    origin_count = meter_count = 0
    if _cache is not None:
        # Only the native, cutoff-bound join uses this cache. External callers
        # can pass a live shade table, whose decisions also depend on as_of.
        plan = (closed_prefix(archive, intervals, as_of, output_caps)
                if as_of is not None and shading is None and _restore_caps is None else None)
        prefix = _cache.lookup(plan[0] if plan else None)
        if plan:
            _, origin_count, meter_count = plan
            if prefix is None:
                prefix = JoinState()
                origins = archive[:origin_count]
                _join_part(prefix, origins, intervals[:meter_count], origins, as_of, None, output_caps,
                           collect=True, restore_caps=None)
                _cache.prefix = prefix
            state = prefix.continuation()
    # Direct cells never cross the boundary. An unfinished endpoint window can
    # cross it, so use ALL issued cells and occupied direct samples for that pass.
    _join_part(state, archive[origin_count:], intervals[meter_count:], archive, as_of, shading, output_caps,
               collect=diagnostics is not None or rejection_details is not None, restore_caps=_restore_caps)
    outcomes = state.outcomes
    if diagnostics is not None or rejection_details is not None:
        if diagnostics is not None:
            diagnostics.clear()
        if rejection_details is not None:
            rejection_details.clear()
        inverters = set(state.endpoints) | {row["inverter_id"] for row in archive}
        for inverter in sorted(inverters):
            completed = [(start, end, reasons) for (key, start, end), reasons in outcomes.items()
                         if key == inverter and (as_of is None or end <= as_of)]
            rejected = [(start, end, reasons) for start, end, reasons in completed if "accepted" not in reasons]
            if rejection_details is not None:
                details = RejectionDetails()
                for start, end, reasons in rejected:
                    if start < end:
                        details.add(start, end, reasons)
                details.total = len(rejected)
                rejection_details[inverter] = details.to_dict()
            if diagnostics is None:
                continue
            counts = Counter(reason for _, _, reasons in rejected for reason in reasons)
            count, crossings, spans = state.stored.get(inverter, (0, 0, []))
            seconds = _unique_seconds(state.accepted[inverter])
            diagnostics[inverter] = {
                "count_scope": "unique_target_cells_not_forecast_origins",
                "completed_target_cells": len(completed),
                "pending_target_cells": sum(key == inverter and end > as_of for key, _, end in outcomes) if as_of is not None else 0,
                "accepted_target_cells": sum("accepted" in reasons for _, _, reasons in completed),
                "rejected_target_cells": len(rejected), "rejection_reasons": dict(counts),
                "accepted_unique_measured_seconds": seconds, "accepted_unique_target_hours": int(seconds // 3600),
                "stored_measurement_intervals": count,
                "stored_unique_measured_seconds": sum((b - a).total_seconds() for a, b in spans),
                "whole_cross_hour_intervals": crossings,
            }
    # Preserve the original ordering: direct cells in archive order followed
    # by endpoint windows in first-seen inverter order and then time order.
    return state.regular + [sample for rows in state.endpoints.values() for sample in rows]


def _join_part(state, archive, intervals, endpoint_archive, as_of, shading, output_caps, *, collect, restore_caps):
    """Continue an exact join at a boundary shared by archive and measurements."""
    by_inverter = {}
    for stored_row in intervals:
        cap = restore_caps[stored_row["inverter_id"]] * 1000 if restore_caps is not None else None
        for row in expand_interval(stored_row, cap_w=cap):
            start, end = utc_time(datetime.fromisoformat(row["start"])), utc_time(datetime.fromisoformat(row["end"]))
            energy = row["energy_kwh"]
            if (end <= start or isinstance(energy, bool) or not isinstance(energy, (int, float))
                    or not math.isfinite(energy) or energy < 0):
                continue
            by_inverter.setdefault(row["inverter_id"], []).append((start, end, row))
    for rows in by_inverter.values():
        rows.sort(key=lambda item: (item[0], item[1]))
    measurement_indexes = {key: MeasurementIndex(rows, as_of) for key, rows in by_inverter.items()}
    samples, seen = state.regular, set()
    for inverter, rows in by_inverter.items():
        state.endpoints.setdefault(inverter, [])
        if collect:
            count, crossings, spans = state.stored.get(inverter, (0, 0, []))
            crossings += sum(end > start.replace(minute=0, second=0, microsecond=0) + timedelta(hours=1)
                             for start, end, _ in rows)
            # Union the spans before summing durations, including adjacent
            # pieces across midnight, to retain the exact floating-point sum.
            state.stored[inverter] = count + len(rows), crossings, _merged_spans(
                spans + [(start, end) for start, end, _ in rows])
    selected_blocks = {}

    def note(target, reason):
        if collect:
            state.outcomes[target].add(reason)

    for row in archive:
        inverter = row["inverter_id"]
        a, b = utc_time(datetime.fromisoformat(row["start"])), utc_time(datetime.fromisoformat(row["end"]))
        issued = utc_time(datetime.fromisoformat(row["issued_at"]))
        target = inverter, a, b
        target_duration = (b - a).total_seconds()
        raw_shade_factor = row["features"].get("beam_shade_factor", 1.0)
        shade_factor_valid = (
            not isinstance(raw_shade_factor, bool)
            and isinstance(raw_shade_factor, (int, float))
            and math.isfinite(float(raw_shade_factor))
            and 0.0 <= float(raw_shade_factor) <= 1.0
        )
        stale_shade = not shade_factor_valid
        if shade_factor_valid and shading is not None:
            angles = feature_solar_angles(row["features"])
            if angles is not None:
                current_factor = shading.transmittance(inverter, angles[0], angles[1], as_of=as_of)
                stale_shade = not shade_factors_compatible(float(raw_shade_factor), current_factor)
            elif shading.filled_bins(inverter, as_of=as_of) > 0 or not shade_factors_compatible(float(raw_shade_factor), 1.0):
                stale_shade = True
        rejected = False
        for condition, reason in ((issued > a, "issued_after_target_start"),
                                  (target_duration < 1800, "target_shorter_than_minimum"),
                                  (row["features"].get("source_partial_at_issue", 0) != 0, "source_partial_at_issue"),
                                  (stale_shade, "stale_beam_shade_baseline")):
            if condition:
                note(target, reason)
                rejected = True
        if rejected:
            continue
        if as_of is not None and b > as_of:
            note(target, "target_not_yet_completed")
            continue
        if target not in selected_blocks:
            index = measurement_indexes.get(inverter)
            selected_blocks[target] = (_measurement_block(index, a, b) if index is not None
                                       else (None, {"no_whole_measurement_inside_target"}))
        selected, reasons = selected_blocks[target]
        for reason in reasons:
            note(target, reason)
        if selected is None:
            continue
        start, stop, energy, observed = selected.start, selected.end, selected.energy, selected.observed
        duration = selected.duration
        coverage = duration / target_duration
        edge_seconds = max((start - a).total_seconds(), (b - stop).total_seconds())
        if (duration < MIN_TRAINING_SECONDS or coverage < MIN_MEASUREMENT_COVERAGE
                or edge_seconds > MAX_MEASUREMENT_EDGE_SECONDS):
            if duration < MIN_TRAINING_SECONDS:
                note(target, "insufficient_measured_duration")
            if coverage < MIN_MEASUREMENT_COVERAGE:
                note(target, "insufficient_measurement_coverage")
            if edge_seconds > MAX_MEASUREMENT_EDGE_SECONDS:
                note(target, "measurement_edge_exceeded")
            continue
        note(target, "accepted")
        if collect and (as_of is None or max(b, observed) <= as_of):
            state.accepted[inverter].update(selected.support)
        key = (inverter, start, stop, issued)
        if key in seen:
            continue
        features = {**row["features"], "lead_hours": midpoint_lead_hours(issued, a, b), "target_duration_seconds": target_duration,
                    "measurement_coverage_fraction": coverage, "measurement_edge_fraction": edge_seconds / target_duration,
                    "measurement_edge_seconds": edge_seconds,
                    "measurement_gap_seconds": selected.gap_seconds}
        if output_caps is not None and inverter in output_caps and "output_cap_w" not in features:
            features["output_cap_w"] = float(output_caps[inverter])
        samples.append(TrainingSample(issued_at=issued, start=start, end=stop, observed_at=observed,
            inverter_id=inverter, baseline_w=row["baseline_w"], actual_w=energy * 3600000 / duration,
            features=features, curtailed=False, measurement_support=selected.support))
        seen.add(key)
    # Shifted windows reuse original forecasts, never regenerate historical
    # physics. They may use only support not already selected by legacy cells.
    extra = _endpoint_training(endpoint_archive, measurement_indexes, samples, as_of, shading, output_caps, state.pending)
    for sample in extra:
        state.endpoints[sample.inverter_id].append(sample)
        target = sample.inverter_id, sample.start, sample.end
        note(target, "accepted")
        if collect:
            state.accepted[sample.inverter_id].update(sample.measurement_support)


@dataclass(frozen=True)
class _RestoredHistory:
    """Private worker result; no live coordinator state is touched in preparation."""
    archive: list[dict]
    intervals: list[dict]
    snapshots: dict[str, dict]
    origins: dict[str, dict]
    shading: BeamShadeTable
    part_count: int
    latest: dict[tuple[str, datetime], tuple[int, dict]]
    pruned: bool


class AdaptiveSolarCoordinator(DataUpdateCoordinator):
    """Refresh cheap local calculations every five minutes, weather hourly."""

    def __init__(self, hass, entry, config: SiteConfig, client) -> None:
        super().__init__(hass, _LOGGER, config_entry=entry, name=DOMAIN, update_interval=timedelta(seconds=UPDATE_SECONDS))
        self.export = ArchiveExport(hass, entry.entry_id,
            enabled=entry.options.get(CONF_ARCHIVE_EXPORT, entry.data.get(CONF_ARCHIVE_EXPORT, False)) is True,
            source_report_profile=entry.options.get(CONF_SOURCE_REPORT_PROFILE, entry.data.get(CONF_SOURCE_REPORT_PROFILE, FULL)))
        if self.export.enabled:
            client.archive_sink = self.export.record
        self._export_fit_samples = []
        self._export_observation_sources = []
        self._export_software = None
        self._shade_session_id = str(uuid4())
        self._shade_step_sequence = 0
        self._shade_previous_step_id = None
        self.site = config
        self.client = client
        self.shading = BeamShadeTable()
        self.engine = ForecastEngine(config, shading=self.shading)
        self.tracker = EnergyIntervalTracker()
        self.archive: list[dict] = []
        self.intervals: list[dict] = []
        self.daily_snapshots: dict[str, dict] = {}
        self.daily_snapshot_provenance: dict[str, dict] = {}
        self._pending_day_start_imports: dict[str, tuple[dict, dict]] = {}
        self._interval_latest: dict[tuple[str, datetime], tuple[int, dict]] = {}
        self._measurement_part_count = 0
        self._history_revision = 0
        self._join_cache = JoinCache()
        self.learner_status: dict = {}
        self.input_quality: dict[str, str] = {}
        self._shade_inputs: dict[str, dict[str, Any]] = {}
        self._power_history = PowerObservationHistory(config.power_nowcast_window_minutes)
        self._unsub = None
        self._unsub_reports = None
        self._measurement_valid_since: dict[str, datetime | None] = {}
        self._measurement_seen_changed: dict[str, datetime] = {}
        self._curtailment_clear_since: dict[str, datetime | None] = {}
        self._curtailment_seen_changed: dict[str, datetime] = {}
        self._curtailment_seen_updated: dict[str, datetime] = {}
        self._curtailment_invalidated_at: dict[str, datetime] = {}
        self._curtailment_tracking_active = False
        self._learner = None
        self._fit_signature = None
        self._fit_as_of: datetime | None = None
        self._training_snapshot: dict | None = None
        self._bias_shadow = None
        self._bias_fit_signature = None
        self.bias_shadow_status: dict = {}
        self._shadow_archive_pending: tuple[ForecastPoint, ...] = ()
        self.resource_diagnostics = {"scope": "since_restart", "fit_count": 0, "fit_reuse_count": 0,
            "fit_failure_count": 0, "last_fit_success_at": None, "last_fit_failure_at": None,
            "fit_error": None, "join_seconds": 0.0, "fit_seconds": 0.0, "forecast_seconds": 0.0}
        self._closing = False
        self._save_pending = False
        self._persistence_active = False
        self._setup_commit_handle = None
        self._store_writable = False
        self._history_storage_status = "not_loaded"
        # Old geometry/bindings must never train a newly configured system.
        self._fingerprint, self._history_fingerprint, self._shade_fingerprint = config_fingerprints(config)
        self._comparison_archive = ComparisonArchive(self._fingerprint, self._history_fingerprint,
                                                    {inv.id: inv.output_cap_w for inv in config.inverters}, config.timezone)
        self._comparison_store = Store(hass, 1, f"{DOMAIN}.{entry.entry_id}.comparison_v1",
                                       serialize_in_event_loop=False)
        self._comparison_store_writable = False
        self._comparison_persistence_active = False
        self._comparison_saved_revision = 0
        self._comparison_save_task = None
        self._comparison_storage_status = "not_loaded"
        self._store = Store(hass, 1, f"{DOMAIN}.{entry.entry_id}.history_v2",
                            atomic_writes=True, serialize_in_event_loop=False)
        self._delta_store = Store(hass, 1, f"{DOMAIN}.{entry.entry_id}.history_delta_v1",
                                  atomic_writes=True, serialize_in_event_loop=False)
        self._checkpoint: history_delta.Checkpoint | None = None
        self._delta_cleanup_pending = False
        self._history_lock = asyncio.Lock()
        self._cancel_history_timer = self._unsub_history_stop = None
        self._legacy_store = Store(hass, 1, f"{DOMAIN}.{entry.entry_id}")
        self._mtg_options = validate_mtg_options(entry.options.get(CONF_MTG_SHADE, entry.data.get(CONF_MTG_SHADE)), config)
        self._mtg_enabled = self._mtg_options.get("enabled", False)
        self._mtg_raw_shading = BeamShadeTable()
        self._mtg_shading = BeamShadeTable()
        self.mtg_shade_status: dict = {"enabled": self._mtg_enabled}
        self._mtg_fallback_since = None
        self._mtg_store = Store(hass, 1, f"{DOMAIN}.{entry.entry_id}.mtg_shade_v1", serialize_in_event_loop=False)
        self._mtg_store_writable = self._mtg_persistence_active = self._mtg_save_pending = False
        self._mtg_storage_status = "disabled" if not self._mtg_enabled else "not_loaded"
        self._mtg_fingerprint = hashlib.sha256(canonical_bytes({
            "shade_fingerprint": self._shade_fingerprint,
            "options": {k: v for k, v in self._mtg_options.items() if k != "enabled"},
            "model": MTG_MODEL, "model_source_sha256": MTG_MODEL_SOURCE_SHA256,
            "contract": "mtg-shade-output-only-v1",
        })).hexdigest()

    async def async_restore(self) -> None:
        """Restore data, not executable model objects or unverified anchors."""
        await self._async_restore_mtg()
        await self._async_restore_comparison()
        self._store_writable = False
        try:
            stored, standalone = await self.hass.async_add_executor_job(self._read_primary_history)
        except Exception as err:
            self._history_storage_status = "invalid_primary_preserved_read_only"
            _LOGGER.warning("Preserving unreadable/unknown Adaptive Solar primary history: %s", type(err).__name__)
            return
        legacy = stored is None
        if legacy:
            self._store_writable = True  # New namespace; legacy is never written.
            self._history_storage_status = "new_primary"
            try:
                stored = await self.hass.async_add_executor_job(self._read_history_store, self._legacy_store)
            except Exception as err:
                # A missing Primary can start neutral. The unreadable legacy
                # source remains untouched and is never treated as evidence.
                self._history_storage_status = "invalid_legacy_preserved_new_primary"
                _LOGGER.warning("Preserving unreadable/unknown Adaptive Solar legacy history: %s", type(err).__name__)
                return
            if stored is None:
                return
            if not isinstance(stored, dict) or stored.get("fingerprint") != self._fingerprint:
                _LOGGER.warning("Retaining incompatible opaque legacy Adaptive Solar history without migration")
                return
        elif (not isinstance(stored, dict) or type(stored.get("history_schema")) is not int or stored["history_schema"] != 2
              or not isinstance(stored.get("history_fingerprint"), str)
              or len(stored["history_fingerprint"]) != 64
              or any(char not in "0123456789abcdef" for char in stored["history_fingerprint"])):
            _LOGGER.warning("Retaining unrecognized Adaptive Solar history without overwriting it")
            self._history_storage_status = "invalid_primary_preserved_read_only"
            return
        else:
            self._store_writable = True
            self._history_storage_status = "recognized_primary"
            if stored["history_fingerprint"] != self._history_fingerprint:
                # A known physical/source change starts a fresh primary only
                # after successful setup; failed reloads preserve the old file.
                self.shading = BeamShadeTable()
                self.engine.shading = self.shading
                # Already issued past/today forecasts are historical records,
                # not training data for the newly configured model. Only the
                # new self-describing provenance can cross this boundary.
                try:
                    snapshots, origins = await self.hass.async_add_executor_job(
                        self._validated_snapshots, stored, False, self.site, self._history_fingerprint)
                    self.daily_snapshots, self.daily_snapshot_provenance = snapshots, origins
                except (KeyError, TypeError, ValueError, OverflowError):
                    self.daily_snapshots, self.daily_snapshot_provenance = {}, {}
                    self._store_writable = False
                    self._history_storage_status = "invalid_primary_preserved_read_only"
                    _LOGGER.warning("Retaining invalid Adaptive Solar day-start provenance")
                return
        compatible_features = (stored.get("fingerprint") == self._fingerprint
                               and stored.get("learning_feature_contract") == LEARNING_FEATURE_CONTRACT)
        if not compatible_features:
            # Legacy features may include restored environmental/power reports
            # or have a different GHI-cohort/weather-time meaning.
            # Keep independently validated meters and actually published daily
            # snapshots, but never reuse those features or a derived learner.
            self._learner = self._fit_signature = None
            self._fit_as_of = None
            self._training_snapshot = None
            self.learner_status = {}
        try:
            restored = await self.hass.async_add_executor_job(
                self._validated_history, stored, compatible_features, self.site,
                self._fingerprint, self._history_fingerprint, self._shade_fingerprint)
            self.archive, self.intervals = restored.archive, restored.intervals
            self.daily_snapshots, self.daily_snapshot_provenance = restored.snapshots, restored.origins
            self.shading = restored.shading
            self.engine.shading = self.shading
            self._measurement_part_count, self._interval_latest = restored.part_count, restored.latest
            if restored.pruned:
                self._history_revision += 1
            if standalone and not legacy and compatible_features:
                # A verified previous-version file is already a checkpoint.
                # Recovery with an overlay will consolidate on the first save.
                self._checkpoint = history_delta.Checkpoint(stored)
        except (KeyError, TypeError, ValueError, OverflowError):
            self.archive, self.intervals, self.daily_snapshots, self._interval_latest = [], [], {}, {}
            self.daily_snapshot_provenance = {}
            self.shading = BeamShadeTable()
            self.engine.shading = self.shading
            self._store_writable = legacy  # Preserve corrupt existing primary.
            self._history_storage_status = ("invalid_legacy_preserved_new_primary" if legacy
                                            else "invalid_primary_preserved_read_only")
            _LOGGER.warning("Ignoring invalid Adaptive Solar history")

    @staticmethod
    def _validated_history(stored, compatible_features, site, fingerprint, history_fingerprint, shade_fingerprint):
        """Validate an exclusively owned payload and prepare all bulk state off-loop."""
        archive = stored.get("archive", []) if compatible_features else []
        intervals = stored.get("intervals", [])
        if not isinstance(archive, list) or not isinstance(intervals, list):
            raise ValueError("invalid history arrays")
        # Reject malformed persistence as a whole rather than let bad rows
        # silently train. Dataclasses enforce timestamp/number validation.
        if len(archive) > MAX_ARCHIVE_ROWS or len(intervals) > MAX_TRAINING_ROWS:
            raise ValueError("history exceeds retention bound")
        part_count = 0
        for row in intervals:
            if not isinstance(row, dict):
                raise ValueError("invalid measurement row")
            if "measurement_parts" in row:
                parts = row["measurement_parts"]
                if not isinstance(parts, (list, tuple)) or not 1 <= len(parts) <= MAX_MEASUREMENT_PARTS_PER_ROW:
                    raise ValueError("invalid original measurement parts")
                part_count += len(parts)
            else:
                part_count += 1
        if part_count > MAX_MEASUREMENT_PARTS:
            raise ValueError("measurement history exceeds original-parts bound")
        caps = {inv.id: inv.output_cap_w / 1000 for inv in site.inverters}
        for row in archive:
            start, end = utc_time(datetime.fromisoformat(row["start"])), utc_time(datetime.fromisoformat(row["end"]))
            if utc_time(datetime.fromisoformat(row["issued_at"])) > start:
                raise ValueError("history was not prospective")
            ForecastPoint(start, end, row["inverter_id"], row["baseline_w"], row.get("power_w", row["baseline_w"]), features=row["features"])
            if (row["inverter_id"] not in caps
                    or max(row["baseline_w"], row.get("power_w", row["baseline_w"])) > caps[row["inverter_id"]] * 1000):
                raise ValueError("forecast history violates output measurement boundary")
        for row in intervals:
            start, end = utc_time(datetime.fromisoformat(row["start"])), utc_time(datetime.fromisoformat(row["end"]))
            observed = utc_time(datetime.fromisoformat(row["observed_at"]))
            energy = row["energy_kwh"]
            if "measurement_contract" in row:
                if (row["measurement_contract"] != MEASUREMENT_CONTRACT
                        or not isinstance(row.get("continuity_id"), str)
                        or len(row["continuity_id"]) != 32
                        or any(char not in "0123456789abcdef" for char in row["continuity_id"])
                        or (row.get("boundary_reason") is not None
                            and (not isinstance(row["boundary_reason"], str) or len(row["boundary_reason"]) > 80))):
                    raise ValueError("invalid measurement lineage")
            if not 0 < (end - start).total_seconds() <= 3600 or observed < end or isinstance(energy, bool) or not isinstance(energy, (float, int)) or not math.isfinite(energy) or energy < 0 or row["inverter_id"] not in caps or energy > caps[row["inverter_id"]] * (end - start).total_seconds() / 3600 * 1.1:
                raise ValueError("invalid measured history")
        # Validate each original part against its cap inside the mandatory
        # cold join. There is no need to expand every row twice on restart.
        join_training(archive, intervals, _restore_caps=caps)
        snapshots, origins = AdaptiveSolarCoordinator._validated_snapshots(stored, True, site, history_fingerprint)
        shade_compatible = (
            stored.get("shade_fingerprint") == shade_fingerprint
            or ("shade_fingerprint" not in stored and stored.get("fingerprint") == fingerprint)
        )
        shading = (BeamShadeTable.from_dict(stored.get(BEAM_SHADE_STORE_KEY), inverter_ids=set(caps))
                   if shade_compatible else BeamShadeTable())
        if shade_compatible and BEAM_SHADE_STORE_KEY in stored:
            value = stored[BEAM_SHADE_STORE_KEY]
            # The optional parser intentionally cold-starts legacy schemas.
            # A malformed current/unknown payload must not masquerade as a
            # writable empty table and erase the original primary on save.
            legacy_shade = isinstance(value, dict) and type(value.get("schema")) is int and value["schema"] in (1, 2)
            if not legacy_shade and shading.to_dict() != value:
                raise ValueError("invalid RAW shade table")
        size = len(archive), len(intervals)
        archive, intervals, part_count, latest = AdaptiveSolarCoordinator._pruned_history(archive, intervals, datetime.now(UTC))
        return _RestoredHistory(archive, intervals, snapshots, origins, shading, part_count, latest,
                                size != (len(archive), len(intervals)))

    async def _async_restore_mtg(self):
        """Independent sibling: option toggles never alter RAW history or hashes."""
        if not self._mtg_enabled:
            return
        self._mtg_store_writable = False
        def restore():
            path = Path(self._mtg_store.path)
            if path.exists() and (not path.is_file() or path.stat().st_size > 8 * 1024 * 1024):
                raise ValueError("invalid MTG Store size/type")
            stored = self._read_history_store(self._mtg_store)
            if stored is None:
                return "new", BeamShadeTable(), BeamShadeTable(), None
            if (type(stored.get("schema")) is not int or stored["schema"] != 1
                    or not isinstance(stored.get("fingerprint"), str) or len(stored["fingerprint"]) != 64
                    or any(c not in "0123456789abcdef" for c in stored["fingerprint"])):
                raise ValueError("unrecognized MTG Store")
            if stored["fingerprint"] != self._mtg_fingerprint:
                return "binding_mismatch_preserved_read_only", BeamShadeTable(), BeamShadeTable(), None
            tables = []
            for key in ("output_raw", "output_mtg"):
                value = stored[key]
                table = BeamShadeTable.from_dict(value, inverter_ids={self._mtg_options["inverter_id"]})
                if table.to_dict() != value:
                    raise ValueError("invalid MTG shade table")
                tables.append(table)
            fallback = stored.get("raw_fallback_since")
            fallback = utc_time(datetime.fromisoformat(fallback)) if fallback is not None else None
            if fallback is not None and fallback > datetime.now(UTC):
                raise ValueError("future MTG fallback clock")
            return "restored", *tables, fallback
        try:
            state, raw, mtg, fallback = await self.hass.async_add_executor_job(restore)
        except Exception as err:
            self._mtg_storage_status = "invalid_preserved_read_only"
            _LOGGER.warning("Preserving invalid MTG shade history: %s", type(err).__name__)
        else:
            self._mtg_raw_shading, self._mtg_shading = raw, mtg
            self._mtg_fallback_since = fallback
            self._mtg_store_writable = state in {"new", "restored"}
            self._mtg_storage_status = state

    @callback
    def _stored_mtg(self):
        self._mtg_save_pending = False
        return {"schema": 1, "fingerprint": self._mtg_fingerprint,
                "model": MTG_MODEL, "fit_last_local_day": MTG_FIT_END,
                "raw_fallback_since": self._mtg_fallback_since.isoformat() if self._mtg_fallback_since else None,
                "output_raw": self._mtg_raw_shading.to_dict(), "output_mtg": self._mtg_shading.to_dict()}

    def _stored_mtg_threadsafe(self):
        if get_ident() == self.hass.loop_thread_id:
            return self._stored_mtg()
        return run_callback_threadsafe(self.hass.loop, self._stored_mtg).result()

    @callback
    def _schedule_mtg_save(self):
        if self._mtg_persistence_active and not self._closing and not self._mtg_save_pending:
            self._mtg_save_pending = True
            self._mtg_store.async_delay_save(self._stored_mtg_threadsafe, 30)

    def _read_primary_history(self):
        primary = self._read_history_store(self._store)
        delta = self._read_history_store(self._delta_store)
        return history_delta.restore(primary, delta), delta is None

    @staticmethod
    def _read_history_store(store):
        """Read each real file once without native load/migration side effects."""
        path = Path(store.path)
        try:
            path.lstat()
        except FileNotFoundError:
            return None  # Only an absent directory entry permits legacy fallback.
        envelope = load_json(str(path))
        minor = envelope.get("minor_version", 1) if isinstance(envelope, dict) else None
        if (not isinstance(envelope, dict) or type(envelope.get("version")) is not int
                or envelope["version"] != store.version or type(minor) is not int
                or minor != store.minor_version or envelope.get("key") != store.key
                or not isinstance(envelope.get("data"), dict)):
            raise ValueError("unrecognized history Store envelope")
        return envelope["data"]

    async def _async_restore_comparison(self) -> None:
        """Read optional large history in a worker, preserving invalid originals."""
        try:
            archive = await self.hass.async_add_executor_job(self._load_comparison)
        except Exception as err:
            self._comparison_storage_status = "invalid_store_preserved_read_only"
            self._comparison_archive.restore_status = "invalid_store_ignored"
            _LOGGER.warning("Preserving invalid optional comparison store: %s", type(err).__name__)
        else:
            self._comparison_store_writable = True
            self._comparison_storage_status = "writable"
            if archive is None:
                return
            if (archive.fingerprint != self._fingerprint or archive.history_fingerprint != self._history_fingerprint
                    or archive.output_caps != {inv.id: inv.output_cap_w for inv in self.site.inverters}
                    or archive.zone.key != self.site.timezone):
                self._comparison_archive.restore_status = "configuration_changed_new_archive"
                return
            self._comparison_archive = archive

    def _load_comparison(self):
        # A direct read is deliberate: Store.async_load renames broken JSON.
        # Preserve the original optional file unchanged, including unknown formats.
        path = Path(self._comparison_store.path)
        try:
            path.lstat()
        except FileNotFoundError:
            return None
        archive = ComparisonArchive.from_dict(self._read_comparison_data())
        archive.prune(datetime.now(UTC))
        return archive

    def _read_comparison_data(self):
        envelope = load_json(self._comparison_store.path)
        if (not isinstance(envelope, dict) or type(envelope.get("version")) is not int
                or envelope["version"] != 1 or type(envelope.get("minor_version")) is not int
                or envelope["minor_version"] != 1 or envelope.get("key") != self._comparison_store.key):
            raise ValueError("unrecognized comparison Store envelope")
        return envelope.get("data")

    @staticmethod
    def _comparison_digest(value):
        # Streaming canonical hashing avoids a second full JSON string copy.
        checksum = hashlib.sha256()
        encoder = json.JSONEncoder(sort_keys=True, separators=(",", ":"), allow_nan=False)
        for chunk in encoder.iterencode(value):
            checksum.update(chunk.encode("utf-8"))
        return checksum.digest()

    def _comparison_payload(self, rows):
        payload = self._comparison_archive.to_dict(rows)
        return payload, self._comparison_digest(payload)

    def _comparison_saved(self, checksum):
        return self._comparison_digest(self._read_comparison_data()) == checksum

    @callback
    def _schedule_comparison_save(self) -> None:
        if (self._comparison_persistence_active and not self._closing
                and self._comparison_archive.revision != self._comparison_saved_revision
                and (self._comparison_save_task is None or self._comparison_save_task.done())):
            self._comparison_save_task = self.hass.async_create_task(
                self._async_save_comparison(), "Adaptive Solar comparison persistence")

    async def _async_save_comparison(self) -> None:
        if not self._comparison_persistence_active or not self._comparison_store_writable:
            return
        try:
            while self._comparison_archive.revision != self._comparison_saved_revision:
                revision = self._comparison_archive.revision
                # Captures never mutate their rows. Freeze the outer sequence
                # before letting a worker copy/export its potentially large body.
                rows = tuple(self._comparison_archive.snapshots)
                payload, checksum = await self.hass.async_add_executor_job(self._comparison_payload, rows)
                await self._comparison_store.async_save(payload)
                if not await self.hass.async_add_executor_job(self._comparison_saved, checksum):
                    raise ValueError("comparison storage readback mismatch")
                self._comparison_saved_revision = revision
                self._comparison_storage_status = "writable"
        except Exception as err:
            self._comparison_storage_status = "write_failed"
            _LOGGER.warning("Optional comparison persistence failed: %s", type(err).__name__)

    def _restore_snapshots(self, stored, *, same_history):
        self.daily_snapshots, self.daily_snapshot_provenance = self._validated_snapshots(
            stored, same_history, self.site, self._history_fingerprint)

    @staticmethod
    def _validated_snapshots(stored, same_history, site, history_fingerprint):
        snapshots, metadata = stored.get("daily_snapshots", {}), stored.get("daily_snapshot_provenance", {})
        curves = stored.get("daily_snapshot_curves", {})
        if not isinstance(curves, dict) or len(curves) > 32:
            curves = {}  # Optional display data cannot invalidate learning history.
        if not isinstance(snapshots, dict) or not isinstance(metadata, dict) or len(snapshots) > 32:
            raise ValueError("invalid snapshots")
        now = datetime.now(UTC)
        today = now.astimezone(ZoneInfo(site.timezone)).date()
        current = provenance(site)
        restored, origins = {}, {}
        for day, snapshot in snapshots.items():
            if isinstance(snapshot, dict) and day in curves:
                snapshot = {**snapshot, "forecast": curves[day]}
            origin = metadata.get(day)
            if origin is None:
                if not same_history:
                    continue  # Opaque old configurations cannot be guessed.
                # Matching physical provenance proves caps/identity, but a
                # weather/observation change may have changed the full hash.
                origin = {**current, "config_fingerprint": stored.get("fingerprint")}
            elif not isinstance(origin, dict):
                raise ValueError("invalid snapshot provenance")
            elif origin.get("site_identity") != current["site_identity"]:
                continue  # Different location/timezone/stage boundary.
            snapshot, origin = validate_snapshot(day, snapshot, origin, site, strict_curve=False)
            target = datetime.fromisoformat(day).date()
            if target < today - timedelta(days=7) or (not same_history and target > today):
                continue
            if target > today and origin["history_fingerprint"] != history_fingerprint:
                continue
            restored[day], origins[day] = snapshot, origin
        return restored, origins

    async def async_restore_day_start(self, day, snapshot, source_site, source_provenance=None):
        """Explicit operator import of one missing historical issued forecast."""
        if not self._persistence_active or self._closing:
            raise ValueError("entry persistence is not writable")
        now = datetime.now(UTC)
        today = now.astimezone(ZoneInfo(self.site.timezone)).date()
        target = datetime.fromisoformat(day).date()
        if (not today - timedelta(days=7) <= target <= today
                or day in self.daily_snapshots or day in self._pending_day_start_imports):
            raise ValueError("only a missing retained historical day may be restored")
        origin = provenance(source_site, source="operator_restore")
        if source_provenance is not None:
            # Validate the supplied issue-time identity, not today's MTG option.
            _, supplied = validate_snapshot(day, snapshot, source_provenance, source_site)
            if any(supplied[key] != value for key, value in provenance(source_site).items() if key != "source"):
                raise ValueError("source configuration does not match original provenance")
            origin = {**supplied, "source": "operator_restore"}
        snapshot, origin = validate_snapshot(day, snapshot, origin, self.site)
        # Serialize imports with both timer and final saves. A second writer
        # must never publish an unverified proposal, including on failure.
        async with self._history_lock:
            if not self._persistence_active or self._closing:
                raise ValueError("entry persistence is not writable")
            today = datetime.now(ZoneInfo(self.site.timezone)).date()
            if not today - timedelta(days=7) <= target <= today or day in self.daily_snapshots:
                raise ValueError("only a missing retained historical day may be restored")
            self._pending_day_start_imports[day] = snapshot, origin
            try:
                # The full checkpoint (including curve and original provenance)
                # is read back and verified before exposing this import.
                await self._async_save_history(force=True)
            finally:
                self._pending_day_start_imports.pop(day, None)
                if self.daily_snapshots.get(day) is snapshot:
                    self.async_update_listeners()

    @callback
    def async_commit_setup(self, *, defer_writes=False) -> None:
        """Enable writes only after first refresh and platform setup succeeded."""
        self._persistence_active = self._store_writable and not self._closing
        self._comparison_persistence_active = self._comparison_store_writable and not self._closing
        self._mtg_persistence_active = self._mtg_store_writable and not self._closing
        if defer_writes:
            # Native ConfigEntry sets LOADED without yielding after our setup
            # returns. A synchronous commit failure can cancel this callback
            # before any export worker or Store delay-save is activated.
            self._setup_commit_handle = self.hass.loop.call_soon(self._async_start_setup_writes)
        else:
            self._async_start_setup_writes()

    @callback
    def _async_start_setup_writes(self) -> None:
        self._setup_commit_handle = None
        if self._closing:
            return
        self.export.activate()
        self._schedule_mtg_save()
        if self._store_writable and not self._closing:
            self._unsub_history_stop = self.hass.bus.async_listen_once(
                EVENT_HOMEASSISTANT_FINAL_WRITE, self._async_final_history)
            self._schedule_save()
        if self._comparison_store_writable and not self._closing:
            self._schedule_comparison_save()

    @callback
    def async_abort_setup(self) -> None:
        """Revoke a deferred commit before platform/coordinator rollback yields."""
        self._closing = True
        self._persistence_active = self._comparison_persistence_active = False
        self._mtg_persistence_active = False
        self._cancel_history_save()
        if self._unsub_history_stop is not None:
            self._unsub_history_stop()
            self._unsub_history_stop = None
        if self._setup_commit_handle is not None:
            self._setup_commit_handle.cancel()
            self._setup_commit_handle = None

    @callback
    def async_start_tracking(self) -> None:
        """Track original meter/control/validity reports; never synthesize energy."""
        started = datetime.now(UTC)
        self._curtailment_tracking_active = True
        for inv in self.site.inverters:
            if inv.measurement_valid_entity_id:
                state = self.hass.states.get(inv.measurement_valid_entity_id)
                self._measurement_valid_since[inv.id] = started if self._measurement_flag_valid(state) else None
                if state is not None:
                    self._measurement_seen_changed[inv.id] = state.last_changed
            if inv.curtailed_entity_id:
                state = self.hass.states.get(inv.curtailed_entity_id)
                self._curtailment_clear_since[inv.id] = started if self._curtailment_flag_clear(state) else None
                if state is not None:
                    self._curtailment_seen_changed[inv.id] = state.last_changed
                    self._curtailment_seen_updated[inv.id] = state.last_updated
        ids = sorted({entity for inv in self.site.inverters for entity in
                      (inv.energy_entity_id, inv.curtailed_entity_id, inv.measurement_valid_entity_id) if entity})
        # The archive observes reports passively. Extend the same subscriptions
        # so a shared raw/control entity is never registered twice.
        if self.export.enabled:
            ids = sorted(set(ids) | self._raw_source_roles().keys())
        if ids:
            self._unsub = async_track_state_change_event(self.hass, ids, self._async_state_changed)
            self._unsub_reports = async_track_state_report_event(self.hass, ids, self._async_state_reported)
        # Wait for the first actual numeric meter event before anchoring. A
        # pre-existing HA state may predate setup and its earlier interval has
        # no monitored availability/curtailment evidence.

    @callback
    def _async_state_changed(self, event) -> None:
        if self._closing:
            return
        entity = event.data["entity_id"]
        now = event.time_fired.astimezone(UTC)
        self._export_source_report(event, now)
        if not self._is_measurement_source(entity):
            return
        for inv in self.site.inverters:
            if entity == inv.measurement_valid_entity_id:
                self._measurement_flag_report(inv, event.data.get("new_state"), now)
            if entity == inv.curtailed_entity_id:
                self._curtailment_flag_report(inv, event.data.get("new_state"), now)
            if entity == inv.energy_entity_id:
                old, new = event.data.get("old_state"), event.data.get("new_state")
                if (old is not None and new is not None
                        and old.attributes.get("unit_of_measurement") != new.attributes.get("unit_of_measurement")):
                    # A unit change reinterprets the held counter value. It
                    # supplies no evidence for a delta across that boundary,
                    # even when both units are valid and the delta fits the cap.
                    self.tracker.invalidate(inv.id, "counter_unit_changed")
                # A forced report advances last_changed even for the same
                # value; an attribute-only update does not prove a measurement.
                if old is None or new is None or old.state != new.state or old.last_changed != new.last_changed:
                    self._record_energy(inv, new, now)
                else:
                    self.tracker.note(inv.id, "attribute_only_update_ignored")
                    if state_number(new, now, "energy", reported_at=new.last_updated) is None:
                        self.tracker.invalidate(inv.id, "counter_attributes_invalidated")
        self._schedule_save()

    @callback
    def _async_state_reported(self, event) -> None:
        if self._closing:
            return
        entity = event.data["entity_id"]
        now = event.time_fired.astimezone(UTC)
        self._export_source_report(event, now)
        if not self._is_measurement_source(entity):
            return
        # HA may mutate new_state.last_reported before this callback runs.
        # The timestamp captured in this event is the actual report boundary.
        stamp = event.data["last_reported"]
        for inv in self.site.inverters:
            if entity == inv.measurement_valid_entity_id:
                self._measurement_flag_report(inv, event.data.get("new_state"), max(now, stamp.astimezone(UTC)))
            if entity == inv.curtailed_entity_id:
                self._curtailment_flag_report(inv, event.data.get("new_state"), max(now, stamp.astimezone(UTC)))
            if entity == inv.energy_entity_id:
                self._record_energy(inv, event.data["new_state"], now, reported_at=stamp)
        self._schedule_save()

    def _is_measurement_source(self, entity):
        return any(entity in (inv.energy_entity_id, inv.curtailed_entity_id, inv.measurement_valid_entity_id)
                   for inv in self.site.inverters)

    def _raw_source_roles(self):
        """Configured roles, including overlaps, with no private HA attributes."""
        roles = defaultdict(dict)
        for role, entity, kind in (("irradiance", self.site.irradiance_entity_id, "irradiance"),
                                   ("temperature", self.site.temperature_entity_id, "temperature"),
                                   ("wind", self.site.wind_entity_id, "wind")):
            if entity:
                roles[entity][role] = kind
        for inv in self.site.inverters:
            for role, entity, kind in ((f"power_{inv.id}", inv.power_entity_id, "power"),
                                       (f"energy_{inv.id}", inv.energy_entity_id, "energy"),
                                       (f"curtailment_{inv.id}", inv.curtailed_entity_id, "control"),
                                       (f"measurement_valid_{inv.id}", inv.measurement_valid_entity_id, "validity")):
                if entity:
                    roles[entity][role] = kind
        if self._mtg_enabled:
            roles[self._mtg_options["power_entity_id"]][f"mtg_output_power_{self._mtg_options['inverter_id']}"] = "power"
        return roles

    @staticmethod
    def _raw_state(state, entity, *, reported_at=None):
        return {"entity_id": entity, "state": state.state if state is not None else None,
                "last_changed": state.last_changed if state is not None else None,
                "last_updated": state.last_updated if state is not None else None,
                "last_reported": reported_at or getattr(state, "last_reported", None),
                "attributes": {key: state.attributes[key] for key in
                               ("unit_of_measurement", "state_class", "restored")
                               if state is not None and key in state.attributes}}

    def _raw_state_snapshot(self, now):
        """Capture immutable scalar fields at the same cutoff as observations."""
        snapshot = {}
        for entity, roles in self._raw_source_roles().items():
            state = self.hass.states.get(entity)
            item = self._raw_state(state, entity)
            quality = {}
            for role, kind in roles.items():
                numeric = kind not in ("control", "validity")
                value = state_number(state, now, kind) if numeric else None
                quality[role] = {"status": self.input_quality.get(role,
                    "valid" if value is not None else "missing_stale_restored_or_invalid" if numeric
                    else "missing" if state is None else "restored" if state.attributes.get("restored") else state.state),
                    "normalized_value": value}
            item["quality"] = quality
            snapshot[entity] = item
        return snapshot

    def _export_source_report(self, event, received):
        if not self.export.enabled:
            return
        state = event.data.get("new_state")
        reported_at = event.data.get("last_reported")
        if reported_at is None and state is not None:
            # HA may mutate last_reported before a state_changed listener runs.
            # last_updated freezes that original update; state_reported carries
            # its own immutable report boundary in the event data above.
            reported_at = state.last_updated
        payload = {**self._raw_state(state, event.data["entity_id"], reported_at=reported_at),
                   "event_type": event.event_type, "event_received_at": received}
        try:
            if self.export.status.get("last_error") is not None:
                self.export.report_policy.marker_ready = False
            try:
                keep = self.export.report_policy.keep(payload, self._raw_source_roles().get(event.data["entity_id"], {}), received)
            except Exception:
                self.export.report_policy.marker_ready = False
                keep = True
            if not keep:
                return
            self.export.record("source_report", payload, received)
        except Exception:
            # Optional diagnostics must never change meter/control processing.
            _LOGGER.debug("Adaptive Solar raw report export failed", exc_info=True)

    @staticmethod
    def _measurement_flag_valid(state) -> bool:
        return state is not None and state.state == "on" and not state.attributes.get("restored")

    def _measurement_validity(self, inv) -> str:
        if not inv.measurement_valid_entity_id:
            return "not_configured"
        state = self.hass.states.get(inv.measurement_valid_entity_id)
        if self._measurement_flag_valid(state):
            return "valid"
        return "invalid" if state is not None and state.state in ("on", "off") else "unknown"

    def _measurement_flag_report(self, inv, state, received: datetime) -> None:
        # Use the event's state, not a newer state already in hass.states: an
        # off/on burst must retain the invalidation independently of ordering.
        if not self._measurement_flag_valid(state):
            self._measurement_valid_since[inv.id] = None
            self.tracker.anchors.pop(inv.id, None)
            self.tracker.invalidate(inv.id, "measurement_validity_invalidated")
        elif self._measurement_valid_since.get(inv.id) is None:
            self._measurement_valid_since[inv.id] = received
        if state is not None:
            self._measurement_seen_changed[inv.id] = state.last_changed
        self.input_quality[f"measurement_valid_{inv.id}"] = self._measurement_validity(inv)

    def _measurement_since(self, inv) -> datetime | None:
        """Original reports must follow monitoring startup and latest recovery.

        Flag on asserts that the external adapter has already resynchronized
        its original counter; it is neither an energy report nor curtailment.
        A cached state cannot establish an unmonitored measurement interval.
        """
        state = self.hass.states.get(inv.measurement_valid_entity_id)
        since = self._measurement_valid_since.get(inv.id)
        if (not self._measurement_flag_valid(state) or since is None
                or state.last_changed != self._measurement_seen_changed.get(inv.id)):
            return None  # a newer on transition is not processed/qualified yet
        return since

    @staticmethod
    def _curtailment_flag_clear(state) -> bool:
        return state is not None and state.state == "off" and not state.attributes.get("restored")

    def _curtailment_status(self, inv) -> str:
        if not inv.curtailed_entity_id:
            return "not_configured"
        state = self.hass.states.get(inv.curtailed_entity_id)
        if state is None or state.attributes.get("restored"):
            return "unknown"
        return {"off": "clear", "on": "active"}.get(state.state, "unknown")

    def _curtailment_safe(self, inv) -> bool:
        return self._curtailment_status(inv) in ("not_configured", "clear")

    def _curtailment_flag_report(self, inv, state, received: datetime) -> None:
        # Use the event's state, not a newer state already in hass.states: an
        # on/off or restored/off burst must retain invalidation independently of ordering.
        if not self._curtailment_flag_clear(state):
            self._curtailment_clear_since[inv.id] = None
            stamp = received
            if state is not None:
                stamp = max(received, state.last_changed.astimezone(UTC), state.last_updated.astimezone(UTC))
            prev_inv = self._curtailment_invalidated_at.get(inv.id)
            self._curtailment_invalidated_at[inv.id] = max(prev_inv, stamp) if prev_inv is not None else stamp
            self.tracker.anchors.pop(inv.id, None)
            self.tracker.invalidate(inv.id, "curtailment_invalidated")
        elif self._curtailment_clear_since.get(inv.id) is None:
            self._curtailment_clear_since[inv.id] = received
        if state is not None:
            self._curtailment_seen_changed[inv.id] = state.last_changed
            self._curtailment_seen_updated[inv.id] = state.last_updated
        self.input_quality[f"curtailment_{inv.id}"] = self._curtailment_status(inv)

    def _curtailment_since(self, inv) -> datetime | None:
        state = self.hass.states.get(inv.curtailed_entity_id)
        if not self._curtailment_flag_clear(state):
            return None
        if not self._curtailment_tracking_active:
            return datetime.min.replace(tzinfo=UTC)
        since = self._curtailment_clear_since.get(inv.id)
        if (since is None
                or state.last_changed != self._curtailment_seen_changed.get(inv.id)
                or state.last_updated != self._curtailment_seen_updated.get(inv.id)):
            return None
        return since

    def _record_energy(self, inv, state, now: datetime, *, reported_at: datetime | None = None) -> None:
        stamp = reported_at or (state.last_updated.astimezone(UTC) if state is not None else now)
        if inv.measurement_valid_entity_id:
            since = self._measurement_since(inv)
            if since is None or stamp <= since:
                self.tracker.anchors.pop(inv.id, None)
                self.tracker.invalidate(inv.id, "blocked_measurement_invalid" if since is None else "counter_predates_measurement_valid")
                return
        value = state_number(state, now, "energy", reported_at=stamp)
        if inv.curtailed_entity_id:
            clear_since = self._curtailment_since(inv)
            invalidated_at = self._curtailment_invalidated_at.get(inv.id)
            curtailment_safe = (
                clear_since is not None
                and stamp >= clear_since
                and (invalidated_at is None or stamp > invalidated_at)
            )
        else:
            curtailment_safe = True
        interval = self.tracker.record(inv.id, stamp, value, curtailment_safe, inv.output_cap_w, observed_at=now)
        if interval is not None:
            if inv.curtailed_entity_id:
                interval["curtailment_measurement_contract"] = CURTAILMENT_MEASUREMENT_CONTRACT
            exported = dict(interval)
            if self.export.enabled and self._export_software is not None:
                exported["source_binding"] = {
                    "schema": 1, "energy_entity_id": inv.energy_entity_id,
                    "config_sha256": hashlib.sha256(canonical_bytes(self.site.to_dict())).hexdigest(),
                    "producer_sha256": self._export_software["source_sha256"],
                }
            self.export.record("qualified_interval", exported, now)
            self._append_interval(interval)

    def _append_interval(self, interval: dict) -> None:
        """Merge adjacent pieces within a UTC hour; retain whole crossings.

        Never split a meter delta across hour boundaries. That would need an
        unobserved within-interval production profile. A missing/blocked piece
        leaves a discontinuity and therefore starts a separate segment.
        """
        start, end = datetime.fromisoformat(interval["start"]), datetime.fromisoformat(interval["end"])
        incoming_parts = len(interval.get("measurement_parts", ())) or 1
        self._measurement_part_count += incoming_parts
        hour = start.replace(minute=0, second=0, microsecond=0)
        if end > hour + timedelta(hours=1):
            # A larger original forecast cell may contain the whole delta.
            # Do not discard measured energy merely because hours divide it.
            self.intervals.append(interval)
            if len(self.intervals) > MAX_TRAINING_ROWS or self._measurement_part_count > MAX_MEASUREMENT_PARTS:
                self._prune(datetime.now(UTC))
            self._history_revision += 1
            return
        key = (interval["inverter_id"], hour)
        position, previous = self._interval_latest.get(key, (len(self.intervals), None))
        if (previous is not None and previous["end"] == interval["start"]
                and previous.get("curtailment_measurement_contract") == interval.get("curtailment_measurement_contract")
                and continuity(previous) == continuity(interval)
                and interval.get("boundary_reason") is None
                and (len(previous.get("measurement_parts", ())) or 1) + incoming_parts <= MAX_MEASUREMENT_PARTS_PER_ROW):
            merged = {**previous, "end": interval["end"], "observed_at": interval["observed_at"], "energy_kwh": previous["energy_kwh"] + interval["energy_kwh"]}
            if continuity(interval) is not None:
                def parts(row):
                    return tuple(row.get("measurement_parts") or
                                 ((row["start"], row["end"], row["observed_at"], row["energy_kwh"]),))
                original = parts(previous)
                incoming = parts(interval)
                compacted = list(original)
                for part in incoming:
                    last = compacted[-1] if compacted else None
                    if (last is not None and last[1] == part[0]
                            and (datetime.fromisoformat(part[1]) - datetime.fromisoformat(last[0])).total_seconds()
                            <= MEASUREMENT_DETAIL_SECONDS):
                        compacted[-1] = (last[0], part[1],
                                         max(datetime.fromisoformat(last[2]), datetime.fromisoformat(part[2])).isoformat(),
                                         last[3] + part[3])
                    else:
                        compacted.append(part)
                merged["measurement_parts"] = tuple(compacted)
                self._measurement_part_count -= len(original) + len(incoming) - len(compacted)
                merged["observed_at"] = max(datetime.fromisoformat(previous["observed_at"]),
                                            datetime.fromisoformat(interval["observed_at"])).isoformat()
            self.intervals[position] = merged
            self._interval_latest[key] = (position, merged)
        else:
            self.intervals.append(interval)
            self._interval_latest[key] = (len(self.intervals) - 1, interval)
            if len(self.intervals) > MAX_TRAINING_ROWS:
                self._prune(datetime.now(UTC))
        if self._measurement_part_count > MAX_MEASUREMENT_PARTS:
            self._prune(datetime.now(UTC))
        self._history_revision += 1

    def _observations(self, now: datetime) -> tuple[Observation, ...]:
        observations = []
        self.input_quality = {}
        self._shade_inputs = {}
        temp_state = self.hass.states.get(self.site.temperature_entity_id) if self.site.temperature_entity_id else None
        wind_state = self.hass.states.get(self.site.wind_entity_id) if self.site.wind_entity_id else None
        ghi_state = self.hass.states.get(self.site.irradiance_entity_id) if self.site.irradiance_entity_id else None
        ghi = state_number(ghi_state, now, "irradiance")
        ghi_time = (
            utc_time(getattr(ghi_state, "last_reported", None) or ghi_state.last_updated)
            if ghi is not None and ghi_state is not None
            else None
        )
        if self.site.irradiance_entity_id:
            self.input_quality["irradiance"] = "valid" if ghi is not None else "ignored:missing_stale_future_or_invalid"
        temp = state_number(temp_state, now, "temperature")
        wind = state_number(wind_state, now, "wind")
        for key, entity, value in (("temperature", self.site.temperature_entity_id, temp), ("wind", self.site.wind_entity_id, wind)):
            if entity:
                self.input_quality[key] = "valid" if value is not None else "missing_stale_or_invalid"
        for inv in self.site.inverters:
            control = self.hass.states.get(inv.curtailed_entity_id) if inv.curtailed_entity_id else None
            control_state = self._curtailment_status(inv)
            self.input_quality[f"curtailment_{inv.id}"] = control_state
            if inv.measurement_valid_entity_id:
                self.input_quality[f"measurement_valid_{inv.id}"] = self._measurement_validity(inv)
            if control_state in ("active", "unknown"):
                # This timestamps the control decision at issue, not a fabricated
                # power measurement. Its value is independently unavailable.
                observations.append(Observation(time=now, inverter_id=inv.id, curtailed=True))
            state = self.hass.states.get(inv.power_entity_id) if inv.power_entity_id else None
            raw_power = state_number(state, now, "power")
            over_cap = raw_power is not None and raw_power > inv.output_cap_w * 1.1
            power = None if over_cap else raw_power
            power_time = (getattr(state, "last_reported", None) or state.last_updated) if state is not None else None
            raw_power_time = utc_time(power_time) if raw_power is not None and power_time is not None else None
            # Current off cannot rehabilitate a report from an earlier active
            # or unknown phase. Attribute-only removal of restored preserves
            # last_changed, so last_updated also bounds the clear phase.
            predates_clear = (raw_power is not None and control_state == "clear"
                              and power_time <= max(control.last_changed, control.last_updated))
            measurement_ignored = None
            if inv.measurement_valid_entity_id:
                since = self._measurement_since(inv)
                if since is None:
                    measurement_ignored = "ignored:measurement_invalid_or_not_monitored"
                elif power_time is not None and power_time <= since:
                    measurement_ignored = "ignored:predates_measurement_valid"
                if measurement_ignored:
                    power = None
            if inv.power_entity_id:
                self.input_quality[f"power_{inv.id}"] = (measurement_ignored or
                    ("ignored:predates_curtailment_clear" if (power is not None and predates_clear) else
                     "valid" if power is not None else "missing_stale_or_invalid"))
            self._shade_inputs[inv.id] = {
                "power_w": raw_power,
                "power_time": raw_power_time,
                "ghi_w_m2": ghi,
                "ghi_time": ghi_time,
                "curtailed_or_invalid": (
                    control_state in ("active", "unknown")
                    or predates_clear
                    or bool(measurement_ignored)
                    or over_cap
                ),
            }
            # Environmental readings carry their original timestamps separately:
            # refreshing a recent temperature must not freshen an old power value.
            if power is not None:
                observations.append(Observation(time=power_time, inverter_id=inv.id, power_w=power,
                                                curtailed=predates_clear or not self._curtailment_safe(inv)))
            for source, key, value in ((temp_state, "temperature_c", temp), (wind_state, "wind_m_s", wind), (ghi_state, "ghi_w_m2", ghi)):
                if value is not None:
                    observations.append(Observation(time=getattr(source, "last_reported", None) or source.last_updated, inverter_id=inv.id, **{key: value}))
        if self.site.power_nowcast_window_minutes:
            phases = {inv.id: (
                self._curtailment_status(inv), self._curtailment_invalidated_at.get(inv.id),
                self._curtailment_clear_since.get(inv.id), self._measurement_valid_since.get(inv.id),
            ) for inv in self.site.inverters}
            return self._power_history.update(observations, now, phases)
        return tuple(observations)

    @staticmethod
    def _evaluate_beam_shade_stage(config: SiteConfig, inv, forecasts, now: datetime,
                                   observations: tuple[Observation, ...],
                                   shading: BeamShadeTable,
                                   stage_input: dict[str, Any] | None = None,
                                   *, decision_sink=None) -> dict[str, Any]:
        decision = evaluate_shade_step(
            config, inv, forecasts, now, observations, shading, stage_input,
            solar_position_fn=solar_position, clear_sky_ghi_fn=clear_sky_ghi,
            reference_powers_fn=shade_reference_powers,
        )
        if decision_sink is not None:
            decision_sink[inv.id] = decision
        return decision["status"]

    def _mtg_stage_input(self, now):
        """Normalize only the explicitly bound OUTPUT source, not global power."""
        inv = next(inv for inv in self.site.inverters if inv.id == self._mtg_options["inverter_id"])
        state = self.hass.states.get(self._mtg_options["power_entity_id"])
        power = state_number(state, now, "power")
        stamp = utc_time(getattr(state, "last_reported", None) or state.last_updated) if power is not None else None
        control = self.hass.states.get(inv.curtailed_entity_id) if inv.curtailed_entity_id else None
        control_state = self._curtailment_status(inv)
        predates_clear = (stamp is not None and control_state == "clear"
                          and stamp <= max(control.last_changed, control.last_updated))
        since = self._measurement_since(inv) if inv.measurement_valid_entity_id else None
        invalid = (control_state in ("active", "unknown") or predates_clear
                   or (inv.measurement_valid_entity_id and (since is None or (stamp is not None and stamp <= since)))
                   or (power is not None and power > inv.output_cap_w * 1.1))
        raw = self._shade_inputs[inv.id]
        return {"power_w": power, "power_time": stamp, "ghi_w_m2": raw["ghi_w_m2"],
                "ghi_time": raw["ghi_time"], "curtailed_or_invalid": bool(invalid)}

    @staticmethod
    def _mtg_overlay(original, selected, inverter_id):
        """Detached selected-stage overlay; never mutate the original RAW table."""
        value, replacement = original.to_dict(), selected.to_dict()
        for key in ("inverters", "released", "unqualified_legacy"):
            if key in value:
                value[key].pop(inverter_id, None)
            if inverter_id in replacement.get(key, {}):
                value.setdefault(key, {})[inverter_id] = replacement[key][inverter_id]
        return BeamShadeTable.from_dict(value)

    def _calculate_mtg(self, forecasts, now, observations, original, raw_result,
                       stage_input, satellite, raw_table, mtg_table, fallback_since):
        """Worker-local tables/arms; only returned state is installed on the loop."""
        inv = next(inv for inv in self.site.inverters if inv.id == self._mtg_options["inverter_id"])
        raw_decision = evaluate_shade_step(
            self.site, inv, forecasts, now, observations, raw_table, stage_input,
            solar_position_fn=solar_position, clear_sky_ghi_fn=clear_sky_ghi,
            reference_powers_fn=shade_reference_powers)
        corrected = evaluate_mtg_shade_step(
            self.site, inv, forecasts, now, observations, mtg_table, stage_input, satellite,
            solar_position_fn=solar_position, clear_sky_ghi_fn=clear_sky_ghi,
            reference_powers_fn=shade_reference_powers)
        correction_status = corrected["irradiance"]["status"]
        if correction_status == "corrected":
            learning_phase, fallback_since = "mtg_corrected", None
        else:
            fallback_since = fallback_since if fallback_since is not None else now
            learning_phase = ("output_raw_control_bounded_fallback"
                              if timedelta(0) <= now - fallback_since <= MAX_RAW_FALLBACK else "mtg_learning_paused")
        # The persistent solar-window profile is NOT a short-lived nowcast.
        # Input freshness gates only new samples; the table's own unchanged
        # 45-day release/retention/drift policy controls its forecast factors.
        phase = "output_mtg"
        neutral = BeamShadeTable()
        tables = {"no_profile": neutral, "output_raw": raw_table, "output_mtg": mtg_table}
        # Shared temperature/wind/GHI and control evidence. Power is deliberately
        # absent in ALL three arms: only learned beam transmission may differ.
        environment = tuple(replace(obs, power_w=None) for obs in observations)
        arms = {}
        results = {}
        for name, table in tables.items():
            overlay = self._mtg_overlay(original, table, inv.id)
            result = self.engine.forecast(forecasts, now, observations=environment, learner=None, shading=overlay)
            results[name] = result
            arms[name] = {
                "points": json_value(tuple(point for point in result.points if point.inverter_id == inv.id)),
                "table": table.to_dict(), "windows": table.window_diagnostics(inv.id, as_of=now),
                "decision": (raw_decision if name == "output_raw" else corrected["decision"] if name == "output_mtg" else None),
            }
        selected = results[phase]
        inverter_status = {**(raw_result.inverter_status or {}), inv.id: f"physics_mtg_shade:{phase}"}
        diagnostic_status = dict(raw_result.diagnostic_status or {})
        diagnostic_status[f"power_nowcast:{quote(inv.id, safe='')}"] = "disabled:mtg_shade_candidate"
        diagnostic_status["mtg_shade"] = phase
        published = replace(raw_result,
            points=tuple(point for point in raw_result.points if point.inverter_id != inv.id)
                   + tuple(point for point in selected.points if point.inverter_id == inv.id),
            model_status={**{unquote(key): value for key, value in diagnostic_status.items()}, **inverter_status},
            inverter_status=inverter_status, diagnostic_status=diagnostic_status)
        evidence = {"schema": 1, "enabled": True, "inverter_id": inv.id,
            "model": MTG_MODEL, "model_source_sha256": MTG_MODEL_SOURCE_SHA256, "fit_last_local_day": MTG_FIT_END,
            "issued_at": now, "active_phase": phase, "learning_phase": learning_phase,
            "raw_fallback_since": fallback_since, "raw_ghi_fallback_used_for_mtg": False,
            "output_raw_control_learning": "continues_with_existing_gates",
            "profile_selection": "persistent_output_mtg_table_own_release_policy",
            "configuration": {**self._mtg_options, "scope": "single_output_shade_learning"},
            "output_type": inv.output_type, "measurement_boundary": inv.measurement_boundary,
            "storage_status": self._mtg_storage_status,
            "policy": {"satellite_max_age_seconds": MAX_SATELLITE_AGE.total_seconds(),
                       "raw_learning_fallback_seconds": MAX_RAW_FALLBACK.total_seconds()},
            "residuals": "disabled_for_candidate_stage", "power_nowcast": "disabled_for_candidate_stage",
            "comparison_scope": "same_weather_and_environment_no_residuals_no_power_nowcast",
            "power_entity_id": self._mtg_options["power_entity_id"],
            "irradiance": corrected["irradiance"], "arms": arms,
            "raw_history_scope": "original_RAW_only_not_candidate_features",
            "legacy_replay_scope": "raw_result_and_original_RAW_checkpoint_only",
            "raw_result": json_value(raw_result)}
        return published, raw_table, mtg_table, fallback_since, evidence

    async def _async_update_report_policy(self, now):
        """Optional once/day executor work; failures preserve full raw diagnostics."""
        policy = self.export.report_policy
        if not self.export.enabled or policy.profile == FULL:
            return
        day = now.astimezone(ZoneInfo(self.site.timezone)).date().isoformat()
        if policy.attempted_day == day:
            return
        try:
            plan = await self.hass.async_add_executor_job(calculate_night_plan, self.site, now)
        except Exception:
            plan = None
        policy.prepare(day, plan)
        try:
            self.export.record("source_report_policy", policy.marker(), now)
            policy.marker_ready = self.export.status.get("last_error") is None
        except Exception:
            # Never let optional detail selection block forecasts or measurements.
            policy.marker_ready = False

    async def _async_update_data(self):
        if self._closing:
            raise UpdateFailed("Coordinator is closed")
        if self.export.enabled and self._export_software is None:
            try:
                self._export_software = await self.hass.async_add_executor_job(software_provenance)
            except (OSError, ValueError):
                _LOGGER.warning("Archive source provenance unavailable")
        now = datetime.now(UTC)
        await self._async_update_report_policy(now)
        self._prune(now)
        try:
            forecasts = await self.client.async_forecasts(now)
        except WeatherError as err:
            if not self._closing:
                self._capture_comparison(None, received_at=datetime.now(UTC))
            raise UpdateFailed(str(err)) from err
        if self._closing:
            raise UpdateFailed("Coordinator is closed")
        mtg_satellite = MTGSnapshot("disabled")
        if self._mtg_enabled:
            mtg_satellite = await self.hass.async_add_executor_job(
                read_mtg_handoff, self.hass.config.path(self._mtg_options["satellite_path"]), self.site, datetime.now(UTC),
                self.hass.config.config_dir)
        if self._closing:
            raise UpdateFailed("Coordinator is closed")
        now = datetime.now(UTC)
        self._prune(now)
        observations = self._observations(now)
        power_history_diagnostics = deepcopy(self._power_history.diagnostics)
        mtg_input = self._mtg_stage_input(now) if self._mtg_enabled else None
        raw_state_snapshot = self._raw_state_snapshot(now) if self.export.enabled else None
        observation_sources = []
        if self.export.enabled and self.site.power_nowcast_window_minutes:
            cutoff = now - timedelta(minutes=self.site.power_nowcast_window_minutes)
            self._export_observation_sources = [item for item in self._export_observation_sources
                                                if item["captured_at"] >= cutoff][-127:]
            self._export_observation_sources.append({"captured_at": now, "sources": raw_state_snapshot})
            observation_sources = list(self._export_observation_sources)
        # Both histories publish rows once. Merging meter parts replaces the
        # whole row, and selection/pruning replace containers. Snapshot their
        # membership here, without deep-copying the history on the HA loop.
        archive, intervals = tuple(self.archive), tuple(self.intervals)
        join_cache = self._join_cache.candidate()
        shading = self.shading.copy()
        shade_inputs = {inv_id: dict(values) for inv_id, values in self._shade_inputs.items()}
        mtg_raw_table, mtg_table = self._mtg_raw_shading.copy(), self._mtg_shading.copy()
        mtg_fallback_since = self._mtg_fallback_since
        history_revision = self._history_revision
        receipt_ids = getattr(self.client, "receipt_ids", {})
        weather_receipt_ids = dict(receipt_ids) if isinstance(receipt_ids, dict) else {}
        weather_errors = dict(self.client.errors) if self.export.enabled else {}
        input_quality = dict(self.input_quality)
        meter_quality = {}
        for inv in self.site.inverters:
            state = self.hass.states.get(inv.energy_entity_id) if inv.energy_entity_id else None
            source = ("not_configured" if not inv.energy_entity_id else "valid_reported_state"
                      if state_number(state, now, "energy") is not None else "missing_stale_restored_or_invalid")
            validity = self._measurement_validity(inv)
            if inv.measurement_valid_entity_id:
                since = self._measurement_since(inv)
                if since is None:
                    source = "blocked_measurement_invalid_or_not_monitored"
                elif state is None or state.last_reported <= since:
                    source = "awaiting_report_after_measurement_valid"
            meter_quality[inv.id] = {
                "energy_source": source, "measurement_validity": validity,
                "measurement_validity_source_configured": bool(inv.measurement_valid_entity_id),
                "measurement_validity_scope": "current_external_input_not_curtailment_or_interval_proof",
                "curtailment_source_configured": bool(inv.curtailed_entity_id),
                "curtailment_safe_at_issue": self._curtailment_safe(inv),
                "legacy_curtailment_intervals": sum(1 for row in intervals if row["inverter_id"] == inv.id
                    and inv.curtailed_entity_id and row.get("curtailment_measurement_contract") != CURTAILMENT_MEASUREMENT_CONTRACT),
                "legacy_curtailment_scope": "retained_history_requires_operator_qualification",
                "anchor_present": inv.id in self.tracker.anchors,
                "pending_counter_aggregation": inv.id in self.tracker.pending,
                "pending_invalidation": inv.id in self.tracker.dirty,
                "last_event_outcome": self.tracker.last_outcome.get(inv.id),
                "event_counts_since_restart": dict(self.tracker.events.get(inv.id, {})),
                "event_count_scope": "received_events_not_measured_hours",
                "report_tracking": "value_changes_force_updates_and_filtered_state_reported",
                "unbound_curtailment_assumption": "unconstrained" if not inv.curtailed_entity_id else None,
                "report_evidence": "ha_receipt_not_physical_source_qualification",
            }

        output_caps = {inv.id: inv.output_cap_w for inv in self.site.inverters}
        measurement_valid_since = {inv.id: self._measurement_since(inv) for inv in self.site.inverters
                                   if inv.measurement_valid_entity_id}

        def calculate():
            shade_learning = None
            shading_before = None
            decisions = {} if self.export.enabled else None
            if self.export.enabled:
                # Advance on evaluation, independently of serialization/queue/
                # disk success. Missing exports remain detectable in the chain.
                self._shade_step_sequence += 1
                previous_step_id = self._shade_previous_step_id
                step_id = str(uuid4())
                self._shade_previous_step_id = step_id
                shading_before = shading.to_dict()
                shade_learning = {
                    "schema": 1, "session_id": self._shade_session_id,
                    "step_sequence": self._shade_step_sequence, "step_id": step_id,
                    "previous_step_id": previous_step_id, "evaluated_at": now,
                    "initial_state_source": "session_seed" if previous_step_id is None else "previous_step",
                    "initial_state_scope": "unverified_preexisting_history" if previous_step_id is None else "captured_previous_step",
                    "raw_state_snapshot": raw_state_snapshot,
                    "observation_sources": observation_sources,
                    "measurement_valid_since": measurement_valid_since,
                }
            beam_shade_by_inv = {
                inv.id: self._evaluate_beam_shade_stage(
                    self.site, inv, forecasts, now, observations, shading, shade_inputs.get(inv.id),
                    decision_sink=decisions,
                )
                for inv in self.site.inverters
            }
            if shade_learning is not None:
                shade_learning.update(
                    policy_version=next(iter(decisions.values()))["policy_version"],
                    inputs={inv_id: decision["input"] for inv_id, decision in decisions.items()},
                    decisions=decisions,
                )
            alignment = {}
            targets = {}
            resources = dict(self.resource_diagnostics)
            if self.site.power_nowcast_window_minutes:
                resources["power_observation_history"] = power_history_diagnostics
            started = perf_counter()
            samples = join_training(
                archive, intervals, diagnostics=alignment, as_of=now,
                output_caps=output_caps, rejection_details=targets, _cache=join_cache,
            )
            # Do not preselect historical phases against today's live table.
            # ResidualLearner first fixes regimes/chronological blocks, then
            # selects each training phase from its own available originals.
            # Endpoint joining still requires compatible factors within the
            # actually integrated archived support. Prediction guards enforce
            # compatibility with the currently published shaded baseline.
            resources["join_seconds"] = max(0.0, perf_counter() - started)
            resources["accepted_unique_measured_hours"] = {
                inv_id: values.get("accepted_unique_measured_seconds", 0) / 3600
                for inv_id, values in alignment.items()}
            # Compare the complete joined inputs and the learner's time gates
            # for the receipt and completion of the original forecast cell.
            sample_key = tuple(samples)
            signature = (sample_key, tuple(_fit_time_rejection(row, now, output_caps) for row in samples))
            learner, fit_signature, snapshot = self._learner, self._fit_signature, self._training_snapshot
            fit_as_of, export_fit_samples = self._fit_as_of, self._export_fit_samples
            evaluated_at = detail_time(now)
            resources["fit_seconds"] = 0.0
            # A clock rollback can move issuance before the cached fit cutoff.
            if learner is None or fit_signature != signature or now < fit_as_of:
                rows = {}
                started = perf_counter()
                resources["fit_count"] += 1
                try:
                    candidate = ResidualLearner(timezone_name=self.site.timezone, output_caps=output_caps)
                    # The worker may finish after cancellation. Publish its private
                    # generation only with the learner after archive selection.
                    previous = learner.fit_cache if learner is not None and now >= fit_as_of else None
                    candidate.fit_cache = previous.candidate() if previous is not None else FitCache()
                    candidate.fit(samples, now, diagnostics=rows)
                except Exception as err:  # Optional learning must not suppress mandatory physics.
                    learner, fit_signature, fit_as_of = None, None, None
                    export_fit_samples = []
                    rows = {}  # A partially fitted model has no valid row decisions.
                    resources.update({"fit_error": type(err).__name__, "last_fit_failure_at": now.isoformat(),
                                      "fit_failure_count": resources["fit_failure_count"] + 1})
                    _LOGGER.warning("Residual fitting failed; using physics: %s", type(err).__name__)
                else:
                    learner, fit_signature, fit_as_of = candidate, signature, now
                    if self.export.enabled:
                        export_fit_samples = json_value(samples)
                    resources.update({"fit_error": None, "last_fit_success_at": now.isoformat()})
                resources["fit_seconds"] = max(0.0, perf_counter() - started)
                snapshot = {"evaluated_at": evaluated_at, "alignment": alignment,
                            "targets": targets, "rows": rows}
            else:
                resources["fit_reuse_count"] += 1
            # Keep v1 target counts paired with their fit details. The current
            # alignment has its own cutoff and drives the live blocking reasons.
            status = {}
            empty_alignment = {"completed_target_cells": 0, "pending_target_cells": 0,
                               "accepted_target_cells": 0, "rejected_target_cells": 0,
                               "accepted_unique_measured_seconds": 0,
                               "accepted_unique_target_hours": 0, "rejection_reasons": {}}
            for inv in self.site.inverters:
                beam_shade = beam_shade_by_inv[inv.id]
                quality = alignment.get(inv.id, empty_alignment)
                reasons = list(quality["rejection_reasons"])
                if meter_quality[inv.id]["energy_source"] != "valid_reported_state":
                    reasons.append("missing_energy_source" if not inv.energy_entity_id else "invalid_or_unavailable_energy_source")
                if not quality["completed_target_cells"]:
                    reasons.append("no_completed_archived_forecast_targets")
                if resources["fit_error"]:
                    reasons.append("residual_fit_failed")
                status[inv.id] = {**(learner.status.get(inv.id, {"state": "insufficient_history"})
                                    if learner else {"state": "fit_failed"}),
                    "beam_shade": beam_shade,
                    "beam_shade_windows": shading.window_diagnostics(inv.id, as_of=now),
                    "training_quality": {"meter": meter_quality[inv.id],
                        "current_alignment": {**quality, "evaluated_at": evaluated_at},
                        "alignment": snapshot["alignment"].get(inv.id, empty_alignment),
                        "rejection_details": {"schema_version": 1, "evaluated_at": snapshot["evaluated_at"],
                            "targets": snapshot["targets"].get(inv.id, RejectionDetails().to_dict()),
                            "rows": snapshot["rows"].get(inv.id, RejectionDetails().to_dict())},
                        "blocking_reasons": sorted(set(reasons)),
                        "policy": {"min_coverage_fraction": MIN_MEASUREMENT_COVERAGE,
                                   "max_missing_edge_seconds": MAX_MEASUREMENT_EDGE_SECONDS,
                                   "minimum_source_target_seconds": 1800,
                                   "max_counter_delta_seconds": MAX_ENERGY_GAP_SECONDS,
                                   "counter_plausibility_window_seconds": COUNTER_PLAUSIBILITY_WINDOW_SECONDS,
                                   "counter_pending_wait_seconds": COUNTER_PENDING_WAIT_SECONDS,
                                   "measurement_contract": MEASUREMENT_CONTRACT,
                                   "max_internal_gap_seconds": MAX_MEASUREMENT_SINGLE_GAP_SECONDS,
                                    "max_internal_gap_seconds_per_target_hour": MAX_MEASUREMENT_GAP_SECONDS_PER_HOUR,
                                    "max_partial_support_gap_seconds": MAX_PARTIAL_MEASUREMENT_GAP_SECONDS,
                                    "partial_support_requires_native_whole_pieces": True,
                                    "partial_support_does_not_assert_continuity": True,
                                   "endpoint_window_min_seconds": 3600,
                                   "endpoint_window_max_seconds": 4500,
                                   "gap_energy_and_duration_filled": False,
                                   "whole_measurements_only": True}}}
            started = perf_counter()
            result = self.engine.forecast(forecasts, now, observations=observations, learner=learner, shading=shading)
            resources["forecast_seconds"] = max(0.0, perf_counter() - started)
            # Shadow has no path into ForecastResult.points or operational learning.
            bias, bias_signature = self._bias_shadow, self._bias_fit_signature
            candidate_points = []
            bias_status = {}
            try:
                if bias is None or bias_signature != sample_key:
                    candidate_bias = EarlyBiasShadow(timezone_name=self.site.timezone, output_caps=output_caps)
                    candidate_bias.fit(samples, now)
                    bias, bias_signature = candidate_bias, sample_key
                bias_status = {"policy": "early-bias-shadow-v1", "operational_use": False,
                               "fit_error": None, "fit_evaluated_at": bias.evaluated_at, "learning": bias.status}
                for point in result.points:
                    if self._mtg_enabled and point.inverter_id == self._mtg_options["inverter_id"]:
                        # This optional candidate is fit on RAW originals, not
                        # the selected stage's independent MTG baseline. Keep
                        # it missing rather than publish a falsely paired arm.
                        continue
                    prediction = bias.predict(point.inverter_id, point.features, point.baseline_w,
                                              output_caps[point.inverter_id])
                    if prediction.status == "shadow_bias_candidate":
                        candidate_points.append(replace(point, power_w=prediction.power_w, lower_w=None, upper_w=None))
            except Exception as err:  # An optional shadow cannot change published output.
                bias, bias_signature, candidate_points = None, None, []
                bias_status = {"policy": "early-bias-shadow-v1", "operational_use": False,
                                "fit_error": type(err).__name__, "learning": {}}
                _LOGGER.warning("Bias shadow failed: %s", type(err).__name__)
            if self._mtg_enabled:
                bias_status["excluded_inverters"] = {
                    self._mtg_options["inverter_id"]: "active_mtg_baseline_not_raw_shadow_qualified"}
            raw_result = result
            mtg_state = None
            mtg_evidence = None
            if self._mtg_enabled:
                mtg_started = perf_counter()
                try:
                    mtg_state = self._calculate_mtg(forecasts, now, observations, shading, raw_result,
                        mtg_input, mtg_satellite, mtg_raw_table, mtg_table, mtg_fallback_since)
                except Exception as err:  # Optional MTG failure cannot suppress valid RAW output.
                    mtg_evidence = {"schema": 1, "enabled": True,
                        "inverter_id": self._mtg_options["inverter_id"], "issued_at": now,
                        "active_phase": "original_raw_error_fallback", "learning_phase": "mtg_step_failed",
                        "error_type": type(err).__name__, "arms": {}, "raw_result": json_value(raw_result)}
                    _LOGGER.warning("MTG shade step failed; using original RAW forecast: %s", type(err).__name__)
                else:
                    result = mtg_state[0]
                    mtg_evidence = mtg_state[4]
                resources["mtg_shade_seconds"] = max(0.0, perf_counter() - mtg_started)
                resources["forecast_seconds"] += resources["mtg_shade_seconds"]
                status[self._mtg_options["inverter_id"]]["mtg_shade"] = json_value({
                    key: value for key, value in mtg_evidence.items() if key not in ("arms", "raw_result")})
                # Complete separate OUTPUT-window diagnostics are intentionally
                # in the ordinary unrecorded learning attribute, not RAW state.
                status[self._mtg_options["inverter_id"]]["mtg_shade"]["windows"] = {
                    name: arm["windows"] for name, arm in mtg_evidence["arms"].items()}
                if mtg_state is not None:
                    report = status[self._mtg_options["inverter_id"]]
                    fit_keys = {"state"} | (set(learner.status.get(self._mtg_options["inverter_id"], {})) if learner else set())
                    raw_fit = {key: report.pop(key) for key in fit_keys if key in report}
                    report.update({"state": "mtg_profile", "published_application": "mtg_profile",
                                   "raw_fit": raw_fit, "raw_fit_applied": False})
            events = []
            if self.export.enabled:
                try:
                    if self._export_software is None:
                        self._export_software = software_provenance()
                    individual_model_physics = {weather.model: json_value(self.engine.forecast(
                        (weather,), now, observations=(), learner=None, shading=shading)) for weather in forecasts}
                    computed_at = datetime.now(UTC)
                    events = replay_events({
                        "site": self.site.to_dict(), "software": self._export_software,
                        "learning_feature_contract": LEARNING_FEATURE_CONTRACT,
                        "issued_at": now.isoformat(), "computed_at": computed_at.isoformat(),
                        "weather": json_value(forecasts),
                        "weather_receipt_ids": weather_receipt_ids, "weather_errors": weather_errors,
                        "observations": json_value(observations), "input_quality": input_quality,
                        "result": json_value(result), "shade_learning": shade_learning,
                        **({"mtg_shade": mtg_evidence} if mtg_evidence is not None else {}),
                        "early_bias_shadow": {"status": bias_status, "points": json_value(candidate_points)},
                        "individual_model_physics": individual_model_physics,
                    }, {"history_revision": history_revision, "fit_as_of": fit_as_of,
                        "fit_samples": export_fit_samples, "shading": shading.to_dict(),
                        "shading_before": shading_before,
                        "training_snapshot": snapshot, "learner_available": learner is not None}, computed_at)
                except Exception as err:
                    events = [("export_failure", json.dumps({"error_type": type(err).__name__}), now, None)]
            return (result, status, shading, learner, fit_signature, snapshot, resources,
                    bias, bias_signature, bias_status, tuple(candidate_points), events, export_fit_samples, fit_as_of,
                    raw_result, mtg_state)

        try:
            (result, status, shading, learner, fit_signature, snapshot, resources,
             bias, bias_signature, bias_status, candidate_points, export_events, export_fit_samples, fit_as_of,
             raw_result, mtg_state) = await self.hass.async_add_executor_job(calculate)
        except Exception:
            if not self._closing:
                self._capture_comparison(None, received_at=datetime.now(UTC))
            raise
        if self._closing:
            raise UpdateFailed("Coordinator is closed")
        # Representative-origin selection scans the bounded full archive.
        # Its private worker result must satisfy actual return-time cutoffs and
        # any retention changes received from meters while it was calculating.
        try:
            selected_archive, available_at = await self._async_selected_archive(raw_result)
        except Exception:
            if not self._closing:
                self._capture_comparison(None, received_at=datetime.now(UTC))
            raise
        self._join_cache = join_cache
        self._export_fit_samples, self._fit_as_of = export_fit_samples, fit_as_of
        self._learner, self._fit_signature, self._training_snapshot = learner, fit_signature, snapshot
        self.resource_diagnostics = resources
        self._bias_shadow, self._bias_fit_signature = bias, bias_signature
        self.bias_shadow_status = bias_status
        self._shadow_archive_pending = candidate_points
        self.shading = shading
        self.engine.shading = shading
        self.learner_status = status
        if mtg_state is not None:
            self._mtg_raw_shading, self._mtg_shading = mtg_state[1:3]
            self._mtg_fallback_since = mtg_state[3]
            self._schedule_mtg_save()
        if self._mtg_enabled:
            self.mtg_shade_status = {key: value for key, value in status[self._mtg_options["inverter_id"]]["mtg_shade"].items()
                                     if key != "windows"}
        if self.site.irradiance_entity_id:
            diagnostics = result.model_status if result.diagnostic_status is None else result.diagnostic_status
            self.input_quality["irradiance_nowcast"] = diagnostics.get("irradiance", "ignored:no_observation")
        # This is actual local availability after the complete executor result
        # returned, including optional shadow computation. issued_at alone is
        # the earlier calculation origin and cannot prove a day/target cutoff.
        # Archive selection is part of the complete executor result as well.
        # Encoding/export CPU is part of output availability. Worker-local
        # computed_at describes calculation completion, never an earlier receipt.
        self.export.submit([(kind, text, available_at, event_id)
                            for kind, text, _received, event_id in export_events])
        self._archive_result(result, available_at=available_at, selected_archive=selected_archive)
        self._schedule_save()
        return result

    async def _async_selected_archive(self, result):
        available_at = datetime.now(UTC)
        while True:
            # Published rows are immutable; meter pruning only replaces their
            # outer container. Never send live intervals or imports to a worker.
            rows = tuple(self.archive)
            selected = await self.hass.async_add_executor_job(
                self._selected_archive, rows, result, self.site, available_at)
            if self._closing:
                raise UpdateFailed("Coordinator is closed")
            returned_at = datetime.now(UTC)
            before, after = max(result.issued_at, available_at), max(result.issued_at, returned_at)
            crossed_target = any(before <= point.start < after for point in result.points)
            changed_rows = (len(rows) != len(self.archive)
                            or any(old is not current for old, current in zip(rows, self.archive)))
            if not crossed_target and not changed_rows:
                return selected, returned_at
            # Re-select from the current original rows, never a prior selection:
            # expired new cells may have displaced still-valid older origins.
            available_at = returned_at

    @staticmethod
    def _selected_archive(archive, result, site, available_at):
        """Select representative/paired origins without editing caller state."""
        prospective_at = max(result.issued_at, available_at)
        # Slot count is fixed by configured site size, never by outcome scores.
        # Budget includes future targets and has a 120-day / 60k-row upper bound;
        # it does not promise 120 days of actual paired history.
        slots = 3 if len(site.inverters) <= 3 else 2 if len(site.inverters) <= 6 else 1
        groups = {}
        candidates = list(archive)
        for point in result.points:
            if (prospective_at > point.start or point.baseline_w <= 0
                    or point.features.get("sun_elevation_deg", 0) <= 0
                    or point.features.get("source_partial_at_issue", 0) != 0
                    or feature_regime(point.features) is None):
                continue
            candidates.append({"issued_at": result.issued_at.isoformat(), "start": point.start.isoformat(),
                "end": point.end.isoformat(), "inverter_id": point.inverter_id,
                "baseline_w": point.baseline_w, "power_w": point.power_w,
                "features": {**point.features, **ghi_feature_values(point.features), "lead_hours": midpoint_lead_hours(result.issued_at, point.start, point.end)}})
        for row in candidates:
            if row["baseline_w"] <= 0 or row["features"].get("sun_elevation_deg", 0) <= 0 or row["features"].get("source_partial_at_issue", 0) != 0 or feature_regime(row["features"]) is None:
                continue
            lead = midpoint_lead_hours(datetime.fromisoformat(row["issued_at"]), datetime.fromisoformat(row["start"]), datetime.fromisoformat(row["end"]))
            key = (row["inverter_id"], row["start"], row["end"], lead_bin(lead), feature_regime(row["features"]))
            # Repeated identical origins never take multiple representative slots.
            groups.setdefault(key, {})[row["issued_at"]] = row
        selected = []
        centers = (3, 15, 36, 72, (96 + max(96, site.forecast_days * 24)) / 2)
        for key, values in groups.items():
            rows = list(values.values())
            def lead(row):
                return midpoint_lead_hours(datetime.fromisoformat(row["issued_at"]), datetime.fromisoformat(row["start"]), datetime.fromisoformat(row["end"]))
            regime, index = key[-1], key[-2]
            center = 1.5 if regime == "ghi" and index == 0 else centers[index]
            middle = min(rows, key=lambda row: (abs(lead(row) - center), -datetime.fromisoformat(row["issued_at"]).timestamp()))
            # NWP representatives are never displaced by GHI or sensor failure.
            # Keep at most two additional GHI edge origins per bin (one for
            # >=7 inverters); total row/date limits remain hard upper bounds.
            budget = (2 if len(site.inverters) <= 6 else 1) if regime == "ghi" else slots
            choices = [middle] if budget == 1 else [min(rows, key=lead), max(rows, key=lead)]
            if budget == 3:
                choices.append(middle)
            selected.extend({row["issued_at"]: row for row in choices}.values())
        paired = _paired_forecast_origins(candidates, slots=1 if len(site.inverters) >= 7 else 2,
                                          forecast_days=site.forecast_days)
        def target_bin(row):
            return (row["inverter_id"], row["start"], row["end"], feature_regime(row["features"]),
                    lead_bucket(datetime.fromisoformat(row["issued_at"]), datetime.fromisoformat(row["start"]),
                                datetime.fromisoformat(row["end"])))
        paired_targets = {target_bin(row)
                          for row in paired}
        # Replace independently chosen origins for paired targets, rather
        # than silently doubling their full old row budget. Isolated cells
        # keep the established per-cell representatives unchanged.
        selected = [row for row in selected if target_bin(row) not in paired_targets]
        selected.extend(paired)
        return sorted(selected, key=lambda row: (row["start"], row["inverter_id"], row["issued_at"]))[-MAX_ARCHIVE_ROWS:]

    def _archive_result(self, result, *, available_at: datetime | None = None, selected_archive=None) -> None:
        available_at = utc_time(datetime.now(UTC) if available_at is None else available_at, "available_at")
        prospective_at = max(result.issued_at, available_at)
        self._archive_comparison(result)
        self.archive = (selected_archive if selected_archive is not None
                        else AdaptiveSolarCoordinator._selected_archive(self.archive, result, self.site, available_at))
        zone = ZoneInfo(self.site.timezone)
        for offset in range(self.site.forecast_days):
            day = result.issued_at.astimezone(zone).date() + timedelta(days=offset)
            start = datetime.combine(day, time.min, zone).astimezone(UTC)
            end = datetime.combine(day + timedelta(days=1), time.min, zone).astimezone(UTC)
            if prospective_at > start:
                continue
            snapshot = make_snapshot(result, start, end, self.site)
            if snapshot is not None:
                self.daily_snapshots[day.isoformat()] = snapshot
                self.daily_snapshot_provenance[day.isoformat()] = self.forecast_provenance(result)

    def forecast_provenance(self, result):
        """Bind a real published issue to its MTG application, never infer old issues."""
        enabled = self._mtg_enabled
        inverter = self._mtg_options["inverter_id"] if enabled else None
        statuses = result.inverter_status if result.inverter_status is not None else result.model_status
        phase = ("output_mtg" if "physics_mtg_shade:output_mtg" in statuses.get(inverter, "").split(";")
                 else "original_raw_error_fallback") if enabled else "disabled"
        return provenance(self.site, mtg_shade={
            "schema": 1, "enabled": enabled, "inverter_id": inverter, "active_phase": phase,
            "model_source_sha256": MTG_MODEL_SOURCE_SHA256 if enabled else None,
            "binding_sha256": self._mtg_fingerprint if enabled else None})

    def _archive_comparison(self, result) -> None:
        """Archive prospective comparison arms without adding training rows."""
        self._capture_comparison(result, received_at=datetime.now(UTC))

    def _capture_comparison(self, result, *, received_at) -> None:
        """Record a real attempt, including a failed calculation's empty arms."""
        if self._closing:
            return
        arms = {"adaptive": result.points if result is not None else (),
                "operative_baseline": tuple(ForecastPoint(point.start, point.end, point.inverter_id,
                        point.baseline_w, point.baseline_w) for point in result.points) if result is not None else (),
                "shadow:early_bias": self._shadow_archive_pending if result is not None else ()}
        issues = {source: dict(result.member_issued_at) if result is not None else {} for source in arms}
        models = set(self.site.weather_models) | (set(result.member_points) if result is not None else set())
        for model in models:
            source = f"nwp:{model}"
            arms[source] = result.member_points.get(model, ()) if result is not None else ()
            issues[source] = ({model: result.member_issued_at[model]}
                              if result is not None and model in result.member_issued_at else {})
        for snapshot in self._comparison_archive.snapshots:
            arms.setdefault(snapshot["source"], ())
            issues.setdefault(snapshot["source"], {})
        try:
            self._comparison_archive.capture(arms,
                calculated_at=result.issued_at if result is not None else received_at,
                received_at=received_at, weather_issues=issues)
        except (KeyError, TypeError, ValueError, OverflowError):
            self._comparison_archive.restore_status = "capture_rejected"
            _LOGGER.warning("Rejected optional comparison capture; forecast and training history remain independent")
        else:
            # The dirty revision also retries a previously failed native write,
            # retaining the original receipt rather than constructing a new one.
            self._schedule_comparison_save()

    def _prune(self, now: datetime) -> None:
        if self._comparison_archive.prune(now):
            self._schedule_comparison_save()
        previous_size = len(self.archive), len(self.intervals)
        self.archive, self.intervals, self._measurement_part_count, self._interval_latest = self._pruned_history(
            self.archive, self.intervals, now)
        oldest_day = (now.astimezone(ZoneInfo(self.site.timezone)).date() - timedelta(days=7)).isoformat()
        self.daily_snapshots = {key: value for key, value in self.daily_snapshots.items() if key >= oldest_day}
        self.daily_snapshot_provenance = {key: value for key, value in self.daily_snapshot_provenance.items()
                                          if key in self.daily_snapshots}
        if previous_size != (len(self.archive), len(self.intervals)):
            self._history_revision += 1

    @staticmethod
    def _pruned_history(archive, intervals, now):
        """Return bounded containers and their index without editing inputs."""
        cutoff = (now - timedelta(days=RETENTION_DAYS)).isoformat()
        archive = [row for row in archive if row["end"] >= cutoff][-MAX_ARCHIVE_ROWS:]
        intervals = [row for row in intervals if row["end"] >= cutoff][-MAX_TRAINING_ROWS:]
        kept, count = [], 0
        for row in reversed(intervals):
            size = len(row.get("measurement_parts", ())) or 1
            if count + size > MAX_MEASUREMENT_PARTS:
                break
            kept.append(row)
            count += size
        intervals = list(reversed(kept))
        latest = {(row["inverter_id"], datetime.fromisoformat(row["start"]).replace(minute=0, second=0, microsecond=0)): (index, row) for index, row in enumerate(intervals)}
        return archive, intervals, count, latest

    @callback
    def _schedule_save(self) -> None:
        # Keep the first deadline, even when meters report every second.
        if self._persistence_active and not self._closing and not self._save_pending:
            self._save_pending = True
            self._cancel_history_timer = async_call_later(self.hass, 30, self._async_flush_history)

    @callback
    def _cancel_history_save(self):
        self._save_pending = False
        if self._cancel_history_timer is not None:
            self._cancel_history_timer()
            self._cancel_history_timer = None

    async def _async_flush_history(self, _now=None):
        async with self._history_lock:
            if self._save_pending and self._persistence_active and not self._closing:
                try:
                    await self._async_save_history(force=False)
                except Exception as err:
                    _LOGGER.warning("History save failed, retry scheduled: %s", type(err).__name__)

    async def _async_final_history(self, event=None):
        """Consolidate for code rollback on clean HA shutdown or entry unload."""
        if event is not None:
            self._unsub_history_stop = None
        async with self._history_lock:
            self._cancel_history_save()
            if not self._persistence_active:
                return
            # While stopping HA defers even Store.async_save until final_write.
            # Keep our own listener so there is still a verifiable disk readback.
            if self.hass.state is CoreState.stopping:
                if self._unsub_history_stop is None:
                    self._unsub_history_stop = self.hass.bus.async_listen_once(
                        EVENT_HOMEASSISTANT_FINAL_WRITE, self._async_final_history)
                return
            try:
                await self._async_save_history(force=True)
            finally:
                if self.hass.state is not CoreState.stopping:
                    self._persistence_active = False
                    self._cancel_history_save()
                    if self._unsub_history_stop is not None:
                        self._unsub_history_stop()
                        self._unsub_history_stop = None

    async def _async_save_history(self, *, force):
        """Called under the writer lock. New reports get a new deadline."""
        self._cancel_history_save()
        try:
            snapshot = self._stored()
            task = self.hass.async_create_task(
                self._async_write_history(snapshot, force), "Adaptive Solar history persistence")
            try:
                await asyncio.shield(task)
            except asyncio.CancelledError:
                # A submitted executor write cannot be cancelled. Drain it
                # before allowing a newer save or reloaded coordinator to win.
                await task
                raise
        except BaseException:
            # Even a failed *readback* might follow an atomic replacement.
            # Never write an overlay against a now-uncertain checkpoint.
            self._checkpoint = None
            self._schedule_save()
            raise

    def _prepare_history_write(self, snapshot, checkpoint, force):
        if checkpoint is not None:
            plan = checkpoint.plan(snapshot, force)
            if plan is not None:
                payload, updated = plan
                return self._delta_store, payload, updated
        previous = self._read_history_store(self._delta_store)
        if previous is not None:
            snapshot[history_delta.SUPERSEDES] = history_delta.delta_digest(previous)
        return self._store, snapshot, history_delta.Checkpoint(snapshot, history_delta.checkpoint_digest(snapshot))

    def _verify_history_write(self, store, checkpoint):
        # Native Store can log and return normally on disk/serialization errors.
        saved = self._read_history_store(store)
        if saved is not None:
            if store is self._delta_store:
                if history_delta.delta_digest(saved) == checkpoint.last_delta:
                    return
            elif history_delta.checkpoint_digest(saved) == checkpoint.digest:
                # AtomicWriter can fail its directory sync *after* replacement.
                # A readback alone then sees the new file. Confirm durability
                # before removing or overwriting the old checkpoint's overlay.
                if history_delta.SUPERSEDES in saved:
                    directory = os.open(Path(store.path).parent, os.O_RDONLY | os.O_DIRECTORY)
                    try:
                        os.fsync(directory)
                    finally:
                        os.close(directory)
                return
        raise ValueError("history storage readback failed")

    async def _async_write_history(self, snapshot, force):
        base = None if self._pending_day_start_imports else self._checkpoint
        store, payload, checkpoint = await self.hass.async_add_executor_job(
            self._prepare_history_write, snapshot, base, force)
        if payload is not None:
            if self.hass.state is CoreState.stopping:
                # Do not let a deferred Store write race the final checkpoint.
                raise RuntimeError("waiting for final history write")
            await store.async_save(payload)
            await self.hass.async_add_executor_job(self._verify_history_write, store, checkpoint)
            self._checkpoint = checkpoint
            self._delta_cleanup_pending = store is self._store and history_delta.SUPERSEDES in payload
            # Publish inside the shielded operation. A cancelled service call
            # cannot undo an already verified import at the next timer save.
            for day, (value, origin) in self._pending_day_start_imports.items():
                self.daily_snapshots[day], self.daily_snapshot_provenance[day] = value, origin
        if self._delta_cleanup_pending:
            # A committed operator import must remain visible even if cleanup
            # fails. Retry on the next save unless a new delta replaces it.
            try:
                await self._delta_store.async_remove()
            except OSError as err:
                _LOGGER.warning("Superseded history delta retained: %s", type(err).__name__)
            else:
                self._delta_cleanup_pending = False

    @callback
    def _stored(self) -> dict[str, Any]:
        # Enforce the same bounds the reader requires even if no forecast
        # refresh succeeds between meter reports, delayed writes or shutdown.
        self._prune(datetime.now(UTC))
        # Published forecast rows/features, snapshot curves/provenance and
        # measurement parts are replaced, never edited in place. Detached
        # containers therefore stay stable while native Store encodes them
        # in its executor; _append_interval replaces a merged row as well.
        snapshots = dict(self.daily_snapshots)
        origins = {day: self.daily_snapshot_provenance.get(day, provenance(self.site)) for day in snapshots}
        for day, (snapshot, origin) in self._pending_day_start_imports.items():
            snapshots[day], origins[day] = snapshot, origin
        # Keep the legacy snapshot shape readable by 0.2.17 on rollback. The
        # optional curves are atomic siblings in the same existing Store.
        curves = {day: snapshot["forecast"] for day, snapshot in snapshots.items() if "forecast" in snapshot}
        snapshots = {day: {key: value for key, value in snapshot.items() if key != "forecast"}
                     for day, snapshot in snapshots.items()}
        return {"fingerprint": self._fingerprint, "history_schema": 2, "history_fingerprint": self._history_fingerprint,
                "shade_fingerprint": self._shade_fingerprint,
                "learning_feature_contract": LEARNING_FEATURE_CONTRACT,
                "measurement_contract": MEASUREMENT_CONTRACT,
                BEAM_SHADE_STORE_KEY: self.shading.to_dict(),
                "archive": list(self.archive), "intervals": list(self.intervals),
                "daily_snapshots": snapshots, "daily_snapshot_provenance": origins, "daily_snapshot_curves": curves}

    async def async_close(self) -> None:
        self._closing = True
        if self._setup_commit_handle is not None:
            self._setup_commit_handle.cancel()
            self._setup_commit_handle = None
        first_error = None

        def failed(error):
            nonlocal first_error
            if first_error is None:
                first_error = error
            else:
                _LOGGER.error("Additional Adaptive Solar close failure", exc_info=(type(error), error, error.__traceback__))

        for attr in ("_unsub", "_unsub_reports"):
            if unsubscribe := getattr(self, attr):
                try:
                    unsubscribe()
                except BaseException as error:
                    failed(error)
                finally:
                    setattr(self, attr, None)

        async def finish(action):
            try:
                await action()
            except BaseException as error:
                failed(error)

        await finish(self.async_shutdown)
        await finish(self.export.close)
        if self._comparison_save_task is not None:
            await finish(lambda: self._comparison_save_task)
        if self._persistence_active:
            await finish(self._async_final_history)
        if self._comparison_persistence_active:
            try:
                self._comparison_archive.prune(datetime.now(UTC))
                await finish(self._async_save_comparison)
            except BaseException as error:
                failed(error)
            finally:
                self._comparison_persistence_active = False
        if self._mtg_persistence_active:
            self._mtg_persistence_active = False
            await finish(lambda: self._mtg_store.async_save(self._stored_mtg()))
        if first_error is not None:
            raise first_error
