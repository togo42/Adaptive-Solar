"""Synthetic mechanism tests, explicitly NOT satellite forecast skill evidence."""
from copy import deepcopy
from dataclasses import replace
from datetime import UTC, datetime, timedelta
import ast
import base64
import gzip
import hashlib
import json
from math import exp
from pathlib import Path
import shutil
import subprocess
import sys
from types import SimpleNamespace
import xml.etree.ElementTree as ET

import pytest

from custom_components.adaptive_solar.archive_export import json_value
from custom_components.adaptive_solar.core.archive import ArchiveJournal, ArchiveStore, canonical_bytes
from custom_components.adaptive_solar.core.evaluation import ActualRecord
from custom_components.adaptive_solar.core.engine import ForecastEngine
from custom_components.adaptive_solar.core.models import (
    ForecastPoint, ForecastResult, InverterConfig, Observation, SiteConfig, StringConfig, WeatherForecast, WeatherPoint,
)
from custom_components.adaptive_solar.core import satellite_nowcast as m
from scripts import compare_satellite_nowcast as cli

T = datetime(2026, 6, 21, 10, tzinfo=UTC)


@pytest.fixture
def site():
    return SiteConfig(52, 13, "Europe/Berlin", (StringConfig("s", "i", 5, 30, 180),),
                      (InverterConfig("i", 5),), irradiance_entity_id="sensor.ghi")


@pytest.fixture
def geometry(monkeypatch):
    monkeypatch.setattr(m, "clear_sky_ghi", lambda *_: 500)
    monkeypatch.setattr(m, "clear_sky_ghi_mean", lambda *_: 500)
    monkeypatch.setattr(m, "solar_position", lambda *_: SimpleNamespace(elevation_deg=35))


def original(power=1000, *, end=None, issue=T, ghi=400, local=True):
    features = {"ghi_regime": float(local), "ghi_nowcast_gain": .65,
                "ghi_observation_w_m2": ghi, "ghi_observation_age_seconds": 0.0}
    return ForecastResult(issue, (ForecastPoint(T - timedelta(minutes=10), end or T + timedelta(hours=4),
                                               "i", power, power, power * .9, power * 1.1, features),))


def attempt(ghi=600, *, end=None, requested=None, received=None, error=None):
    end = end or T - timedelta(minutes=20)
    dhi = min(ghi, 100)
    cell = m.SatelliteCell(end - timedelta(minutes=10), end, ghi, dhi, ghi - dhi, 600)
    return m.SatelliteAttempt(requested or T - timedelta(minutes=1), received or T,
                              () if error else (cell,), error)


def run(site, base=None, sat=None, *, obs=None, cutoff=T, boundaries=()):
    return m.shadow_forecast(site, base or original(), T, cutoff,
                             obs if obs is not None else (Observation(T, "i", ghi_w_m2=400),),
                             (sat or attempt(),), boundaries=boundaries)


def event(site, base=None, *, receipt=T, sequence=1):
    return {"kind": "forecast_issued", "received_at": receipt.isoformat(), "sequence": sequence,
            "event_id": f"event-{sequence}", "generation": "test-generation",
            "payload": {"site": site.to_dict(), "issued_at": T.isoformat(),
                        "result": json_value(base or original()),
                        "observations": [json_value(Observation(T, "i", ghi_w_m2=400))]}}


def plan():
    return {"schema": cli.PLAN_SCHEMA, "as_of": (T + timedelta(days=2)).isoformat(),
             "origins": [{"cutoff": T.isoformat(), "inverter_id": "i"}]}


def fresh_cli_test(request, tmp_path):
    """Run source-identical tests with CLI bound before pytest/core collection.

    No product flags, reloading or attestations are changed. The child must
    genuinely pass one non-skipped test under the ordinary main() contract.
    """
    if not cli.PREIMPORTED_IMPLEMENTATIONS:
        return False
    child = tmp_path / "fresh-cli"
    child.mkdir()
    code = """
import sys
sys.path.insert(0, sys.argv[1])
from scripts import compare_satellite_nowcast as cli
assert not cli.PREIMPORTED_IMPLEMENTATIONS
import pytest
raise SystemExit(pytest.main(sys.argv[2:]))
"""
    run = subprocess.run([sys.executable, "-I", "-B", "-c", code, str(cli.ROOT), request.node.nodeid, "-q",
                          "-o", f"cache_dir={child / 'cache'}", f"--basetemp={child / 'tmp'}",
                          f"--junitxml={child / 'tests.xml'}"], cwd=cli.ROOT, capture_output=True, text=True, timeout=60)
    assert run.returncode == 0, run.stdout + run.stderr
    suites = ET.parse(child / "tests.xml").getroot().findall("testsuite")
    assert {key: sum(int(s.attrib[key]) for s in suites) for key in ("tests", "errors", "failures", "skipped")} == {
        "tests": 1, "errors": 0, "failures": 0, "skipped": 0}
    return True


def test_agreement_is_neutral_not_a_second_nwp_gain(site, geometry):
    before = original()
    baseline, shadow, info = run(site, before, attempt(400))
    assert info["status"] == "neutral_agreement"
    assert info["increment"] == 0
    assert shadow.points[0].power_w == baseline.points[0].power_w == 1000
    assert before.points[0].features["ghi_nowcast_gain"] == .65
    assert baseline.points[0].start == T  # No already elapsed part is scored.
    assert baseline.points[0].lower_w == 900
    assert shadow.points[0].lower_w is None


def test_increment_is_bounded_age_decayed_and_preserves_original(site, geometry):
    before = original()
    frozen = deepcopy(before)
    baseline, shadow, info = run(site, before, boundaries=(T + timedelta(minutes=30),))
    expected = .15 * 1800 * (exp(-1200 / 1800) - exp(-3000 / 1800)) / 1800
    assert info["increment"] == .15
    assert shadow.points[0].power_w == pytest.approx(1000 * (1 + expected))
    assert before == frozen
    assert all(p.start >= T for p in baseline.points + shadow.points)
    assert not info["operational_use"]


def test_energy_increment_partition_invariant_and_expires(site, geometry):
    _, whole, _ = run(site)
    _, split, _ = run(site, boundaries=tuple(T + timedelta(minutes=v) for v in (10, 30, 60, 70, 90, 120)))
    assert whole.energy_kwh(T, T + timedelta(hours=4)) == pytest.approx(split.energy_kwh(T, T + timedelta(hours=4)))
    assert all(p.power_w == 1000 for p in split.points if p.start >= T + timedelta(minutes=70))
    assert m.decay_weight(T + timedelta(minutes=70), T + timedelta(minutes=90), T - timedelta(minutes=20)) == 0


@pytest.mark.parametrize("ghi,sign", [(0, -1), (100, -1), (1000, 1)])
def test_negative_and_positive_corrections_and_cap(site, geometry, ghi, sign):
    _, shadow, info = run(site, original(4900), attempt(ghi))
    assert info["increment"] * sign > 0
    assert all(0 <= p.power_w <= 5000 for p in shadow.points)
    if sign > 0:
        _, capped, _ = run(site, original(5000), attempt(ghi))
        assert capped.points[0].power_w == 5000


def test_pv_is_never_used_as_cloud_proxy(site, geometry):
    a = run(site, obs=(Observation(T, "i", power_w=0, ghi_w_m2=400),))[1]
    b = run(site, obs=(Observation(T, "i", power_w=5000, ghi_w_m2=400, curtailed=True),))[1]
    assert a == b
    base, shadow, info = run(site, obs=(Observation(T, "i", power_w=400),))
    assert not info["eligible_baseline"]
    assert info["status"] == "no_fresh_local_ghi"
    assert base == shadow


def test_new_late_failure_blocks_old_success_only_when_known(site, geometry):
    success = attempt(requested=T - timedelta(minutes=3), received=T - timedelta(minutes=2))
    failed = attempt(requested=T - timedelta(minutes=1), received=T + timedelta(seconds=1), error="transport_error")
    cell, _ = m.select_satellite([failed, success], T)
    assert cell is not None
    cell, info = m.select_satellite([success, failed], T + timedelta(seconds=1))
    assert cell is None
    assert info["status"] == "satellite_failure"
    base, shadow, info = run(site, sat=failed, cutoff=T + timedelta(seconds=1))
    assert base == shadow


def test_null_tail_uses_last_complete_cell_of_same_latest_response():
    good = attempt()
    missing = replace(good.cells[0], start=T - timedelta(minutes=20), end=T - timedelta(minutes=10), dhi=None)
    cell, info = m.select_satellite([replace(good, cells=(*good.cells, missing))], T)
    assert cell == good.cells[0]
    assert info["status"] == "usable"
    assert info["latest_complete_end"] == good.cells[0].end.isoformat()
    assert info["latest_interval_end"] == missing.end.isoformat()
    assert info["missing_tail_cells"] == info["missing_cells"] == 1
    assert info["age_seconds"] == 1200  # Null tail does not refresh the age.


def test_latest_all_null_response_does_not_rescue_older_response():
    old = attempt(requested=T - timedelta(minutes=3), received=T - timedelta(minutes=2))
    latest = replace(attempt(), cells=(replace(attempt().cells[0], ghi=None, dhi=None, direct=None, dni=None),))
    cell, info = m.select_satellite([old, latest], T)
    assert cell is None
    assert info["status"] == "no_complete_native_cells"
    assert info["latest_complete_end"] is None
    assert info["missing_tail_cells"] == 1


def test_newest_response_owns_the_complete_cell_not_older_success():
    old = attempt(ghi=1000, requested=T - timedelta(minutes=3), received=T - timedelta(minutes=2))
    latest = attempt(ghi=400)
    tail = replace(latest.cells[0], start=latest.cells[0].end, end=latest.cells[0].end + timedelta(minutes=10), dni=None)
    latest = replace(latest, cells=(*latest.cells, tail))
    selected, _ = m.select_satellite([old, latest], T)
    assert selected == latest.cells[0]
    assert selected.ghi == 400


def test_missing_tail_does_not_extend_maximum_complete_cell_age():
    latest = attempt(end=T - timedelta(minutes=70))
    tail = replace(latest.cells[0], start=T - timedelta(minutes=20), end=T - timedelta(minutes=10), dni=None)
    selected, info = m.select_satellite([replace(latest, cells=(*latest.cells, tail))], T)
    assert selected is None
    assert info["status"] == "satellite_stale"
    assert info["age_seconds"] == 4200
    assert info["missing_tail_cells"] == 1


@pytest.mark.parametrize("ghi,dhi,direct", [(600, 100, 498), (600, 100, 512), (10, 5, 7)])
def test_horizontal_partition_accepts_only_rounding_tolerance(ghi, dhi, direct):
    assert replace(attempt().cells[0], ghi=ghi, dhi=dhi, direct=direct).ghi == ghi


@pytest.mark.parametrize("ghi,dhi,direct,dni", [(600, 100, 513, 600), (600, 100, 513, None), (10, 5, 8, 600)])
def test_invalid_newest_cell_is_not_treated_as_missing_tail(ghi, dhi, direct, dni):
    with pytest.raises(ValueError, match="horizontal irradiance partition"):
        replace(attempt().cells[0], start=T - timedelta(minutes=10), end=T,
                ghi=ghi, dhi=dhi, direct=direct, dni=dni)


def test_satellite_age_uses_cell_end_not_fresh_receipt():
    cell, info = m.select_satellite([attempt(end=T - timedelta(minutes=70))], T)
    assert cell is None
    assert info["age_seconds"] == 4200
    assert info["status"] == "satellite_stale"
    assert m.select_satellite([attempt(received=T + timedelta(seconds=1))], T)[0] is None


@pytest.mark.parametrize("changes", [{"ghi": True}, {"dni": float("nan")}, {"start": T}, {"end": T + timedelta(seconds=1)}])
def test_native_cell_rejects_nonfinite_bool_and_invented_grid(changes):
    with pytest.raises(ValueError):
        replace(attempt().cells[0], **changes)


def test_future_unfinished_duplicate_and_conflicting_attempts_rejected():
    with pytest.raises(ValueError, match="Uncompleted"):
        attempt(end=T + timedelta(minutes=10))
    with pytest.raises(ValueError, match="ordering"):
        attempt(requested=T + timedelta(seconds=1))
    with pytest.raises(ValueError, match="Failed"):
        replace(attempt(), error="http_error")
    with pytest.raises(ValueError, match="overlapping"):
        replace(attempt(), cells=attempt().cells * 2)
    with pytest.raises(ValueError, match="Conflicting"):
        m.select_satellite([attempt(400), attempt(500)], T)
    assert m.select_satellite([attempt(), attempt()], T)[0] is not None


def test_baseline_needs_original_ghi_features_not_just_config(site, geometry):
    base, shadow, info = run(site, original(local=False))
    assert base == shadow
    assert not info["eligible_baseline"]
    assert info["status"] == "local_ghi_not_evidenced_in_baseline"
    _, _, info = run(site, obs=(Observation(T - timedelta(minutes=6), "i", ghi_w_m2=400),))
    assert info["status"] == "no_fresh_local_ghi"
    with pytest.raises(ValueError, match="observations"):
        run(site, obs=(Observation(T + timedelta(seconds=1), "i", ghi_w_m2=400),), cutoff=T + timedelta(seconds=2))
    with pytest.raises(ValueError, match="receipt"):
        m.shadow_forecast(site, original(), T + timedelta(seconds=1), T, (), ())


def test_non_ghi_regime_and_past_cells_remain_uncorrected(site, geometry):
    issued = original(end=T + timedelta(minutes=30))
    later = replace(issued.points[0], start=T + timedelta(minutes=30), end=T + timedelta(hours=2), features={})
    past = replace(later, start=T - timedelta(hours=1), end=issued.points[0].start)
    _, shadow, _ = run(site, replace(issued, points=(past, *issued.points, later)))
    assert len(shadow.points) == 2
    assert shadow.points[-1].power_w == 1000


@pytest.mark.parametrize("date,hours", [("2026-03-28T23:00:00+00:00", 23), ("2026-10-24T22:00:00+00:00", 25)])
def test_fixed_future_classes_and_rest_day_obey_dst(date, hours):
    cutoff = datetime.fromisoformat(date)
    windows = m.future_windows(cutoff, "Europe/Berlin")
    assert (windows["rest_of_day"][1] - cutoff).total_seconds() == hours * 3600
    assert list(windows) == ["0_60min", "60_120min", "120_180min", "rest_of_day"]
    assert all(cutoff <= start < end for start, end in windows.values())


@pytest.mark.parametrize("actual,outcome", [(1000, "lost"), (1200, "won")])
def test_comparison_reports_losses_as_well_as_wins(site, geometry, actual, outcome):
    actuals = [ActualRecord(T, T + timedelta(hours=1), "i", actual, T + timedelta(hours=1))]
    report = cli.compare(plan(), site, [event(site)], [attempt()], actuals)
    first = report["strata"]["i|0_60min"]
    assert first["outcomes"][outcome] == 1
    assert first["paired"] == 1
    assert report["statistical_acceptance"] == "not_evaluated"
    assert report["accuracy_claim"] == "none"
    assert len(report["tasks"]) == 4
    assert report["strata"]["i|rest_of_day"]["paired"] == 0


def test_missing_satellite_is_neutral_fallback_with_separate_status(site, geometry):
    actuals = [ActualRecord(T, T + timedelta(hours=1), "i", 1000, T + timedelta(hours=1))]
    report = cli.compare(plan(), site, [event(site)], [], actuals)
    summary = report["strata"]["i|0_60min"]
    assert summary["outcomes"]["neutral"] == 1
    assert summary["statuses"] == {"no_received_satellite_attempt": 1}


def test_no_hourly_meter_splitting_and_late_actual_revisions(site, geometry):
    hour = ActualRecord(T, T + timedelta(hours=1), "i", 1000, T + timedelta(hours=2))
    frozen = plan()
    frozen["origins"][0]["cutoff"] = (T + timedelta(seconds=1)).isoformat()
    report = cli.compare(frozen, site, [event(site)], [attempt()], [hour])
    assert report["strata"]["i|0_60min"]["paired"] == 0
    assert report["tasks"][0]["excluded"] == {"missing_actual": 1}
    late = replace(hour, observed_at=T + timedelta(days=3))
    report = cli.compare(plan(), site, [event(site)], [attempt()], [late])
    assert all(value["paired"] == 0 for value in report["strata"].values())


def test_newer_empty_forecast_cannot_reveal_older_success(site, geometry):
    empty = event(site, ForecastResult(T, ()), receipt=T + timedelta(seconds=1), sequence=2)
    frozen = plan()
    frozen["origins"][0]["cutoff"] = (T + timedelta(seconds=2)).isoformat()
    report = cli.compare(frozen, site, [event(site), empty], [attempt()], [])
    assert report["tasks"][0]["diagnostic"]["event_id"] == "event-2"
    assert not report["tasks"][0]["diagnostic"]["eligible_baseline"]


def test_original_reader_never_opens_writable_index_or_changes_originals(tmp_path, site, monkeypatch):
    journal = ArchiveJournal(tmp_path / "journal")
    journal.append("forecast_issued", event(site)["payload"], T)
    store = ArchiveStore(tmp_path / "host")
    store.ingest_page("test", journal.page())
    originals = tmp_path / "host/originals"
    before = {str(p): p.read_bytes() for p in originals.rglob("*.gz")}
    monkeypatch.setattr(ArchiveStore, "__init__", lambda *_: pytest.fail("Writable constructor called"))
    read = cli.forecast_events(originals, "test")
    assert len(read) == 1
    assert read[0]["payload"] == event(site)["payload"]
    assert before == {str(p): p.read_bytes() for p in originals.rglob("*.gz")}
    assert cli.forecast_events(originals, "different") == []
    path = next(originals.rglob("*.gz"))
    path.write_bytes(gzip.compress(b"{}"))
    with pytest.raises(ValueError, match="checksum"):
        cli.forecast_events(originals, "test")


def test_real_geometry_has_no_hidden_pv_dependency(site):
    baseline, shadow, info = run(site)
    assert info["status"] == "applied"
    assert shadow.points[0].power_w != baseline.points[0].power_w


def test_real_issued_engine_result_is_the_reference_not_a_physics_ablation(site, monkeypatch):
    weather = WeatherForecast(site.weather_models[0], T - timedelta(minutes=10), tuple(
        WeatherPoint(T + timedelta(hours=i), T + timedelta(hours=i + 1), 700, 700, 100, 20, 2, 20)
        for i in range(-1, 4)))
    observations = (Observation(T, "i", power_w=500, ghi_w_m2=400),)
    issued = ForecastEngine(site).forecast((weather,), T, observations)
    assert any(p.features["ghi_regime"] == 1 for p in issued.points)
    monkeypatch.setattr(ForecastEngine, "forecast", lambda *_: pytest.fail("Original was recomputed"))
    baseline, shadow, info = m.shadow_forecast(site, issued, T, T, observations, (attempt(),))
    assert info["eligible_baseline"]
    assert [p.power_w for p in baseline.points] == [p.power_w for p in issued.points]
    assert [p.baseline_w for p in baseline.points] == [p.baseline_w for p in issued.points]
    assert shadow.points != baseline.points


def test_weak_geometry_is_neutral_and_not_a_missing_baseline(site, geometry, monkeypatch):
    monkeypatch.setattr(m, "clear_sky_ghi_mean", lambda *_: 10)
    baseline, shadow, info = run(site)
    assert info["eligible_baseline"]
    assert info["status"] == "weak_irradiance_reference"
    assert baseline == shadow


def satellite_capture_fixture(site):
    """Parser orchestration fixture; native parser itself remains study-owned."""
    def digest(value):
        return hashlib.sha256(canonical_bytes(value)).hexdigest()
    config = {"site": {"latitude": site.latitude, "longitude": site.longitude, "timezone": site.timezone},
              "satellite_enabled": True}
    fields = {"ghi": "shortwave_radiation", "dhi": "diffuse_radiation", "direct": "direct_radiation", "dni": "direct_normal_irradiance"}
    planned = T - timedelta(minutes=1)
    start = T.replace(hour=0) - timedelta(days=1)
    cell = attempt().cells[0]
    normalized = {"intervals": [{"start": cell.start.isoformat(), "end": cell.end.isoformat(),
                                  "available_at": T.isoformat(), "unit": "W/m²",
                                  **{key: getattr(cell, key) for key in fields}}],
                  "latest_complete_end": cell.end.isoformat(), "lag_seconds": 1200.0, "error": None}
    reader = SimpleNamespace(SCHEMA="irradiance-live-capture-v1", FIELDS=fields, ENDPOINT="https://example.invalid",
                             validate_config=lambda value: value, digest=digest,
                             normalize_satellite=lambda *_: deepcopy(normalized))
    row = {"requested_at": planned.isoformat(), "received_at": T.isoformat(),
           "window_planned_at": planned.isoformat(), "source_id": m.PRODUCT, "status": "ok",
           "raw_body_base64": base64.b64encode(b"{}").decode(), "body_bytes": 2,
           "body_sha256": hashlib.sha256(b"{}").hexdigest(), "http_status": 200, **deepcopy(normalized),
           "request": {"method": "GET", "endpoint": reader.ENDPOINT, "parameters": {
               "latitude": site.latitude, "longitude": site.longitude,
               "hourly": ",".join(fields.values()), "models": m.PRODUCT, "temporal_resolution": "native",
               "timezone": "GMT", "timeformat": "iso8601", "start_date": start.date().isoformat(),
               "end_date": planned.date().isoformat()}}}
    capture = {"schema": reader.SCHEMA, "config": config, "config_sha256": digest(config),
               "started_at": (T - timedelta(minutes=2)).isoformat(), "finished_at": T.isoformat(),
               "satellite_poll_status": "performed", "satellite": [row]}
    return capture, reader


def test_existing_collector_adapter_checks_receipts_hashes_and_normalized_cells(site):
    capture, reader = satellite_capture_fixture(site)
    attempts = cli.satellite_attempts([capture], site, reader)
    assert attempts[0].available_at == T
    assert attempts[0].cells == attempt().cells
    corrupted = deepcopy(capture)
    corrupted["satellite"][0]["body_sha256"] = "f" * 64
    with pytest.raises(ValueError, match="hash"):
        cli.satellite_attempts([corrupted], site, reader)
    corrupted = deepcopy(capture)
    corrupted["satellite"][0]["intervals"][0]["ghi"] = 1200
    with pytest.raises(ValueError, match="normalized"):
        cli.satellite_attempts([corrupted], site, reader)
    corrupted = deepcopy(capture)
    corrupted["satellite"][0]["latest_complete_end"] = T.isoformat()
    with pytest.raises(ValueError, match="normalized"):
        cli.satellite_attempts([corrupted], site, reader)
    corrupted = deepcopy(capture)
    corrupted["satellite"][0]["received_at"] = (T - timedelta(hours=1)).isoformat()
    with pytest.raises(ValueError, match="timing"):
        cli.satellite_attempts([corrupted], site, reader)


def test_existing_collector_null_tail_is_retained_and_usable_in_shadow(site, geometry):
    capture, reader = satellite_capture_fixture(site)
    row = capture["satellite"][0]
    missing = {**row["intervals"][0], "start": (T - timedelta(minutes=20)).isoformat(),
               "end": (T - timedelta(minutes=10)).isoformat(), "ghi": None, "dhi": None, "direct": None, "dni": None}
    row["intervals"].append(missing)
    normalized = {key: deepcopy(row[key]) for key in ("intervals", "latest_complete_end", "lag_seconds", "error")}
    reader.normalize_satellite = lambda *_: deepcopy(normalized)
    attempts = cli.satellite_attempts([capture], site, reader)
    baseline, shadow, info = m.shadow_forecast(site, original(), T, T, (Observation(T, "i", ghi_w_m2=400),), attempts)
    assert info["status"] == "applied"
    assert info["missing_tail_cells"] == 1
    assert info["latest_complete_end"] == row["latest_complete_end"]
    assert shadow.points[0].power_w > baseline.points[0].power_w


@pytest.mark.parametrize("dni", [None, 600])
def test_adapter_rejects_invalid_latest_partition_instead_of_rescuing_previous_cell(site, dni):
    capture, reader = satellite_capture_fixture(site)
    row = capture["satellite"][0]
    bad = {**row["intervals"][0], "start": (T - timedelta(minutes=20)).isoformat(),
           "end": (T - timedelta(minutes=10)).isoformat(), "direct": 513, "dni": dni}
    row["intervals"].append(bad)
    if dni is not None:
        row.update(latest_complete_end=bad["end"], lag_seconds=600)
    normalized = {key: deepcopy(row[key]) for key in ("intervals", "latest_complete_end", "lag_seconds", "error")}
    reader.normalize_satellite = lambda *_: deepcopy(normalized)
    with pytest.raises(ValueError, match="horizontal irradiance partition"):
        cli.satellite_attempts([capture], site, reader)


def test_existing_collector_adapter_does_not_backdate_failure_completion(site):
    capture, reader = satellite_capture_fixture(site)
    row = capture["satellite"][0]
    late = T + timedelta(seconds=10)
    capture["finished_at"] = late.isoformat()
    row.update(error="transport_error", status="transport_error", failed_at=late.isoformat(), intervals=[])
    attempts = cli.satellite_attempts([capture], site, reader)
    assert attempts[0].available_at == late
    assert not attempts[0].cells
    row["intervals"] = [{}]
    with pytest.raises(ValueError, match="successful curve"):
        cli.satellite_attempts([capture], site, reader)


def test_cli_runs_empty_prospective_schedule_and_protects_existing_output(tmp_path, site, monkeypatch, request):
    if fresh_cli_test(request, tmp_path):
        return
    originals = tmp_path / "originals"
    originals.mkdir()
    study = tmp_path / "study/scripts"
    study.mkdir(parents=True)
    for name in ("collect_irradiance_live.py", "collect_irradiance_sources.py", "irradiance_common.py"):
        (study / name).write_text("# synthetic parser hash fixture\n")
    plan_path, site_path = tmp_path / "plan.json", tmp_path / "site.json"
    plan_path.write_text(json.dumps(plan()))
    site_path.write_text(json.dumps(site.to_dict()))
    actuals, satellites, output = tmp_path / "actuals.jsonl", tmp_path / "satellites.json", tmp_path / "report.json"
    actuals.write_text("")
    satellites.write_text("{}")
    monkeypatch.setattr(cli, "load_satellite", lambda *_: [])
    args = [str(plan_path), "--site-json", str(site_path), "--forecast-originals", str(originals),
            "--source", "test", "--study-checkout", str(study.parent), "--satellite-export", str(satellites),
            "--actual-captures", str(actuals), "--output", str(output)]
    before = hashlib.sha256(plan_path.read_bytes()).hexdigest()
    assert cli.main(args) == 0
    report = json.loads(output.read_text())
    assert len(report["tasks"]) == 4
    assert all(row["paired"] == 0 for row in report["strata"].values())
    assert report["input_sha256"]["plan"] == hashlib.sha256(canonical_bytes(plan())).hexdigest()
    assert hashlib.sha256(plan_path.read_bytes()).hexdigest() == before
    body = output.read_bytes()
    assert cli.main(args) == 2
    assert output.read_bytes() == body
    args[-1] = str(originals / "report.json")
    assert cli.main(args) == 2
    assert not (originals / "report.json").exists()


@pytest.mark.parametrize("change_during_read", [False, True])
@pytest.mark.parametrize("source_kind", ["live", "export"])
def test_satellite_cli_binds_original_bytes_and_rejects_input_drift(tmp_path, site, monkeypatch,
                                                                  change_during_read, source_kind, request):
    if fresh_cli_test(request, tmp_path):
        return
    originals = tmp_path / "originals"
    originals.mkdir()
    study = tmp_path / "study/scripts"
    study.mkdir(parents=True)
    for name in ("collect_irradiance_live.py", "collect_irradiance_sources.py", "irradiance_common.py"):
        (study / name).write_text("# synthetic parser hash fixture\n")
    plan_path, site_path = tmp_path / "plan.json", tmp_path / "site.json"
    plan_path.write_text(json.dumps(plan()))
    site_path.write_text(json.dumps(site.to_dict()))
    actuals, live = tmp_path / "actuals.jsonl", tmp_path / "live"
    actuals.write_text("")
    path = live / "captures/day/same-name.json.gz" if source_kind == "live" else tmp_path / "satellite-export.json.gz"
    path.parent.mkdir(parents=True, exist_ok=True)
    capture, reader = satellite_capture_fixture(site)
    normalize = reader.normalize_satellite

    def save():
        value = capture if source_kind == "live" else {"full_original_satellite_due_captures": [
            {"original_capture": capture, "capture_sha256": reader.digest(capture)}]}
        path.write_bytes(gzip.compress(json.dumps(value).encode(), mtime=0))

    def normalization(*args):
        value = normalize(*args)
        if change_during_read:
            capture["satellite"][0]["raw_body_base64"] = base64.b64encode(b'{"changed":true}').decode()
            save()
        return value

    reader.read_capture = lambda path: json.loads(gzip.decompress(path.read_bytes()))
    reader.normalize_satellite = normalization
    monkeypatch.setattr(cli, "study_reader", lambda _, **kwargs: reader)
    save()
    output = tmp_path / "first-report.json"
    args = [str(plan_path), "--site-json", str(site_path), "--forecast-originals", str(originals),
            "--source", "test", "--study-checkout", str(study.parent),
            "--satellite-live-root" if source_kind == "live" else "--satellite-export",
            str(live if source_kind == "live" else path),
            "--actual-captures", str(actuals), "--output", str(output)]
    if change_during_read:
        assert cli.main(args) == 2
        assert not output.exists()
        return
    raw = path.read_bytes()
    assert cli.main(args) == 0
    first = json.loads(output.read_text())
    inventory = [{"path": "captures/day/same-name.json.gz" if source_kind == "live" else path.name, "bytes": len(raw),
                  "sha256": hashlib.sha256(raw).hexdigest()}]
    # Same filename and normalized cells, different valid original HTTP body.
    body = b'{"changed":true}'
    capture["satellite"][0].update(raw_body_base64=base64.b64encode(body).decode(),
                                    body_bytes=len(body), body_sha256=hashlib.sha256(body).hexdigest())
    save()
    args[-1] = str(tmp_path / "second-report.json")
    assert cli.main(args) == 0
    second = json.loads(Path(args[-1]).read_text())
    assert second["input_sha256"]["satellite"] != first["input_sha256"]["satellite"]
    assert first["satellite_input_files"] == inventory
    assert first["input_sha256"]["satellite"] == (hashlib.sha256(canonical_bytes(inventory)).hexdigest()
                                                  if source_kind == "live" else hashlib.sha256(raw).hexdigest())
    assert path.read_bytes() != raw


def scored_cli_case(tmp_path):
    """Real archive reader, Recorder normalization and scoring; synthetic data."""
    from scripts.capture_actuals import normalize_capture
    from tests.test_capture_actuals import capture, mask

    site = SiteConfig(52, 13, "Europe/Berlin", (StringConfig("s", "roof", 5, 30, 180),),
                      (InverterConfig("roof", 5),), irradiance_entity_id="sensor.synthetic")
    evt = event(site, replace(original(), points=tuple(replace(p, inverter_id="roof") for p in original().points)))
    evt["payload"]["observations"] = [json_value(Observation(T, "roof", ghi_w_m2=400))]
    journal = ArchiveJournal(tmp_path / "journal")
    journal.append("forecast_issued", evt["payload"], T)
    store = ArchiveStore(tmp_path / "archive")
    store.ingest_page("synthetic", journal.page())
    study = tmp_path / "study/scripts"
    study.mkdir(parents=True)
    for name in cli.STUDY_FILES:
        (study / name).write_text("# synthetic unused parser for neutral-fallback orchestration\n")
    plan_path, site_path, satellite, actuals, output = (tmp_path / name for name in
        ("plan.json", "site.json", "satellite.json", "actuals.jsonl", "report.json"))
    frozen = {**plan(), "origins": [{"cutoff": T.isoformat(), "inverter_id": "roof"}]}
    plan_path.write_text(json.dumps(frozen))
    site_path.write_text(json.dumps(site.to_dict()))
    satellite.write_text("{}")

    def actual_line(value):
        end, received = T + timedelta(hours=4), T + timedelta(days=1)
        quality = mask(start=T, end=end)
        quality["provenance"]["source"] = "Geprüfte Quelle\u2028mit Unicode"
        normalized = normalize_capture(capture(start=T, end=end, value=value, received=received), quality,
                                       normalized_at=received)
        # Preserve noncanonical whitespace, CRLF and a literal Unicode line
        # separator inside a JSON string; these are valid text-file JSONL bytes.
        return b" " + json.dumps(normalized, ensure_ascii=False).encode("utf-8") + b"\r\n"

    raw_a, raw_b = actual_line(1), actual_line(2)
    actuals.write_bytes(raw_a)
    args = [str(plan_path), "--site-json", str(site_path), "--forecast-originals", str(tmp_path / "archive/originals"),
            "--source", "synthetic", "--study-checkout", str(study.parent), "--satellite-export", str(satellite),
            "--actual-captures", str(actuals), "--output", str(output)]
    return SimpleNamespace(site=site, args=args, actuals=actuals, raw_a=raw_a, raw_b=raw_b,
                           output=output, study=study.parent, satellite=satellite)


@pytest.mark.parametrize("change", ["stable", "append", "replace"])
def test_cli_actual_hash_binds_exact_normalized_snapshot_and_rejects_drift(tmp_path, monkeypatch, geometry, change, request):
    if fresh_cli_test(request, tmp_path):
        return
    case = scored_cli_case(tmp_path)
    monkeypatch.setattr(cli, "load_satellite", lambda *_: [])
    real_compare, observed = cli.compare, []

    def after_parse(*args):
        assert args[-1] and all(record.power_w == 1000 for record in args[-1])
        scored = real_compare(*args)
        observed.append(scored)
        if change == "append":
            with case.actuals.open("ab") as stream:
                stream.write(case.raw_b)
        elif change == "replace":
            replacement = tmp_path / "replacement.jsonl"
            replacement.write_bytes(case.raw_b)
            replacement.replace(case.actuals)
        return scored

    monkeypatch.setattr(cli, "compare", after_parse)
    assert cli.main(case.args) == (0 if change == "stable" else 2)
    # All branches went through real parsing, quality revision handling,
    # original hydration and scoring on revision A; none scored a fake result.
    paired = [row for row in observed[0]["tasks"] if row["metrics"]["baseline"]["count"]]
    assert len(paired) == 3
    assert all(row["metrics"]["baseline"]["energy_bias_kwh"] == pytest.approx(0) for row in paired)
    if change == "stable":
        report = json.loads(case.output.read_bytes())
        assert report["tasks"] == observed[0]["tasks"] and report["strata"] == observed[0]["strata"]
        assert report["input_sha256"]["actual_captures"] == hashlib.sha256(case.raw_a).hexdigest()
        assert case.actuals.read_bytes() == case.raw_a
    else:
        assert not case.output.exists()
        # Do not rescue favorable A after drift. B alone really has different
        # scores; the contradictory appended archive needs explicit selection.
        monkeypatch.setattr(cli, "compare", real_compare)
        code = cli.main(case.args)
        if change == "append":
            assert code == 2 and not case.output.exists()
        else:
            assert code == 0
            report = json.loads(case.output.read_bytes())
            assert report["input_sha256"]["actual_captures"] == hashlib.sha256(case.raw_b).hexdigest()
            paired_b = [row for row in report["tasks"] if row["metrics"]["baseline"]["count"]]
            assert len(paired_b) == 3
            assert all(row["metrics"]["baseline"]["energy_bias_kwh"] == pytest.approx(-1) for row in paired_b)


@pytest.mark.parametrize("extra", [0, 1])
def test_cli_actual_snapshot_read_is_bounded_before_normalization(tmp_path, monkeypatch, geometry, extra, request):
    if fresh_cli_test(request, tmp_path):
        return
    case = scored_cli_case(tmp_path)
    monkeypatch.setattr(cli, "load_satellite", lambda *_: [])
    monkeypatch.setattr(cli, "MAX_INPUT", len(case.raw_a) - extra)
    original, calls = cli.bounded_bytes, []

    def bounded(path):
        calls.append(path)
        return original(path)

    monkeypatch.setattr(cli, "bounded_bytes", bounded)
    assert cli.main(case.args) == (2 if extra else 0)
    assert calls == [case.actuals] * (1 if extra else 2)
    assert case.output.exists() is not bool(extra)


def isolated_cli_case(tmp_path):
    """Full source-identical runtime and real synthetic study modules."""
    case = scored_cli_case(tmp_path)
    runtime = tmp_path / "runtime"
    component = cli.ROOT / "custom_components/adaptive_solar"
    for source in component.rglob("*"):
        if source.is_file() and source.suffix in {".py", ".json"}:
            target = runtime / "custom_components/adaptive_solar" / source.relative_to(component)
            target.parent.mkdir(parents=True, exist_ok=True)
            shutil.copyfile(source, target)
    (runtime / "scripts").mkdir()
    for name in ("compare_satellite_nowcast.py", "capture_actuals.py", "replay_paths.py"):
        shutil.copyfile(cli.ROOT / "scripts" / name, runtime / "scripts" / name)
    capture, reader = satellite_capture_fixture(case.site)
    row = capture["satellite"][0]
    normalized = {key: row[key] for key in ("intervals", "latest_complete_end", "lag_seconds", "error")}
    raw = canonical_bytes(normalized)
    row.update(raw_body_base64=base64.b64encode(raw).decode(), body_bytes=len(raw), body_sha256=hashlib.sha256(raw).hexdigest())
    case.satellite.write_text(json.dumps({"full_original_satellite_due_captures": [
        {"original_capture": capture, "capture_sha256": reader.digest(capture)}]}))
    scripts = case.study / "scripts"
    (scripts / "irradiance_common.py").write_text(
        "import hashlib, json\n"
        "def digest(value):\n    return hashlib.sha256(json.dumps(value, sort_keys=True, separators=(',', ':'), ensure_ascii=False).encode()).hexdigest()\n"
        "def validate_config(value):\n    return value\n")
    (scripts / "collect_irradiance_sources.py").write_text(
        f"FIELDS = {reader.FIELDS!r}\nENDPOINT = {reader.ENDPOINT!r}\n")
    (scripts / "collect_irradiance_live.py").write_text(
        "import json\nfrom scripts.irradiance_common import digest, validate_config\n"
        "from scripts.collect_irradiance_sources import FIELDS, ENDPOINT\n"
        f"SCHEMA = {reader.SCHEMA!r}\n"
        "def normalize_satellite(raw, *args):\n    return json.loads(raw)\n")
    return case, runtime


@pytest.mark.parametrize("change", ["stable", "script", "core", "helper", "component", *cli.STUDY_FILES,
                                  "core_before_main", "parser_before_main", "parser_during_import"])
def test_cli_code_pins_retain_used_bytes_and_reject_import_or_score_drift(tmp_path, change):
    """A fresh real CLI imports real synthetic study modules, never HTTP/HA."""
    case, runtime = isolated_cli_case(tmp_path)
    scripts = case.study / "scripts"
    if change == "parser_during_import":
        with (scripts / "collect_irradiance_live.py").open("a") as stream:
            stream.write("from pathlib import Path\np = Path(__file__)\np.write_bytes(p.read_bytes() + b'\\n# changed during import\\n')\n")
    targets = {"script": runtime / "scripts/compare_satellite_nowcast.py",
               "core": runtime / "custom_components/adaptive_solar/core/satellite_nowcast.py",
               "helper": runtime / "scripts/capture_actuals.py",
               "component": runtime / "custom_components/adaptive_solar/archive_export.py",
               "core_before_main": runtime / "custom_components/adaptive_solar/core/satellite_nowcast.py",
               **{name: scripts / name for name in cli.STUDY_FILES}}
    target = targets.get(change, scripts / "collect_irradiance_live.py")
    before = hashlib.sha256(target.read_bytes()).hexdigest()
    code = """
import json, sys
from pathlib import Path
sys.path.insert(0, sys.argv[1])
from scripts import compare_satellite_nowcast as cli
change, target = sys.argv[2], Path(sys.argv[3])
argv = json.loads(sys.argv[4])
real = cli.compare
def scored(*args):
    result = real(*args)
    assert sum(bool(t['metrics']['baseline']['count']) for t in result['tasks']) == 3
    if change not in {'stable', 'core_before_main', 'parser_before_main', 'parser_during_import'}:
        target.write_bytes(target.read_bytes() + b'\\n# changed after actual scoring\\n')
    return result
cli.compare = scored
if change == 'core_before_main':
    target.write_bytes(target.read_bytes() + b'\\n# changed after comparison module import\\n')
if change == 'parser_before_main':
    cli.study_reader(Path(argv[argv.index('--study-checkout') + 1]))
    target.write_bytes(target.read_bytes() + b'\\n# changed after earlier parser import\\n')
raise SystemExit(cli.main(argv))
"""
    run = subprocess.run([sys.executable, "-I", "-B", "-c", code, str(runtime), change, str(target), json.dumps(case.args)],
                         capture_output=True, text=True, timeout=30)
    assert run.returncode == (0 if change == "stable" else 2), run.stdout + run.stderr
    assert case.output.exists() is (change == "stable")
    if change == "stable":
        report = json.loads(case.output.read_bytes())
        assert report["script_sha256"] == hashlib.sha256((runtime / "scripts/compare_satellite_nowcast.py").read_bytes()).hexdigest()
        assert report["study_parser_sha256"]["collect_irradiance_live.py"] == before
        assert report["core_sha256"] == report["comparison_code_sha256"]["custom_components/adaptive_solar/core/satellite_nowcast.py"]
        assert report["input_sha256"]["actual_captures"] == hashlib.sha256(case.raw_a).hexdigest()


LOCAL_PREIMPORT_MODULES = ["scripts.capture_actuals", "scripts.replay_paths",
    "custom_components.adaptive_solar.archive_export", *[
        "custom_components.adaptive_solar.core" + ("" if p.stem == "__init__" else "." + p.stem)
        for p in sorted((cli.ROOT / "custom_components/adaptive_solar/core").glob("*.py"))]]


def run_cli_probe(case, runtime, code, *extra):
    return subprocess.run([sys.executable, "-I", "-B", "-c", code, str(runtime), json.dumps(case.args), *extra],
                          capture_output=True, text=True, timeout=30)


def test_reader_attribute_inventory_matches_mode_specific_required_callbacks():
    tree = ast.parse(Path(cli.__file__).read_text())

    def usage(nodes):
        attributes, callbacks = set(), set()
        for node in nodes:
            for child in ast.walk(node):
                if isinstance(child, ast.Attribute) and isinstance(child.value, ast.Name) and child.value.id == "reader":
                    attributes.add(child.attr)
                if (isinstance(child, ast.Call) and isinstance(child.func, ast.Attribute)
                        and isinstance(child.func.value, ast.Name) and child.func.value.id == "reader"):
                    callbacks.add(child.func.attr)
        return attributes, callbacks

    loader = next(node for node in tree.body if isinstance(node, ast.FunctionDef) and node.name == "load_satellite")
    branch = next(node for node in loader.body if isinstance(node, ast.If))
    assert ast.unparse(branch.test) == "args.satellite_live_root"
    all_attributes, all_callbacks = usage([tree])
    assert all_callbacks == {"digest", "validate_config", "normalize_satellite", "read_capture"}
    assert all_attributes - all_callbacks == {"SCHEMA", "FIELDS", "ENDPOINT"}
    common = usage([node for node in tree.body if node is not loader])[1]
    assert common == {"digest", "validate_config", "normalize_satellite"}
    assert usage(branch.body)[1] == {"read_capture"}
    assert usage(branch.orelse)[1] == {"digest"}
    assert set(cli.STUDY_CALLBACKS) == {"live", "export"}
    for mode, nodes in (("live", branch.body), ("export", branch.orelse)):
        assert set(cli.STUDY_CALLBACKS[mode]) == common | usage(nodes)[1]


def live_cli_case(tmp_path):
    """Actual gzip/JSON reader, original capture and three qualified real pairs."""
    case, runtime = isolated_cli_case(tmp_path)
    capture = json.loads(case.satellite.read_bytes())["full_original_satellite_due_captures"][0]["original_capture"]
    live = tmp_path / "live"
    path = live / "captures/2026-06-21/capture.json.gz"
    path.parent.mkdir(parents=True)
    with gzip.open(path, "wt", encoding="utf-8") as stream:
        json.dump(capture, stream)
    with (case.study / "scripts/collect_irradiance_live.py").open("a") as stream:
        stream.write("\nimport gzip\ndef read_capture(path):\n"
                     "    with gzip.open(path, 'rt', encoding='utf-8') as stream:\n"
                     "        return json.load(stream)\n")
    index = case.args.index("--satellite-export")
    case.args[index:index + 2] = ["--satellite-live-root", str(live)]
    return case, runtime


def relocate_study_callback(case, name, owner, *, failure=None):
    """Normal source definitions/reexports only, not runtime gate/module patching."""
    scripts = case.study / "scripts"
    original = scripts / ("irradiance_common.py" if name in {"digest", "validate_config"} else "collect_irradiance_live.py")
    source = original.read_text()
    definition = next(node for node in ast.parse(source).body if isinstance(node, ast.FunctionDef) and node.name == name)
    function = ast.get_source_segment(source, definition)
    marker = case.output.with_name("callback-executed")
    lines = function.splitlines()
    lines.insert(1, f"    Path({str(marker)!r}).touch()")
    with (scripts / owner).open("a") as stream:
        stream.write("\nimport gzip, hashlib, json\nfrom pathlib import Path\n" + "\n".join(lines) + "\n")
        if failure == "identity":
            stream.write(f"retained = {name}\ndef {name}(*a, **k):\n    raise ValueError('replacement')\n")
    with (scripts / "collect_irradiance_live.py").open("a") as stream:
        exported = "retained" if failure == "identity" else name
        stream.write(f"\nfrom scripts.{Path(owner).stem} import {exported} as {name}\n")
    return marker


@pytest.mark.parametrize("name", ["digest", "validate_config", "normalize_satellite", "read_capture"])
@pytest.mark.parametrize("owner", cli.STUDY_FILES)
def test_all_live_reader_callbacks_accept_each_bound_study_owner(tmp_path, name, owner):
    case, runtime = live_cli_case(tmp_path)
    marker = relocate_study_callback(case, name, owner)
    code = """
import json, sys
sys.path.insert(0, sys.argv[1])
from scripts import compare_satellite_nowcast as cli
raise SystemExit(cli.main(json.loads(sys.argv[2])))
"""
    run = run_cli_probe(case, runtime, code)
    assert run.returncode == 0, run.stdout + run.stderr
    assert marker.exists()
    report = json.loads(case.output.read_bytes())
    assert sum(bool(t["metrics"]["baseline"]["count"]) for t in report["tasks"]) == 3
    assert report["input_sha256"]["actual_captures"] == hashlib.sha256(case.raw_a).hexdigest()


@pytest.mark.parametrize("mode,name", [(mode, name) for mode, names in cli.STUDY_CALLBACKS.items() for name in names])
@pytest.mark.parametrize("failure", ["foreign", "missing", "identity"])
def test_required_reader_callbacks_reject_unbound_or_missing_before_invocation(tmp_path, mode, name, failure):
    case, runtime = live_cli_case(tmp_path) if mode == "live" else isolated_cli_case(tmp_path)
    marker = case.output.with_name("callback-executed")
    if failure == "missing":
        with (case.study / "scripts/collect_irradiance_live.py").open("a") as stream:
            stream.write(f"\ndel {name}\n")
    else:
        relocate_study_callback(case, name, "unbound_reader.py" if failure == "foreign" else "collect_irradiance_sources.py",
                                failure=failure)
    code = """
import json, sys
sys.path.insert(0, sys.argv[1])
from scripts import compare_satellite_nowcast as cli
raise SystemExit(cli.main(json.loads(sys.argv[2])))
"""
    run = run_cli_probe(case, runtime, code)
    assert run.returncode == 2 and "requires a fresh CLI process" in run.stderr, run.stdout + run.stderr
    assert not marker.exists() and not case.output.exists()


def test_live_reader_owner_is_rechecked_before_publication(tmp_path):
    case, runtime = live_cli_case(tmp_path)
    scripts = case.study / "scripts"
    (scripts / "unbound_reader.py").write_text("def read_capture(*a):\n    raise ValueError('foreign')\n")
    with (scripts / "collect_irradiance_live.py").open("a") as stream:
        stream.write("\ndef read_capture(path):\n"
                     "    global read_capture\n"
                     "    with gzip.open(path, 'rt', encoding='utf-8') as stream:\n"
                     "        capture = json.load(stream)\n"
                     "    from scripts.unbound_reader import read_capture\n"
                     "    return capture\n")
    code = """
import json, sys
sys.path.insert(0, sys.argv[1])
from scripts import compare_satellite_nowcast as cli
real = cli.compare
def scored(*args):
    report = real(*args)
    assert sum(bool(t['metrics']['baseline']['count']) for t in report['tasks']) == 3
    return report
cli.compare = scored
raise SystemExit(cli.main(json.loads(sys.argv[2])))
"""
    run = run_cli_probe(case, runtime, code)
    assert run.returncode == 2 and "requires a fresh CLI process" in run.stderr, run.stdout + run.stderr
    assert not case.output.exists()


@pytest.mark.parametrize("owner", ["bound", "foreign"])
def test_live_reader_real_source_drift_and_fresh_B_contrast(tmp_path, owner):
    case, runtime = live_cli_case(tmp_path)
    filename = "collect_irradiance_sources.py" if owner == "bound" else "unbound_reader.py"
    marker = relocate_study_callback(case, "read_capture", filename)
    helper = case.study / "scripts" / filename
    record_path = tmp_path / "reader-drift.json"
    code = """
import hashlib, json, sys
from pathlib import Path
sys.path.insert(0, sys.argv[1])
from scripts import compare_satellite_nowcast as cli
assert not cli.PREIMPORTED_IMPLEMENTATIONS
argv = json.loads(sys.argv[2]); helper = Path(sys.argv[3])
first_exit = cli.main(argv)
first = json.loads(Path(argv[-1]).read_bytes()) if Path(argv[-1]).exists() else None
a = hashlib.sha256(helper.read_bytes()).hexdigest()
helper.write_text(helper.read_text() + '\\ndef read_capture(*a, **k):\\n    raise ValueError("real source B")\\n')
b = hashlib.sha256(helper.read_bytes()).hexdigest()
argv[-1] = str(Path(argv[-1]).with_name('second-after-drift.json'))
second_exit = cli.main(argv)
second = json.loads(Path(argv[-1]).read_bytes()) if Path(argv[-1]).exists() else None
Path(sys.argv[4]).write_text(json.dumps({'first_exit': first_exit, 'second_exit': second_exit,
    'A_sha256': a, 'B_sha256': b, 'first': first, 'second': second}))
"""
    run = run_cli_probe(case, runtime, code, str(helper), str(record_path))
    assert run.returncode == 0, run.stdout + run.stderr
    record = json.loads(record_path.read_bytes())
    assert record["A_sha256"] != record["B_sha256"]
    assert record["first_exit"] == (0 if owner == "bound" else 2)
    assert record["second_exit"] == 2 and record["second"] is None
    assert marker.exists() is (owner == "bound")
    if owner == "bound":
        assert sum(bool(t["metrics"]["baseline"]["count"]) for t in record["first"]["tasks"]) == 3
        assert record["first"]["study_parser_sha256"][filename] == record["A_sha256"]
    else:
        assert record["first"] is None and "requires a fresh CLI process" in run.stderr
    fresh_args = [*case.args[:-1], str(case.output.with_name("fresh-B-report.json"))]
    fresh = subprocess.run([sys.executable, "-I", "-B", str(runtime / "scripts/compare_satellite_nowcast.py"), *fresh_args],
                           capture_output=True, text=True, timeout=30)
    assert fresh.returncode == 2, fresh.stdout + fresh.stderr
    assert not Path(fresh_args[-1]).exists()
    assert ("failed (ValueError)" if owner == "bound" else "requires a fresh CLI process") in fresh.stderr


@pytest.mark.parametrize("module_name", LOCAL_PREIMPORT_MODULES)
@pytest.mark.parametrize("drift", [False, True])
def test_all_local_preimports_require_fresh_cli_even_without_disk_drift(tmp_path, module_name, drift):
    case, runtime = isolated_cli_case(tmp_path)
    code = """
import importlib, json, sys
from pathlib import Path
sys.path.insert(0, sys.argv[1])
name, drift = sys.argv[3], sys.argv[4] == 'True'
loaded = importlib.import_module(name)
if drift:
    function = {'scripts.capture_actuals': 'actual_records_from_captures',
                'scripts.replay_paths': 'validate_output',
                'custom_components.adaptive_solar.archive_export': 'software_provenance',
                'custom_components.adaptive_solar.core.satellite_nowcast': 'future_windows'}.get(name, '_new_revision')
    path = Path(loaded.__file__)
    path.write_bytes(path.read_bytes() + ('\\ndef ' + function + '(*a, **k):\\n    raise ValueError("new B")\\n').encode())
from scripts import compare_satellite_nowcast as cli
assert name in cli.PREIMPORTED_IMPLEMENTATIONS
raise SystemExit(cli.main(json.loads(sys.argv[2])))
"""
    run = run_cli_probe(case, runtime, code, module_name, str(drift))
    assert run.returncode == 2 and "requires a fresh CLI process" in run.stderr, run.stdout + run.stderr
    assert not case.output.exists()


@pytest.mark.parametrize("relative", ["scripts/replay_paths.py", "scripts/capture_actuals.py",
    "custom_components/adaptive_solar/archive_export.py", "scripts/compare_satellite_nowcast.py"])
@pytest.mark.parametrize("drift", [False, True])
def test_preimport_alias_is_detected_by_file_and_spec_origin(tmp_path, relative, drift):
    case, runtime = isolated_cli_case(tmp_path)
    code = """
import importlib.util, json, sys
from pathlib import Path
sys.path.insert(0, sys.argv[1])
path = Path(sys.argv[1]) / sys.argv[3]
spec = importlib.util.spec_from_file_location('unbound_alias', path)
module = importlib.util.module_from_spec(spec)
sys.modules['unbound_alias'] = module
spec.loader.exec_module(module)
if sys.argv[4] == 'True':
    path.write_bytes(path.read_bytes() + b'\\ndef _new_revision(*a, **k):\\n    raise ValueError("B")\\n')
from scripts import compare_satellite_nowcast as cli
assert 'unbound_alias' in cli.PREIMPORTED_IMPLEMENTATIONS
raise SystemExit(cli.main(json.loads(sys.argv[2])))
"""
    run = run_cli_probe(case, runtime, code, relative, str(drift))
    assert run.returncode == 2 and "requires a fresh CLI process" in run.stderr, run.stdout + run.stderr
    assert not case.output.exists()


@pytest.mark.parametrize("scenario", ["foreign_before", "foreign_after", "same_origin_new_instance", "alias_after",
                                     "foreign_export_core", "foreign_export_helper", "foreign_export_component", "foreign_export_paths"])
def test_dependency_origins_cache_instances_and_export_owners_are_bound(tmp_path, scenario):
    case, runtime = isolated_cli_case(tmp_path)
    code = """
import importlib.util, json, shutil, sys
from pathlib import Path
root = Path(sys.argv[1]); sys.path.insert(0, str(root))
scenario = sys.argv[3]
def load(name, path):
    spec = importlib.util.spec_from_file_location(name, path)
    module = importlib.util.module_from_spec(spec)
    sys.modules[name] = module
    spec.loader.exec_module(module)
    return module
foreign = root.parent / 'foreign.py'
if scenario == 'foreign_before':
    shutil.copyfile(root / 'scripts/replay_paths.py', foreign)
    load('scripts.replay_paths', foreign)
elif scenario.startswith('foreign_export_'):
    relative, function = {
      'foreign_export_core': ('custom_components/adaptive_solar/core/satellite_nowcast.py', 'future_windows'),
      'foreign_export_helper': ('scripts/capture_actuals.py', 'actual_records_from_captures'),
      'foreign_export_component': ('custom_components/adaptive_solar/archive_export.py', 'software_provenance'),
      'foreign_export_paths': ('scripts/replay_paths.py', 'validate_output')}[scenario]
    foreign.write_text('def '+function+'(*a, **k):\\n    raise ValueError("foreign implementation")\\n')
    load('foreign_dependency', foreign)
    path = root / relative
    path.write_text(path.read_text() + '\\nfrom foreign_dependency import '+function+'\\n')
from scripts import compare_satellite_nowcast as cli
if scenario not in {'foreign_before'}:
    assert not cli.PREIMPORTED_IMPLEMENTATIONS
if scenario == 'foreign_after':
    shutil.copyfile(root / 'scripts/replay_paths.py', foreign)
    load('scripts.replay_paths', foreign)
elif scenario == 'same_origin_new_instance':
    load('scripts.replay_paths', root / 'scripts/replay_paths.py')
elif scenario == 'alias_after':
    load('late_alias', root / 'scripts/replay_paths.py')
raise SystemExit(cli.main(json.loads(sys.argv[2])))
"""
    run = run_cli_probe(case, runtime, code, scenario)
    assert run.returncode == 2 and "requires a fresh CLI process" in run.stderr, run.stdout + run.stderr
    assert not case.output.exists()


@pytest.mark.parametrize("name", cli.STUDY_FILES)
def test_preimported_study_alias_is_not_recertified(tmp_path, name):
    case, runtime = isolated_cli_case(tmp_path)
    code = """
import importlib.util, json, sys
from pathlib import Path
sys.path.insert(0, sys.argv[1])
argv = json.loads(sys.argv[2]); study = Path(argv[argv.index('--study-checkout')+1])
sys.path.append(str(study))
spec = importlib.util.spec_from_file_location('study_alias', study / 'scripts' / sys.argv[3])
module = importlib.util.module_from_spec(spec); sys.modules['study_alias'] = module
spec.loader.exec_module(module)
from scripts import compare_satellite_nowcast as cli
assert not cli.PREIMPORTED_IMPLEMENTATIONS
raise SystemExit(cli.main(argv))
"""
    run = run_cli_probe(case, runtime, code, name)
    assert run.returncode == 2 and "requires a fresh CLI process" in run.stderr, run.stdout + run.stderr
    assert not case.output.exists()


@pytest.mark.parametrize("mode", ["script", "twice"])
@pytest.mark.parametrize("input_mode", ["export", "live"])
def test_genuine_fresh_cli_and_two_trusted_main_calls_keep_three_real_pairs(tmp_path, mode, input_mode):
    case, runtime = live_cli_case(tmp_path) if input_mode == "live" else isolated_cli_case(tmp_path)
    if mode == "script":
        run = subprocess.run([sys.executable, "-I", "-B", str(runtime / "scripts/compare_satellite_nowcast.py"), *case.args],
                             capture_output=True, text=True, timeout=30)
    else:
        code = """
import json, sys
from pathlib import Path
sys.path.insert(0, sys.argv[1])
from scripts import compare_satellite_nowcast as cli
assert not cli.PREIMPORTED_IMPLEMENTATIONS
argv = json.loads(sys.argv[2]); output = Path(argv[-1])
assert cli.main(argv) == 0
argv[-1] = str(output.with_name('second.json'))
assert cli.main(argv) == 0
first, second = (json.loads(p.read_bytes()) for p in (output, Path(argv[-1])))
assert first['tasks'] == second['tasks'] and first['strata'] == second['strata']
"""
        run = run_cli_probe(case, runtime, code)
    assert run.returncode == 0, run.stdout + run.stderr
    report = json.loads(case.output.read_bytes())
    assert sum(bool(t["metrics"]["baseline"]["count"]) for t in report["tasks"]) == 3
    assert report["input_sha256"]["actual_captures"] == hashlib.sha256(case.raw_a).hexdigest()


def test_preloaded_pure_archive_and_monitor_api_remain_usable(tmp_path):
    from tests.test_mtg_monitor import inputs

    case, runtime = isolated_cli_case(tmp_path)
    shutil.copyfile(cli.ROOT / "scripts/monitor_mtg_shade.py", runtime / "scripts/monitor_mtg_shade.py")
    code = """
import json, sys
from pathlib import Path
sys.path.insert(0, sys.argv[1])
from scripts.monitor_mtg_shade import monitor
from scripts import compare_satellite_nowcast as cli
assert cli.PREIMPORTED_IMPLEMENTATIONS
argv = json.loads(sys.argv[2])
assert len(cli.forecast_events(Path(argv[argv.index('--forecast-originals')+1]), 'synthetic')) == 1
assert cli.read_json(Path(argv[0]))['origins']
plan, events, measured = json.loads(sys.argv[3])
report = monitor(plan, events, measured)
assert report['support_groups']['partial']['paired_tasks'] == 1
assert cli.main(argv) == 2
"""
    run = run_cli_probe(case, runtime, code, json.dumps(inputs()))
    assert run.returncode == 0 and "requires a fresh CLI process" in run.stderr, run.stdout + run.stderr
    assert not case.output.exists()
