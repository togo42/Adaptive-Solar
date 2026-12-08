"""Exercise real HA config-entry flow handling and selectors."""
import asyncio
from unittest.mock import AsyncMock, patch

import probatio as vol
import pytest
from homeassistant import config_entries
from homeassistant.data_entry_flow import FlowResultType
from pytest_homeassistant_custom_component.common import MockConfigEntry

from custom_components.adaptive_solar.const import DOMAIN
from custom_components.adaptive_solar.weather import OpenMeteoClient, WeatherError
from custom_components.adaptive_solar.core.models import MAX_FORECAST_DAYS, InverterConfig, SiteConfig, StringConfig

SITE = {"latitude": 52.1, "longitude": 13.1, "timezone": "Europe/Berlin", "weather_models": ["best_match", "icon_d2"], "forecast_days": 7}
INV = {"id": "roof", "max_ac_kw": 5, "efficiency": 0.96, "power_entity_id": "sensor.power", "energy_entity_id": "sensor.energy", "curtailed_entity_id": "input_boolean.curtailed", "add_another": False}
STRING = {"id": "south", "inverter_id": "roof", "peak_kw": 6, "tilt_deg": 30, "azimuth_deg": 180, "loss_fraction": 0.14, "temperature_coefficient": -0.004, "horizon": [{"azimuth_deg": 180, "elevation_deg": 15, "beam_transmission": 0.3}], "add_another": False}


@pytest.mark.parametrize("days", [8, 16])
async def test_native_site_selector_shares_model_seven_day_maximum(hass, enable_custom_integrations, days):
    result = await hass.config_entries.flow.async_init(DOMAIN, context={"source": config_entries.SOURCE_USER})
    schema = result["data_schema"]
    selected = next(value for key, value in schema.schema.items() if key.schema == "forecast_days")
    assert selected.config["max"] == MAX_FORECAST_DAYS == 7
    assert schema(SITE)["forecast_days"] == 7
    with pytest.raises(vol.Invalid):
        schema({**SITE, "forecast_days": days})


async def test_complete_native_flow_multiple_inverters_strings_and_sensor_bindings(hass, enable_custom_integrations):
    result = await hass.config_entries.flow.async_init(DOMAIN, context={"source": config_entries.SOURCE_USER})
    assert result["type"] == FlowResultType.FORM
    assert result["step_id"] == "site"
    result = await hass.config_entries.flow.async_configure(result["flow_id"], SITE)
    assert result["step_id"] == "inverter"
    schema = result["data_schema"].schema
    power_selector = next(value for key, value in schema.items() if key.schema == "power_entity_id")
    assert power_selector.config["filter"][0]["device_class"] == ["power"]
    result = await hass.config_entries.flow.async_configure(result["flow_id"], {**INV, "add_another": True})
    result = await hass.config_entries.flow.async_configure(result["flow_id"], {**INV, "id": "shed", "power_entity_id": "sensor.shed_power", "energy_entity_id": "sensor.shed_energy"})
    assert result["step_id"] == "string"
    result = await hass.config_entries.flow.async_configure(result["flow_id"], {**STRING, "add_another": True})
    with patch("custom_components.adaptive_solar.async_setup_entry", new=AsyncMock(return_value=True)), patch.object(
        OpenMeteoClient, "async_forecasts", new=AsyncMock(return_value=(object(),))
    ):
        result = await hass.config_entries.flow.async_configure(result["flow_id"], {**STRING, "id": "east", "inverter_id": "shed", "azimuth_deg": 90})
        await hass.async_block_till_done()
    assert result["type"] == FlowResultType.CREATE_ENTRY
    saved = SiteConfig.from_dict(result["data"]["site"])
    assert len(saved.strings) == len(saved.inverters) == 2
    assert saved.inverters[0].energy_entity_id == "sensor.energy"
    assert saved.strings[0].horizon[0].beam_transmission == 0.3


async def test_invalid_timezone_duplicate_id_and_invalid_horizon_are_form_errors(hass, enable_custom_integrations):
    result = await hass.config_entries.flow.async_init(DOMAIN, context={"source": "user"})
    result = await hass.config_entries.flow.async_configure(result["flow_id"], {**SITE, "timezone": "nonsense"})
    assert result["errors"] == {"timezone": "invalid_timezone"}
    result = await hass.config_entries.flow.async_configure(result["flow_id"], SITE)
    result = await hass.config_entries.flow.async_configure(result["flow_id"], {**INV, "add_another": True})
    result = await hass.config_entries.flow.async_configure(result["flow_id"], INV)
    assert result["errors"] == {"base": "invalid_inverter"}
    result = await hass.config_entries.flow.async_configure(result["flow_id"], {**INV, "id": "second", "remove": True})
    result = await hass.config_entries.flow.async_configure(result["flow_id"], {**STRING, "horizon": [{"azimuth_deg": 180, "elevation_deg": 15}, {"azimuth_deg": 180, "elevation_deg": 25}]})
    assert result["errors"] == {"base": "invalid_string"}


async def test_native_empty_model_list_points_to_models_and_can_be_corrected(hass, enable_custom_integrations):
    result = await hass.config_entries.flow.async_init(DOMAIN, context={"source": "user"})
    result = await hass.config_entries.flow.async_configure(result["flow_id"], {**SITE, "weather_models": []})
    assert result["errors"] == {"weather_models": "invalid_weather_models"}
    result = await hass.config_entries.flow.async_configure(result["flow_id"], SITE)
    assert result["step_id"] == "inverter"


@pytest.mark.parametrize("field,value", [("forecast_days", "bad"), ("physics_substeps", "bad"),
                                        ("physics_substeps", 3), ("forecast_days", True),
                                        ("power_nowcast_window_minutes", 2.5)])
async def test_direct_site_handler_invalid_numbers_are_not_timezone_errors(hass, enable_custom_integrations, field, value):
    result = await hass.config_entries.flow.async_init(DOMAIN, context={"source": "user"})
    handler = hass.config_entries.flow._progress[result["flow_id"]]
    before = dict(handler._site)
    result = await handler.async_step_site({**SITE, field: value})
    assert result["errors"] == {"base": "invalid_site"}
    assert handler._site == before


async def test_options_edit_existing_equipment_and_preserve_stable_id(hass, enable_custom_integrations):
    site = SiteConfig(SITE["latitude"], SITE["longitude"], SITE["timezone"], (StringConfig("south", "roof", 5, 30, 180),), (InverterConfig("roof", 5),), tuple(SITE["weather_models"]))
    entry = MockConfigEntry(domain=DOMAIN, data={"site": site.to_dict()})
    entry.add_to_hass(hass)
    result = await hass.config_entries.options.async_init(entry.entry_id)
    assert result["step_id"] == "site"
    result = await hass.config_entries.options.async_configure(result["flow_id"], SITE)
    result = await hass.config_entries.options.async_configure(result["flow_id"], {**INV, "max_ac_kw": 4})
    with patch.object(OpenMeteoClient, "async_forecasts", new=AsyncMock(side_effect=AssertionError("weather settings are unchanged"))):
        result = await hass.config_entries.options.async_configure(result["flow_id"], {**STRING, "peak_kw": 7})
    assert result["type"] == FlowResultType.CREATE_ENTRY
    assert entry.options["site"]["inverters"][0]["max_ac_kw"] == 4
    assert entry.options["site"]["strings"][0]["id"] == "south"


@pytest.mark.parametrize("profile", ["full", "night_sparse_v1"])
async def test_native_diagnostic_profile_is_opt_in_and_separate_from_site(hass, enable_custom_integrations, profile):
    from custom_components.adaptive_solar.diagnostic_export import CONF_SOURCE_REPORT_PROFILE
    from custom_components.adaptive_solar.snapshots import config_fingerprints

    site = SiteConfig(SITE["latitude"], SITE["longitude"], SITE["timezone"], (StringConfig("south", "roof", 5, 30, 180),),
                      (InverterConfig("roof", 5),), tuple(SITE["weather_models"]))
    entry = MockConfigEntry(domain=DOMAIN, data={"site": site.to_dict()})
    entry.add_to_hass(hass)
    result = await hass.config_entries.options.async_init(entry.entry_id)
    assert result["data_schema"](SITE)[CONF_SOURCE_REPORT_PROFILE] == "full"
    with pytest.raises(vol.Invalid):
        result["data_schema"]({**SITE, CONF_SOURCE_REPORT_PROFILE: "unknown"})
    result = await hass.config_entries.options.async_configure(result["flow_id"],
        {**SITE, "archive_export": True, CONF_SOURCE_REPORT_PROFILE: profile})
    result = await hass.config_entries.options.async_configure(result["flow_id"], INV)
    result = await hass.config_entries.options.async_configure(result["flow_id"], STRING)
    assert result["type"] == FlowResultType.CREATE_ENTRY
    assert entry.options.get(CONF_SOURCE_REPORT_PROFILE, "full") == profile
    assert CONF_SOURCE_REPORT_PROFILE not in entry.options["site"]
    physical = SiteConfig.from_dict(entry.options["site"])
    expected = config_fingerprints(physical)
    result = await hass.config_entries.options.async_init(entry.entry_id)
    assert result["data_schema"](SITE)[CONF_SOURCE_REPORT_PROFILE] == profile
    result = await hass.config_entries.options.async_configure(result["flow_id"],
        {**SITE, "archive_export": True, CONF_SOURCE_REPORT_PROFILE: "full"})
    result = await hass.config_entries.options.async_configure(result["flow_id"], INV)
    await hass.config_entries.options.async_configure(result["flow_id"], STRING)
    assert entry.options.get(CONF_SOURCE_REPORT_PROFILE, "full") == "full"
    assert config_fingerprints(SiteConfig.from_dict(entry.options["site"])) == expected


async def start_simple_flow(hass, site=SITE):
    flow = hass.config_entries.flow
    result = await flow.async_init(DOMAIN, context={"source": config_entries.SOURCE_USER})
    result = await flow.async_configure(result["flow_id"], site)
    return await flow.async_configure(result["flow_id"], INV)


async def test_weather_failure_keeps_form_retryable_and_new_flags_in_options(hass, enable_custom_integrations):
    result = await start_simple_flow(hass, {**SITE, "archive_export": True, "archive_source_report_profile": "night_sparse_v1"})
    forecast = AsyncMock(side_effect=[WeatherError("simulated outage"), (object(),)])
    with patch.object(OpenMeteoClient, "async_forecasts", forecast), patch(
        "custom_components.adaptive_solar.async_setup_entry", new=AsyncMock(return_value=True)
    ):
        flow = hass.config_entries.flow
        result = await flow.async_configure(result["flow_id"], STRING)
        assert result["step_id"] == "string" and result["errors"] == {"base": "cannot_connect"}
        assert not hass.config_entries.async_entries(DOMAIN)
        result = await flow.async_configure(result["flow_id"], STRING)
        await hass.async_block_till_done()
    assert result["type"] is FlowResultType.CREATE_ENTRY
    assert set(result["data"]) == {"site"}
    assert result["result"].options == {"archive_export": True, "archive_source_report_profile": "night_sparse_v1"}
    assert forecast.await_count == 2


async def test_concurrent_duplicate_flows_keep_one_entry_and_allow_another_site(hass, enable_custom_integrations):
    flow = hass.config_entries.flow
    first = await start_simple_flow(hass)
    second = await start_simple_flow(hass)
    both_checking = asyncio.Event()
    checks = 0

    async def forecast(now):
        nonlocal checks
        checks += 1
        if checks == 2:
            both_checking.set()
        await asyncio.wait_for(both_checking.wait(), 2)
        return (object(),)

    with patch.object(OpenMeteoClient, "async_forecasts", side_effect=forecast), patch(
        "custom_components.adaptive_solar.async_setup_entry", new=AsyncMock(return_value=True)
    ):
        results = await asyncio.gather(*(flow.async_configure(result["flow_id"], STRING) for result in (first, second)))
        duplicate, = [result for result in results if result["type"] is FlowResultType.ABORT]
        assert duplicate["reason"] == "already_configured"
        assert len(hass.config_entries.async_entries(DOMAIN)) == 1
        distinct = await start_simple_flow(hass, {**SITE, "latitude": 54.0})
        assert (await flow.async_configure(distinct["flow_id"], STRING))["type"] is FlowResultType.CREATE_ENTRY
        await hass.async_block_till_done()
    assert len(hass.config_entries.async_entries(DOMAIN)) == 2


async def test_options_flow_repairs_invalid_stored_timezone_without_saving_on_outage(hass, enable_custom_integrations):
    site = SiteConfig(SITE["latitude"], SITE["longitude"], SITE["timezone"], (StringConfig("south", "roof", 5, 30, 180),),
                      (InverterConfig("roof", 5),), tuple(SITE["weather_models"]))
    entry = MockConfigEntry(domain=DOMAIN, data={"site": {**site.to_dict(), "timezone": "unknown/old-timezone"}})
    entry.add_to_hass(hass)
    options = hass.config_entries.options
    result = await options.async_init(entry.entry_id)
    result = await options.async_configure(result["flow_id"], SITE)
    result = await options.async_configure(result["flow_id"], INV)
    forecast = AsyncMock(side_effect=[WeatherError("simulated outage"), (object(),)])
    with patch.object(OpenMeteoClient, "async_forecasts", forecast):
        result = await options.async_configure(result["flow_id"], STRING)
        assert result["errors"] == {"base": "cannot_connect"}
        assert not entry.options
        result = await options.async_configure(result["flow_id"], STRING)
    assert result["type"] is FlowResultType.CREATE_ENTRY
    assert entry.options["site"]["timezone"] == SITE["timezone"]
