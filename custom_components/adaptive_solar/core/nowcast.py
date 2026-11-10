"""Bounded original-report history for the optional normalized power candidate."""
from __future__ import annotations

from datetime import timedelta

from .models import utc_time


class PowerObservationHistory:
    """Retain reports read at refresh, without manufacturing a measurement.

    No interpolation or persistence. Missing/invalid power or a changed validity
    phase discards the stage's preceding cohort before any new report is added.
    Stages omitted from the current phase mapping lose their retained history.
    The caller supplies phase identity from independently monitored boundaries.
    """

    def __init__(self, minutes: int, max_reports: int = 128):
        self.window = timedelta(minutes=minutes)
        self.max_reports = max_reports
        self._rows = {}
        self._phases = {}
        self._last_dropped = {}
        self.diagnostics = {}

    def update(self, observations, now, phases):
        now = utc_time(now)
        incoming = tuple(observations)
        for stage in self._rows.keys() | self._phases.keys():
            if stage not in phases:
                self._rows.pop(stage, None)
                self._phases.pop(stage, None)
                self._last_dropped.pop(stage, None)
                self.diagnostics.pop(stage, None)
        for stage, phase in phases.items():
            own = [obs for obs in incoming if obs.inverter_id == stage]
            valid = any(obs.power_w is not None and not obs.curtailed for obs in own) and not any(obs.curtailed for obs in own)
            if not valid or self._phases.get(stage) != phase:
                self._rows.pop(stage, None)
                self._last_dropped.pop(stage, None)
            self._phases[stage] = phase
            if not valid:
                self.diagnostics[stage] = self._diagnostic((), now, stage, "cleared:missing_or_invalid_power")
                continue
            rows = self._rows.setdefault(stage, {})
            for obs in own:
                if now - self.window <= obs.time <= now:
                    # Distinct environmental reports at the same instant are
                    # retained; a repeat of a power report replaces that report.
                    kind = tuple(name for name in ("power_w", "temperature_c", "wind_m_s", "ghi_w_m2") if getattr(obs, name) is not None)
                    rows[obs.time, kind] = obs
            rows = {key: obs for key, obs in rows.items() if now - self.window <= obs.time <= now}
            ordered = sorted(rows.items(), key=lambda item: item[0], reverse=True)
            dropped = ordered[self.max_reports:]
            if dropped:
                self._last_dropped[stage] = max(self._last_dropped.get(stage, now - self.window),
                                                max(key[0] for key, _ in dropped))
            self._rows[stage] = dict(ordered[:self.max_reports])
            self.diagnostics[stage] = self._diagnostic(self._rows[stage].values(), now, stage, "bounded_original_reports")
        # Current invalidity/control decisions remain visible to the engine;
        # only valid original history is added, exact duplicate objects omitted.
        result = list(incoming)
        for rows in self._rows.values():
            for obs in rows.values():
                if obs not in result:
                    result.append(obs)
        return tuple(result)

    def _diagnostic(self, rows, now, stage, status):
        """Describe retained source support, not the engine's comparable cohort."""
        rows = tuple(rows)
        power_times = [obs.time for obs in rows if obs.power_w is not None and not obs.curtailed]
        last_dropped = self._last_dropped.get(stage)
        truncated = last_dropped is not None and now - self.window <= last_dropped <= now
        if last_dropped is not None and not truncated:
            self._last_dropped.pop(stage, None)
        return {
            "status": "bounded:report_limit_truncated" if truncated else status,
            "configured_window_seconds": self.window.total_seconds(),
            "max_reports_per_stage_including_environment": self.max_reports,
            "retained_reports": len(rows), "retained_power_reports": len(power_times),
            "retained_power_span_seconds": (max(power_times) - min(power_times)).total_seconds() if power_times else 0.0,
            "report_limit_truncated": truncated,
            "support_scope": "retained_original_reports_not_comparable_smoothing_support",
        }
