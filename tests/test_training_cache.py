"""Differential checks of the exact native training join across updates."""
from __future__ import annotations

import asyncio
from copy import deepcopy
from datetime import UTC, datetime, timedelta
import threading
from weakref import ref
from zoneinfo import ZoneInfo

from freezegun import freeze_time
import pytest

from custom_components.adaptive_solar import coordinator as module
from custom_components.adaptive_solar.core.training_cache import JoinCache
from tests.test_measurement_gap_tolerance import interrupted_counter, rich_forecast
from tests.test_measurement_lineage import counter_series, forecast_cells
from tests.test_meter_quality import NOW, coordinator
from tests.test_training_alignment import archived, measured

MIDNIGHT = NOW.replace(hour=0)
HOUR = timedelta(hours=1)


def paired(cache, archive, meters, now=NOW, **options):
    """Compare every field, including order and bounded rejection diagnostics."""
    def run(candidate):
        alignment, reasons = {}, {}
        rows = module.join_training(archive, meters, diagnostics=alignment, rejection_details=reasons,
                                    as_of=now, _cache=candidate, **options)
        return rows, alignment, reasons

    result = run(cache)
    assert result == run(None)
    return result


def test_open_window_and_multiple_stages_keep_sample_order_and_support():
    cache = JoinCache()
    start = MIDNIGHT - 3 * HOUR
    # Quarter-hour archive cells can only support integrated endpoint windows.
    archive = forecast_cells(start=start, issues=(4, 6), count=24)
    for position, row in enumerate(archive):
        at = start + timedelta(minutes=15 * (position // 2))
        row.update(start=at.isoformat(), end=(at + timedelta(minutes=15)).isoformat())
    parts = counter_series(start + timedelta(minutes=5), [300] * 60)
    # First-seen meter order differs from archive order. Both stages carry
    # their unfinished 23:05-00:05 window across the cached boundary.
    archive = [dict(row, inverter_id=inv) for row in archive for inv in ("a", "b")]
    meters = [dict(row, inverter_id=inv) for row in parts for inv in ("b", "a")]
    direct = start - HOUR
    archive.insert(0, archived(direct))
    meters.insert(0, measured(direct, start))
    rows, alignment, _ = paired(cache, archive, meters)
    assert rows[0].inverter_id == "i"
    assert [row.inverter_id for row in rows[1:]] == ["b"] * 10 + ["a"] * 10
    assert sum(row.start < MIDNIGHT < row.end for row in rows) == 4
    assert alignment["a"]["stored_unique_measured_seconds"] == 5 * 3600
    before = cache.prefix
    assert paired(cache, archive, meters)[0] == rows
    assert cache.prefix is before and cache.stats["hits"] == 1
    # Changing a live endpoint must not alter the previous cached carry.
    paired(cache, archive, meters[:-2])
    paired(cache, archive, meters)
    assert cache.stats["hits"] == 3


def coalesced():
    start = MIDNIGHT - 2 * HOUR
    row = measured(start, start + HOUR)
    row.update(measurement_contract=module.MEASUREMENT_CONTRACT, continuity_id="a" * 32,
               measurement_parts=[[r["start"], r["end"], r["observed_at"], r["energy_kwh"]]
                                  for r in counter_series(start, [300] * 12)])
    return [archived(start), archived(start + HOUR), archived(MIDNIGHT)], [
        row, measured(start + HOUR, MIDNIGHT), measured(MIDNIGHT, MIDNIGHT + HOUR)]


@pytest.mark.parametrize("change", ["parts", "energy", "lineage", "binding", "forecast", "cap",
                                     "curtailment", "receipt", "pruning", "conflict", "quality"])
def test_historical_replacement_never_trusts_row_count_or_revision(change):
    cache = JoinCache()
    archive, meters = coalesced()
    caps = {"i": 5000}
    original, _, _ = paired(cache, archive, meters, output_caps=caps)
    old = ref(cache.prefix)
    assert len(original) == 3
    assert paired(cache, deepcopy(archive), deepcopy(meters), output_caps=caps)[0] == original
    assert cache.stats["hits"] == 1
    if change == "parts":
        # Nested correction preserves aggregate energy and the row's end.
        meters[0]["measurement_parts"][0][3] += .01
        meters[0]["measurement_parts"][1][3] -= .01
    elif change == "energy":
        meters[1]["energy_kwh"] += .25
    elif change == "lineage":
        meters[0]["continuity_id"] = "b" * 32
    elif change == "binding":
        meters[0]["source_binding"] = {"energy_entity_id": "sensor.energy", "schema": 1}
    elif change == "forecast":
        archive[0]["features"]["baseline_w"] += .1
    elif change == "cap":
        caps["i"] = 4000
    elif change == "curtailment":
        meters[0]["curtailment_measurement_contract"] = module.CURTAILMENT_MEASUREMENT_CONTRACT
    elif change == "receipt":
        meters[1]["observed_at"] = NOW.isoformat()
    elif change == "pruning":
        archive.pop(0)
        meters.pop(0)
    elif change == "conflict":
        meters.insert(1, dict(meters[1], energy_kwh=1.5))
    else:
        archive[1]["features"]["source_partial_at_issue"] = 1
    changed, _, _ = paired(cache, archive, meters, output_caps=caps)
    assert old() is None
    assert cache.stats["invalidations"] == 1
    if change in {"energy", "forecast", "cap", "receipt", "pruning", "conflict", "quality"}:
        assert changed != original


def test_cutoff_rollback_late_receipt_and_malformed_earlier_row():
    cache = JoinCache()
    archive, meters = coalesced()
    meters[1]["observed_at"] = NOW.isoformat()
    assert len(paired(cache, archive, meters)[0]) == 3
    before = NOW - timedelta(microseconds=1)
    assert len(paired(cache, archive, meters, before)[0]) == 2
    assert cache.prefix is None
    assert len(paired(cache, archive, meters)[0]) == 3
    meters[0]["measurement_parts"][0][3] = True
    with pytest.raises(ValueError, match="part timing/energy"):
        module.join_training(archive, meters, as_of=NOW, _cache=cache)


@pytest.mark.parametrize("case", ["overlap", "target", "order", "unbounded", "live_shading"])
def test_ambiguous_or_unbound_calls_use_full_join(case):
    cache = JoinCache()
    archive, meters = coalesced()
    paired(cache, archive, meters)
    when, options = NOW, {}
    if case == "overlap":
        meters.append(measured(MIDNIGHT - timedelta(seconds=30), MIDNIGHT + timedelta(seconds=30)))
    elif case == "target":
        archive[1] = archived(MIDNIGHT - HOUR, duration=5400, lead=3)
    elif case == "order":
        archive.reverse()
    elif case == "unbounded":
        when = None
    else:
        options["shading"] = module.BeamShadeTable()
    paired(cache, archive, meters, when, **options)
    assert cache.prefix is None
    assert cache.stats["bypasses"] == cache.stats["invalidations"] == 1


@pytest.mark.parametrize("local_date,hours", [("2026-03-29", 23), ("2026-10-25", 25)])
def test_accelerated_multiday_dst_replay_with_curtailment_and_missing_windows(local_date, hours):
    cache = JoinCache()
    local = datetime.fromisoformat(local_date).replace(tzinfo=ZoneInfo("Europe/Berlin"))
    start = (local - timedelta(days=1)).astimezone(UTC)
    end = (local + timedelta(days=2)).astimezone(UTC)
    assert end - start == (48 + hours) * HOUR
    archive, meters = [], []
    for hour in range(48 + hours):
        cursor = start + hour * HOUR
        archive.append(rich_forecast(cursor))
        if hour == 0 or hour % 13:
            meters.extend(interrupted_counter(cursor, "curtailment" if hour % 5 == 0 else "none"))
        paired(cache, archive, meters, cursor + HOUR)
    assert cache.stats["hits"] > 60 and cache.stats["invalidations"] >= 2


async def test_worker_freezes_live_membership_while_meter_rows_are_replaced(hass, monkeypatch):
    instance = coordinator(hass)
    instance.archive, instance.intervals = coalesced()
    parts = counter_series(NOW, [60] * 3)
    for row in parts[:2]:
        instance._append_interval(row)
    original = deepcopy(instance.intervals)
    observed = []
    entered, finish = asyncio.Event(), threading.Event()
    real = module.join_training

    def blocked(archive, intervals, **kwargs):
        assert threading.get_ident() != hass.loop_thread_id
        hass.loop.call_soon_threadsafe(entered.set)
        assert finish.wait(10)
        observed.extend(intervals)
        return real(archive, intervals, **kwargs)

    monkeypatch.setattr(module, "join_training", blocked)
    with freeze_time(NOW + timedelta(minutes=4), real_asyncio=True):
        task = hass.async_create_task(instance._async_update_data())
        waiting = asyncio.create_task(entered.wait())
        try:
            done, _ = await asyncio.wait((task, waiting), return_when=asyncio.FIRST_COMPLETED)
            if task in done:
                await task
            assert entered.is_set()
            instance._append_interval(parts[2])
            assert instance.intervals != original
        finally:
            finish.set()
            waiting.cancel()
            await task
        assert observed == original
        assert instance._join_cache.stats["misses"] == 1
        await instance.async_close()


async def test_restore_keeps_per_part_cap_with_one_expansion(hass, monkeypatch):
    instance = coordinator(hass)
    _, meters = coalesced()
    original = module.expand_interval
    calls = []

    def counted(row, *, cap_w):
        calls.append(cap_w)
        return original(row, cap_w=cap_w)

    monkeypatch.setattr(module, "expand_interval", counted)
    with freeze_time(NOW):
        data = {"intervals": meters}
        args = data, True, instance.site, instance._fingerprint, instance._history_fingerprint, instance._shade_fingerprint
        assert instance._validated_history(*args).intervals == meters
        assert calls == [5000.0] * len(meters)
        # The total hour remains valid at 1 kWh. Just its first five minutes
        # exceed the 5 kW stage's 10% tolerance.
        for index, part in enumerate(meters[0]["measurement_parts"]):
            part[3] = 0.5 if index == 0 else 0.5 / 11
        with pytest.raises(ValueError, match="part timing/energy"):
            instance._validated_history(*args)
        await instance.async_close()
