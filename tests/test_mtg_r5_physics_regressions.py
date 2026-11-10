"""HA-free R5 counterexamples using real pvlib, not mocked library results."""
from dataclasses import replace
from datetime import UTC, datetime, timedelta
import json
import math
from pathlib import Path

import pvlib
import pytest

from custom_components.adaptive_solar.core import physics
from custom_components.adaptive_solar.core.models import InverterConfig, SiteConfig, StringConfig, WeatherPoint
from custom_components.adaptive_solar.core.shade_learning import evaluate_shade_step
from custom_components.adaptive_solar.core.shading import BeamShadeTable, compute_beam_shade_factor

AT = datetime(2026, 6, 21, 11, 30, tzinfo=UTC)


def scenario(b0, *, backface=False):
    string = StringConfig("s", "i", 5, 30, 180, iam_ashrae_b0=b0)
    config = SiteConfig(52, 13, "Europe/Berlin", (string,), (InverterConfig("i", 20),))
    sun = physics.solar_position(config, AT)
    assert sun.elevation_deg > 0
    # Opposite azimuth: AOI = tilt + zenith. Use actual pvlib solar geometry.
    string = replace(string, tilt_deg=90 if backface else 88 - sun.zenith_deg,
                     azimuth_deg=(sun.azimuth_deg + 180) % 360)
    config = replace(config, strings=(string,))
    weather = WeatherPoint(AT - timedelta(minutes=30), AT + timedelta(minutes=30),
                           550, 800, 150, 20, 2, 10)
    return config, string, weather, sun


def test_installed_pvlib_matches_the_manifest_pin():
    manifest = Path(__file__).resolve().parents[1] / "custom_components/adaptive_solar/manifest.json"
    assert f"pvlib=={pvlib.__version__}" in json.loads(manifest.read_text())["requirements"]


@pytest.mark.parametrize("b0", (.05, .2))
@pytest.mark.parametrize("angle", (0, 80, 85, 88, 89.999, 90, 95, 100))
def test_real_ashrae_clips_grazing_and_backface_angles(angle, b0):
    expected = 0 if angle >= 90 else max(0, 1 - b0 * (1 / math.cos(math.radians(angle)) - 1))
    for signed_angle in (angle, -angle):
        iam = float(pvlib.iam.ashrae(signed_angle, b=b0))
        assert math.isfinite(iam) and 0 <= iam <= 1
        assert iam == pytest.approx(expected)
        if angle >= 88:
            assert iam == 0


@pytest.mark.parametrize("b0", (.05, .2))
def test_positive_dni_backface_keeps_diffuse_power_without_negative_direct(b0):
    config, string, weather, sun = scenario(b0, backface=True)
    aoi = pvlib.irradiance.aoi(string.tilt_deg, string.azimuth_deg, sun.zenith_deg, sun.azimuth_deg)
    assert aoi > 90 and weather.dni_w_m2 > 0
    poa = pvlib.irradiance.get_total_irradiance(
        string.tilt_deg, string.azimuth_deg, sun.zenith_deg, sun.azimuth_deg,
        weather.dni_w_m2, weather.ghi_w_m2, weather.dhi_w_m2,
        dni_extra=pvlib.irradiance.get_extra_radiation(AT), model="haydavies", albedo=.2,
    )
    assert poa["poa_direct"] == 0
    assert poa["poa_diffuse"] > 0 and poa["poa_ground_diffuse"] > 0
    assert poa["poa_diffuse"] == pytest.approx(poa["poa_sky_diffuse"] + poa["poa_ground_diffuse"])
    # Independent arithmetic check: diffuse-only heating and cell-effective POA.
    temperature = weather.temperature_c + poa["poa_diffuse"] / (
        string.faiman_u0 + string.faiman_u1 * weather.wind_m_s * string.wind_speed_factor)
    expected = poa["poa_diffuse"] * string.peak_kw * (
        1 + string.temperature_coefficient * (temperature - 25)) * (1 - string.loss_fraction)
    powers = [physics.string_dc_power(config, string, weather, beam_shade_factor=factor)
              for factor in (0, .5, 1)]
    assert powers[0] == powers[1] == powers[2]
    assert powers[0] > 0 and powers[0] == pytest.approx(expected)
    assert powers[0] == physics.string_dc_power(config, replace(string, iam_ashrae_b0=0), weather)


@pytest.mark.parametrize("b0", (.05, .2))
def test_real_pre_iam_heating_can_invert_p0_p1_but_low_beam_prevents_learning(b0):
    config, string, weather, sun = scenario(b0)
    aoi = pvlib.irradiance.aoi(string.tilt_deg, string.azimuth_deg, sun.zenith_deg, sun.azimuth_deg)
    assert aoi == pytest.approx(88) and float(pvlib.iam.ashrae(aoi, b=b0)) == 0
    p0_dc = physics.string_dc_power(config, string, weather, beam_shade_factor=0)
    p1_dc = physics.string_dc_power(config, string, weather, beam_shade_factor=1)
    # Direct irradiation still heats before IAM: no universal P1 >= P0 claim.
    assert 0 < p1_dc < p0_dc
    p0 = physics.inverter_power(config, weather, beam_shade_factor=0)["i"]
    p1 = physics.inverter_power(config, weather, beam_shade_factor=1)["i"]
    assert p0 == pytest.approx(p0_dc * config.inverters[0].efficiency)
    assert p1 == pytest.approx(p1_dc * config.inverters[0].efficiency)
    with pytest.raises(ValueError, match="p1_w must exceed p0_w"):
        compute_beam_shade_factor((p0 + p1) / 2, p0, p1)
    table = BeamShadeTable()
    before = table.to_dict()
    ghi = physics.clear_sky_ghi(config, AT)
    decision = evaluate_shade_step(
        config, config.inverters[0], (), AT, (), table,
        {"power_w": (p0 + p1) / 2, "power_time": AT, "ghi_w_m2": ghi,
         "ghi_time": AT, "curtailed_or_invalid": False},
        # Only the reference-provider seam is supplied; powers above are real.
        reference_powers_fn=lambda *_: (p0, p1),
    )
    assert decision["reasons"] == ["low_beam"]
    assert not decision["accepted"] and decision["factor"] is None
    assert table.to_dict() == before


@pytest.mark.parametrize("value", (math.nan, math.inf, -math.inf))
def test_nonfinite_physics_guard_still_rejects_instead_of_clipping(value):
    with pytest.raises(physics.PhysicsUnavailable, match="nonfinite_iam"):
        physics._finite_physics(value, "iam")


def test_real_ashrae_nan_remains_unavailable_not_zero():
    iam = float(pvlib.iam.ashrae(math.nan, b=.05))
    assert math.isnan(iam)
    with pytest.raises(physics.PhysicsUnavailable, match="nonfinite_iam"):
        physics._finite_physics(iam, "iam")
