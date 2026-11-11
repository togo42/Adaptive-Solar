"""Native HA isolation, fair OUTPUT controls, export arms and sibling lifecycle."""
from copy import deepcopy
from datetime import timedelta
import json
from pathlib import Path
from types import SimpleNamespace
from unittest.mock import AsyncMock, patch

from freezegun import freeze_time
import pytest
from pytest_homeassistant_custom_component.common import MockConfigEntry

from custom_components.adaptive_solar.coordinator import AdaptiveSolarCoordinator
from custom_components.adaptive_solar.core.models import InverterConfig, SiteConfig, StringConfig, WeatherForecast, WeatherPoint
from custom_components.adaptive_solar.core.mtg_shade import MTGSnapshot
from custom_components.adaptive_solar.core.physics import SolarPosition
from custom_components.adaptive_solar.core.replay import hydrate_forecast
from custom_components.adaptive_solar.core.shading import BeamShadeTable, feature_solar_angles
from tests.storage_helpers import seed_store
from tests.test_mtg_shade import NOW, handoff


@pytest.fixture(autouse=True)
def isolated_config_dir(hass, tmp_path):
    hass.config.config_dir = str(tmp_path)


def instance(hass, *, enabled=True, entry=None, export=False, output_type="dc"):
    site = SiteConfig(52, 13, "Europe/Berlin", (StringConfig("s", "dc", 5, 30, 180),),
        (InverterConfig("dc", power_entity_id="sensor.input_power", energy_entity_id="sensor.output_energy",
                        output_type=output_type, max_output_kw=5),), irradiance_entity_id="sensor.ghi")
    options = {"enabled": enabled, "inverter_id": "dc", "power_entity_id": "sensor.output_power",
               "satellite_path": "adaptive_solar_inputs/mtg-latest.json"}
    if entry is None:
        entry = MockConfigEntry(domain="adaptive_solar", data={"site": site.to_dict()},
                                options={"mtg_shade": options, "archive_export": export})
        entry.add_to_hass(hass)
    start = NOW.replace(minute=0)
    weather = WeatherForecast("best_match", NOW, tuple(WeatherPoint(start + timedelta(hours=h), start + timedelta(hours=h+1),
        600 if h < 4 else 0, 400 if h < 4 else 0, 200 if h < 4 else 0, 20, 2, 30) for h in range(16)))
    client = SimpleNamespace(async_forecasts=AsyncMock(return_value=(weather,)), errors={}, receipt_ids={})
    return AdaptiveSolarCoordinator(hass, entry, site, client), entry


def put_handoff(hass, payload=None):
    path = Path(hass.config.path("adaptive_solar_inputs/mtg-latest.json"))
    path.parent.mkdir(exist_ok=True)
    path.write_text(json.dumps(handoff() if payload is None else payload))
    return path


def sources(hass):
    hass.states.async_set("sensor.input_power", "3000", {"unit_of_measurement": "W"})
    hass.states.async_set("sensor.output_power", "1000", {"unit_of_measurement": "W"})
    hass.states.async_set("sensor.ghi", "800", {"unit_of_measurement": "W/m²"})


def refs(*args):
    ghi = next(obs.ghi_w_m2 for obs in args[-1] if obs.ghi_w_m2 is not None)
    return ghi / 8, ghi * 2.625


def physics_seams():
    return (patch("custom_components.adaptive_solar.coordinator.solar_position", return_value=SolarPosition(20, 182, 70)),
            patch("custom_components.adaptive_solar.coordinator.clear_sky_ghi", return_value=1000),
            patch("custom_components.adaptive_solar.coordinator.shade_reference_powers", side_effect=refs))


@pytest.mark.parametrize("override", [None, {}, {"enabled": False}])
async def test_creation_data_option_is_used_unless_options_explicitly_override(hass, override):
    template, entry = instance(hass)
    binding = dict(entry.options["mtg_shade"])
    overrides = {} if override is None else {"mtg_shade": override}
    hass.config_entries.async_update_entry(entry, data={**entry.data, "mtg_shade": binding}, options=overrides)
    created, _ = instance(hass, entry=entry)
    try:
        assert created._mtg_enabled is (override is None)
        assert created._mtg_options == (binding if override is None else override)
        assert (created._fingerprint, created._history_fingerprint, created._shade_fingerprint) == (
            template._fingerprint, template._history_fingerprint, template._shade_fingerprint)
    finally:
        await template.async_close()
        await created.async_close()


async def test_separate_output_power_trains_fair_raw_and_mtg_without_rebinding_old_raw(hass):
    active, _ = instance(hass)
    p1, p2, p3 = physics_seams()
    with freeze_time(NOW, real_asyncio=True), p1, p2, p3:
        put_handoff(hass)
        sources(hass)
        try:
            result = await active._async_update_data()
            original = active.shading.bin_samples("dc", 182, 20, as_of=NOW)
            raw = active._mtg_raw_shading.bin_samples("dc", 182, 20, as_of=NOW)
            corrected = active._mtg_shading.bin_samples("dc", 182, 20, as_of=NOW)
            assert original == (1.0,)
            assert raw == (.45,)
            assert len(corrected) == 1 and corrected[0] < raw[0]
            assert active.site.inverters[0].power_entity_id == "sensor.input_power"
            assert result.inverter_status["dc"] == "physics_mtg_shade:output_mtg"
            assert active.mtg_shade_status["residuals"] == "disabled_for_candidate_stage"
            assert active.mtg_shade_status["configuration"] == {
                "enabled": True, "inverter_id": "dc", "power_entity_id": "sensor.output_power",
                "satellite_path": "adaptive_solar_inputs/mtg-latest.json", "scope": "single_output_shade_learning"}
            assert active.mtg_shade_status["policy"] == {
                "satellite_max_age_seconds": 1800, "raw_learning_fallback_seconds": 1800}
            assert active.mtg_shade_status["profile_selection"] == "persistent_output_mtg_table_own_release_policy"
            # Exactly the original RAW features are selected for its own fits.
            for row in active.archive:
                assert "mtg" not in row["features"]
                assert row["features"]["beam_shade_factor"] == 1.0
        finally:
            await active.async_close()


async def test_newest_failed_handoff_does_not_learn_from_prior_success_and_learning_fallback_is_bounded(hass):
    active, _ = instance(hass)
    p1, p2, p3 = physics_seams()
    with freeze_time(NOW, real_asyncio=True) as clock, p1, p2, p3:
        put_handoff(hass)
        sources(hass)
        try:
            await active._async_update_data()
            before = active._mtg_shading.to_dict()
            failure = handoff()
            failure["status"] = "http_error"
            put_handoff(hass, failure)
            clock.move_to(NOW + timedelta(minutes=15))
            sources(hass)
            await active._async_update_data()
            assert active._mtg_shading.to_dict() == before
            assert active.mtg_shade_status["active_phase"] == "output_mtg"
            assert active.mtg_shade_status["learning_phase"] == "output_raw_control_bounded_fallback"
            assert active.mtg_shade_status["irradiance"]["satellite_status"] == "latest_attempt_failed"
            clock.move_to(NOW + timedelta(minutes=46))
            sources(hass)
            result = await active._async_update_data()
            assert active.mtg_shade_status["active_phase"] == "output_mtg"
            assert active.mtg_shade_status["learning_phase"] == "mtg_learning_paused"
            assert active._mtg_shading.to_dict() == before
            assert all(point.features["beam_shade_factor"] == 1 for point in result.points)
        finally:
            await active.async_close()


async def test_invalid_output_does_not_borrow_original_power_and_does_not_block_original_raw(hass):
    active, _ = instance(hass)
    p1, p2, p3 = physics_seams()
    with freeze_time(NOW, real_asyncio=True), p1, p2, p3:
        put_handoff(hass)
        sources(hass)
        hass.states.async_set("sensor.output_power", "unknown", {"unit_of_measurement": "W"})
        try:
            await active._async_update_data()
            assert active.shading.bin_samples("dc", 182, 20, as_of=NOW) == (1.0,)
            assert active._mtg_raw_shading.to_dict()["inverters"] == {}
            assert active._mtg_shading.to_dict()["inverters"] == {}
        finally:
            await active.async_close()


async def test_real_export_freezes_three_same_origin_arms_and_independent_table_decisions(hass):
    active, _ = instance(hass, export=True)
    p1, p2, p3 = physics_seams()
    with freeze_time(NOW, real_asyncio=True), p1, p2, p3:
        put_handoff(hass)
        sources(hass)
        try:
            result = await active._async_update_data()
            active.async_commit_setup()
            events = (await active.export.page())["page"]["events"]
            issued, = [hydrate_forecast(event, events) for event in events if event["kind"] == "forecast_issued"]
            payload = issued["payload"]
            frozen = deepcopy(payload["mtg_shade"])
            assert payload["result"]["issued_at"] == NOW.isoformat()
            assert frozen["issued_at"] == NOW.isoformat()
            assert set(frozen["arms"]) == {"no_profile", "output_raw", "output_mtg"}
            assert frozen["active_phase"] == "output_mtg"
            raw = frozen["arms"]["output_raw"]["decision"]
            corrected = frozen["arms"]["output_mtg"]["decision"]
            assert raw["input"]["power_w"] == corrected["input"]["power_w"] == 1000
            assert raw["input"]["power_time"] == corrected["input"]["power_time"] == NOW.isoformat()
            assert raw["accepted"] and corrected["accepted"]
            assert corrected["input"]["ghi_w_m2"] > raw["input"]["ghi_w_m2"]
            from scripts.monitor_mtg_shade import _arm_points

            for arm in frozen["arms"].values():
                assert arm["windows"]["evaluated_at"] == NOW.isoformat()
                assert all(point["inverter_id"] == frozen["inverter_id"] for point in arm["points"])
                assert _arm_points(arm, frozen["inverter_id"]) == arm["points"]
                assert all(point["power_w"] == point["baseline_w"] and point["lower_w"] is None for point in arm["points"])
            assert payload["result"]["points"] == json.loads(json.dumps([
                {"start": p.start.isoformat(), "end": p.end.isoformat(), "inverter_id": p.inverter_id,
                 "baseline_w": p.baseline_w, "power_w": p.power_w, "lower_w": p.lower_w,
                 "upper_w": p.upper_w, "features": p.features} for p in result.points]))
            active._mtg_shading = BeamShadeTable()
            assert payload["mtg_shade"] == frozen
        finally:
            await active.async_close()


async def test_sibling_roundtrip_and_disable_leave_original_raw_store_and_fingerprints_unchanged(hass):
    active, entry = instance(hass)
    p1, p2, p3 = physics_seams()
    with freeze_time(NOW, real_asyncio=True), p1, p2, p3:
        put_handoff(hass)
        sources(hass)
        await active.async_restore()
        await active._async_update_data()
        raw_before, mtg_before = deepcopy(active._stored()), deepcopy(active._stored_mtg())
        active.async_commit_setup()
        await active.async_close()
        restored, _ = instance(hass, entry=entry)
        await restored.async_restore()
        assert restored._stored() == raw_before
        assert restored._stored_mtg() == mtg_before
        await restored.async_close()
        options = {**entry.options, "mtg_shade": {**entry.options["mtg_shade"], "enabled": False}}
        hass.config_entries.async_update_entry(entry, options=options)
        disabled, _ = instance(hass, entry=entry)
        await disabled.async_restore()
        assert disabled._stored() == raw_before
        assert disabled._fingerprint == active._fingerprint
        assert disabled._history_fingerprint == active._history_fingerprint
        assert disabled._shade_fingerprint == active._shade_fingerprint
        sibling_bytes = Path(disabled._mtg_store.path).read_bytes()
        with patch("custom_components.adaptive_solar.coordinator.read_mtg_handoff", side_effect=AssertionError):
            result = await disabled._async_update_data()
        assert "mtg_shade" not in result.diagnostic_status
        disabled.async_commit_setup()
        await disabled.async_close()
        assert Path(disabled._mtg_store.path).read_bytes() == sibling_bytes


async def test_sibling_failed_setup_never_writes_and_corruption_is_preserved_read_only(hass):
    active, _ = instance(hass)
    with freeze_time(NOW, real_asyncio=True):
        await active.async_restore()
        await active.async_close()
        assert not Path(active._mtg_store.path).exists()
    corrupt, _ = instance(hass)
    path = Path(corrupt._mtg_store.path)
    path.parent.mkdir(exist_ok=True)
    path.write_text("not json")
    with freeze_time(NOW, real_asyncio=True):
        await corrupt.async_restore()
        assert corrupt._mtg_storage_status == "invalid_preserved_read_only"
        corrupt.async_commit_setup()
        await corrupt.async_close()
    assert path.read_text() == "not json"


async def test_changed_output_binding_cold_starts_read_only_without_modifying_raw(hass):
    active, _ = instance(hass)
    await active.async_restore()
    payload = active._stored_mtg()
    payload["fingerprint"] = "a" * 64
    seed_store(active._mtg_store, payload)
    old_raw = active._stored()
    await active._async_restore_mtg()
    assert active._mtg_storage_status == "binding_mismatch_preserved_read_only"
    assert active._stored() == old_raw
    await active.async_close()
    assert json.loads(Path(active._mtg_store.path).read_text())["data"] == payload


async def test_uncorrected_missing_support_pauses_learning_without_switching_profile(hass):
    active, _ = instance(hass)
    weather = await active.client.async_forecasts(NOW)
    original = BeamShadeTable()
    source = {"power_w": None, "power_time": None, "ghi_w_m2": 800, "ghi_time": NOW,
              "curtailed_or_invalid": False}
    raw_result = active.engine.forecast(weather, NOW)
    result = active._calculate_mtg(weather, NOW, (), original, raw_result, source,
                                  MTGSnapshot("latest_attempt_failed"), BeamShadeTable(), BeamShadeTable(), None)
    assert result[4]["active_phase"] == "output_mtg"
    assert result[4]["learning_phase"] == "output_raw_control_bounded_fallback"
    assert result[4]["arms"]["output_mtg"]["decision"]["accepted"] is False
    await active.async_close()


async def test_released_mtg_changes_published_physics_but_raw_archives_and_fit_inputs_stay_exact(hass):
    active, _ = instance(hass)
    disabled, _ = instance(hass, enabled=False)
    with freeze_time(NOW, real_asyncio=True):
        weather = await active.client.async_forecasts(NOW)
        for point in active.engine.forecast(weather, NOW).points:
            angles = feature_solar_angles(point.features)
            if angles is None or angles[1] <= 0:
                continue
            for day, minute in ((2, 30), (2, 15), (2, 0), (1, 15), (1, 0)):
                at = NOW - timedelta(days=day, minutes=minute)
                active._mtg_shading.record("dc", *angles, at, .2, as_of=at)
        put_handoff(hass)
        sources(hass)
        p1, p2, p3 = physics_seams()
        with p1, p2, p3:
            try:
                candidate = await active._async_update_data()
                original = await disabled._async_update_data()
                assert active.archive == disabled.archive
                assert active._fit_signature == disabled._fit_signature
                assert active._training_snapshot == disabled._training_snapshot
                assert active.shading.to_dict() == disabled.shading.to_dict()
                assert any(point.features["beam_shade_factor"] < 1 for point in candidate.points)
                assert sum(point.baseline_w for point in candidate.points) < sum(point.baseline_w for point in original.points)
                assert all(row["features"]["beam_shade_factor"] == 1 for row in active.archive)
            finally:
                await active.async_close()
                await disabled.async_close()


async def test_fallback_deadline_survives_reload_and_is_not_freshened_by_file_reads(hass):
    active, entry = instance(hass)
    with freeze_time(NOW, real_asyncio=True) as clock:
        failure = handoff()
        failure["status"] = "transport_error"
        put_handoff(hass, failure)
        sources(hass)
        await active.async_restore()
        await active._async_update_data()
        assert active._mtg_fallback_since == NOW
        active.async_commit_setup()
        await active.async_close()
        clock.move_to(NOW + timedelta(minutes=31))
        reloaded, _ = instance(hass, entry=entry)
        await reloaded.async_restore()
        assert reloaded._mtg_fallback_since == NOW
        sources(hass)
        try:
            await reloaded._async_update_data()
            assert reloaded.mtg_shade_status["active_phase"] == "output_mtg"
            assert reloaded.mtg_shade_status["learning_phase"] == "mtg_learning_paused"
            assert reloaded._mtg_fallback_since == NOW
        finally:
            await reloaded.async_close()


@pytest.mark.parametrize("offset", [timedelta(minutes=31), timedelta(hours=8)])
async def test_released_mtg_profile_persists_through_outage_and_night_for_day_ahead(hass, offset):
    active, entry = instance(hass)
    now = NOW + offset
    with freeze_time(now, real_asyncio=True):
        start = now.replace(minute=0, second=0, microsecond=0)
        weather = WeatherForecast("best_match", now, tuple(WeatherPoint(
            start + timedelta(hours=h), start + timedelta(hours=h + 1), 600, 400, 200, 20, 2, 30)
            for h in range(48)))
        active.client.async_forecasts.return_value = (weather,)
        for point in active.engine.forecast((weather,), now).points:
            angles = feature_solar_angles(point.features)
            if angles is None or angles[1] <= 0:
                continue
            for day, minute in ((2, 30), (2, 15), (2, 0), (1, 15), (1, 0)):
                at = now - timedelta(days=day, minutes=minute)
                active._mtg_shading.record("dc", *angles, at, .2, as_of=at)
                active.shading.record("dc", *angles, at, .7, as_of=at)
        active._mtg_fallback_since = now - timedelta(hours=1)
        before, original = active._mtg_shading.to_dict(), active.shading.to_dict()
        # No handoff and no physical report are created to manufacture freshness.
        try:
            result = await active._async_update_data()
            assert active.mtg_shade_status["active_phase"] == "output_mtg"
            assert active.mtg_shade_status["learning_phase"] == "mtg_learning_paused"
            assert active.mtg_shade_status["raw_ghi_fallback_used_for_mtg"] is False
            assert active._mtg_shading.to_dict() == before
            assert active.shading.to_dict() == original
            future = [point for point in result.points if point.start.date() > now.date() and point.baseline_w > 0]
            assert future and all(point.features["beam_shade_factor"] == .2 for point in future)
            # Off selects the original RAW table, not OUTPUT-MTG or its inputs.
            options = {**entry.options, "mtg_shade": {**entry.options["mtg_shade"], "enabled": False}}
            hass.config_entries.async_update_entry(entry, options=options)
            disabled, _ = instance(hass, entry=entry)
            disabled.shading = active.shading.copy()
            disabled.engine.shading = disabled.shading
            disabled.client.async_forecasts.return_value = (weather,)
            try:
                off_result = await disabled._async_update_data()
                off_future = [point for point in off_result.points if point.start.date() > now.date() and point.baseline_w > 0]
                assert off_future and all(point.features["beam_shade_factor"] == .7 for point in off_future)
                assert disabled.shading.to_dict() == original
            finally:
                await disabled.async_close()
        finally:
            await active.async_close()


@pytest.mark.parametrize("invalid", ["restored", "over_cap", "stale", "curtailed"])
async def test_output_source_keeps_original_freshness_cap_restore_and_control_gates(hass, invalid):
    active, _ = instance(hass)
    with freeze_time(NOW - timedelta(minutes=16), real_asyncio=True) as clock:
        sources(hass)
        clock.move_to(NOW)
        sources_time = active.hass.states.get("sensor.output_power").last_reported
        if invalid != "stale":
            sources(hass)
        if invalid == "restored":
            hass.states.async_set("sensor.output_power", "1000", {"unit_of_measurement": "W", "restored": True})
        if invalid == "over_cap":
            hass.states.async_set("sensor.output_power", "5501", {"unit_of_measurement": "W"})
        if invalid == "curtailed":
            # Current externally unknown/active controls are tested through the
            # same existing generic gate, not a hardware-specific status.
            with patch.object(active, "_curtailment_status", return_value="active"):
                active._observations(NOW)
                assert active._mtg_stage_input(NOW)["curtailed_or_invalid"]
        else:
            active._observations(NOW)
            normalized = active._mtg_stage_input(NOW)
            if invalid == "over_cap":
                assert normalized["curtailed_or_invalid"]
            else:
                assert normalized["power_w"] is None
            if invalid == "stale":
                assert hass.states.get("sensor.output_power").last_reported == sources_time
        await active.async_close()
