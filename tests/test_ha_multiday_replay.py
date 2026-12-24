"""Accelerated coordinator replay with real HA stores and deterministic solar inputs."""

from datetime import UTC, datetime, timedelta
from hashlib import sha256
from itertools import count
from types import SimpleNamespace
from uuid import UUID
from zoneinfo import ZoneInfo

from freezegun import freeze_time
import pytest
from pytest_homeassistant_custom_component.common import MockConfigEntry

from custom_components.adaptive_solar import coordinator as module
from custom_components.adaptive_solar.archive_export import encoded
from custom_components.adaptive_solar.core.models import WeatherForecast, WeatherPoint
from tests.test_coordinator import site


def weather(now):
    hour = now.replace(minute=0)
    points = []
    for offset in range(32):
        at = hour + timedelta(hours=offset)
        clouds = (15, 85, 40)[at.hour % 3]
        ghi = (100 - clouds) * 7 if 5 <= at.hour < 18 else 0
        points.append(WeatherPoint(at, at + timedelta(hours=1), ghi, ghi * 0.6, ghi * 0.4, 15, 3, clouds))
    return (WeatherForecast("best_match", now, tuple(points)),)


@pytest.mark.parametrize("month,day,hours", [(3, 29, 23), (10, 25, 25)])
async def test_three_local_days(hass, monkeypatch, month, day, hours):
    """Trace hashes allow the same test to be compared on the pre-change tree."""
    zone = ZoneInfo("Europe/Berlin")
    change = datetime(2026, month, day, tzinfo=zone)
    begin = (change - timedelta(days=1)).astimezone(UTC)
    finish = (change + timedelta(days=2)).astimezone(UTC)
    assert (finish - begin).total_seconds() == (48 + hours) * 3600
    config = site()
    entry = MockConfigEntry(domain="adaptive_solar", data={"site": config.to_dict()})
    entry.add_to_hass(hass)
    ids = count(1)
    # Jumping virtual time is intentional. The benchmark measures real loop delay.
    monkeypatch.setattr(hass.loop, "slow_callback_duration", 601)
    monkeypatch.setattr(module, "uuid4", lambda: UUID(int=next(ids)))

    async def forecasts(now):
        return weather(now)

    def fresh():
        return module.AdaptiveSolarCoordinator(hass, entry, config, SimpleNamespace(async_forecasts=forecasts))

    trace = sha256()
    generated = 0.0
    with freeze_time(begin, real_asyncio=True) as clock:
        hass.states.async_set("binary_sensor.curtailed", "off")
        c = fresh()
        await c.async_restore()
        c.async_start_tracking()
        c.async_commit_setup()
        for step in range((48 + hours) * 12):
            at = begin + timedelta(minutes=5 * step)
            clock.move_to(at)
            if step in (122, 126):
                hass.states.async_set("binary_sensor.curtailed", "on" if step == 122 else "off")
            if 6 <= at.hour < 17:
                generated += (0.03, 0.12, 0.18)[at.hour % 3]
            hass.states.async_set(
                "sensor.energy",
                "unavailable" if step == 144 else str(generated),
                {"unit_of_measurement": "kWh"},
                force_update=True,
            )
            await hass.async_block_till_done()
            if step == 151:
                c._record_energy(
                    config.inverters[0], hass.states.get("sensor.energy"), at, reported_at=at - timedelta(minutes=10)
                )
                assert c.tracker.last_outcome["i"] == "nonforward_timestamp"
            if step % 12:
                continue
            # Recompute the full reference directly before the coordinator adds new origins.
            alignment = {}
            rows = module.join_training(
                c.archive, c.intervals, as_of=at, output_caps={"i": 5000.0}, diagnostics=alignment
            )
            result = await c._async_update_data()
            assert result.points and c._fit_signature[0] == tuple(rows)
            if alignment:
                quality = c.learner_status["i"]["training_quality"]["current_alignment"]
                assert all(quality[k] == v for k, v in alignment["i"].items())
            assert c.resource_diagnostics["fit_error"] is None
            trace.update(
                encoded(
                    (
                        result,
                        rows,
                        c._training_snapshot,
                        c.learner_status,
                        c.resource_diagnostics["fit_count"],
                        c.resource_diagnostics["fit_reuse_count"],
                    )
                ).encode()
            )
            if hasattr(c, "_async_flush_history"):
                await c._async_flush_history()
            else:
                await c._store._async_callback_delayed_write()
            if step == 36 * 12:
                before = encoded(c._stored())
                await c.async_close()
                c = fresh()
                await c.async_restore()
                assert encoded(c._stored()) == before
                assert not c.tracker.anchors
                c.async_start_tracking()
                c.async_commit_setup()
        assert c.intervals and c.archive and c._fit_signature[0]
        assert len(c.daily_snapshots[change.date().isoformat()]["forecast"]["i"]) == hours
        trace.update(encoded(c._stored()).encode())
        await c.async_close()
        print(f"multiday-{hours}h {trace.hexdigest()}")
