"""Explicit AC/DC MTG learning binding, outside the unchanged physical site."""
from __future__ import annotations

from pathlib import PurePosixPath
import re

from .core.models import SiteConfig

CONF_MTG_SHADE = "mtg_shade"
_FIELDS = {"enabled", "inverter_id", "power_entity_id", "satellite_path"}


def validate_mtg_options(value, site: SiteConfig | None = None) -> dict:
    """Validate an opt-in measured output source without changing raw fingerprints.

    The input is a collector-produced file, not an arbitrary URL or executable.
    Keep it in a dedicated configuration-relative input directory. Disabling
    retains the binding so the same independent table can be resumed later.
    """
    if value is None:
        return {}
    if not isinstance(value, dict) or set(value) - _FIELDS:
        raise ValueError("invalid MTG learning options")
    if not value:
        return {}
    clean = dict(value)
    if type(clean.get("enabled", False)) is not bool:
        raise ValueError("MTG enabled must be a boolean")
    clean.setdefault("enabled", False)
    for key in ("inverter_id", "power_entity_id", "satellite_path"):
        if key in clean and (not isinstance(clean[key], str) or not clean[key].strip()):
            raise ValueError("invalid MTG source binding")
    if "power_entity_id" in clean and not re.fullmatch(r"sensor\.[a-z0-9_]+", clean["power_entity_id"]):
        raise ValueError("MTG output power must be a sensor entity")
    if "satellite_path" in clean:
        name = clean["satellite_path"]
        path = PurePosixPath(name)
        if (path.is_absolute() or ".." in path.parts or "\\" in name
                or len(path.parts) < 2 or path.parts[0] != "adaptive_solar_inputs"
                or str(path) != name or path.suffix != ".json" or len(name) > 255):
            raise ValueError("MTG satellite file must be under adaptive_solar_inputs/")
    if not clean["enabled"]:
        return clean
    if not _FIELDS.issubset(clean):
        raise ValueError("enabled MTG learning needs all source bindings")
    if site is None:
        return clean
    inverter = next((inv for inv in site.inverters if inv.id == clean["inverter_id"]), None)
    if inverter is None or not inverter.energy_entity_id:
        raise ValueError("MTG learning requires a measured AC or DC output stage")
    power = clean["power_entity_id"]
    if not site.irradiance_entity_id or power in {
            site.irradiance_entity_id, site.temperature_entity_id, site.wind_entity_id,
            inverter.energy_entity_id}:
        raise ValueError("MTG learning needs distinct irradiance, output power and energy")
    if any(power in (other.power_entity_id, other.energy_entity_id)
           for other in site.inverters if other.id != inverter.id):
        raise ValueError("MTG output power cannot use another output stage's measurement entity")
    if any(power in (other.curtailed_entity_id, other.measurement_valid_entity_id)
           for other in site.inverters):
        raise ValueError("MTG output power cannot use a control or validity entity")
    return clean
