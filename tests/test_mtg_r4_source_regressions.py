"""R4 source bindings, explicit bounded support and the real join/fit seam."""
from copy import deepcopy
from dataclasses import replace
from datetime import timedelta
from types import SimpleNamespace
from unittest.mock import AsyncMock

from freezegun import freeze_time
from homeassistant.data_entry_flow import FlowResultType
import pytest
from pytest_homeassistant_custom_component.common import MockConfigEntry

from custom_components.adaptive_solar import async_setup_entry
from custom_components.adaptive_solar.const import MEASUREMENT_CONTRACT
from custom_components.adaptive_solar.coordinator import AdaptiveSolarCoordinator, config_fingerprints, join_training
from custom_components.adaptive_solar.core.learning import ResidualLearner
from custom_components.adaptive_solar.core.models import InverterConfig, Observation, SiteConfig, StringConfig, WeatherForecast, WeatherPoint
from custom_components.adaptive_solar.core.nowcast import PowerObservationHistory
from custom_components.adaptive_solar.core.replay import _inputs, hydrate_forecast, reconstruct_state
from custom_components.adaptive_solar.core.shading import BeamShadeTable, feature_solar_angles
from custom_components.adaptive_solar.diagnostics import async_get_config_entry_diagnostics
from custom_components.adaptive_solar.mtg_options import validate_mtg_options
from tests.test_learning import EPOCH, status_regime_rows, synthetic_days
from tests.test_measurement_lineage import counter_series, forecast_cells

NOW = EPOCH + timedelta(days=50)


def four_stages():
    stages = tuple(InverterConfig(
        name, max_output_kw=5, output_type="dc" if name == "dc" else "ac",
        power_entity_id=f"sensor.{name}_power", energy_entity_id=f"sensor.{name}_energy",
    ) for name in ("ac0", "ac1", "ac2", "dc"))
    return SiteConfig(52, 13, "Europe/Berlin", tuple(
        StringConfig(f"string_{stage.id}", stage.id, 5, 30, 180) for stage in stages
    ), stages, irradiance_entity_id="sensor.ghi", temperature_entity_id="sensor.temperature",
        wind_entity_id="sensor.wind")


def binding(stage="ac0", power=None):
    return {"enabled": True, "inverter_id": stage, "power_entity_id": power or f"sensor.{stage}_power",
            "satellite_path": "adaptive_solar_inputs/mtg.json"}


@pytest.mark.parametrize("target", ["ac0", "dc"])
@pytest.mark.parametrize("other", ["ac1", "ac2"])
@pytest.mark.parametrize("role", ["power", "energy"])
def test_mtg_rejects_other_stage_measurements_without_changing_site(target, other, role):
    site = four_stages()
    original, fingerprints = site.to_dict(), config_fingerprints(site)
    with pytest.raises(ValueError, match="another output stage"):
        validate_mtg_options(binding(target, f"sensor.{other}_{role}"), site)
    assert site.to_dict() == original and config_fingerprints(site) == fingerprints


@pytest.mark.parametrize("source", ["sensor.ghi", "sensor.temperature", "sensor.wind", "sensor.ac0_energy"])
def test_mtg_rejects_conflicting_environment_and_own_energy(source):
    with pytest.raises(ValueError, match="distinct"):
        validate_mtg_options(binding(power=source), four_stages())


def test_mtg_rejects_sensor_control_role_but_keeps_disabled_binding():
    site = four_stages()
    site = replace(site, inverters=(site.inverters[0], replace(site.inverters[1], curtailed_entity_id="sensor.control"), *site.inverters[2:]))
    with pytest.raises(ValueError, match="control or validity"):
        validate_mtg_options(binding(power="sensor.control"), site)
    disabled = {**binding(power="sensor.control"), "enabled": False}
    assert validate_mtg_options(disabled, site) == disabled


@pytest.mark.parametrize("stage", ["ac0", "ac1", "ac2", "dc"])
def test_each_of_four_unique_output_bindings_allows_own_power_or_new_output(stage):
    site = four_stages()
    for power in (f"sensor.{stage}_power", f"sensor.{stage}_separate_output"):
        value = binding(stage, power)
        original = deepcopy(value)
        assert validate_mtg_options(value, site) == original
        assert value == original
    assert site.power_nowcast_window_minutes == 0


@pytest.mark.parametrize("target,source", [("ac0", "sensor.dc_power"), ("dc", "sensor.ac0_power")])
@pytest.mark.parametrize("in_options", [False, True])
async def test_saved_cross_stage_binding_fails_native_setup_before_weather_or_store_write(
    hass, tmp_path, monkeypatch, target, source, in_options,
):
    from custom_components.adaptive_solar.weather import OpenMeteoClient

    site = four_stages()
    invalid = binding(target, source)
    data = {"site": site.to_dict(), **({} if in_options else {"mtg_shade": invalid})}
    options = {"mtg_shade": invalid} if in_options else {}
    entry = MockConfigEntry(domain="adaptive_solar", data=data, options=options)
    entry.add_to_hass(hass)
    hass.config.config_dir = str(tmp_path)
    fetch = AsyncMock(side_effect=AssertionError("invalid binding must fail before weather"))
    monkeypatch.setattr(OpenMeteoClient, "async_forecasts", fetch)
    before = {path: path.read_bytes() for path in tmp_path.rglob("*") if path.is_file()}
    with pytest.raises(ValueError, match="another output stage"):
        await async_setup_entry(hass, entry)
    fetch.assert_not_called()
    assert {path: path.read_bytes() for path in tmp_path.rglob("*") if path.is_file()} == before
    assert dict(entry.options) == options and dict(entry.data) == data


@pytest.mark.parametrize("options", [False, True])
async def test_native_creation_and_options_flow_reject_cross_stage_at_finish(hass, enable_custom_integrations, options):
    site = four_stages()
    if options:
        entry = MockConfigEntry(domain="adaptive_solar", data={"site": site.to_dict()},
                                options={"mtg_shade": binding(power="sensor.dc_power")})
        entry.add_to_hass(hass)
        original = deepcopy(dict(entry.options))
        result = await hass.config_entries.options.async_init(entry.entry_id)
        manager = hass.config_entries.options
    else:
        result = await hass.config_entries.flow.async_init("adaptive_solar", context={"source": "user"})
        manager = hass.config_entries.flow
    values = {key: value for key, value in site.to_dict().items() if key not in ("strings", "inverters")}
    values["mtg_shade"] = binding(power="sensor.dc_power")
    result = await manager.async_configure(result["flow_id"], values)
    for index, inv in enumerate(site.inverters):
        if inv.output_type == "dc" and result["step_id"] == "inverter":
            result = await manager.async_configure(result["flow_id"], {"id": inv.id, "output_type": "dc"})
            assert result["step_id"] == "dc_inverter"
        selected = {key: value for key, value in inv.to_dict().items() if value is not None}
        result = await manager.async_configure(result["flow_id"], {**selected, "add_another": index < 3})
    for index, string in enumerate(site.to_dict()["strings"]):
        result = await manager.async_configure(result["flow_id"], {**string, "add_another": index < 3})
    assert result["type"] == FlowResultType.FORM
    assert result["errors"] == {"base": "invalid_string"}
    if options:
        assert dict(entry.options) == original


def test_bounded_history_reports_shared_budget_and_actual_power_span_without_reweighting():
    history = PowerObservationHistory(15)
    for second in range(0, 901, 5):
        at = NOW - timedelta(seconds=900 - second)
        incoming = tuple(Observation(at, "wr", **{key: value}) for key, value in (
            ("power_w", 1000), ("temperature_c", 20), ("wind_m_s", 2), ("ghi_w_m2", 600)))
        result = history.update(incoming, at, {"wr": "clear"})
    report = history.diagnostics["wr"]
    assert len(result) == report["retained_reports"] == 128
    assert report["retained_power_reports"] == 32
    assert report["configured_window_seconds"] == 900
    assert report["retained_power_span_seconds"] == 155
    assert report["status"] == "bounded:report_limit_truncated"
    assert report["report_limit_truncated"] is True
    assert report["support_scope"] == "retained_original_reports_not_comparable_smoothing_support"
    assert {obs.time for obs in result if obs.power_w is not None} == {
        NOW - timedelta(seconds=5 * index) for index in range(32)}
    # A repeated retained report cannot erase earlier in-window truncation.
    history.update(incoming, NOW + timedelta(seconds=1), {"wr": "clear"})
    assert history.diagnostics["wr"]["report_limit_truncated"] is True
    # Truncation expires honestly; it is not a forever-error flag.
    later = NOW + timedelta(minutes=16)
    history.update((Observation(later, "wr", power_w=1000),), later, {"wr": "clear"})
    assert history.diagnostics["wr"]["report_limit_truncated"] is False
    assert history.diagnostics["wr"]["retained_power_span_seconds"] == 0


@pytest.mark.parametrize("change", ["phase", "missing", "omitted"])
def test_history_boundary_clears_old_truncation_and_support(change):
    history = PowerObservationHistory(15, max_reports=2)
    for second in range(3):
        at = NOW + timedelta(seconds=second)
        history.update((Observation(at, "wr", power_w=1000),), at, {"wr": "clear"})
    assert history.diagnostics["wr"]["report_limit_truncated"]
    at = NOW + timedelta(seconds=3)
    if change == "omitted":
        history.update((), at, {})
        assert "wr" not in history.diagnostics
    else:
        rows = () if change == "missing" else (Observation(at, "wr", power_w=1000),)
        history.update(rows, at, {"wr": "recovered" if change == "phase" else "clear"})
        assert history.diagnostics["wr"]["report_limit_truncated"] is False
        assert history.diagnostics["wr"]["retained_power_reports"] == (change == "phase")


def originals(rows, *, endpoints=False):
    archive, intervals = [], []
    for row in rows:
        start, end = row.start, row.end
        if endpoints:
            # Exactly one hour shifted across source cells, with common issue
            # and unchanged phase on both original fragments.
            start += timedelta(minutes=2)
            end += timedelta(minutes=2)
            for a, b in ((row.start, row.end), (row.end, row.end + timedelta(hours=1))):
                archive.append({"inverter_id": row.inverter_id, "issued_at": row.issued_at.isoformat(),
                                "start": a.isoformat(), "end": b.isoformat(),
                                "baseline_w": row.baseline_w, "features": {**row.features, "output_cap_w": 5000}})
        else:
            archive.append({"inverter_id": row.inverter_id, "issued_at": row.issued_at.isoformat(),
                            "start": start.isoformat(), "end": end.isoformat(),
                            "baseline_w": row.baseline_w, "features": {**row.features, "output_cap_w": 5000}})
        intervals.append({"inverter_id": row.inverter_id, "start": start.isoformat(), "end": end.isoformat(),
                          "observed_at": max(row.observed_at, end).isoformat(),
                          "energy_kwh": row.actual_w * (end - start).total_seconds() / 3600000,
                          "measurement_contract": MEASUREMENT_CONTRACT, "continuity_id": f"{start.isoformat()}"})
    return archive, intervals


def current_table(rows, factor):
    table = BeamShadeTable()
    for angles in {feature_solar_angles(row.features) for row in rows} - {None}:
        for days, minutes in ((2, 30), (2, 15), (2, 0), (1, 15), (1, 0)):
            at = NOW - timedelta(days=days, minutes=minutes)
            table.record("wr", *angles, at, factor, as_of=at)
    assert table.filled_bins("wr", as_of=NOW) > 0
    return table


async def pipeline(hass, tmp_path, rows, table, *, endpoints=False, history=False):
    site = SiteConfig(52, 13, "UTC", (StringConfig("s", "wr", 5, 30, 180),),
                      (InverterConfig("wr", 5, power_entity_id="sensor.power", energy_entity_id="sensor.energy"),),
                      temperature_entity_id="sensor.temperature" if history else None,
                      wind_entity_id="sensor.wind" if history else None,
                      irradiance_entity_id="sensor.ghi" if history else None,
                      power_nowcast_window_minutes=15 if history else 0)
    hass.config.config_dir = str(tmp_path)
    entry = MockConfigEntry(domain="adaptive_solar", data={"site": site.to_dict()}, options={"archive_export": True})
    entry.add_to_hass(hass)
    weather = WeatherForecast("best_match", NOW - timedelta(hours=1), (
        WeatherPoint(NOW, NOW + timedelta(hours=1), 0, 0, 0, 20, 2, 10),))
    client = SimpleNamespace(async_forecasts=AsyncMock(return_value=(weather,)), errors={}, receipt_ids={}, diagnostics={})
    coordinator = AdaptiveSolarCoordinator(hass, entry, site, client)
    coordinator.archive, coordinator.intervals = originals(rows, endpoints=endpoints)
    coordinator.shading = table
    try:
        with freeze_time(NOW, real_asyncio=True) as clock:
            if history:
                for second in range(0, 161, 5):
                    at = NOW - timedelta(seconds=160 - second)
                    clock.move_to(at)
                    for entity, value, unit in (("sensor.power", "1000", "W"), ("sensor.temperature", "20", "°C"),
                                                ("sensor.wind", "2", "m/s"), ("sensor.ghi", "600", "W/m²")):
                        hass.states.async_set(entity, value, {"unit_of_measurement": unit})
                    await hass.async_block_till_done()
                    coordinator._observations(at)
            await coordinator._async_update_data()
            coordinator.async_commit_setup()
            events = (await coordinator.export.page(limit=500))["page"]["events"]
            event = next(event for event in events if event["kind"] == "forecast_issued")
            hydrated = hydrate_forecast(event, events)
            replay = _inputs(hydrated["payload"], reconstruct_state(event, events))
            diagnostics = await async_get_config_entry_diagnostics(hass, entry=SimpleNamespace(runtime_data=coordinator))
            return deepcopy(coordinator.learner_status), deepcopy(coordinator._export_fit_samples), replay, diagnostics
    finally:
        await coordinator.async_close()


@pytest.mark.parametrize("regime", ["nwp", "ghi"])
@pytest.mark.parametrize("training_factor,calibration_factor", [(1.0, .5), (.5, 1.0)])
@pytest.mark.parametrize("endpoints", [False, True])
async def test_real_coordinator_join_fit_and_export_do_not_preselect_current_calibration_phase(
    hass, tmp_path, regime, training_factor, calibration_factor, endpoints,
):
    rows = [replace(row, features={**row.features, "beam_shade_factor": training_factor})
            for row in status_regime_rows(regime)]
    changed = [replace(row, features={**row.features, "beam_shade_factor": calibration_factor})
               if row.start >= EPOCH + timedelta(days=40) else row for row in rows]
    table = current_table(changed, calibration_factor)
    archive, intervals = originals(changed, endpoints=endpoints)
    # Preserve and explicitly reproduce the legacy current-table diagnostic
    # view; it must NOT be fed into the chronological learner by the coordinator.
    old = join_training(archive, intervals, as_of=NOW, shading=table)
    assert len(old) == 120
    assert ResidualLearner().fit(old, NOW).status["wr"]["state"] == "insufficient_history"
    expected = ResidualLearner(timezone_name="UTC", output_caps={"wr": 5000}).fit(join_training(archive, intervals, as_of=NOW), NOW)
    status, exported, replay, _ = await pipeline(hass, tmp_path, changed, table, endpoints=endpoints)
    assert len(exported) == 600
    assert all(row["features"].get("measurement_endpoint_window", 0) == int(endpoints) for row in exported)
    actual = status["wr"]["regimes"][regime]
    assert actual == expected.status["wr"]["regimes"][regime]
    assert actual["state"] == "active"
    assert replay.learner.status["wr"]["regimes"][regime] == actual
    assert actual["lead_bins"]["0-6h"]["calibration_target_hours"] == 0


async def test_real_join_keeps_later_validation_phase_as_fallback_not_deleted(hass, tmp_path):
    rows = [replace(row, features={**row.features, "beam_shade_factor": .5})
            if EPOCH + timedelta(days=35) <= row.start < EPOCH + timedelta(days=40) else row
            for row in synthetic_days()]
    status, exported, replay, _ = await pipeline(hass, tmp_path, rows, current_table(rows, .5))
    report = status["wr"]
    assert len(exported) == 600
    assert report["state"] == "rejected_validation"
    assert report["validation_start"] == (EPOCH + timedelta(days=30)).date().isoformat()
    assert report["validation_daily_win_fraction"] == .5
    assert replay.learner.status["wr"]["state"] == "rejected_validation"


async def test_real_join_keeps_nwp_cohort_when_other_regime_has_new_shade(hass, tmp_path):
    nwp = status_regime_rows("nwp")
    ghi = [replace(row, features={**row.features, "beam_shade_factor": .5}) for row in status_regime_rows("ghi")]
    rows = nwp + ghi
    status, exported, replay, _ = await pipeline(hass, tmp_path, rows, current_table(rows, .5))
    expected = ResidualLearner(timezone_name="UTC", output_caps={"wr": 5000}).fit(join_training(*originals(nwp), as_of=NOW), NOW)
    assert len(exported) == 1200
    assert status["wr"]["regimes"]["nwp"] == expected.status["wr"]["regimes"]["nwp"]
    assert replay.learner.status["wr"]["regimes"]["nwp"] == status["wr"]["regimes"]["nwp"]


async def test_native_coordinator_publishes_history_limit_diagnostics(hass, tmp_path):
    _, _, _, diagnostics = await pipeline(hass, tmp_path, [], BeamShadeTable(), history=True)
    report = diagnostics["resources"]["power_observation_history"]["wr"]
    assert report["status"] == "bounded:report_limit_truncated"
    assert report["configured_window_seconds"] == 900
    assert report["max_reports_per_stage_including_environment"] == 128
    assert report["retained_reports"] == 128
    assert report["retained_power_reports"] == 32
    assert report["retained_power_span_seconds"] == 155


@pytest.mark.parametrize("change", ["factor", "regime", "issue", "gap", "partial"])
def test_endpoint_archived_support_still_cannot_mix_phases_or_issues(change):
    from tests.test_training_alignment import NOW as START

    cells = forecast_cells(count=2)
    rows = counter_series(START + timedelta(minutes=2), [300] * 12)
    assert len(join_training(cells, rows, as_of=START + timedelta(hours=2))) == 1
    if change == "factor":
        cells[-1]["features"]["beam_shade_factor"] = .5
    elif change == "regime":
        cells[-1]["features"].update(ghi_regime=1, ghi_nowcast_gain=1.1, ghi_observation_age_seconds=1)
    elif change == "issue":
        cells[-1]["issued_at"] = (START - timedelta(hours=3)).isoformat()
    elif change == "gap":
        cells[-1]["start"] = (START + timedelta(hours=1, seconds=1)).isoformat()
    else:
        cells[-1]["features"]["source_partial_at_issue"] = 1
    assert join_training(cells, rows, as_of=START + timedelta(hours=2)) == []
