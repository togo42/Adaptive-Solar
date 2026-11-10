"""Native Store preservation and issue-bound MTG metadata, without productive HA."""
from copy import deepcopy
from dataclasses import replace
from datetime import datetime, timedelta
from pathlib import Path
from types import SimpleNamespace
from unittest.mock import patch
from zoneinfo import ZoneInfo

from freezegun import freeze_time
from homeassistant.config_entries import ConfigEntryState
import pytest

from custom_components.adaptive_solar import services
from custom_components.adaptive_solar.coordinator import AdaptiveSolarCoordinator
from custom_components.adaptive_solar.core.models import (
    ForecastPoint, ForecastResult, InverterConfig, StringConfig, WeatherForecast, WeatherPoint,
)
from custom_components.adaptive_solar.core.shading import BeamShadeTable
from custom_components.adaptive_solar.sensor import AdaptiveSolarSensor, day_bounds
from custom_components.adaptive_solar.snapshots import (
    make_snapshot, provenance, snapshot_model_identity, validate_snapshot,
)
from tests.conftest import NATIVE_STORE_WRITE
from tests.storage_helpers import seed_store
from tests.test_mtg_shade import NOW
from tests.test_mtg_shade_coordinator import instance, physics_seams, put_handoff, sources


@pytest.fixture(autouse=True)
def isolated_native_stores(hass, tmp_path, monkeypatch):
    hass.config.config_dir = str(tmp_path)
    # Exercise native delayed callbacks/serialization, not the shared shim.
    from homeassistant.helpers.storage import Store

    monkeypatch.setattr(Store, "_async_write_data", NATIVE_STORE_WRITE)


@pytest.fixture(params=("dc", "ac"))
def output_type(request):
    # Keep the same arbitrary stage ID in both cases: type follows SiteConfig,
    # never a guessed meaning of the identifier (here deliberately "dc").
    return request.param


def learned_table(factor=.35):
    table = BeamShadeTable()
    for days, minutes in ((2, 30), (2, 15), (2, 0), (1, 15), (1, 0)):
        stamp = NOW - timedelta(days=days, minutes=minutes)
        table.record("dc", 182, 20, stamp, factor, as_of=stamp)
    return table


@pytest.mark.parametrize("damage", ["bin", "sample", "release", "schema", "type"])
async def test_invalid_raw_shade_primary_survives_setup_delay_and_close_byte_exact(hass, damage, output_type):
    active, _ = instance(hass, enabled=False, output_type=output_type)
    with freeze_time(NOW, real_asyncio=True):
        payload = active._stored()
        shade = learned_table().to_dict()
        if damage == "bin":
            shade["inverters"]["dc"]["bad:20"] = []
        elif damage == "sample":
            shade["inverters"]["dc"]["180:20"][0]["factor"] = 2
        elif damage == "release":
            shade["released"]["dc"]["180:20"][0]["factor"] = -1
        elif damage == "schema":
            shade["schema"] = 4
        else:
            shade = None
        payload["beam_shade_v1"] = shade
        seed_store(active._store, payload)
        path = Path(active._store.path)
        original = path.read_bytes()
        await active.async_restore()
        assert active.shading.to_dict()["inverters"] == {}
        # A valid forecast remains possible, but cannot authorize overwriting.
        assert (await active._async_update_data()).points
        active.async_commit_setup()
        active._schedule_save()
        writable, pending = active._persistence_active, active._save_pending
        await active._store._async_callback_delayed_write()
        await active.async_close()
        assert path.read_bytes() == original
        assert active._history_storage_status == "invalid_primary_preserved_read_only"
        assert not writable and not pending


@pytest.mark.parametrize("kind", ["missing", "empty", "legacy1", "legacy2", "current"])
async def test_accepted_raw_shade_stores_remain_writable_without_invented_legacy_evidence(hass, kind, output_type):
    active, entry = instance(hass, enabled=False, output_type=output_type)
    with freeze_time(NOW, real_asyncio=True):
        payload = active._stored()
        table = learned_table()
        if kind == "missing":
            payload.pop("beam_shade_v1")
        elif kind == "empty":
            payload["beam_shade_v1"] = BeamShadeTable().to_dict()
        elif kind.startswith("legacy"):
            payload["beam_shade_v1"] = {"schema": int(kind[-1]), "inverters": {
                "dc": {"180:20": [{"quarter_hour": (NOW - timedelta(days=1)).replace(
                    minute=0).isoformat(), "factor": .2}]}}}
        else:
            payload["beam_shade_v1"] = table.to_dict()
        seed_store(active._store, payload)
        await active.async_restore()
        assert active._store_writable
        assert active.shading.transmittance("dc", 182, 20, as_of=NOW) == (.35 if kind == "current" else 1)
        active.async_commit_setup()
        await active._store._async_callback_delayed_write()
        await active.async_close()
        restored, _ = instance(hass, entry=entry, output_type=output_type)
        await restored.async_restore()
        assert restored._store_writable
        assert restored.shading.to_dict() == active.shading.to_dict()
        await restored.async_close()


@pytest.mark.parametrize("binding", ["power_entity_id", "satellite_path", "geometry", "model"])
async def test_mtg_binding_mismatch_preserves_real_profiles_through_commit_off_on_and_return(hass, binding, output_type):
    active, entry = instance(hass, output_type=output_type)
    original_options = deepcopy(dict(entry.options))
    original_site = active.site
    with freeze_time(NOW, real_asyncio=True):
        await active.async_restore()
        active._mtg_shading = learned_table()
        active._mtg_raw_shading = learned_table()
        active.async_commit_setup()
        await active._mtg_store._async_callback_delayed_write()
        await active.async_close()
        path = Path(active._mtg_store.path)
        original_bytes = path.read_bytes()
        options, changed_site = deepcopy(original_options), original_site
        if binding in {"power_entity_id", "satellite_path"}:
            options["mtg_shade"][binding] = ("sensor.other_output" if binding == "power_entity_id"
                                            else "adaptive_solar_inputs/other.json")
        elif binding == "geometry":
            changed_site = replace(original_site, strings=(replace(original_site.strings[0], tilt_deg=31),))
        hass.config_entries.async_update_entry(entry, options=options)
        changed = AdaptiveSolarCoordinator(hass, entry, changed_site, active.client)
        if binding == "model":
            changed._mtg_fingerprint = "b" * 64
        await changed.async_restore()
        assert changed._mtg_shading.to_dict()["inverters"] == {}
        assert (await changed._async_update_data()).points
        changed.async_commit_setup()
        changed._schedule_mtg_save()
        writable, pending = changed._mtg_persistence_active, changed._mtg_save_pending
        await changed._mtg_store._async_callback_delayed_write()
        await changed.async_close()
        assert path.read_bytes() == original_bytes
        assert changed._mtg_storage_status == "binding_mismatch_preserved_read_only"
        assert not writable and not pending
        hass.config_entries.async_update_entry(entry, options={**options, "mtg_shade": {
            **options["mtg_shade"], "enabled": False}})
        disabled, _ = instance(hass, entry=entry, output_type=output_type)
        await disabled.async_restore()
        disabled.async_commit_setup()
        await disabled.async_close()
        assert path.read_bytes() == original_bytes
        hass.config_entries.async_update_entry(entry, options=original_options)
        restored, _ = instance(hass, entry=entry, output_type=output_type)
        await restored.async_restore()
        assert restored._mtg_storage_status == "restored"
        assert restored._mtg_shading.to_dict() == learned_table().to_dict()
        assert restored._mtg_raw_shading.to_dict() == learned_table().to_dict()
        await restored.async_close()


@pytest.mark.parametrize("other_stage", [False, True])
async def test_published_mtg_is_not_raw_fit_activation_or_physics_fallback(hass, other_stage, output_type):
    active, entry = instance(hass, output_type=output_type)
    if other_stage:
        site = replace(active.site, strings=(*active.site.strings, StringConfig("s-ac", "ac", 5, 30, 180)),
                       inverters=(*active.site.inverters, InverterConfig("ac", 5)))
        await active.async_close()
        active = AdaptiveSolarCoordinator(hass, entry, site, active.client)

    class RawLearner:
        def __init__(self, **kwargs):
            self.status = {inv.id: {"state": "active", "active_regimes": ["nwp"],
                "regimes": {"nwp": {"state": "active"}}} for inv in active.site.inverters}

        def fit(self, *args, **kwargs):
            return self

        def predict(self, inverter, features, baseline, cap):
            return SimpleNamespace(status="residual_nwp", power_w=baseline, lower_w=None, upper_w=None)

    p1, p2, p3 = physics_seams()
    with freeze_time(NOW, real_asyncio=True), p1, p2, p3, patch(
            "custom_components.adaptive_solar.coordinator.ResidualLearner", RawLearner):
        put_handoff(hass)
        sources(hass)
        try:
            result = await active._async_update_data()
            active.async_set_updated_data(result)
            sensor = AdaptiveSolarSensor(active, entry, "dc", "quality")
            assert sensor._model_application() == "mtg_profile"
            assert sensor._quality(NOW)[0] == "mtg_profile"
            assert active.learner_status["dc"]["state"] == "mtg_profile"
            assert active.learner_status["dc"]["raw_fit"]["state"] == "active"
            assert active.learner_status["dc"]["raw_fit_applied"] is False
            assert active._learner.status["dc"]["state"] == "active"
            assert active.mtg_shade_status["output_type"] == output_type
            assert active.mtg_shade_status["measurement_boundary"] == active.site.inverters[0].measurement_boundary
            support = sensor._learning_horizon()["inverters"]["dc"]["validated_lead_support"]
            assert not any(item["state"] == "active" for item in support.values())
            if other_stage:
                assert AdaptiveSolarSensor(active, entry, None, "quality")._model_application() == "residual_mtg_profile"
                assert AdaptiveSolarSensor(active, entry, None, "quality")._quality(NOW)[0] == "complete"
                assert active.learner_status["ac"]["state"] == "active"
        finally:
            await active.async_close()


def full_day(site, day="2026-06-02", *, mtg=True):
    start, end = day_bounds(datetime.fromisoformat(day + "T12:00:00+00:00"), site.timezone, 0)
    result = ForecastResult(start - timedelta(minutes=5), (ForecastPoint(
        start, end, "dc", 100, 100),), inverter_status={"dc": "physics_mtg_shade:output_mtg" if mtg else "physics"},
        diagnostic_status={})
    return start, end, result


@pytest.mark.parametrize("phase", ["output_mtg", "original_raw_error_fallback", "disabled"])
async def test_issue_snapshot_provenance_survives_save_reload_and_sensor_toggle(hass, phase, output_type):
    active, entry = instance(hass, enabled=phase != "disabled", output_type=output_type)
    start, end, result = full_day(active.site, mtg=phase == "output_mtg")
    day = start.astimezone(ZoneInfo(active.site.timezone)).date().isoformat()
    with freeze_time(result.issued_at, real_asyncio=True):
        await active.async_restore()
        active._archive_result(result, available_at=result.issued_at)
        assert day in active.daily_snapshots
        origin = deepcopy(active.daily_snapshot_provenance[day])
        snapshot = deepcopy(active.daily_snapshots[day])
        assert origin["mtg_shade"]["active_phase"] == phase
        active.async_commit_setup()
        await active._store._async_callback_delayed_write()
        await active.async_close()
    with freeze_time(start + timedelta(hours=12), real_asyncio=True):
        options = {**entry.options, "mtg_shade": {**entry.options["mtg_shade"], "enabled": phase == "disabled"}}
        hass.config_entries.async_update_entry(entry, options=options)
        restored, _ = instance(hass, entry=entry, output_type=output_type)
        await restored.async_restore()
        assert restored.daily_snapshot_provenance[day] == origin
        assert restored.daily_snapshots[day] == snapshot
        restored.async_set_updated_data(result)
        attrs = AdaptiveSolarSensor(restored, entry, "dc", "day", 0).extra_state_attributes
        assert attrs["forecast_provenance"] == origin
        assert attrs["forecast_configuration_changed"]
        assert restored._fingerprint == active._fingerprint
        await restored.async_close()


@pytest.mark.parametrize("day,hours", [("2026-03-29", 23), ("2026-10-25", 25)])
async def test_mtg_snapshot_keeps_real_dst_energy_and_never_fills_missing_or_late_days(hass, day, hours, output_type):
    active, _ = instance(hass, output_type=output_type)
    start, end, result = full_day(active.site, day)
    with freeze_time(result.issued_at, real_asyncio=True):
        try:
            snapshot = make_snapshot(result, start, end, active.site)
            assert len(snapshot["forecast"]["dc"]) == hours
            assert snapshot["energies"]["dc"] == pytest.approx(.1 * hours)
            origin = active.forecast_provenance(result)
            assert validate_snapshot(day, snapshot, origin, active.site) == (snapshot, origin)
            active._archive_result(result, available_at=start + timedelta(microseconds=1))
            assert not active.daily_snapshots
            missing = replace(result, points=())
            active._archive_result(missing, available_at=result.issued_at)
            assert not active.daily_snapshots
        finally:
            await active.async_close()


async def test_operator_restore_keeps_original_mtg_marker_and_unmarked_legacy_stays_unmarked(hass, output_type):
    active, entry = instance(hass, output_type=output_type)
    start, end, result = full_day(active.site)
    day = "2026-06-02"
    snapshot = make_snapshot(result, start, end, active.site)
    marked = active.forecast_provenance(result)
    with freeze_time(start + timedelta(hours=12), real_asyncio=True):
        await active.async_restore()
        active.async_commit_setup()
        # Schema accepts the optional original, without changing old callers.
        assert services._RESTORE_SCHEMA({"config_entry_id": entry.entry_id, "day": day,
            "snapshot": snapshot, "source_site": active.site.to_dict(), "source_provenance": marked})["source_provenance"] == marked
        services.async_register_reference_service(hass, entry.entry_id)
        loaded = SimpleNamespace(domain="adaptive_solar", state=ConfigEntryState.LOADED, runtime_data=active)
        try:
            with patch.object(hass.config_entries, "async_get_entry", return_value=loaded):
                await hass.services.async_call("adaptive_solar", services.RESTORE_SERVICE, {
                    "config_entry_id": entry.entry_id, "day": day, "snapshot": snapshot,
                    "source_site": active.site.to_dict(), "source_provenance": marked}, blocking=True)
        finally:
            services.async_unregister_reference_service(hass, entry.entry_id)
        origin = active.daily_snapshot_provenance[day]
        assert origin == {**marked, "source": "operator_restore"}
        assert active.daily_snapshots[day] == snapshot
        await active.async_close()
        restored, _ = instance(hass, entry=entry, output_type=output_type)
        await restored.async_restore()
        assert restored.daily_snapshot_provenance[day] == origin
        await restored.async_close()
        legacy = provenance(active.site)
        clean, clean_origin = validate_snapshot(day, snapshot, legacy, active.site)
        assert clean == snapshot and clean_origin == legacy and "mtg_shade" not in clean_origin
        assert snapshot_model_identity(legacy) == {"contract": "pre_mtg_unmarked"}
        assert snapshot_model_identity(legacy) != snapshot_model_identity(marked)
        assert snapshot_model_identity(legacy) != snapshot_model_identity({**legacy, "mtg_shade": {
            "schema": 1, "enabled": False, "inverter_id": None, "active_phase": "disabled",
            "model_source_sha256": None, "binding_sha256": None}})


@pytest.mark.parametrize("metadata_present", [False, True])
async def test_unmarked_stored_snapshot_never_inherits_current_mtg_option_on_load_or_save(hass, metadata_present, output_type):
    active, _ = instance(hass, output_type=output_type)
    start, end, result = full_day(active.site)
    snapshot = make_snapshot(result, start, end, active.site)
    original_origin = provenance(active.site)
    with freeze_time(start + timedelta(hours=12), real_asyncio=True):
        payload = active._stored()
        payload["daily_snapshots"] = {"2026-06-02": snapshot}
        payload["daily_snapshot_provenance"] = {"2026-06-02": original_origin} if metadata_present else {}
        seed_store(active._store, payload)
        try:
            await active.async_restore()
            assert active.daily_snapshots["2026-06-02"] == snapshot
            assert active.daily_snapshot_provenance["2026-06-02"] == original_origin
            active.async_commit_setup()
            await active._store._async_callback_delayed_write()
            saved = active._read_history_store(active._store)
            assert saved["daily_snapshot_provenance"]["2026-06-02"] == original_origin
            assert "mtg_shade" not in saved["daily_snapshot_provenance"]["2026-06-02"]
        finally:
            await active.async_close()


@pytest.mark.parametrize("phase", ["output_mtg", "original_raw_error_fallback", "disabled"])
async def test_real_update_archives_issue_phase_not_satellite_or_fit_state(hass, phase, output_type):
    active, _ = instance(hass, enabled=phase != "disabled", output_type=output_type)
    start = NOW.replace(minute=0)
    weather = WeatherForecast("best_match", NOW, tuple(WeatherPoint(
        start + timedelta(hours=h), start + timedelta(hours=h + 1), 600, 400, 200, 20, 2, 30)
        for h in range(48)))
    active.client.async_forecasts.return_value = (weather,)
    with freeze_time(NOW, real_asyncio=True):
        put_handoff(hass)
        sources(hass)
        try:
            if phase == "original_raw_error_fallback":
                with patch.object(active, "_calculate_mtg", side_effect=ValueError("synthetic failure")):
                    await active._async_update_data()
            else:
                await active._async_update_data()
            assert active.daily_snapshots
            for day, origin in active.daily_snapshot_provenance.items():
                assert origin["mtg_shade"]["active_phase"] == phase
                assert origin["mtg_shade"]["enabled"] is (phase != "disabled")
                assert day > NOW.astimezone(ZoneInfo(active.site.timezone)).date().isoformat()
            if phase == "original_raw_error_fallback":
                assert active.learner_status["dc"]["state"] != "mtg_profile"
                assert "raw_fit_applied" not in active.learner_status["dc"]
        finally:
            await active.async_close()


@pytest.mark.parametrize("bad", [{}, {"enabled": 1}, {"enabled": False}, {"active_phase": "disabled"},
                                 {"model_source_sha256": "not-a-hash"}, {"binding_sha256": None}, {"schema": True}])
async def test_malformed_mtg_provenance_cannot_be_laundered_into_valid_snapshot(hass, bad, output_type):
    active, _ = instance(hass, output_type=output_type)
    start, end, result = full_day(active.site)
    snapshot = make_snapshot(result, start, end, active.site)
    origin = active.forecast_provenance(result)
    origin["mtg_shade"] = {**origin["mtg_shade"], **bad} if bad else {}
    try:
        with pytest.raises(ValueError, match="MTG"):
            validate_snapshot("2026-06-02", snapshot, origin, active.site)
    finally:
        await active.async_close()


async def test_snapshot_cannot_reinterpret_ac_as_dc_or_dc_as_ac(hass, output_type):
    active, _ = instance(hass, output_type=output_type)
    start, end, result = full_day(active.site)
    snapshot = make_snapshot(result, start, end, active.site)
    marked = active.forecast_provenance(result)
    opposite = replace(active.site, inverters=(InverterConfig(
        "dc", output_type="ac" if output_type == "dc" else "dc", max_output_kw=5),))
    try:
        with pytest.raises(ValueError, match="provenance"):
            validate_snapshot("2026-06-02", snapshot, marked, opposite)
        assert marked["site_identity"] != provenance(opposite)["site_identity"]
    finally:
        await active.async_close()


async def test_four_independent_entries_keep_three_ac_and_one_dc_profiles_separate(hass):
    entries, originals = [], {}
    with freeze_time(NOW, real_asyncio=True):
        for index, (output, factor) in enumerate((("dc", .2), ("ac", .4), ("ac", .6), ("ac", .8))):
            template, entry = instance(hass, output_type=output)
            await template.async_close()
            site = replace(template.site, inverters=(replace(template.site.inverters[0],
                power_entity_id=f"sensor.raw_power_{index}", energy_entity_id=f"sensor.output_energy_{index}"),))
            options = {**entry.options, "mtg_shade": {**entry.options["mtg_shade"],
                "power_entity_id": f"sensor.output_power_{index}"}}
            hass.config_entries.async_update_entry(entry, data={"site": site.to_dict()}, options=options)
            active = AdaptiveSolarCoordinator(hass, entry, site, template.client)
            await active.async_restore()
            active._mtg_shading = learned_table(factor)
            active._mtg_raw_shading = learned_table(1)
            active.async_commit_setup()
            await active._mtg_store._async_callback_delayed_write()
            await active.async_close()
            entries.append((entry, site, template.client, output, factor))
            originals[active._mtg_store.path] = Path(active._mtg_store.path).read_bytes()
        assert len(originals) == 4
        for entry, site, client, output, factor in reversed(entries):
            restored = AdaptiveSolarCoordinator(hass, entry, site, client)
            try:
                await restored.async_restore()
                assert restored._mtg_shading.transmittance("dc", 182, 20, as_of=NOW) == factor
                assert restored._mtg_raw_shading.transmittance("dc", 182, 20, as_of=NOW) == 1
                assert set(restored._mtg_shading.to_dict()["inverters"]) == {"dc"}
                assert restored.site.inverters[0].output_type == output
                assert Path(restored._mtg_store.path).read_bytes() == originals[restored._mtg_store.path]
            finally:
                await restored.async_close()
