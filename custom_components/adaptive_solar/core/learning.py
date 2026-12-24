"""Conservative, per-inverter residual learning from archived forecast features.

``ResidualLearner().fit(samples, as_of)`` reconstructs models from JSON-safe
TrainingSample rows; executable model serializations are deliberately unnecessary.
The model sees target-day chronological train / validation / calibration blocks.
It is never refitted on its validation or calibration labels. Validation is an
internal activation check, not evidence of superiority over another integration.
Repeated forecast issues receive a total weight of one per measured interval.
Empirical absolute-error bounds describe the held-out calibration archive only;
they are not a guarantee of future coverage or conditional P10/P90 estimates.
Calibration uses the published training-only estimator, and only selected issues
at or after the conservative complete training-label availability cutoff.
"""

from __future__ import annotations

from collections import Counter, defaultdict
from dataclasses import dataclass
from datetime import datetime, timezone
import math
from typing import Iterable, Mapping
from zoneinfo import ZoneInfo

import numpy as np
from sklearn.ensemble import GradientBoostingRegressor

from ..const import MAX_PARTIAL_MEASUREMENT_GAP_SECONDS
from .fit_cache import FitCache
from .models import TrainingSample, midpoint_lead_hours
from .rejection import RejectionDetails
from .shading import SHADE_BASELINE_TOLERANCE, feature_shade_bin, shade_factors_compatible

MIN_MEASUREMENT_COVERAGE = 0.92
MIN_TRAINING_SECONDS = MIN_MEASUREMENT_COVERAGE * 1800
MAX_MEASUREMENT_EDGE_SECONDS = 180

FEATURE_NAMES = (
    "baseline_w", "sun_elevation_deg", "sun_azimuth_sin", "sun_azimuth_cos",
    "day_of_year_sin", "day_of_year_cos", "temperature_c", "wind_m_s",
    "cloud_cover_pct", "lead_hours",
    "ghi_nowcast_gain", "ghi_observation_age_seconds", "ghi_regime",
)
LEAD_FEATURE_INDEX = FEATURE_NAMES.index("lead_hours")
LEAD_BIN_NAMES = ("0-6h", "6-24h", "24-48h", "48-96h", "96h+")


def lead_bin(lead_hours: float) -> int:
    """Same numeric boundaries as coordinator archive arms, without HA imports."""
    return next((index for index, boundary in enumerate((6, 24, 48, 96))
                 if lead_hours < boundary), 4)


def _target_hours(rows: list[TrainingSample]) -> int:
    """Whole hours of unique observed duration, never one vote per tiny piece."""
    merged = []
    for start, end in sorted({span for row in rows for span in (row.measurement_support or ((row.start, row.end),))}):
        if merged and start <= merged[-1][1]:
            merged[-1] = (merged[-1][0], max(end, merged[-1][1]))
        else:
            merged.append((start, end))
    return int(sum((end - start).total_seconds() for start, end in merged) // 3600)


def _aligned_duration(row: TrainingSample) -> bool:
    """Recheck real support, not uninterrupted lineage, for partial targets.

    No missing second contributes duration/weight or inferred energy. The 92%
    coverage budget includes internal holes and both missing target edges.
    """
    support = row.measurement_support or ((row.start, row.end),)
    duration = sum((b - a).total_seconds() for a, b in support)
    gaps = [(support[index][0] - support[index - 1][1]).total_seconds() for index in range(1, len(support))]
    elapsed = (row.end - row.start).total_seconds()
    target = row.features.get("target_duration_seconds", elapsed)
    if (any(gap < 0 or gap > MAX_PARTIAL_MEASUREMENT_GAP_SECONDS for gap in gaps)
            or elapsed > target):
        return False
    coverage = row.features.get("measurement_coverage_fraction", 1.0)
    edge = row.features.get("measurement_edge_fraction", 0.0)
    edge_seconds = row.features.get("measurement_edge_seconds", edge * target)
    missing_edges = target - elapsed
    return (duration >= MIN_TRAINING_SECONDS and target >= 1800
            and edge_seconds - 1e-6 <= missing_edges <= 2 * edge_seconds + 1e-6
            and MIN_MEASUREMENT_COVERAGE <= coverage <= 1.0
            and 0 <= edge_seconds <= MAX_MEASUREMENT_EDGE_SECONDS
            and math.isclose(edge_seconds, edge * target, rel_tol=1e-9, abs_tol=1e-9)
            and math.isclose(row.features.get("measurement_gap_seconds", sum(gaps)), sum(gaps), rel_tol=1e-9, abs_tol=1e-9)
            and math.isclose(duration / target, coverage, rel_tol=1e-9, abs_tol=1e-9))


@dataclass(frozen=True)
class Prediction:
    power_w: float
    lower_w: float | None = None
    upper_w: float | None = None
    status: str = "physics_cold_start"


def _aware(value: datetime) -> bool:
    return isinstance(value, datetime) and value.tzinfo is not None and value.utcoffset() is not None


def ghi_feature_values(features: Mapping[str, float]) -> dict[str, float] | None:
    """Explicit regimes, with conservative backward-compatible archive defaults.

    Legacy rows without any GHI marker are NWP. Legacy applied-GHI rows already
    carry gain AND age; these may be classified as GHI, never silently as NWP.
    An incomplete or contradictory marker set fails closed.
    """
    markers = {"ghi_nowcast_gain", "ghi_observation_age_seconds", "ghi_observation_w_m2"}
    explicit = features.get("ghi_regime")
    if explicit is None:
        regime = 1 if markers.intersection(features) else 0
    else:
        if isinstance(explicit, bool) or explicit not in (0, 1):
            return None
        regime = int(explicit)
    if regime and not {"ghi_nowcast_gain", "ghi_observation_age_seconds"} <= set(features):
        return None
    gain = features.get("ghi_nowcast_gain", 1.0)
    age = features.get("ghi_observation_age_seconds", 0.0)
    if any(isinstance(value, bool) or not isinstance(value, (int, float)) or not math.isfinite(value) for value in (gain, age)):
        return None
    if not 0.35 <= gain <= 1.65 or not 0 <= age <= 300:
        return None
    if regime == 0 and (gain != 1 or age != 0 or "ghi_observation_w_m2" in features):
        return None
    return {"ghi_nowcast_gain": float(gain), "ghi_observation_age_seconds": float(age), "ghi_regime": float(regime)}


def feature_regime(features: Mapping[str, float]) -> str | None:
    values = ghi_feature_values(features)
    return None if values is None else "ghi" if values["ghi_regime"] else "nwp"


def _vector(features: Mapping[str, float]) -> list[float] | None:
    ghi = ghi_feature_values(features)
    if ghi is None:
        return None
    values = {**features, **ghi}
    try:
        row = [float(values[name]) for name in FEATURE_NAMES]
    except (KeyError, TypeError, ValueError, OverflowError):
        return None
    return row if all(math.isfinite(value) for value in row) else None


def _input_rejection(row: TrainingSample, as_of: datetime, vector, shade_factor, cap_w) -> str | None:
    """The input gate itself, in the original short-circuit order."""
    for name in ("issued_at", "start", "end", "observed_at"):
        if not _aware(getattr(row, name)):
            return f"invalid_{name}"
    if row.issued_at > row.start:
        return "issued_after_target_start"
    if row.start >= row.end:
        return "nonpositive_target_duration"
    if row.end > row.observed_at:
        return "observation_before_target_end"
    if row.observed_at > as_of:
        return "observation_not_yet_available"
    if not isinstance(row.features, Mapping):
        return "invalid_feature_vector"
    try:
        if not _aligned_duration(row):
            return "invalid_measurement_alignment"
    except (TypeError, ValueError, OverflowError):
        return "invalid_measurement_alignment"
    if row.curtailed:
        return "curtailed"
    if vector is None:
        return "invalid_feature_vector"
    if shade_factor is None:
        return "invalid_shade_factor"
    if cap_w is None:
        return "invalid_output_cap"
    try:
        if not math.isfinite(row.baseline_w):
            return "invalid_baseline"
        if not math.isfinite(row.actual_w):
            return "invalid_actual_power"
        if not 0 < row.baseline_w <= cap_w * (1.0 + 1e-8):
            return "baseline_out_of_range"
        if not 0 <= row.actual_w <= cap_w * (1.1 + 1e-8):
            return "actual_power_out_of_range"
        if not row.features.get("sun_elevation_deg", 0) > 0:
            return "nonpositive_sun_elevation"
        if not row.features["lead_hours"] >= 0:
            return "negative_lead_time"
        # The original forecast cell may have asymmetric unmeasured edges.
        # Its lead locates that cell's midpoint, not the measured support's.
        elapsed = (row.end - row.start).total_seconds()
        target = row.features.get("target_duration_seconds", elapsed)
        shift = (midpoint_lead_hours(row.issued_at, row.start, row.end)
                 - row.features["lead_hours"]) * 3600
        left, right = (target - elapsed) / 2 + shift, (target - elapsed) / 2 - shift
        edge = row.features.get("measurement_edge_seconds",
                                row.features.get("measurement_edge_fraction", 0.0) * target)
        if (min(left, right) < -1e-6
                or not math.isclose(max(left, right), edge, rel_tol=1e-9, abs_tol=1e-6)):
            return "lead_time_mismatch"
        if (row.start - row.issued_at).total_seconds() < left - 1e-6:
            return "issued_after_target_start"
        if (as_of - row.end).total_seconds() < right - 1e-6:
            return "target_not_yet_completed"
        if not math.isclose(row.features["baseline_w"], row.baseline_w, rel_tol=1e-8, abs_tol=1e-6):
            return "baseline_feature_mismatch"
    except (TypeError, ValueError, OverflowError):
        return "invalid_feature_vector"
    return None


def _valid_shade_factor(features: Mapping[str, float]) -> float | None:
    raw = features.get("beam_shade_factor", 1.0)
    if isinstance(raw, bool) or not isinstance(raw, (int, float)) or not math.isfinite(float(raw)):
        return None
    value = float(raw)
    if not 0.0 <= value <= 1.0:
        return None
    if value < 1.0 - 1e-6 and feature_shade_bin(features) is None:
        return None
    return value


def _shade_reference(rows: Iterable[TrainingSample]) -> dict[tuple[int, int], float]:
    """Latest archived phase of this training subset, never of its holdouts."""
    latest = {}
    for row in rows:
        if (s_bin := feature_shade_bin(row.features)) is not None:
            key = row.issued_at, row.start
            if s_bin not in latest or key >= latest[s_bin][0]:
                latest[s_bin] = (key, float(row.features.get("beam_shade_factor", 1.0)))
    return {s_bin: value for s_bin, (_, value) in latest.items()}


def _shade_training_indices(rows: list[TrainingSample], indices: tuple[int, ...]) -> tuple[int, ...]:
    reference = _shade_reference(rows[index] for index in indices)
    return tuple(index for index in indices
                 if (s_bin := feature_shade_bin(rows[index].features)) is None
                 or shade_factors_compatible(float(rows[index].features.get("beam_shade_factor", 1.0)), reference[s_bin]))


def _valid_output_cap(features: Mapping[str, float], configured_cap: float | None = None) -> float | None:
    raw = features.get("output_cap_w")
    if raw is not None:
        if isinstance(raw, bool) or not isinstance(raw, (int, float)) or not math.isfinite(float(raw)) or float(raw) <= 0:
            return None
        feat_cap = float(raw)
        if configured_cap is not None and not math.isclose(feat_cap, configured_cap, rel_tol=1e-6, abs_tol=1e-6):
            return None
        return feat_cap
    if (isinstance(configured_cap, bool) or not isinstance(configured_cap, (int, float))
            or not math.isfinite(configured_cap) or configured_cap <= 0):
        return None
    return float(configured_cap)


def _interval_weights(rows: list[TrainingSample]) -> np.ndarray:
    return _weights(rows)


def _weights(rows: list[TrainingSample]) -> np.ndarray:
    # Each measured second has a total weight of one, including partially
    # overlapping targets and repeated origins. Gaps receive zero weight.
    events = defaultdict(Counter)
    for row in rows:
        for start, end in row.measurement_support or ((row.start, row.end),):
            events[row.inverter_id][start] += 1
            events[row.inverter_id][end] -= 1
    integrals = {}
    for inverter, changes in events.items():
        active, integral, previous, values = 0, 0.0, None, {}
        for stamp, change in sorted(changes.items()):
            if previous is not None and active:
                integral += (stamp - previous).total_seconds() / active
            values[stamp] = integral
            active += change
            previous = stamp
        integrals[inverter] = values
    return np.array([sum(integrals[row.inverter_id][end] - integrals[row.inverter_id][start]
                         for start, end in row.measurement_support or ((row.start, row.end),))
                     for row in rows])


def _mae(actual: np.ndarray, predicted: np.ndarray, weights: np.ndarray) -> float:
    return float(np.average(np.abs(actual - predicted), weights=weights))


class ResidualLearner:
    """Gradient boosted residuals gated against physics on independent days.

    ``min_days`` counts unique target dates in ``timezone_name``. Defaults need
    28 days, 240 distinct UTC target hours, and four days in each held-out block.
    Interval duration weights prevent frequent energy-meter samples from
    outweighing slower meters or duplicate forecast origins.
    Unknown/missing features, night, curtailment and future labels are excluded.
    Training validity also requires that an issue predates the target interval
    and that its observation was finalized after the interval ended.
    Each lead bin additionally needs four independent validation days, 24 target
    hours in both training and validation, and the same improvement/win gate.
    Calibration bounds require four independent calibration days and 30 target
    hours in that specific bin. NWP and applied-GHI regimes have independent
    models, chronological gates, lead ranges and calibration. Neither regime
    activates or calibrates the other; legacy marker-free rows remain NWP.
    """

    def __init__(
        self,
        *,
        timezone_name: str = "UTC",
        min_days: int = 28,
        min_samples: int = 240,
        min_holdout_days: int = 4,
        min_bin_target_hours: int = 24,
        min_improvement: float = 0.05,
        min_daily_win_fraction: float = 0.6,
        calibration_coverage: float = 0.9,
        output_caps: Mapping[str, float] | None = None,
    ) -> None:
        if min_days < 7 or min_samples < 12 or min_holdout_days < 1 or min_bin_target_hours < 12:
            raise ValueError("Insufficient minimum history configuration")
        if not 0 <= min_improvement < 1 or not 0.5 <= min_daily_win_fraction <= 1:
            raise ValueError("Invalid activation threshold")
        if not 0 < calibration_coverage < 1:
            raise ValueError("Invalid calibration coverage")
        self.output_caps: dict[str, float] = {}
        if output_caps is not None:
            for key, cap in output_caps.items():
                if isinstance(cap, bool) or not isinstance(cap, (int, float)) or not math.isfinite(float(cap)) or float(cap) <= 0:
                    raise ValueError("Invalid output cap")
                self.output_caps[str(key)] = float(cap)
        self.timezone = ZoneInfo(timezone_name)
        self.min_days = min_days
        self.min_samples = min_samples
        self.min_holdout_days = min_holdout_days
        self.min_bin_target_hours = min_bin_target_hours
        self.min_improvement = min_improvement
        self.min_daily_win_fraction = min_daily_win_fraction
        self.calibration_coverage = calibration_coverage
        self._models: dict[tuple[str, str], tuple[GradientBoostingRegressor, dict[int, tuple[float | None, float, float, dict[tuple[int, int], float]]]]] = {}
        self._bin_shade_factors: dict[tuple[str, str], dict[tuple[int, int], float]] = {}
        self.status: dict[str, dict] = {}
        self._regime_status: dict[str, dict[str, dict]] = {}
        self.fit_cache: FitCache | None = None

    def fit(self, samples: Iterable[TrainingSample], as_of: datetime,
            *, output_caps: Mapping[str, float] | None = None, diagnostics: dict | None = None) -> ResidualLearner:
        """Rebuild only from finalized labels available at ``as_of``.

        Ambiguous duplicate issues (same issue/interval, different features or
        label) are dropped together. A target with conflicting actual values
        across issues is dropped altogether, rather than selecting a lucky row.
        Whole targets belong to their local start date, including UTC hours
        crossing local midnight. Earlier blocks purge targets overlapping the
        next block's actual support; measured energy is never split.
        """
        if not _aware(as_of):
            raise ValueError("as_of must be timezone-aware")
        as_of = as_of.astimezone(timezone.utc)
        if self.fit_cache is None:
            return self._fit(samples, as_of, output_caps, diagnostics)
        with self.fit_cache.generation(as_of):
            return self._fit(samples, as_of, output_caps, diagnostics)

    def _fit(self, samples, as_of, output_caps, diagnostics):
        if output_caps is not None:
            for key, cap in output_caps.items():
                if isinstance(cap, bool) or not isinstance(cap, (int, float)) or not math.isfinite(float(cap)) or float(cap) <= 0:
                    raise ValueError("Invalid output cap")
                self.output_caps[str(key)] = float(cap)
        self._models.clear()
        self._bin_shade_factors.clear()
        self.status.clear()
        self._regime_status.clear()
        if diagnostics is not None:
            diagnostics.clear()
        details: dict[str, RejectionDetails] = {}
        groups: dict[str, list[TrainingSample]] = defaultdict(list)
        rejected: Counter[str] = Counter()
        rejected_regimes: Counter[tuple[str, str | None]] = Counter()
        for row in samples:
            groups[row.inverter_id]  # Keep diagnostics even if every row is rejected.
            mapped = isinstance(row.features, Mapping)
            vector = _vector(row.features) if mapped else None
            shade_factor = _valid_shade_factor(row.features) if mapped else None
            cap_w = _valid_output_cap(row.features, self.output_caps.get(row.inverter_id)) if mapped else None
            reason = _input_rejection(row, as_of, vector, shade_factor, cap_w)
            if reason is None:
                groups[row.inverter_id].append(row)
            else:
                rejected[row.inverter_id] += 1
                regime = feature_regime(row.features) if mapped else None
                rejected_regimes[row.inverter_id, regime] += 1
                if diagnostics is not None:
                    details.setdefault(row.inverter_id, RejectionDetails()).add(
                        row.start, row.end, [reason], issued_at=row.issued_at, regime=regime or "unknown")
        for inverter, raw_rows in groups.items():
            issues: dict[tuple, list[TrainingSample]] = defaultdict(list)
            for row in raw_rows:
                issues[row.issued_at, row.start, row.end].append(row)
            rows = []
            for duplicates in issues.values():
                first = duplicates[0]
                if all(row.actual_w == first.actual_w and row.baseline_w == first.baseline_w
                       and row.features == first.features for row in duplicates):
                    rows.append(first)
            labels: dict[tuple, set[float]] = defaultdict(set)
            for row in rows:
                labels[row.start, row.end].add(row.actual_w)
            rows = [row for row in rows if len(labels[row.start, row.end]) == 1]
            rows.sort(key=lambda row: (row.start, row.end, row.issued_at))
            self._regime_status[inverter] = {}
            shade_rejections = []
            for regime in ("nwp", "ghi"):
                self._fit_regime(inverter, regime, [row for row in rows if feature_regime(row.features) == regime],
                                 rejected_regimes[inverter, regime], shade_rejections)
            for row in shade_rejections:
                rejected[inverter] += 1
                if diagnostics is not None:
                    details.setdefault(inverter, RejectionDetails()).add(
                        row.start, row.end, ["incompatible_shade_baseline"],
                        issued_at=row.issued_at, regime=feature_regime(row.features) or "unknown")
            excluded = {id(row) for row in shade_rejections}
            rows = [row for row in rows if id(row) not in excluded]
            regimes = self._regime_status[inverter]
            # Flat validation metrics and lead bins belong to ONE explicitly
            # named regime. Prefer active NWP deterministically, then active
            # GHI; an inactive NWP report must not inherit GHI's active state.
            active = [name for name in ("nwp", "ghi") if regimes[name]["state"] == "active"]
            if active:
                primary = active[0]
            else:
                primary = "nwp" if not rows or any(feature_regime(row.features) == "nwp" for row in rows) else "ghi"
            report = {**regimes[primary], "primary_regime": primary, "active_regimes": active,
                      "regimes": regimes, "history_scope": "deduplicated_all_regimes",
                      "target_days": len({row.start.astimezone(self.timezone).date() for row in rows}),
                      "unique_intervals": len({(row.start, row.end) for row in rows}),
                      "unique_target_hours": _target_hours(rows), "issues": len(rows), "rejected_rows": rejected[inverter]}
            self.status[inverter] = report
            if diagnostics is not None:
                diagnostics[inverter] = details.get(inverter, RejectionDetails()).to_dict()
        return self

    def _fit_regime(self, inverter: str, regime: str, rows: list[TrainingSample], rejected: int,
                    shade_rejections: list[TrainingSample]) -> None:
        def day(row: TrainingSample):
            return row.start.astimezone(self.timezone).date()
        dates = sorted({day(row) for row in rows})
        unique = len({(row.start, row.end) for row in rows})
        target_hours = _target_hours(rows)
        report = {"state": "insufficient_history", "target_days": len(dates),
                  "unique_intervals": unique, "unique_target_hours": target_hours,
                  "issues": len(rows), "rejected_rows": rejected,
                  "evidence": "internal_chronological_validation"}
        self._regime_status[inverter][regime] = report
        def compatible_training(block):
            indices = set(_shade_training_indices(block, tuple(range(len(block)))))
            excluded = [row for index, row in enumerate(block) if index not in indices]
            shade_rejections.extend(excluded)
            report["rejected_rows"] += len(excluded)
            return [row for index, row in enumerate(block) if index in indices]

        if len(dates) < self.min_days or target_hours < self.min_samples:
            # No holdout or model exists yet; retain counted cold-start rejects.
            kept = compatible_training(rows)
            report.update(target_days=len({day(row) for row in kept}),
                          unique_intervals=len({(row.start, row.end) for row in kept}),
                          unique_target_hours=_target_hours(kept), issues=len(kept))
            return
        n_holdout = max(self.min_holdout_days, len(dates) // 5)
        if len(dates) - 2 * n_holdout < 3:
            return
        validation_start, calibration_start = dates[-2 * n_holdout], dates[-n_holdout]
        train = [row for row in rows if day(row) < validation_start]
        validation = [row for row in rows if validation_start <= day(row) < calibration_start]
        calibration = [row for row in rows if day(row) >= calibration_start]
        # Start-date grouping alone is insufficient for overlapping source
        # rasters. Keep each target whole and forbid shared label support at
        # both holdout boundaries, also in fractional-offset/DST timezones.
        validation_edge = min(row.start for row in validation)
        calibration_edge = min(row.start for row in calibration)
        train = [row for row in train if row.end <= validation_edge]
        validation = [row for row in validation if row.end <= calibration_edge]
        report["purged_boundary_overlap_rows"] = len(rows) - len(train + validation + calibration)
        # Fix target-day boundaries BEFORE selecting a training phase. Neither
        # a validation feature nor a calibration feature may remove fit rows.
        causal_train = train
        train = compatible_training(train)
        kept = train + validation + calibration
        if len(kept) != len(rows):
            report.update(target_days=len({day(row) for row in kept}),
                          unique_intervals=len({(row.start, row.end) for row in kept}),
                          unique_target_hours=_target_hours(kept), issues=len(kept))
            if report["target_days"] < self.min_days or report["unique_target_hours"] < self.min_samples:
                return
        report.update(train_end=dates[-2 * n_holdout - 1].isoformat(),
                      validation_start=validation_start.isoformat(),
                      validation_end=dates[-n_holdout - 1].isoformat(),
                      calibration_start=calibration_start.isoformat(),
                      calibration_end=dates[-1].isoformat())
        if len({day(row) for row in train}) < 3 or any(len({(row.start, row.end) for row in block}) < 12
               for block in (train, validation, calibration)):
            return
        train_weights = _weights(train)
        weights = _weights(validation)
        def fit_block(block, sample_weight):
            model = GradientBoostingRegressor(
                n_estimators=100, learning_rate=0.05, max_depth=3,
                min_samples_leaf=8, loss="huber", random_state=0,
            )
            x = [_vector(row.features) for row in block]
            y = [row.actual_w - row.baseline_w for row in block]
            if self.fit_cache is not None:
                return self.fit_cache.fit((inverter, regime, FEATURE_NAMES), model, x, y, sample_weight)
            model.fit(x, y, sample_weight=sample_weight)
            return model

        model = fit_block(train, train_weights)
        full_train_idx = _shade_training_indices(causal_train, tuple(range(len(causal_train))))
        max_train_observed = max(row.observed_at for row in causal_train)
        causal_cache: dict[tuple[int, ...], GradientBoostingRegressor | None] = {full_train_idx: model}

        regime_shade = _shade_reference(train)
        bin_specs: dict[int, tuple[list[TrainingSample], list[TrainingSample], float | None, float | None, dict[tuple[int, int], float]]] = {}
        for index in range(len(LEAD_BIN_NAMES)):
            bin_rows = [row for row in validation if lead_bin(row.features["lead_hours"]) == index]
            max_bin_issued = max((row.issued_at for row in bin_rows), default=None)
            train_rows = [
                row for row in train
                if lead_bin(row.features["lead_hours"]) == index
                and (max_bin_issued is None or row.observed_at <= max_bin_issued)
            ]
            lead_min = lead_max = None
            if train_rows and bin_rows:
                lead_min = max(min(row.features["lead_hours"] for row in train_rows), min(row.features["lead_hours"] for row in bin_rows))
                lead_max = min(max(row.features["lead_hours"] for row in train_rows), max(row.features["lead_hours"] for row in bin_rows))
                train_rows = [row for row in train_rows if lead_min <= row.features["lead_hours"] <= lead_max]
                bin_rows = [row for row in bin_rows if lead_min <= row.features["lead_hours"] <= lead_max]
                if bin_rows:
                    max_bin_issued = max(row.issued_at for row in bin_rows)
                    train_rows = [row for row in train_rows if row.observed_at <= max_bin_issued]
            train_shade_bins: dict[tuple[int, int], list[float]] = defaultdict(list)
            for r in train_rows:
                if (b := feature_shade_bin(r.features)) is not None:
                    train_shade_bins[b].append(float(r.features.get("beam_shade_factor", 1.0)))
            val_shade_bins: dict[tuple[int, int], list[float]] = defaultdict(list)
            for r in bin_rows:
                if (b := feature_shade_bin(r.features)) is not None:
                    val_shade_bins[b].append(float(r.features.get("beam_shade_factor", 1.0)))
            validated_shade: dict[tuple[int, int], float] = {}
            for b, t_factors in train_shade_bins.items():
                v_factors = val_shade_bins.get(b)
                if not v_factors:
                    continue
                all_factors = t_factors + v_factors
                ref_factor = regime_shade[b]
                if (
                    max(all_factors) - min(all_factors) <= SHADE_BASELINE_TOLERANCE + 1e-9
                    and all(shade_factors_compatible(f, ref_factor) for f in all_factors)
                ):
                    validated_shade[b] = ref_factor
            bin_specs[index] = (train_rows, bin_rows, lead_min, lead_max, validated_shade)

        causal_shade_cache = {}

        def _is_shade_supported(h: TrainingSample, avail_idx: tuple[int, ...]) -> bool:
            h_bin = lead_bin(h.features["lead_hours"])
            shade_factor = float(h.features.get("beam_shade_factor", 1.0))
            s_bin = feature_shade_bin(h.features)
            # Replay each holdout using only the training phase whose labels
            # were available at ITS issue. Later training phases are not even
            # allowed to filter this earlier model's input subset.
            if avail_idx not in causal_shade_cache:
                causal_shade_cache[avail_idx] = _shade_reference(causal_train[i] for i in avail_idx)
            reference = causal_shade_cache[avail_idx]
            if s_bin in reference and not shade_factors_compatible(shade_factor, reference[s_bin]):
                return False
            if shade_factor < 1.0 - 1e-6:
                return any(
                    lead_bin(causal_train[i].features["lead_hours"]) == h_bin
                    and feature_shade_bin(causal_train[i].features) == s_bin
                    and shade_factors_compatible(shade_factor, float(causal_train[i].features.get("beam_shade_factor", 1.0)))
                    for i in avail_idx
                )
            return True

        def _is_final_shade_supported(h: TrainingSample, validated_shade) -> bool:
            # Calibration describes the final publishable training phase, not
            # an earlier causal subset or an unvalidated shaded solar window.
            factor = float(h.features.get("beam_shade_factor", 1.0))
            s_bin = feature_shade_bin(h.features)
            if s_bin in regime_shade and not shade_factors_compatible(factor, regime_shade[s_bin]):
                return False
            return factor >= 1.0 - 1e-6 or (
                s_bin in validated_shade and shade_factors_compatible(factor, validated_shade[s_bin]))

        def _causal_model(avail_idx: tuple[int, ...]) -> GradientBoostingRegressor | None:
            if avail_idx in causal_cache:
                return causal_cache[avail_idx]
            avail_rows = [causal_train[i] for i in avail_idx]
            if (len({(r.start, r.end) for r in avail_rows}) < 12
                    or len({day(r) for r in avail_rows}) < 3):
                causal_cache[avail_idx] = None
                return None
            sub = fit_block(avail_rows, _interval_weights(avail_rows))
            causal_cache[avail_idx] = sub
            return sub

        def _predict_holdout(holdout_rows: list[TrainingSample]) -> np.ndarray:
            preds = np.full(len(holdout_rows), np.nan, dtype=float)
            by_avail: dict[tuple[int, ...], list[int]] = defaultdict(list)
            for pos, h in enumerate(holdout_rows):
                if h.issued_at >= max_train_observed:
                    avail_idx = full_train_idx
                else:
                    avail_idx = _shade_training_indices(causal_train, tuple(
                        i for i, t in enumerate(causal_train) if t.observed_at <= h.issued_at))
                h_bin = lead_bin(h.features["lead_hours"])
                if any(lead_bin(causal_train[i].features["lead_hours"]) == h_bin for i in avail_idx):
                    by_avail[avail_idx].append(pos)
            for avail_idx, positions in by_avail.items():
                sub = _causal_model(avail_idx)
                if sub is None:
                    continue
                res_positions = [p for p in positions if _is_shade_supported(holdout_rows[p], avail_idx)]
                fb_positions = [p for p in positions if not _is_shade_supported(holdout_rows[p], avail_idx)]
                for p in fb_positions:
                    h = holdout_rows[p]
                    cap_val = _valid_output_cap(h.features, self.output_caps.get(inverter)) or math.inf
                    if math.isfinite(h.baseline_w):
                        preds[p] = min(cap_val, max(0.0, h.baseline_w))
                if res_positions:
                    raw = sub.predict([_vector(holdout_rows[p].features) for p in res_positions])
                    for p, delta in zip(res_positions, raw):
                        h = holdout_rows[p]
                        cap_val = _valid_output_cap(h.features, self.output_caps.get(inverter)) or math.inf
                        val = h.baseline_w + float(delta)
                        if math.isfinite(val):
                            preds[p] = min(cap_val, max(0.0, val))
            return preds

        baseline = np.array([row.baseline_w for row in validation])
        actual = np.array([row.actual_w for row in validation])
        predicted = _predict_holdout(validation)
        baseline_mae = _mae(actual, baseline, weights)
        model_mae = _mae(actual, predicted, weights) if np.all(np.isfinite(predicted)) else math.inf
        wins = []
        for target_day in sorted({day(row) for row in validation}):
            mask = np.array([day(row) == target_day for row in validation])
            wins.append(bool(np.all(np.isfinite(predicted[mask])))
                        and _mae(actual[mask], predicted[mask], weights[mask])
                        < _mae(actual[mask], baseline[mask], weights[mask]))
        win_fraction = sum(wins) / len(wins)
        report.update(physics_validation_mae_w=baseline_mae, residual_validation_mae_w=model_mae,
                      validation_daily_win_fraction=win_fraction)
        if (not np.all(np.isfinite(predicted)) or baseline_mae <= 0
                or model_mae >= baseline_mae * (1 - self.min_improvement)
                or win_fraction < self.min_daily_win_fraction):
            report["state"] = "rejected_validation"
            return
        supported: dict[int, tuple[float | None, float, float, dict[tuple[int, int], float]]] = {}
        bin_reports = {}
        report["lead_bins"] = bin_reports
        for index, name in enumerate(LEAD_BIN_NAMES):
            train_rows, bin_rows, lead_min, lead_max, validated_shade = bin_specs[index]
            bin_report = {"state": "insufficient_validation", "train_target_hours": _target_hours(train_rows),
                          "train_target_days": len({day(row) for row in train_rows}),
                          "validation_target_hours": _target_hours(bin_rows),
                          "validation_target_days": len({day(row) for row in bin_rows})}
            bin_reports[name] = bin_report
            if (bin_report["train_target_hours"] < self.min_bin_target_hours
                    or bin_report["validation_target_hours"] < self.min_bin_target_hours
                    or bin_report["train_target_days"] < self.min_holdout_days
                    or bin_report["validation_target_days"] < self.min_holdout_days):
                continue
            mask = np.array([lead_bin(row.features["lead_hours"]) == index and lead_min <= row.features["lead_hours"] <= lead_max for row in validation])
            bin_weights = _weights(bin_rows)
            bin_actual, bin_baseline, bin_predicted = actual[mask], baseline[mask], predicted[mask]
            physics_mae = _mae(bin_actual, bin_baseline, bin_weights)
            residual_mae = _mae(bin_actual, bin_predicted, bin_weights) if np.all(np.isfinite(bin_predicted)) else math.inf
            bin_wins = []
            for target_day in sorted({day(row) for row in bin_rows}):
                day_mask = np.array([day(row) == target_day for row in bin_rows])
                bin_wins.append(bool(np.all(np.isfinite(bin_predicted[day_mask])))
                                and _mae(bin_actual[day_mask], bin_predicted[day_mask], bin_weights[day_mask])
                                < _mae(bin_actual[day_mask], bin_baseline[day_mask], bin_weights[day_mask]))
            bin_win_fraction = sum(bin_wins) / len(bin_wins)
            bin_report.update(physics_validation_mae_w=physics_mae, residual_validation_mae_w=residual_mae,
                              validation_daily_win_fraction=bin_win_fraction)
            if (physics_mae <= 0 or residual_mae >= physics_mae * (1 - self.min_improvement)
                    or bin_win_fraction < self.min_daily_win_fraction
                    or not np.all(np.isfinite(bin_predicted))):
                bin_report["state"] = "rejected_validation"
                continue
            # One deterministic issue per measured target *within this bin*,
            # restricted to genuinely supported residual applications.
            targets: dict[tuple, TrainingSample] = {}
            for row in calibration:
                if lead_bin(row.features["lead_hours"]) == index and lead_min <= row.features["lead_hours"] <= lead_max:
                    targets.setdefault((row.start, row.end), row)
            bin_calibration = []
            for row in targets.values():
                # Bounds describe the published final fit, not earlier causal
                # submodels used for activation. Keep the original first issue
                # per target; a later issue must not replace an ineligible one.
                # This conservative cutoff covers the entire regime training
                # block (including rows excluded by the final phase filter).
                if row.issued_at < max_train_observed:
                    continue
                avail_idx = full_train_idx
                if (
                    any(lead_bin(causal_train[i].features["lead_hours"]) == index for i in avail_idx)
                    and _causal_model(avail_idx) is not None
                    and _is_shade_supported(row, avail_idx)
                    and _is_final_shade_supported(row, validated_shade)
                ):
                    bin_calibration.append(row)
            calibration_hours = _target_hours(bin_calibration)
            calibration_days = len({day(row) for row in bin_calibration})
            radius = None
            if calibration_hours >= 30 and calibration_days >= self.min_holdout_days:
                raw = model.predict([_vector(row.features) for row in bin_calibration])
                cal_predicted = np.array([row.baseline_w + float(delta)
                                          for row, delta in zip(bin_calibration, raw)])
                caps = [_valid_output_cap(row.features, self.output_caps.get(inverter)) or math.inf
                        for row in bin_calibration]
                cal_predicted = np.where(np.isfinite(cal_predicted),
                                         np.minimum(caps, np.maximum(0.0, cal_predicted)), np.nan)
                errors = np.abs(np.array([row.actual_w for row in bin_calibration]) - cal_predicted)
                if np.all(np.isfinite(errors)):
                    order = np.argsort(errors)
                    duration_weights = _weights(bin_calibration)[order]
                    cumulative = np.cumsum(duration_weights) / duration_weights.sum()
                    radius = float(errors[order[min(len(order) - 1,
                                                  int(np.searchsorted(cumulative, self.calibration_coverage)))]])
            # The range and activation scores above both use the independent
            # train/validation intersection, never the whole named lead bin.
            supported[index] = (radius, lead_min, lead_max, validated_shade)
            bin_report.update(state="active", supported_lead_min_hours=lead_min, supported_lead_max_hours=lead_max, calibration_unique_intervals=len(bin_calibration),
                              calibration_target_hours=calibration_hours, calibration_target_days=calibration_days,
                              calibration_radius_w=radius,
                              uncertainty="empirical_calibration_absolute_error" if radius is not None else "unavailable",
                              nominal_calibration_coverage=self.calibration_coverage if radius is not None else None)
        if supported:
            self._models[inverter, regime] = (model, supported)
            self._bin_shade_factors[inverter, regime] = regime_shade
            report.update(state="active", uncertainty="per_lead_bin_empirical_calibration")
            self._capture_training_support(inverter, regime, train)
        else:
            report["state"] = "insufficient_lead_validation"

    def _capture_training_support(self, inverter: str, regime: str, train: list[TrainingSample]) -> None:
        """Offline subclass hook for the exact accepted fit block; retain nothing by default."""

    def predict(self, inverter_id: str, features: Mapping[str, float], baseline_w: float, cap_w: float) -> Prediction:
        """Return bounded finite power; unknown models safely retain physics."""
        if not math.isfinite(cap_w) or cap_w < 0:
            raise ValueError("cap_w must be finite and nonnegative")
        if not math.isfinite(baseline_w) or baseline_w < 0:
            raise ValueError("baseline_w must be finite and nonnegative")
        fallback_w = min(baseline_w, cap_w)
        vector = _vector(features)
        shade_factor = _valid_shade_factor(features)
        feat_cap = _valid_output_cap(features, cap_w)
        if baseline_w == 0:
            return Prediction(0.0, status="physics_night")
        if (vector is None or shade_factor is None or feat_cap is None
                or vector[LEAD_FEATURE_INDEX] < 0
                or not math.isclose(vector[0], baseline_w, rel_tol=1e-8, abs_tol=1e-6)):
            return Prediction(fallback_w, status="physics_invalid_features")
        if vector[1] <= 0:
            return Prediction(0.0, status="physics_night")
        regime = feature_regime(features)
        fitted = self._models.get((inverter_id, regime))
        if fitted is None:
            reason = self._regime_status.get(inverter_id, {}).get(regime, {}).get("state", "cold_start")
            # Existing NWP-only callers keep their status strings. A missing
            # opposite regime is explicit even when another regime is active.
            other_active = any(key[0] == inverter_id for key in self._models)
            prefix = "physics_regime_" if other_active else "physics_"
            return Prediction(fallback_w, status=f"{prefix}{reason}")
        model, supported = fitted
        index = lead_bin(vector[LEAD_FEATURE_INDEX])
        if index not in supported:
            reason = self._regime_status[inverter_id][regime]["lead_bins"][LEAD_BIN_NAMES[index]]["state"]
            return Prediction(fallback_w, status=f"physics_lead_{reason}")
        radius, lead_min, lead_max, validated_shade = supported[index]
        if not lead_min <= vector[LEAD_FEATURE_INDEX] <= lead_max:
            return Prediction(fallback_w, status="physics_lead_outside_validated_range")
        s_bin = feature_shade_bin(features)
        regime_shade = self._bin_shade_factors.get((inverter_id, regime), {})
        if shade_factor < 1.0 - 1e-6:
            if (s_bin is None or s_bin not in validated_shade
                    or not shade_factors_compatible(shade_factor, validated_shade[s_bin])):
                return Prediction(fallback_w, status="physics_unvalidated_shade_baseline")
        elif s_bin is not None and s_bin in regime_shade:
            if not shade_factors_compatible(shade_factor, regime_shade[s_bin]):
                return Prediction(fallback_w, status="physics_unvalidated_shade_baseline")
        value = baseline_w + float(model.predict([vector])[0])
        if not math.isfinite(value):
            return Prediction(fallback_w, status="physics_nonfinite_model")
        value = min(cap_w, max(0.0, value))
        return Prediction(value, max(0.0, value - radius) if radius is not None else None,
                          min(cap_w, value + radius) if radius is not None else None,
                          "residual_empirical_calibration" if radius is not None else "residual_no_uncertainty")
