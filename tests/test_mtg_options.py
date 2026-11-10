"""Real HA options flows preserve the old site while changing MTG learning only."""
from copy import deepcopy

from homeassistant.data_entry_flow import FlowResultType
import pytest
from pytest_homeassistant_custom_component.common import MockConfigEntry

from custom_components.adaptive_solar.core.models import InverterConfig, SiteConfig, StringConfig
from custom_components.adaptive_solar.mtg_options import CONF_MTG_SHADE, validate_mtg_options
from custom_components.adaptive_solar.snapshots import config_fingerprints


def site(output_type="dc"):
    inv = (InverterConfig("roof", output_type="dc", max_output_kw=5,
                          power_entity_id="sensor.input_power", energy_entity_id="sensor.energy")
           if output_type == "dc" else InverterConfig("roof", 5, energy_entity_id="sensor.energy"))
    return SiteConfig(52, 13, "Europe/Berlin", (StringConfig("south", "roof", 5, 30, 180),),
                      (inv,), irradiance_entity_id="sensor.ghi")


OPTIONS = {"enabled": True, "inverter_id": "roof", "power_entity_id": "sensor.output_power",
           "satellite_path": "adaptive_solar_inputs/mtg-latest.json"}


@pytest.mark.parametrize("value", [None, {}])
def test_disabled_absence_is_legacy(value):
    assert validate_mtg_options(value, site()) == {}


@pytest.mark.parametrize("change", [
    {"enabled": 1}, {"extra": True}, {"satellite_path": "/config/secrets.json"},
    {"satellite_path": "adaptive_solar_inputs/../secrets.json"},
    {"satellite_path": "adaptive_solar_inputs//mtg.json"},
    {"satellite_path": "adaptive_solar_inputs/mtg.txt"},
    {"satellite_path": "adaptive_solar_inputs/mtg\\latest.json"},
    {"power_entity_id": "switch.output"}, {"power_entity_id": "sensor.energy"},
    {"inverter_id": "other"}, {"power_entity_id": ""},
])
def test_invalid_mtg_bindings_fail_closed(change):
    with pytest.raises(ValueError):
        validate_mtg_options({**OPTIONS, **change}, site())


@pytest.mark.parametrize("output_type", ["ac", "dc"])
def test_requires_complete_measured_binding_for_either_output_type(output_type):
    physical = site(output_type)
    assert validate_mtg_options(OPTIONS, physical) == OPTIONS
    with pytest.raises(ValueError):
        validate_mtg_options({"enabled": True}, physical)
    without_energy = physical.to_dict()
    without_energy["inverters"][0].pop("energy_entity_id")
    with pytest.raises(ValueError):
        validate_mtg_options(OPTIONS, SiteConfig.from_dict(without_energy))
    assert validate_mtg_options({**OPTIONS, "enabled": False}, physical) == {**OPTIONS, "enabled": False}


async def edit(hass, entry, options):
    result = await hass.config_entries.options.async_init(entry.entry_id)
    values = {key: value for key, value in entry.options.get("site", entry.data["site"]).items()
              if key not in ("strings", "inverters") and value is not None}
    if options is not None:
        values[CONF_MTG_SHADE] = options
    result = await hass.config_entries.options.async_configure(result["flow_id"], values)
    inv = {key: value for key, value in entry.options.get("site", entry.data["site"])["inverters"][0].items()
           if value is not None}
    result = await hass.config_entries.options.async_configure(result["flow_id"], inv)
    string = deepcopy(entry.options.get("site", entry.data["site"])["strings"][0])
    return await hass.config_entries.options.async_configure(result["flow_id"], string)


@pytest.mark.parametrize("output_type", ["ac", "dc"])
async def test_native_flow_enable_disable_and_omission_preserve_raw_site(hass, enable_custom_integrations, output_type):
    physical = site(output_type)
    before = physical.to_dict()
    fingerprints = config_fingerprints(physical)
    entry = MockConfigEntry(domain="adaptive_solar", data={"site": before})
    entry.add_to_hass(hass)
    result = await edit(hass, entry, OPTIONS)
    assert result["type"] == FlowResultType.CREATE_ENTRY
    assert entry.options[CONF_MTG_SHADE] == OPTIONS
    # Site canonicalization can add existing defaults; all fingerprints must remain exact.
    assert config_fingerprints(SiteConfig.from_dict(entry.options["site"])) == fingerprints
    assert entry.options["site"]["inverters"][0].get("power_entity_id") == before["inverters"][0].get("power_entity_id")
    await edit(hass, entry, None)
    assert entry.options[CONF_MTG_SHADE] == OPTIONS
    await edit(hass, entry, {**OPTIONS, "enabled": False})
    assert entry.options[CONF_MTG_SHADE] == {**OPTIONS, "enabled": False}
    assert config_fingerprints(SiteConfig.from_dict(entry.options["site"])) == fingerprints


async def test_invalid_options_are_rejected_before_mutating_editor(hass, enable_custom_integrations):
    entry = MockConfigEntry(domain="adaptive_solar", data={"site": site().to_dict()})
    entry.add_to_hass(hass)
    result = await hass.config_entries.options.async_init(entry.entry_id)
    handler = hass.config_entries.options._progress[result["flow_id"]]
    before = deepcopy(handler._site)
    values = {key: value for key, value in site().to_dict().items() if key not in ("strings", "inverters")}
    result = await handler.async_step_site({**values, CONF_MTG_SHADE: {"enabled": "yes"}})
    assert result["errors"] == {"base": "invalid_mtg_shade"}
    assert handler._site == before
    assert entry.options == {}
