"""Frozen MTG irradiance correction and bounded read-only collector handoff.

No fitting, HTTP, timers or offline shade tables. The caller reads the handoff in
an executor. Only the newest attempt is considered: missing native tail cells in
that successful response are distinct from rescuing an older successful response.
"""
from __future__ import annotations

from dataclasses import dataclass
from datetime import datetime, timedelta
import json
import math
import os
from pathlib import Path
import stat
from typing import Any, Mapping

from .models import SiteConfig, finite_number, utc_time

CONF_MTG_SHADE = "mtg_shade"
MTG_SOURCE = "dwd_sis_europe_africa_v4"
MTG_MODEL = "only::dwd_sis_europe_africa_v4.gated"
MTG_MODEL_SOURCE_SHA256 = "a2845f82e6415437571dc7ca7c2d6b5f43624bc9271b4dd280e3be2a662d4850"
MTG_FIT_END = "2026-10-10"
MTG_AMPLITUDE = 4.0
MTG_DECAY = 0.104
MTG_ELEVATION_MIN = 2.211770911582461
MTG_ELEVATION_MAX = 47.32229808103299
MAX_HANDOFF_BYTES = 256 * 1024
MAX_CELLS = 288
MAX_SATELLITE_AGE = timedelta(minutes=30)
MAX_RAW_FALLBACK = timedelta(minutes=30)
CELL_DURATION = timedelta(minutes=10)
# Input consistency only, not fitted correction parameters: allow small
# independent component rounding without accepting contradictory horizontal
# fluxes. These are direct-HORIZONTAL + diffuse, never normal-incidence DNI.
PARTITION_ABSOLUTE_TOLERANCE_W_M2 = 2.0
PARTITION_RELATIVE_TOLERANCE = 0.02


def _stamp(value: Any) -> datetime:
    if not isinstance(value, str) or len(value) > 128:
        raise ValueError("invalid satellite time")
    return utc_time(datetime.fromisoformat(value))


@dataclass(frozen=True)
class MTGCell:
    start: datetime
    end: datetime
    received_at: datetime
    ghi: float
    dhi: float
    direct: float
    dni: float

    @property
    def direct_fraction(self) -> float | None:
        return min(1.0, max(0.0, self.direct / self.ghi)) if self.ghi >= 10 else None


@dataclass(frozen=True)
class MTGSnapshot:
    status: str
    received_at: datetime | None = None
    cells: tuple[MTGCell, ...] = ()
    latest_interval_end: datetime | None = None
    missing_tail_cells: int = 0
    missing_cells: int = 0

    @property
    def latest_complete_end(self) -> datetime | None:
        return max((cell.end for cell in self.cells), default=None)

    def latest(self, now: datetime, at: datetime) -> MTGCell | None:
        """Latest complete cell of THIS response, never an older response."""
        now, at = utc_time(now), utc_time(at)
        if (self.status != "ok" or self.received_at is None
                or not timedelta(0) <= now - self.received_at <= MAX_SATELLITE_AGE):
            return None
        cell = max(self.cells, key=lambda cell: cell.end, default=None)
        if (cell is None or cell.received_at > now or cell.end > cell.received_at
                or not timedelta(0) <= now - cell.end <= MAX_SATELLITE_AGE
                or not timedelta(0) <= at - cell.end <= MAX_SATELLITE_AGE):
            return None
        return cell


def parse_mtg_handoff(payload: Any, site: SiteConfig, now: datetime) -> MTGSnapshot:
    """Accept a normalized last satellite attempt or one collector capture.

    The handoff must retain the request coordinates (or explicit ``site``).
    It is untrusted input, not a proof of source authenticity/physical quality.
    """
    now = utc_time(now)
    if not isinstance(payload, dict):
        raise ValueError("invalid satellite handoff")
    location = payload.get("site")
    if payload.get("schema") == "irradiance-live-capture-v1":
        location = payload.get("config", {}).get("site")
        attempts = payload.get("satellite")
        if payload.get("satellite_poll_status") != "performed" or not isinstance(attempts, list) or len(attempts) != 1:
            return MTGSnapshot("no_latest_attempt")
        payload = attempts[0]
    if not isinstance(payload, dict) or payload.get("source_id") != MTG_SOURCE:
        raise ValueError("incorrect satellite source")
    if location is None:
        location = payload.get("request", {}).get("parameters")
    if not isinstance(location, Mapping):
        raise ValueError("missing satellite site")
    for field in ("latitude", "longitude"):
        coordinate = finite_number(location.get(field), field)
        if abs(coordinate - getattr(site, field)) > 1e-6:
            raise ValueError("satellite site mismatch")
    status = payload.get("status")
    if not isinstance(status, str) or not 1 <= len(status) <= 80:
        raise ValueError("invalid satellite status")
    received = _stamp(payload["received_at"]) if payload.get("received_at") is not None else None
    if received is not None and received > now:
        raise ValueError("future satellite receipt")
    if status != "ok" or payload.get("error") is not None or ("http_status" in payload and payload["http_status"] != 200):
        return MTGSnapshot("latest_attempt_failed", received)
    if received is None:
        raise ValueError("missing satellite receipt")
    rows = payload.get("intervals")
    if not isinstance(rows, list) or len(rows) > MAX_CELLS:
        raise ValueError("satellite cell bound exceeded")
    cells = {}
    for row in rows:
        if not isinstance(row, dict) or row.get("unit") != "W/m²":
            raise ValueError("invalid satellite cell")
        start, end = _stamp(row.get("start")), _stamp(row.get("end"))
        if end - start != CELL_DURATION or end.timestamp() % CELL_DURATION.total_seconds() or end > received:
            raise ValueError("invalid or incomplete satellite support")
        if _stamp(row.get("available_at")) != received:
            raise ValueError("satellite cell receipt mismatch")
        values = tuple(finite_number(row[key], key, 0, 2000) if row.get(key) is not None else None
                       for key in ("ghi", "dhi", "direct", "dni"))
        ghi, dhi, direct, _ = values
        if ghi is not None and dhi is not None and direct is not None:
            tolerance = max(PARTITION_ABSOLUTE_TOLERANCE_W_M2, PARTITION_RELATIVE_TOLERANCE * ghi)
            if abs(direct + dhi - ghi) > tolerance:
                # Reject the entire current response, rather than silently
                # skipping its invalid nearest cell to rescue an older one.
                raise ValueError("inconsistent horizontal irradiance partition")
        if end in cells and cells[end] != (start, values):
            raise ValueError("conflicting satellite cell")
        cells[end] = start, values
    complete_cells = tuple(MTGCell(start, end, received, *values) for end, (start, values) in sorted(cells.items())
                           if all(value is not None for value in values))
    latest_complete = complete_cells[-1].end if complete_cells else None
    if "latest_complete_end" in payload:
        declared = payload["latest_complete_end"]
        declared = _stamp(declared) if declared is not None else None
        if declared != latest_complete:
            raise ValueError("satellite latest-complete metadata mismatch")
    missing = [end for end, (_, values) in cells.items() if any(value is None for value in values)]
    return MTGSnapshot("ok" if complete_cells else "no_complete_native_cells", received, complete_cells,
                       max(cells, default=None), sum(latest_complete is None or end > latest_complete for end in missing),
                       len(missing))


def read_mtg_handoff(path: str, site: SiteConfig, now: datetime, config_dir: str | None = None) -> MTGSnapshot:
    """Bounded worker-only read; only the explicit HA config root may be an alias.

    Standalone readers without a trusted root keep the strict whole-path check.
    Never resolve the input suffix: symlinks below the root remain forbidden.
    """
    def unique(pairs):
        result = {}
        for key, value in pairs:
            if key in result:
                raise ValueError("duplicate satellite key")
            result[key] = value
        return result

    try:
        source = Path(path)
        if config_dir is not None:
            configured = Path(config_dir)
            relative = source.relative_to(configured)
            if (not configured.is_absolute() or not source.is_absolute() or ".." in relative.parts
                    or len(relative.parts) < 2 or relative.parts[0] != "adaptive_solar_inputs"
                    or relative.suffix != ".json"):
                raise ValueError("satellite path outside configured input root")
            source = configured.resolve(strict=True) / relative
        if any(part.is_symlink() for part in (source, *source.parents)):
            raise ValueError("satellite path contains a symlink")
        descriptor = os.open(source, os.O_RDONLY | os.O_NONBLOCK | os.O_NOFOLLOW)
        with os.fdopen(descriptor, "rb") as stream:
            info = os.fstat(stream.fileno())
            if not stat.S_ISREG(info.st_mode) or info.st_size > MAX_HANDOFF_BYTES:
                raise ValueError("invalid satellite file size/type")
            raw = stream.read(MAX_HANDOFF_BYTES + 1)
        if len(raw) > MAX_HANDOFF_BYTES:
            raise ValueError("satellite file exceeds bound")
        payload = json.loads(raw, object_pairs_hook=unique)
        return parse_mtg_handoff(payload, site, now)
    except (OSError, ValueError, TypeError, KeyError, AttributeError, OverflowError, RecursionError):
        return MTGSnapshot("handoff_unavailable_or_invalid")


def corrected_ghi(raw_ghi: float, elevation: float, cell: MTGCell) -> tuple[float, str]:
    """Unchanged frozen predict_gated; no site fit or parameter selection."""
    raw = finite_number(raw_ghi, "raw_ghi", 0)
    elevation = finite_number(elevation, "elevation", -90, 90)
    if not MTG_ELEVATION_MIN <= elevation <= MTG_ELEVATION_MAX:
        return raw, "outside_elevation_support"
    fraction = cell.direct_fraction
    if fraction is None:
        return raw, "missing_fraction_raw_fallback"
    feature = 0.0 if raw <= 5 or elevation <= 2 else raw * fraction * math.exp(-MTG_DECAY * elevation)
    return min(3 * raw, raw + MTG_AMPLITUDE * feature), "corrected"
