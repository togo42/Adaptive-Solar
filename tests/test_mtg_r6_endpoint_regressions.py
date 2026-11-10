"""R6: homogeneous contributing endpoint cells, without inventing gap support."""
from copy import deepcopy
from datetime import UTC, datetime, timedelta
from pathlib import Path
from types import SimpleNamespace
from unittest.mock import AsyncMock

from freezegun import freeze_time
import pytest
from pytest_homeassistant_custom_component.common import MockConfigEntry

from custom_components.adaptive_solar import coordinator as coordinator_module
from custom_components.adaptive_solar.coordinator import AdaptiveSolarCoordinator, join_training
from custom_components.adaptive_solar.core.engine import WEATHER_MAX_AGE, shade_reference_powers
from custom_components.adaptive_solar.core.learning import ResidualLearner
from custom_components.adaptive_solar.core.models import (
    InverterConfig, Observation, SiteConfig, StringConfig, WeatherForecast, WeatherPoint,
)
from custom_components.adaptive_solar.core.physics import clear_sky_ghi, solar_position
from custom_components.adaptive_solar.core.shade_learning import evaluate_shade_step
from custom_components.adaptive_solar.core.shading import BeamShadeTable, feature_solar_angles
from tests.test_learning import EPOCH, synthetic_days
from tests.test_measurement_lineage import counter_series


def endpoint_inputs(factors=(.5, .45, .55), *, seconds=(1200, 1200, 1200), regime="nwp", rows=None):
    """Original short cells plus whole, genuinely tracked five-minute deltas."""
    archive, measurements = [], []
    rows = synthetic_days(count=1)[:1] if rows is None else rows
    for row in rows:
        elapsed = 0
        for duration, factor in zip(seconds, factors, strict=True):
            start = row.start + timedelta(seconds=elapsed)
            elapsed += duration
            features = {**row.features, "beam_shade_factor": factor, "output_cap_w": 5000.,
                        "ghi_regime": float(regime == "ghi"), "ghi_nowcast_gain": 1.1 if regime == "ghi" else 1.,
                        "ghi_observation_age_seconds": 1. if regime == "ghi" else 0.}
            archive.append({"inverter_id": row.inverter_id, "issued_at": row.issued_at.isoformat(),
                            "start": start.isoformat(), "end": (row.start + timedelta(seconds=elapsed)).isoformat(),
                            "baseline_w": row.baseline_w, "features": features})
        measurements.extend({**part, "inverter_id": row.inverter_id,
                             "energy_kwh": row.actual_w * 300 / 3600000}
                            for part in counter_series(row.start, [300] * 12))
    return archive, measurements


def diagnostic_table(archive):
    table = BeamShadeTable()
    angles = feature_solar_angles(archive[0]["features"])
    for days, minutes in ((2, 30), (2, 15), (2, 0), (1, 15), (1, 0)):
        stamp = EPOCH - timedelta(days=days, minutes=minutes)
        table.record("wr", *angles, stamp, .5, as_of=stamp)
    return table


def test_runtime_imports_this_worktree_not_the_installed_package():
    root = Path(__file__).resolve().parents[1]
    assert Path(coordinator_module.__file__).resolve() == root / "custom_components/adaptive_solar/coordinator.py"


@pytest.mark.parametrize("regime", ["nwp", "ghi"])
@pytest.mark.parametrize("with_table", [False, True])
@pytest.mark.parametrize("factors,seconds", [
    ((.5, .4, .6), (1200, 1200, 1200)),
    ((.5, .6, .4), (300, 1560, 1740)),
    ((.5, .4, .6, .5), (900, 900, 900, 900)),
    ((.5, .6, .4, .5), (300, 600, 1200, 1500)),
])
def test_endpoint_rejects_full_constituent_span_not_only_first_cell(regime, with_table, factors, seconds):
    archive, measurements = endpoint_inputs(factors, seconds=seconds, regime=regime)
    before = deepcopy((archive, measurements))
    table = diagnostic_table(archive) if with_table else None
    assert join_training(archive, measurements, as_of=EPOCH + timedelta(days=1), shading=table) == []
    assert (archive, measurements) == before


@pytest.mark.parametrize("regime", ["nwp", "ghi"])
@pytest.mark.parametrize("factors,accepted", [
    ((.5, .45, .55), True), ((.4, .5, .45), True), ((0., .05, .1), True),
    ((.5, .55, .6000000005), True), ((.5, .55, .600000002), False),
    ((1., 1., 1.), True), ((1., .9999995, 1.), True),
    ((1., .99, 1.), False), ((.99, 1., .99), False),
])
def test_endpoint_keeps_inclusive_tolerance_and_neutral_category(regime, factors, accepted):
    archive, measurements = endpoint_inputs(factors, seconds=(300, 1560, 1740), regime=regime)
    samples = join_training(archive, measurements, as_of=EPOCH + timedelta(days=1), output_caps={"wr": 5000})
    assert len(samples) == int(accepted)
    if samples:
        sample = samples[0]
        assert sample.features["measurement_endpoint_window"] == 1
        assert sample.features["beam_shade_factor"] == pytest.approx(sum(f * s for f, s in zip(factors, (300, 1560, 1740))) / 3600)
        assert sample.actual_w * 3600 / 3600000 == pytest.approx(sum(p["energy_kwh"] for p in measurements))
        assert sample.measurement_support == tuple((datetime.fromisoformat(p["start"]), datetime.fromisoformat(p["end"]))
                                                   for p in measurements)


@pytest.mark.parametrize("factor", [True, float("nan"), float("inf"), -.01, 1.01])
def test_contributing_invalid_factor_still_rejects_endpoint(factor):
    archive, measurements = endpoint_inputs((.5, factor, .5))
    assert join_training(archive, measurements, as_of=EPOCH + timedelta(days=1)) == []


def gap_inputs(regime="nwp"):
    archive, measurements = endpoint_inputs((.5, .5, .5, .5), seconds=(1200, 1, 1200, 1200), regime=regime)
    # A native one-second timestamp gap is missing energy/time, not a new phase.
    for part in measurements[4:]:
        for key in ("start", "end", "observed_at"):
            part[key] = (datetime.fromisoformat(part[key]) + timedelta(seconds=1)).isoformat()
    return archive, measurements


@pytest.mark.parametrize("regime", ["nwp", "ghi"])
@pytest.mark.parametrize("change", ["shade", "invalid_factor", "partial", "regime", "feature_schema", "baseline", "issue"])
def test_cell_entirely_inside_gap_is_ignored_before_feature_and_phase_checks(regime, change):
    archive, measurements = gap_inputs(regime)
    expected = join_training(archive, measurements, as_of=EPOCH + timedelta(days=1))
    assert len(expected) == 1
    gap = archive[1]
    if change == "shade":
        gap["features"]["beam_shade_factor"] = .9
    elif change == "invalid_factor":
        gap["features"]["beam_shade_factor"] = True
    elif change == "partial":
        gap["features"]["source_partial_at_issue"] = 1
    elif change == "regime":
        gap["features"]["ghi_regime"] = 1 - gap["features"]["ghi_regime"]
    elif change == "feature_schema":
        gap["features"]["unused_extra_feature"] = "not a numerical feature"
    elif change == "baseline":
        gap["baseline_w"] = float("nan")
    else:
        gap["issued_at"] = gap["end"]
    before = deepcopy(measurements)
    samples = join_training(archive, measurements, as_of=EPOCH + timedelta(days=1))
    assert samples == expected
    sample = samples[0]
    assert sample.features["measurement_gap_seconds"] == 1
    assert sample.features["measurement_coverage_fraction"] == pytest.approx(3600 / 3601)
    assert sum((b - a).total_seconds() for a, b in sample.measurement_support) == 3600
    assert measurements == before


def test_gap_only_shade_cell_does_not_block_explicit_current_table_view():
    archive, measurements = gap_inputs()
    archive[1]["features"]["beam_shade_factor"] = .9
    assert len(join_training(archive, measurements, as_of=EPOCH + timedelta(days=1),
                             shading=diagnostic_table(archive))) == 1


@pytest.mark.parametrize("edge", ["left", "right"])
def test_any_positive_gap_cell_overlap_still_requires_valid_original_support(edge):
    archive, measurements = gap_inputs()
    gap = archive[1]
    gap["features"]["beam_shade_factor"] = .9
    key, shift = ("start", -1) if edge == "left" else ("end", 1)
    gap[key] = (datetime.fromisoformat(gap[key]) + timedelta(microseconds=shift)).isoformat()
    assert join_training(archive, measurements, as_of=EPOCH + timedelta(days=1)) == []


@pytest.mark.parametrize("regime", ["nwp", "ghi"])
@pytest.mark.parametrize("change", ["late_issue", "different_issue", "partial", "regime", "late_label", "lineage", "gap"])
def test_contributing_cells_keep_original_chronology_regime_and_continuity_guards(regime, change):
    archive, measurements = endpoint_inputs(regime=regime)
    if change == "late_issue":
        for row in archive:
            row["issued_at"] = (datetime.fromisoformat(archive[0]["start"]) + timedelta(seconds=1)).isoformat()
    elif change == "different_issue":
        archive[1]["issued_at"] = (EPOCH + timedelta(hours=1)).isoformat()
    elif change == "partial":
        archive[1]["features"]["source_partial_at_issue"] = 1
    elif change == "regime":
        archive[1]["features"]["ghi_regime"] = 1 - archive[1]["features"]["ghi_regime"]
    elif change == "late_label":
        measurements[-1]["observed_at"] = (EPOCH + timedelta(days=1, seconds=1)).isoformat()
    elif change == "lineage":
        measurements[6]["continuity_id"] = "different-phase"
    else:
        for part in measurements[4:]:
            for key in ("start", "end", "observed_at"):
                part[key] = (datetime.fromisoformat(part[key]) + timedelta(seconds=2)).isoformat()
    assert join_training(archive, measurements, as_of=EPOCH + timedelta(days=1)) == []


@pytest.mark.parametrize("regime", ["nwp", "ghi"])
def test_endpoint_label_is_available_at_exact_original_receipt_not_before(regime):
    archive, measurements = endpoint_inputs(regime=regime)
    receipt = datetime.fromisoformat(measurements[-1]["end"]) + timedelta(minutes=5)
    measurements[-1]["observed_at"] = receipt.isoformat()
    assert join_training(archive, measurements, as_of=receipt - timedelta(microseconds=1)) == []
    assert len(join_training(archive, measurements, as_of=receipt)) == 1


@pytest.mark.parametrize("output_type", ["ac", "dc"])
@pytest.mark.parametrize("regime", ["nwp", "ghi"])
@pytest.mark.parametrize("mixed", [False, True])
async def test_native_coordinator_fits_only_homogeneous_endpoint_labels(hass, tmp_path, output_type, regime, mixed):
    now = EPOCH + timedelta(days=50)
    factors = (.5, .4, .6) if mixed else (.5, .45, .55)
    archive, measurements = endpoint_inputs(factors, regime=regime, rows=synthetic_days())
    samples = join_training(archive, measurements, as_of=now, output_caps={"wr": 5000})
    expected = ResidualLearner(timezone_name="UTC", output_caps={"wr": 5000}).fit(samples, now)
    site = SiteConfig(52, 13, "UTC", (StringConfig("s", "wr", 5, 30, 180),),
                      (InverterConfig("wr", max_output_kw=5, output_type=output_type,
                                      power_entity_id="sensor.power", energy_entity_id="sensor.energy"),))
    entry = MockConfigEntry(domain="adaptive_solar", data={"site": site.to_dict()}, options={"archive_export": True})
    entry.add_to_hass(hass)
    hass.config.config_dir = str(tmp_path)
    weather = (WeatherForecast("best_match", now - timedelta(hours=1), (
        WeatherPoint(now, now + timedelta(hours=1), 0, 0, 0, 20, 2, 10),)),)
    client = SimpleNamespace(async_forecasts=AsyncMock(return_value=weather), errors={}, receipt_ids={}, diagnostics={})
    coordinator = AdaptiveSolarCoordinator(hass, entry, site, client)
    coordinator.archive, coordinator.intervals = archive, measurements
    try:
        with freeze_time(now, real_asyncio=True):
            await coordinator._async_update_data()
        assert coordinator.resource_diagnostics["fit_count"] == 1
        assert coordinator.resource_diagnostics["fit_error"] is None
        assert len(coordinator._export_fit_samples) == (0 if mixed else 600)
        assert len(samples) == (0 if mixed else 600)
        assert coordinator.learner_status["wr"]["state"] == ("insufficient_history" if mixed else "active")
        assert coordinator._learner.status == expected.status
        assert all(row["features"]["measurement_endpoint_window"] == 1 for row in coordinator._export_fit_samples)
        assert coordinator.archive == archive and coordinator.intervals == measurements
    finally:
        await coordinator.async_close()


def shade_inputs(receipt):
    now = datetime(2026, 6, 21, 10, 5, tzinfo=UTC)
    at = now - timedelta(minutes=1)
    site = SiteConfig(52, 13, "Europe/Berlin", (StringConfig("s", "i", 5, 30, 180),), (InverterConfig("i", 5),))
    weather = (WeatherForecast("best_match", receipt, (
        WeatherPoint(now - timedelta(minutes=5), now + timedelta(minutes=55), 800, 800, 120, 20, 2, 10),)),)
    ghi = Observation(at, "i", ghi_w_m2=clear_sky_ghi(site, at) * .9)
    return site, now, at, weather, ghi


def test_as001_later_weather_keeps_actual_shade_learning_availability():
    site, now, at, weather, ghi = shade_inputs(datetime(2026, 6, 21, 10, 5, tzinfo=UTC))
    p0, p1 = shade_reference_powers(site, weather, now, "i", at, (ghi,))
    table = BeamShadeTable()
    decision = evaluate_shade_step(site, site.inverters[0], weather, now,
                                  (Observation(at, "i", power_w=p0 + .5 * (p1 - p0)), ghi), table)
    assert decision["accepted"] and decision["factor"] == pytest.approx(.5)
    sun = solar_position(site, at)
    assert table.bin_samples("i", sun.azimuth_deg, sun.elevation_deg, as_of=now - timedelta(microseconds=1)) == ()
    assert table.bin_samples("i", sun.azimuth_deg, sun.elevation_deg, as_of=now) == pytest.approx((.5,))


def test_as001_probe_cutoff_would_change_the_actual_weather_age_gate():
    now = datetime(2026, 6, 21, 10, 5, tzinfo=UTC)
    site, now, at, weather, ghi = shade_inputs(now - WEATHER_MAX_AGE - timedelta(seconds=1))
    assert shade_reference_powers(site, weather, now, "i", at, (ghi,)) is None
    assert shade_reference_powers(site, weather, at, "i", at, (ghi,)) is not None
