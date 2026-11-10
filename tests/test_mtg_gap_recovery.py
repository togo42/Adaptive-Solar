"""Short native input outages pause MTG samples, not profiles or whole days.

These are point-pair recovery tests, not a relaxation of energy/ML coverage.
Only physics/provider seams are mocked; source and control reports use HA's bus.
"""
from dataclasses import replace
from datetime import timedelta

from freezegun import freeze_time
import pytest

from custom_components.adaptive_solar.coordinator import AdaptiveSolarCoordinator
from custom_components.adaptive_solar.core.replay import hydrate_forecast
from custom_components.adaptive_solar.core.shading import feature_solar_angles
from tests.test_mtg_shade import NOW
from tests.test_mtg_shade_coordinator import instance, physics_seams, put_handoff, refs, sources


VALID = "binary_sensor.mtg_measurement_valid"
CURTAILED = "binary_sensor.mtg_curtailed"
ENERGY = "sensor.output_energy"
OUTPUT = "sensor.output_power"
GHI = "sensor.ghi"


@pytest.fixture
async def gap_coordinator(hass, tmp_path, fault):
    """Reuse the existing DC/output fixture, adding only the tested control."""
    hass.config.config_dir = str(tmp_path)
    template, entry = instance(hass, export=True)
    stage = template.site.inverters[0]
    if fault == "measurement_validity":
        stage = replace(stage, measurement_valid_entity_id=VALID)
    elif fault == "curtailment":
        stage = replace(stage, curtailed_entity_id=CURTAILED)
    site, client = replace(template.site, inverters=(stage,)), template.client
    await template.async_close()
    hass.config_entries.async_update_entry(entry, data={**entry.data, "site": site.to_dict()})
    coordinator = AdaptiveSolarCoordinator(hass, entry, site, client)
    try:
        yield coordinator
    finally:
        await coordinator.async_close()


def _clear_controls(hass, fault):
    if fault == "measurement_validity":
        hass.states.async_set(VALID, "on")
    elif fault == "curtailment":
        hass.states.async_set(CURTAILED, "off")


def _energy(hass, value):
    hass.states.async_set(ENERGY, str(value), {"unit_of_measurement": "kWh"})


async def _refresh(coordinator, *, setup=False):
    result = await coordinator._async_update_data()
    if setup:
        coordinator.async_commit_setup()
    events = (await coordinator.export.page(limit=500))["page"]["events"]
    issued = [event for event in events if event["kind"] == "forecast_issued"]
    assert issued, "The native coordinator must export its actual MTG decision"
    payload = hydrate_forecast(issued[-1], events)["payload"]
    return result, payload["mtg_shade"], events


async def _seed_released_profile(coordinator):
    """Seed through BeamShadeTable's public API, as in the existing MTG tests."""
    weather = await coordinator.client.async_forecasts(NOW)
    angles = {(182, 20)}  # Existing deterministic recording seam.
    angles.update(angle for point in coordinator.engine.forecast(weather, NOW).points
                  if (angle := feature_solar_angles(point.features)) is not None and angle[1] > 0)
    for angle in angles:
        for days, minutes in ((2, 30), (2, 15), (2, 0), (1, 15), (1, 0)):
            at = NOW - timedelta(days=days, minutes=minutes)
            coordinator._mtg_shading.record("dc", *angle, at, .2, as_of=at)


def _decision(evidence):
    assert evidence["active_phase"] == "output_mtg"
    assert evidence["raw_ghi_fallback_used_for_mtg"] is False
    return evidence["arms"]["output_mtg"]["decision"]


def _references_or_missing(*args):
    # The existing deterministic seam assumes present GHI. Model the real
    # reference function's missing-input result rather than raising StopIteration.
    return refs(*args) if any(obs.ghi_w_m2 is not None for obs in args[-1]) else None


@pytest.mark.parametrize("gap_seconds", [60, 120])
@pytest.mark.parametrize("fault", ["power", "ghi", "measurement_validity", "curtailment"])
async def test_native_mtg_recovers_fresh_pairs_without_hour_wait_or_profile_loss(
    hass, gap_coordinator, fault, gap_seconds,
):
    coordinator = gap_coordinator
    # Cross a quarter while blocked: a duplicate-quarter rejection cannot hide
    # a missed recovery, and recovery does not have to wait for another quarter.
    outage = NOW + timedelta(minutes=9, seconds=45)
    recovery = outage + timedelta(seconds=gap_seconds)
    p1, p2, p3 = physics_seams()
    with freeze_time(NOW - timedelta(seconds=1), real_asyncio=True) as clock, p1, p2, p3 as reference:
        reference.side_effect = _references_or_missing
        _clear_controls(hass, fault)
        coordinator.async_start_tracking()
        clock.move_to(NOW)
        await _seed_released_profile(coordinator)
        put_handoff(hass)
        sources(hass)
        _energy(hass, 10)
        await hass.async_block_till_done()
        _, initial, _ = await _refresh(coordinator, setup=True)
        assert _decision(initial)["accepted"]
        profile = initial["arms"]["output_mtg"]["table"]

        clock.move_to(outage - timedelta(seconds=1))
        sources(hass)
        await hass.async_block_till_done()
        clock.move_to(outage)
        if fault == "power":
            hass.states.async_set(OUTPUT, "unavailable", {"unit_of_measurement": "W"})
        elif fault == "ghi":
            hass.states.async_set(GHI, "unavailable", {"unit_of_measurement": "W/m²"})
        elif fault == "measurement_validity":
            hass.states.async_set(VALID, "off")
        else:
            hass.states.async_set(CURTAILED, "on")
        await hass.async_block_till_done()

        clock.move_to(outage + timedelta(seconds=30))
        # Fresh power received in an invalid control phase must not later be
        # rehabilitated by on/off recovery, despite remaining within age limits.
        if fault in ("measurement_validity", "curtailment"):
            sources(hass)
            await hass.async_block_till_done()
        result, blocked, events = await _refresh(coordinator)
        rejected = _decision(blocked)
        assert not rejected["accepted"]
        expected = "stale_or_unpaired" if fault in ("power", "ghi") else "curtailed_or_invalid"
        assert expected in rejected["reasons"]
        assert blocked["arms"]["output_mtg"]["table"] == profile
        shaded = [point for point in result.points if point.features["beam_shade_factor"] == .2]
        assert shaded and any(point.baseline_w > 0 for point in shaded)
        assert not [event for event in events if event["kind"] == "qualified_interval"]

        clock.move_to(recovery)
        _clear_controls(hass, fault)
        hass.states.async_set(GHI, "800", {"unit_of_measurement": "W/m²"})
        await hass.async_block_till_done()
        if fault in ("measurement_validity", "curtailment"):
            _, old_power, _ = await _refresh(coordinator)
            assert not _decision(old_power)["accepted"]
            assert "curtailed_or_invalid" in _decision(old_power)["reasons"]
            assert old_power["arms"]["output_mtg"]["table"] == profile
            # An original unchanged report at exactly the recovery boundary is
            # still too early. This uses native state_reported, not fake dates.
            hass.states.async_set(OUTPUT, "1000", {"unit_of_measurement": "W"})
            await hass.async_block_till_done()
            _, equal_power, _ = await _refresh(coordinator)
            assert not _decision(equal_power)["accepted"]
            assert "curtailed_or_invalid" in _decision(equal_power)["reasons"]
            assert equal_power["arms"]["output_mtg"]["table"] == profile

        clock.move_to(recovery + timedelta(seconds=1))
        sources(hass)
        await hass.async_block_till_done()
        _, recovered, events = await _refresh(coordinator)
        decision = _decision(recovered)
        assert decision["accepted"]
        assert not decision["reasons"]
        assert decision["input"]["power_time"] == (recovery + timedelta(seconds=1)).isoformat()
        assert decision["input"]["ghi_time"] == (recovery + timedelta(seconds=1)).isoformat()
        # No second energy report exists. Power/GHI recovery must not synthesize
        # an energy label, nor wait for one before admitting this point sample.
        assert coordinator.intervals == []
        assert not [event for event in events if event["kind"] == "qualified_interval"]


@pytest.mark.parametrize("gap_seconds", [60, 120])
@pytest.mark.parametrize("fault", ["counter_unavailable", "counter_reset", "measurement_validity", "curtailment"])
async def test_native_energy_recovery_keeps_original_deltas_not_the_masked_span(
    hass, gap_coordinator, fault, gap_seconds,
):
    coordinator = gap_coordinator
    outage = NOW + timedelta(seconds=20)
    recovery = outage + timedelta(seconds=gap_seconds)
    p1, p2, p3 = physics_seams()
    with freeze_time(NOW - timedelta(seconds=1), real_asyncio=True) as clock, p1, p2, p3:
        _clear_controls(hass, fault)
        coordinator.async_start_tracking()
        clock.move_to(NOW)
        sources(hass)
        put_handoff(hass)
        _energy(hass, 10)
        await hass.async_block_till_done()
        await _refresh(coordinator, setup=True)
        clock.move_to(NOW + timedelta(seconds=10))
        _energy(hass, 10.01)
        await hass.async_block_till_done()

        clock.move_to(outage)
        if fault == "counter_unavailable":
            _energy(hass, "unavailable")
        elif fault == "counter_reset":
            _energy(hass, 0)
        else:
            hass.states.async_set(VALID if fault == "measurement_validity" else CURTAILED,
                                  "off" if fault == "measurement_validity" else "on")
            await hass.async_block_till_done()
            _energy(hass, 10.2)
        await hass.async_block_till_done()
        _, _, events = await _refresh(coordinator)
        before = [event["payload"] for event in events if event["kind"] == "qualified_interval"]
        assert len(before) == 1
        assert before[0]["energy_kwh"] == pytest.approx(.01)

        clock.move_to(recovery)
        _clear_controls(hass, fault)
        await hass.async_block_till_done()
        # The first numeric post-invalid report anchors only. A reset itself
        # already anchored at zero: its subsequent genuine delta is valid, but
        # never spans back into the old counter generation.
        anchor = recovery + timedelta(seconds=1)
        clock.move_to(anchor)
        _energy(hass, .02 if fault == "counter_reset" else 10.5)
        await hass.async_block_till_done()
        _, _, events = await _refresh(coordinator)
        anchored = [event["payload"] for event in events if event["kind"] == "qualified_interval"]
        assert len(anchored) == (2 if fault == "counter_reset" else 1)

        clock.move_to(anchor + timedelta(seconds=60))
        _energy(hass, .03 if fault == "counter_reset" else 10.51)
        await hass.async_block_till_done()
        _, _, events = await _refresh(coordinator)
        accepted = [event["payload"] for event in events if event["kind"] == "qualified_interval"]
        assert accepted[:1] == before
        assert accepted[-1]["start"] == anchor.isoformat()
        assert accepted[-1]["end"] == (anchor + timedelta(seconds=60)).isoformat()
        assert accepted[-1]["energy_kwh"] == pytest.approx(.01)
        assert accepted[-1]["continuity_id"] != before[0]["continuity_id"]
        assert sum(row["energy_kwh"] for row in accepted) == pytest.approx(.04 if fault == "counter_reset" else .02)
        if fault == "counter_reset":
            assert accepted[1]["start"] == outage.isoformat()
            assert accepted[1]["end"] == anchor.isoformat()
            assert accepted[1]["energy_kwh"] == pytest.approx(.02)
        else:
            assert all(row["end"] <= outage.isoformat() or row["start"] >= anchor.isoformat()
                       for row in accepted)
        # The raw qualified export and packed in-memory history conserve the
        # same genuine energy; coalescing cannot recover excluded counter jumps.
        assert sum(row["energy_kwh"] for row in coordinator.intervals) == pytest.approx(
            sum(row["energy_kwh"] for row in accepted))
