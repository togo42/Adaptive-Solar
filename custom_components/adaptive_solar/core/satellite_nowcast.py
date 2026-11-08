"""Offline-only, fixed-policy satellite increment above an issued GHI forecast.

Nothing imports this module in the live forecast path. This is a bounded output
perturbation, not a new irradiance decomposition, fitted model or cloud-motion
forecast. PV output is never an irradiance/cloud observation.
"""
from __future__ import annotations

from dataclasses import dataclass, replace
from datetime import datetime, time, timedelta
from math import exp
from zoneinfo import ZoneInfo

from .models import ForecastPoint, ForecastResult, Observation, SiteConfig, finite_number, utc_time
from .physics import PhysicsUnavailable, clear_sky_ghi, clear_sky_ghi_mean, solar_position

POLICY = "satellite-increment-shadow-v1"
PRODUCT = "dwd_sis_europe_africa_v4"
MAX_INCREMENT = 0.15
DECAY_SECONDS = 1800.0
MAX_AGE_SECONDS = 3600
HORIZON_SECONDS = 5400
SHORT_LEADS = (("0_60min", 0, 60), ("60_120min", 60, 120), ("120_180min", 120, 180))


@dataclass(frozen=True)
class SatelliteCell:
    """One backward native ten-minute slot (W/m²), retaining unpublished nulls."""

    start: datetime
    end: datetime
    ghi: float | None
    dhi: float | None
    direct: float | None
    dni: float | None

    def __post_init__(self):
        for key in ("start", "end"):
            object.__setattr__(self, key, utc_time(getattr(self, key)))
        if (self.end - self.start).total_seconds() != 600 or self.end.timestamp() % 600:
            raise ValueError("Satellite cell must retain its native UTC ten-minute bounds")
        for key in ("ghi", "dhi", "direct", "dni"):
            if getattr(self, key) is not None:
                object.__setattr__(self, key, finite_number(getattr(self, key), key, 0, 2500))
        if all(value is not None for value in (self.ghi, self.dhi, self.direct)):
            if abs(self.direct + self.dhi - self.ghi) > max(2.0, .02 * self.ghi):
                # Invalid evidence is not a missing publication tail. Reject it
                # before selection instead of rescuing another/older cell.
                raise ValueError("Inconsistent horizontal irradiance partition")


@dataclass(frozen=True)
class SatelliteAttempt:
    """Real success receipt OR failure completion; never a nominal latency."""

    requested_at: datetime
    available_at: datetime
    cells: tuple[SatelliteCell, ...] = ()
    error: str | None = None
    product: str = PRODUCT

    def __post_init__(self):
        for key in ("requested_at", "available_at"):
            object.__setattr__(self, key, utc_time(getattr(self, key)))
        if self.product != PRODUCT or self.requested_at > self.available_at:
            raise ValueError("Invalid satellite source or request/receipt ordering")
        if self.error is not None and (not isinstance(self.error, str) or not self.error):
            raise ValueError("Invalid failure status")
        cells = tuple(sorted(self.cells, key=lambda row: row.start))
        if self.error and cells:
            raise ValueError("Failed attempt must not reuse old successful cells")
        if any(cell.end > self.available_at for cell in cells):
            raise ValueError("Uncompleted cell at real satellite receipt")
        if any(a.end > b.start for a, b in zip(cells, cells[1:])):
            raise ValueError("Duplicate/overlapping satellite cells")
        object.__setattr__(self, "cells", cells)


def select_satellite(attempts, cutoff):
    """Last complete cell of newest known attempt; null tails are normal latency."""
    cutoff = utc_time(cutoff)
    known = [row for row in attempts if row.available_at <= cutoff]
    if not known:
        return None, {"status": "no_received_satellite_attempt"}
    newest = max(row.requested_at for row in known)
    latest = [row for row in known if row.requested_at == newest]
    if any(row != latest[0] for row in latest):
        raise ValueError("Conflicting satellite attempts at same request time")
    attempt = latest[0]
    diagnostic = {"requested_at": attempt.requested_at.isoformat(),
                  "available_at": attempt.available_at.isoformat(), "product": attempt.product}
    if attempt.error:
        return None, {**diagnostic, "status": "satellite_failure", "error": attempt.error}
    cells = [cell for cell in attempt.cells if cell.end <= cutoff]
    if not cells:
        return None, {**diagnostic, "status": "no_completed_cell"}
    complete = [cell for cell in cells if all(getattr(cell, key) is not None
                                             for key in ("ghi", "dhi", "direct", "dni"))]
    latest_complete = max((cell.end for cell in complete), default=None)
    missing = [cell for cell in cells if any(getattr(cell, key) is None
                                            for key in ("ghi", "dhi", "direct", "dni"))]
    diagnostic.update(latest_interval_end=max(cell.end for cell in cells).isoformat(),
                      latest_complete_end=latest_complete.isoformat() if latest_complete else None,
                      missing_cells=len(missing),
                      missing_tail_cells=sum(latest_complete is None or cell.end > latest_complete for cell in missing))
    if not complete:
        return None, {**diagnostic, "status": "no_complete_native_cells"}
    cell = max(complete, key=lambda row: row.end)
    diagnostic.update(cell_start=cell.start.isoformat(), cell_end=cell.end.isoformat(),
                      age_seconds=(cutoff - cell.end).total_seconds())
    if (cutoff - cell.end).total_seconds() > MAX_AGE_SECONDS:
        return None, {**diagnostic, "status": "satellite_stale"}
    return cell, {**diagnostic, "status": "usable"}


def decay_weight(start, end, cell_end):
    """Exact mean exp(-age/30min), truncated 90min after native cell end."""
    start, end, cell_end = (utc_time(value) for value in (start, end, cell_end))
    if not cell_end <= start < end:
        raise ValueError("Correction interval must be future to the completed cell")
    stop = min(end, cell_end + timedelta(seconds=HORIZON_SECONDS))
    if stop <= start:
        return 0.0
    a, b = (start - cell_end).total_seconds(), (stop - cell_end).total_seconds()
    return DECAY_SECONDS * (exp(-a / DECAY_SECONDS) - exp(-b / DECAY_SECONDS)) / (end - start).total_seconds()


def future_windows(cutoff, timezone_name):
    """Fixed short leads plus the true remaining local day, never yesterday."""
    cutoff = utc_time(cutoff)
    zone = ZoneInfo(timezone_name)
    tomorrow = cutoff.astimezone(zone).date() + timedelta(days=1)
    midnight = utc_time(datetime.combine(tomorrow, time(), zone))
    windows = {name: (cutoff + timedelta(minutes=a), cutoff + timedelta(minutes=b))
               for name, a, b in SHORT_LEADS}
    # Short leads crossing midnight belong to another task/day, not rest-day.
    windows["rest_of_day"] = (cutoff, midnight)
    return windows


def shadow_forecast(site: SiteConfig, original: ForecastResult, received_at: datetime,
                    cutoff: datetime, observations: tuple[Observation, ...], attempts,
                    *, boundaries: tuple[datetime, ...] = ()):
    """Return future original/candidate plus explicit neutral/failure reasons.

    The satellite clear-sky index is compared to the SAME local GHI observation
    already evidenced in the issued result's features. It is NOT multiplied by
    the original NWP gain again. A gain of one is neutral when those indices
    agree. Only existing GHI-regime cells can receive this increment. Optional
    task boundaries preserve the issued mean while integrating decay exactly.
    """
    cutoff, received_at = utc_time(cutoff), utc_time(received_at)
    if not original.issued_at <= received_at <= cutoff:
        raise ValueError("Original forecast must have a real receipt before cutoff")
    if any(row.time > original.issued_at for row in observations):
        raise ValueError("Original observations must not follow the calculation cutoff")
    caps = {inv.id: inv.output_cap_w for inv in site.inverters}
    cuts = sorted({utc_time(value) for value in boundaries})
    baseline = []
    for point in original.points:
        if point.inverter_id not in caps or point.power_w > caps[point.inverter_id] + 1e-6:
            raise ValueError("Original forecast violates declared physical scope/cap")
        start = max(point.start, cutoff)
        if start >= point.end:
            continue
        edges = [start, *(value for value in cuts if start < value < point.end), point.end]
        baseline.extend(replace(point, start=a, end=b) for a, b in zip(edges, edges[1:]))
    future = ForecastResult(cutoff, tuple(baseline))
    cell, diagnostic = select_satellite(attempts, cutoff)
    diagnostic.update(policy=POLICY, operational_use=False, increment=0.0, corrected_cells=0)
    candidates = [row for row in observations if row.ghi_w_m2 is not None
                  and row.inverter_id in caps and 0 <= (cutoff - row.time).total_seconds() <= 300]
    observation = max(candidates, key=lambda row: row.time) if candidates else None
    if observation is None:
        return future, future, {**diagnostic, "status": "no_fresh_local_ghi", "eligible_baseline": False}
    if len({row.ghi_w_m2 for row in candidates if row.time == observation.time}) != 1:
        return future, future, {**diagnostic, "status": "conflicting_local_ghi", "eligible_baseline": False}
    # Bind to actually applied local input, not merely a configured/live sensor.
    def matches(point):
        features = point.features
        return (features.get("ghi_regime") == 1
                and 0.35 <= features.get("ghi_nowcast_gain", 0) <= 1.65
                and features.get("ghi_observation_w_m2") == observation.ghi_w_m2
                and features.get("ghi_observation_age_seconds") == (original.issued_at - observation.time).total_seconds())

    applied = [point for point in baseline if matches(point)]
    if not applied:
        return future, future, {**diagnostic, "status": "local_ghi_not_evidenced_in_baseline", "eligible_baseline": False}
    diagnostic["eligible_baseline"] = True
    if cell is None:
        return future, future, diagnostic
    try:
        local_clear = clear_sky_ghi(site, observation.time)
        satellite_clear = clear_sky_ghi_mean(site, cell.start, cell.end)
        elevation = solar_position(site, observation.time).elevation_deg
    except PhysicsUnavailable:
        return future, future, {**diagnostic, "status": "nonfinite_geometry"}
    if elevation < 15 or min(local_clear, satellite_clear) < 150 or observation.ghi_w_m2 < 50:
        return future, future, {**diagnostic, "status": "weak_irradiance_reference"}
    local_index = observation.ghi_w_m2 / local_clear
    satellite_index = cell.ghi / satellite_clear
    increment = max(-MAX_INCREMENT, min(MAX_INCREMENT, satellite_index / local_index - 1))
    shadow = []
    for point in baseline:
        weight = decay_weight(point.start, point.end, cell.end) if matches(point) else 0.0
        power = min(caps[point.inverter_id], max(0.0, point.power_w * (1 + increment * weight)))
        # No invented calibrated uncertainty for an output-level perturbation.
        shadow.append(ForecastPoint(point.start, point.end, point.inverter_id, point.baseline_w, power,
                                    features={**point.features, "satellite_increment": increment * weight}))
    changed = sum(a.power_w != b.power_w for a, b in zip(baseline, shadow))
    diagnostic.update(status="neutral_agreement" if not increment else "applied" if changed else "neutral_output", increment=increment,
                      local_clear_sky_index=local_index, satellite_clear_sky_index=satellite_index,
                      corrected_cells=changed)
    return future, ForecastResult(cutoff, tuple(shadow)), diagnostic
