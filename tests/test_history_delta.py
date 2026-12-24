"""Crash, migration, shutdown and corrections against real isolated HA Stores."""
import asyncio
from copy import deepcopy
from datetime import timedelta
import json
from pathlib import Path
from unittest.mock import AsyncMock, patch

import atomicwrites
from freezegun import freeze_time
from homeassistant.const import EVENT_HOMEASSISTANT_FINAL_WRITE
from homeassistant.core import CoreState
from homeassistant.helpers.storage import Store
import pytest

from custom_components.adaptive_solar import history_delta as delta
from custom_components.adaptive_solar.snapshots import provenance
from tests.conftest import NATIVE_STORE_WRITE
from tests.storage_helpers import seed_store
from tests.test_day_start_curve import forecast, site
from tests.test_learning_persistence import NOW, coordinator, evidence

NATIVE_REMOVE = Store.async_remove


@pytest.fixture(autouse=True)
def native_storage(hass):
    with (patch.object(Store, "_async_write_data", NATIVE_STORE_WRITE),
          patch.object(Store, "async_remove", NATIVE_REMOVE)):
        yield


async def active_entry(hass):
    instance, entry = coordinator(hass)
    original = evidence(instance)
    instance.archive = original["archive"]
    instance.intervals = original["intervals"]
    seed_store(instance._store, instance._stored())
    await instance.async_restore()
    instance.async_commit_setup()
    return instance, entry


async def flush(instance):
    instance._schedule_save()
    await instance._async_flush_history()


def data(store):
    return json.loads(Path(store.path).read_bytes())["data"]


def correct(instance, energy):
    # Same row count, same timestamps. Corrections replace published rows.
    instance.intervals[0] = {**instance.intervals[0], "energy_kwh": energy}


async def test_old_checkpoint_stays_byte_exact_and_only_real_changes_write(hass):
    with freeze_time(NOW + timedelta(hours=2), real_asyncio=True):
        active, entry = await active_entry(hass)
        before = Path(active._store.path).read_bytes()
        with patch.object(active._delta_store, "async_save", wraps=active._delta_store.async_save) as save:
            await flush(active)
            save.assert_not_awaited()
            correct(active, 1.01)
            await flush(active)
            assert set(data(active._delta_store)["changes"]) == {"intervals"}
            await flush(active)
            save.assert_awaited_once()
            active.archive = [active.archive[1], {**active.archive[0], "power_w": 1900}]
            active.daily_snapshots = evidence(active)["daily_snapshots"]
            active.daily_snapshot_provenance["2026-06-01"] = provenance(active.site)
            active.shading.record("i", 180, 20, NOW, .75, as_of=NOW + timedelta(hours=1))
            await flush(active)
            assert save.await_count == 2
        assert Path(active._store.path).read_bytes() == before
        # The second delta must also contain the earlier correction without
        # needing the overwritten first delta. No clean close before restart.
        expected = active._stored()
        assert delta.restore(data(active._store), data(active._delta_store)) == expected
        recovered, _ = coordinator(hass, entry)
        await recovered.async_restore()
        assert recovered._store_writable and recovered._stored() == expected
        assert not recovered.tracker.anchors
        await recovered.async_close()  # No committed setup: still no writes.
        assert Path(active._store.path).read_bytes() == before
        await active.async_close()
        assert not Path(active._delta_store.path).exists()
        assert data(active._store)["intervals"] == expected["intervals"]
        assert data(active._store)["daily_snapshots"] == expected["daily_snapshots"]


@pytest.mark.parametrize("day,hours", [("2026-03-29", 23), ("2026-10-25", 25)])
async def test_native_delta_preserves_original_dst_curve_and_metadata(hass, day, hours):
    config = site()
    start, _, result = forecast(config, day)
    with freeze_time(start - timedelta(minutes=5), real_asyncio=True):
        active, entry = coordinator(hass, config=config)
        await active.async_restore()
        active.async_commit_setup()
        await flush(active)
        active._archive_result(result, available_at=result.issued_at)
        await flush(active)
        changes = data(active._delta_store)["changes"]
        assert len(changes["daily_snapshot_curves"][day]["i0"]) == hours
        recovered, _ = coordinator(hass, entry, config)
        await recovered.async_restore()
        assert recovered.daily_snapshots == active.daily_snapshots
        assert recovered.daily_snapshot_provenance == active.daily_snapshot_provenance
        await recovered.async_close()
        await active.async_close()


@pytest.mark.parametrize("fail_at", ["first_delta", "later_delta", "checkpoint"])
async def test_atomic_rename_failure_preserves_last_state_and_retries_without_another_report(hass, fail_at):
    with freeze_time(NOW + timedelta(hours=2), real_asyncio=True):
        active, entry = await active_entry(hass)
        if fail_at != "first_delta":
            correct(active, 1.1)
            await flush(active)
        previous = active._stored()
        correct(active, 1.2)
        with (patch.object(atomicwrites, "replace_atomic", side_effect=OSError("disk full")) as rename,
              patch.object(delta, "MAX_DELTA_WRITES", 1 if fail_at == "checkpoint" else 120)):
            await flush(active)
            rename.assert_called_once()
        assert active._save_pending
        recovered, _ = coordinator(hass, entry)
        await recovered.async_restore()
        assert recovered._store_writable and recovered._stored() == previous
        await recovered.async_close()
        await active._async_flush_history()
        assert not active._save_pending
        assert data(active._store)["intervals"][0]["energy_kwh"] == 1.2
        await active.async_close()


@pytest.mark.parametrize("trigger", ["writes", "size", "service"])
async def test_crash_between_checkpoint_and_delta_cleanup_cannot_replay_stale_changes(hass, trigger):
    with freeze_time(NOW + timedelta(hours=2), real_asyncio=True):
        active, entry = await active_entry(hass)
        correct(active, 1.1)
        await flush(active)
        prior = data(active._delta_store)
        correct(active, 1.2)
        with patch.object(active._delta_store, "async_remove", new_callable=AsyncMock) as remove:
            if trigger == "service":
                day, snapshot = next(iter(evidence(active)["daily_snapshots"].items()))
                await active.async_restore_day_start(day, snapshot, active.site)
            else:
                if trigger == "size":
                    active.daily_snapshots = evidence(active)["daily_snapshots"]
                with (patch.object(delta, "MAX_DELTA_WRITES", 1 if trigger == "writes" else 120),
                      patch.object(delta, "MAX_DELTA_BYTES", len(delta._encoded(prior)) if trigger == "size"
                                   else delta.MAX_DELTA_BYTES)):
                    await flush(active)
            remove.assert_awaited_once()
        assert data(active._store)[delta.SUPERSEDES] == prior["sha256"]
        assert data(active._delta_store) == prior
        recovered, _ = coordinator(hass, entry)
        await recovered.async_restore()
        assert recovered._stored() == active._stored()
        recovered.async_commit_setup()
        await flush(recovered)
        assert not Path(active._delta_store.path).exists()
        await recovered.async_close()
        await active.async_close()


@pytest.mark.parametrize("damage", ["orphan", "wrong_base", "checksum", "envelope", "unknown", "bad_range"])
async def test_bad_store_pair_is_preserved_including_legacy_no_fallback(hass, damage):
    with freeze_time(NOW + timedelta(hours=2), real_asyncio=True):
        active, entry = coordinator(hass)
        seed_store(active._legacy_store, evidence(active))
        primary = active._stored()
        current = {**primary, "intervals": evidence(active)["intervals"]}
        overlay, _ = delta.Checkpoint(primary).plan(current, False)
        if damage == "wrong_base":
            primary["history_fingerprint"] = "0" * 64
        if damage != "orphan":
            seed_store(active._store, primary)
        if damage == "checksum":
            overlay["changes"]["intervals"][0]["energy_kwh"] = 1.1
        if damage == "unknown":
            overlay["extra"] = True
        if damage == "bad_range":
            from hashlib import sha256
            overlay["changes"]["archive"] = [[False, 1]]
            overlay.pop("sha256")
            overlay["sha256"] = sha256(delta._encoded(overlay)).hexdigest()
        seed_store(active._delta_store, overlay)
        if damage == "envelope":
            Path(active._delta_store.path).write_bytes(b"{")
        paths = [Path(store.path) for store in (active._store, active._legacy_store, active._delta_store)]
        before = [p.read_bytes() if p.exists() else None for p in paths]
        recovered, _ = coordinator(hass, entry)
        await recovered.async_restore()
        assert not recovered._store_writable
        assert not recovered.archive and not recovered.intervals
        recovered.async_commit_setup()
        await flush(recovered)
        await recovered.async_close()
        await active.async_close()
        assert [p.read_bytes() if p.exists() else None for p in paths] == before


@pytest.mark.parametrize("unload", [False, True])
async def test_final_write_folds_pending_meter_even_when_unloaded_while_stopping(hass, unload):
    with freeze_time(NOW + timedelta(hours=2), real_asyncio=True):
        active, _ = await active_entry(hass)
        correct(active, 1.1)
        await flush(active)
        correct(active, 1.2)
        active._schedule_save()
        prior = hass.state
        try:
            hass.set_state(CoreState.stopping)
            if unload:
                await active.async_close()
            assert data(active._store)["intervals"][0]["energy_kwh"] == 1
            hass.set_state(CoreState.final_write)
            hass.bus.async_fire(EVENT_HOMEASSISTANT_FINAL_WRITE)
            await hass.async_block_till_done()
        finally:
            hass.set_state(prior)
        assert data(active._store)["intervals"][0]["energy_kwh"] == 1.2
        assert not Path(active._delta_store.path).exists() and not active._save_pending
        assert not active._persistence_active
        if not unload:
            await active.async_close()


async def test_cancelled_inflight_delta_is_drained_before_newer_unload_checkpoint(hass):
    with freeze_time(NOW + timedelta(hours=2), real_asyncio=True):
        active, _ = await active_entry(hass)
        correct(active, 1.1)
        started, release = asyncio.Event(), asyncio.Event()
        save = active._delta_store.async_save

        async def hold(payload):
            started.set()
            await release.wait()
            await save(payload)

        with patch.object(active._delta_store, "async_save", new=hold):
            writing = hass.async_create_task(active._async_flush_history())
            await asyncio.wait_for(started.wait(), 10)
            correct(active, 1.2)
            active._schedule_save()
            writing.cancel()
            closing = hass.async_create_task(active.async_close())
            await asyncio.sleep(0)
            assert not closing.done()
            release.set()
            with pytest.raises(asyncio.CancelledError):
                await writing
            await closing
        assert data(active._store)["intervals"][0]["energy_kwh"] == 1.2
        assert not Path(active._delta_store.path).exists()


def test_bounded_cumulative_patches_replay_many_days_without_prior_deltas():
    primary = {"archive": [], "intervals": [], "history_schema": 2}
    state = delta.Checkpoint(primary)
    current = dict(primary)
    checkpoints = 0
    for hour in range(24 * 16):
        # Sparse updates, out-of-order replacements and pruning of both ends.
        row = {"hour": hour, "value": hour * .1}
        rows = [*current["intervals"][-47:], row]
        if len(rows) > 10:
            rows[5] = {**rows[5], "corrected": hour}
        current = {**current, "archive": [row, *current["archive"][:47]], "intervals": rows}
        planned = state.plan(current, False)
        if planned is None:
            primary = current
            checkpoints += 1
            state = delta.Checkpoint(primary)
            continue
        overlay, state = planned
        assert delta.restore(deepcopy(primary), json.loads(json.dumps(overlay))) == current
        assert state.writes <= delta.MAX_DELTA_WRITES
    assert checkpoints == 3


async def test_failed_cleanup_after_import_remains_committed_and_retries_on_close(hass):
    with freeze_time(NOW + timedelta(hours=2), real_asyncio=True):
        active, entry = await active_entry(hass)
        correct(active, 1.1)
        await flush(active)
        day, snapshot = next(iter(evidence(active)["daily_snapshots"].items()))
        with patch.object(active._delta_store, "async_remove", side_effect=OSError("cannot unlink")):
            await active.async_restore_day_start(day, snapshot, active.site)
        assert active.daily_snapshots[day] == snapshot
        assert active._delta_cleanup_pending
        recovered, _ = coordinator(hass, entry)
        await recovered.async_restore()
        assert recovered.daily_snapshots == active.daily_snapshots
        await recovered.async_close()
        await active.async_close()
        assert not Path(active._delta_store.path).exists()
        assert data(active._store)["daily_snapshots"][day] == snapshot


async def test_unconfirmed_directory_sync_cannot_discard_prior_delta(hass):
    with freeze_time(NOW + timedelta(hours=2), real_asyncio=True):
        active, _ = await active_entry(hass)
        correct(active, 1.1)
        await flush(active)
        old_primary, previous_delta = data(active._store), data(active._delta_store)
        correct(active, 1.2)
        with (patch.object(delta, "MAX_DELTA_WRITES", 1),
              patch("atomicwrites._sync_directory", side_effect=OSError("sync failed")),
              patch("os.fsync", side_effect=OSError("still failing"))):
            await flush(active)
        assert active._save_pending
        assert data(active._delta_store) == previous_delta
        # Both outcomes of an interrupted directory sync remain recoverable.
        assert delta.restore(old_primary, previous_delta)["intervals"][0]["energy_kwh"] == 1.1
        assert delta.restore(data(active._store), previous_delta)["intervals"][0]["energy_kwh"] == 1.2
        await active.async_close()
        assert not Path(active._delta_store.path).exists()


async def test_cancelled_service_cannot_undo_a_verified_import_at_the_next_save(hass):
    with freeze_time(NOW + timedelta(hours=2), real_asyncio=True):
        active, entry = await active_entry(hass)
        day, snapshot = next(iter(evidence(active)["daily_snapshots"].items()))
        started, release = asyncio.Event(), asyncio.Event()
        save = active._store.async_save

        async def hold(payload):
            await save(payload)
            started.set()
            await release.wait()

        with (patch.object(active._store, "async_save", new=hold),
              patch.object(active, "async_update_listeners") as notify):
            importing = hass.async_create_task(active.async_restore_day_start(day, snapshot, active.site))
            await asyncio.wait_for(started.wait(), 10)
            importing.cancel()
            assert day not in active.daily_snapshots
            release.set()
            with pytest.raises(asyncio.CancelledError):
                await importing
            notify.assert_called_once()
        assert active.daily_snapshots[day] == snapshot and not active._pending_day_start_imports
        await flush(active)
        await active.async_close()
        recovered, _ = coordinator(hass, entry)
        await recovered.async_restore()
        assert recovered.daily_snapshots == active.daily_snapshots
        await recovered.async_close()
