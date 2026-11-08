"""Frozen formula, completed satellite support and unchanged shade gate policy."""
from copy import deepcopy
from datetime import UTC, datetime, timedelta
import json
import math

import pytest

from custom_components.adaptive_solar.core.models import InverterConfig, Observation, SiteConfig, StringConfig
from custom_components.adaptive_solar.core.mtg_shade import (
    MAX_CELLS, MAX_HANDOFF_BYTES, MTG_AMPLITUDE, MTG_DECAY, MTG_ELEVATION_MAX,
    MTG_ELEVATION_MIN, MTG_FIT_END, MTG_MODEL, MTG_SOURCE, corrected_ghi,
    parse_mtg_handoff, read_mtg_handoff,
)
from custom_components.adaptive_solar.core.physics import SolarPosition
from custom_components.adaptive_solar.core.shade_learning import evaluate_mtg_shade_step
from custom_components.adaptive_solar.core.shading import BeamShadeTable

NOW = datetime(2026, 11, 8, 10, 20, tzinfo=UTC)
SITE = SiteConfig(52, 13, "Europe/Berlin", (StringConfig("s", "dc", 5, 30, 180),),
                  (InverterConfig("dc", output_type="dc", max_output_kw=5),))


def handoff(now=NOW):
    end = now.replace(minute=(now.minute // 10) * 10, second=0, microsecond=0)
    return {"source_id": MTG_SOURCE, "status": "ok", "received_at": now.isoformat(),
            "site": {"latitude": SITE.latitude, "longitude": SITE.longitude},
            "intervals": [{"start": (end - timedelta(minutes=10)).isoformat(), "end": end.isoformat(),
                           "available_at": now.isoformat(), "ghi": 500, "direct": 400, "dhi": 100,
                           "dni": 800, "unit": "W/m²"}]}


@pytest.mark.parametrize("elevation", [MTG_ELEVATION_MIN, 10, 20, MTG_ELEVATION_MAX])
@pytest.mark.parametrize("raw", [0, 5, 5.001, 100, 800])
def test_frozen_formula_and_support_unchanged(elevation, raw):
    cell = parse_mtg_handoff(handoff(), SITE, NOW).latest(NOW, NOW)
    result, status = corrected_ghi(raw, elevation, cell)
    feature = 0 if raw <= 5 or elevation <= 2 else raw * .8 * math.exp(-.104 * elevation)
    assert result == min(3 * raw, raw + 4 * feature)
    assert status == "corrected"
    assert (MTG_AMPLITUDE, MTG_DECAY, MTG_FIT_END, MTG_MODEL) == (
        4, .104, "2026-10-10", "only::dwd_sis_europe_africa_v4.gated")


@pytest.mark.parametrize("elevation", [MTG_ELEVATION_MIN - 1e-9, MTG_ELEVATION_MAX + 1e-9])
def test_frozen_support_does_not_extrapolate(elevation):
    cell = parse_mtg_handoff(handoff(), SITE, NOW).latest(NOW, NOW)
    assert corrected_ghi(800, elevation, cell) == (800, "outside_elevation_support")


@pytest.mark.parametrize("change", [
    {"source_id": "best_match"}, {"received_at": (NOW + timedelta(seconds=1)).isoformat()},
    {"site": {"latitude": 53, "longitude": 13}}, {"intervals": [handoff()["intervals"][0]] * (MAX_CELLS + 1)},
])
def test_invalid_handoff_rejected(change):
    with pytest.raises(ValueError):
        parse_mtg_handoff({**handoff(), **change}, SITE, NOW)


@pytest.mark.parametrize("change", [
    {"unit": "kW/m²"}, {"ghi": True}, {"ghi": float("nan")}, {"ghi": -1},
    {"available_at": (NOW - timedelta(seconds=1)).isoformat()},
    {"end": (NOW + timedelta(minutes=10)).isoformat()},
    {"start": (NOW - timedelta(hours=1)).isoformat()},
])
def test_invalid_native_cell_rejected(change):
    payload = handoff()
    payload["intervals"][0].update(change)
    with pytest.raises(ValueError):
        parse_mtg_handoff(payload, SITE, NOW)


@pytest.mark.parametrize(("ghi", "dhi", "direct"), [
    (100, 100, 900), (100, 110, 10), (100, 0, 102.001), (100, 0, 97.999),
    (1000, 200, 820.001), (1000, 200, 779.999), (0, 0, 2.001),
])
def test_contradictory_horizontal_components_reject_response(ghi, dhi, direct):
    payload = handoff()
    payload["intervals"][0].update(ghi=ghi, dhi=dhi, direct=direct)
    with pytest.raises(ValueError, match="horizontal irradiance partition"):
        parse_mtg_handoff(payload, SITE, NOW)


@pytest.mark.parametrize(("ghi", "dhi", "direct"), [
    (0, 0, 0), (0, 0, 2), (100, 0, 102), (100, 0, 98),
    (1000, 200, 820), (1000, 200, 780), (500, 100, 400),
])
def test_horizontal_partition_allows_zero_night_and_fixed_small_rounding_tolerance(ghi, dhi, direct):
    payload = handoff()
    payload["intervals"][0].update(ghi=ghi, dhi=dhi, direct=direct)
    snapshot = parse_mtg_handoff(payload, SITE, NOW)
    assert snapshot.status == "ok"
    assert snapshot.latest(NOW, NOW).ghi == ghi


def test_invalid_nearest_partition_does_not_rescue_older_valid_cell_or_response(tmp_path):
    path = tmp_path / "latest.json"
    payload = handoff()
    path.write_text(json.dumps(payload))
    assert read_mtg_handoff(str(path), SITE, NOW).latest(NOW, NOW)
    older = {**payload["intervals"][0], "start": (NOW - timedelta(minutes=20)).isoformat(),
             "end": (NOW - timedelta(minutes=10)).isoformat()}
    payload["intervals"][0].update(ghi=100, dhi=100, direct=900)
    payload["intervals"].insert(0, older)
    path.write_text(json.dumps(payload))
    rejected = read_mtg_handoff(str(path), SITE, NOW)
    assert rejected.status == "handoff_unavailable_or_invalid"
    assert rejected.latest(NOW, NOW) is None
    assert not rejected.cells


def test_latest_failed_attempt_never_rescues_success_even_with_retained_cells():
    valid = handoff()
    failed = {**valid, "status": "http_error", "intervals": valid["intervals"]}
    assert parse_mtg_handoff(failed, SITE, NOW).latest(NOW, NOW) is None
    assert parse_mtg_handoff({**valid, "http_status": 503}, SITE, NOW).latest(NOW, NOW) is None


def test_missing_tail_uses_last_complete_cell_from_same_successful_response():
    valid = handoff()
    incomplete = deepcopy(valid)
    old = deepcopy(incomplete["intervals"][0])
    old.update(start=(NOW - timedelta(minutes=20)).isoformat(), end=(NOW - timedelta(minutes=10)).isoformat())
    incomplete["intervals"].append(old)
    incomplete["intervals"][0]["direct"] = None
    snapshot = parse_mtg_handoff(incomplete, SITE, NOW)
    assert snapshot.status == "ok"
    assert snapshot.latest(NOW, NOW).end == NOW - timedelta(minutes=10)
    assert snapshot.latest_complete_end == NOW - timedelta(minutes=10)
    assert snapshot.latest_interval_end == NOW
    assert snapshot.missing_tail_cells == snapshot.missing_cells == 1


def test_expected_provider_tail_lag_pattern_keeps_receipt_and_support_distinct():
    # Synthetic site/values, timing pattern from a read-only real-collector
    # response: one expected all-null trailing native cell, HTTP 200/status ok.
    receipt = NOW + timedelta(minutes=3, seconds=24, microseconds=711928)
    payload = handoff(receipt)
    valid = payload["intervals"][0]
    valid.update(start=(NOW - timedelta(minutes=20)).isoformat(), end=(NOW - timedelta(minutes=10)).isoformat())
    end = valid["end"]
    tail = {**valid, "start": end, "end": NOW.isoformat(),
            "ghi": None, "dhi": None, "direct": None, "dni": None}
    payload.update(http_status=200, error=None, latest_complete_end=end, intervals=[valid, tail])
    snapshot = parse_mtg_handoff(payload, SITE, receipt)
    cell = snapshot.latest(receipt, receipt)
    assert cell.end == NOW - timedelta(minutes=10)
    assert cell.received_at == receipt
    assert snapshot.missing_tail_cells == 1
    assert snapshot.latest_interval_end == NOW
    payload["latest_complete_end"] = NOW.isoformat()
    with pytest.raises(ValueError, match="metadata mismatch"):
        parse_mtg_handoff(payload, SITE, receipt)


def test_all_missing_newest_response_cannot_reuse_previous_response():
    valid = parse_mtg_handoff(handoff(), SITE, NOW)
    assert valid.latest(NOW, NOW)
    payload = handoff()
    for key in ("ghi", "dhi", "direct", "dni"):
        payload["intervals"][0][key] = None
    newer = parse_mtg_handoff(payload, SITE, NOW)
    assert newer.status == "no_complete_native_cells"
    assert newer.latest(NOW, NOW) is None
    assert not newer.cells


def test_complete_cell_and_receipt_clocks_are_independently_bounded():
    payload = handoff()
    snapshot = parse_mtg_handoff(payload, SITE, NOW)
    assert snapshot.latest(NOW + timedelta(minutes=30), NOW + timedelta(minutes=30))
    assert snapshot.latest(NOW + timedelta(minutes=30, seconds=1), NOW) is None
    assert snapshot.latest(NOW, NOW - timedelta(seconds=1)) is None
    old = handoff(NOW - timedelta(minutes=40))
    old["received_at"] = NOW.isoformat()
    old["intervals"][0]["available_at"] = NOW.isoformat()
    assert parse_mtg_handoff(old, SITE, NOW).latest(NOW, NOW) is None


@pytest.mark.parametrize("now", [datetime(2026, 3, 29, 1, 20, tzinfo=UTC), datetime(2026, 10, 25, 1, 20, tzinfo=UTC)])
def test_native_completed_duration_and_freshness_across_dst(now):
    snapshot = parse_mtg_handoff(handoff(now), SITE, now)
    cell = snapshot.latest(now, now)
    assert cell.end - cell.start == timedelta(minutes=10)
    assert cell.received_at == now


def test_capture_wrapper_accepts_only_explicit_last_performed_attempt():
    attempt = handoff()
    attempt.pop("site")
    payload = {"schema": "irradiance-live-capture-v1", "satellite_poll_status": "performed",
               "config": {"site": {"latitude": SITE.latitude, "longitude": SITE.longitude}}, "satellite": [attempt]}
    assert parse_mtg_handoff(payload, SITE, NOW).latest(NOW, NOW)
    payload["satellite_poll_status"] = "not_due"
    assert parse_mtg_handoff(payload, SITE, NOW).latest(NOW, NOW) is None


def test_reader_is_bounded_read_only_and_rejects_nonregular_files(tmp_path):
    path = tmp_path / "latest.json"
    raw = json.dumps(handoff()).encode()
    path.write_bytes(raw)
    assert read_mtg_handoff(str(path), SITE, NOW).status == "ok"
    assert path.read_bytes() == raw
    path.write_bytes(b"x" * (MAX_HANDOFF_BYTES + 1))
    assert read_mtg_handoff(str(path), SITE, NOW).status == "handoff_unavailable_or_invalid"
    path.write_text('{"source_id":"x","source_id":"y"}')
    assert read_mtg_handoff(str(path), SITE, NOW).status == "handoff_unavailable_or_invalid"
    link = tmp_path / "link.json"
    link.symlink_to(path)
    assert read_mtg_handoff(str(link), SITE, NOW).status == "handoff_unavailable_or_invalid"
    assert read_mtg_handoff(str(tmp_path), SITE, NOW).status == "handoff_unavailable_or_invalid"


def mtg_step(table, *, raw=500, now=NOW, invalid=False, snapshot=None):
    observations = (Observation(now, "dc", ghi_w_m2=raw), Observation(now, "other", ghi_w_m2=raw))
    seen = []
    def reference(*args):
        seen.extend(o.ghi_w_m2 for o in args[-1] if o.ghi_w_m2 is not None)
        return 100, 2100
    result = evaluate_mtg_shade_step(
        SITE, SITE.inverters[0], (), now, observations, table,
        {"power_w": 1100, "power_time": now, "ghi_w_m2": raw, "ghi_time": now, "curtailed_or_invalid": invalid},
        snapshot or parse_mtg_handoff(handoff(now), SITE, now),
        solar_position_fn=lambda *_: SolarPosition(20, 182, 70),
        clear_sky_ghi_fn=lambda *_: 1000, reference_powers_fn=reference)
    return result, seen, observations


def test_corrected_ghi_drives_both_clearness_gate_and_reference_without_raw_conflict():
    table = BeamShadeTable()
    result, seen, original = mtg_step(table)
    corrected = 500 + 4 * 500 * .8 * math.exp(-.104 * 20)
    assert seen == [corrected]
    assert result["decision"]["accepted"]
    assert result["decision"]["reference"]["clearness_index"] == corrected / 1000
    assert result["decision"]["input"]["ghi_w_m2"] == corrected
    assert [o.ghi_w_m2 for o in original] == [500, 500]
    assert result["decision"]["factor"] == .5


def test_mtg_gate_retains_dedup_release_retention_and_curtailment():
    table = BeamShadeTable()
    for day, minute in ((0, 0), (0, 15), (0, 30), (1, 0), (1, 15)):
        now = NOW + timedelta(days=day, minutes=minute)
        result, _, _ = mtg_step(table, now=now)
        assert result["decision"]["accepted"]
    assert result["decision"]["status"]["released"]
    before = table.to_dict()
    assert not mtg_step(table, now=now)[0]["decision"]["accepted"]
    assert not mtg_step(table, now=now + timedelta(minutes=15), invalid=True)[0]["decision"]["accepted"]
    assert table.to_dict() == before
    assert not table.status_for("dc", 182, 20, as_of=now + timedelta(days=46))["released"]


def test_failed_satellite_does_not_train_mtg_using_raw_fallback():
    payload = handoff()
    payload["status"] = "http_error"
    table = BeamShadeTable()
    result, seen, _ = mtg_step(table, snapshot=parse_mtg_handoff(payload, SITE, NOW))
    assert result["decision"]["accepted"] is False
    assert result["irradiance"]["corrected_ghi_w_m2"] is None
    assert not seen
    assert table.to_dict()["inverters"] == {}


def test_missing_tail_diagnostics_are_separate_from_usable_corrected_learning_input():
    payload = handoff()
    tail = payload["intervals"][0]
    complete = {**tail, "start": (NOW - timedelta(minutes=20)).isoformat(),
                "end": (NOW - timedelta(minutes=10)).isoformat()}
    tail.update(ghi=None, dhi=None, direct=None, dni=None)
    payload["intervals"].insert(0, complete)
    snapshot = parse_mtg_handoff(payload, SITE, NOW)
    result, _, _ = mtg_step(BeamShadeTable(), snapshot=snapshot)
    assert result["decision"]["accepted"]
    assert result["irradiance"]["status"] == "corrected"
    assert result["irradiance"]["satellite_status"] == "ok"
    assert result["irradiance"]["satellite_missing_tail_cells"] == 1
    assert result["irradiance"]["satellite_latest_complete_end"] == NOW - timedelta(minutes=10)
    assert result["irradiance"]["satellite_latest_interval_end"] == NOW
    assert result["irradiance"]["satellite_lag_seconds"] == 600
