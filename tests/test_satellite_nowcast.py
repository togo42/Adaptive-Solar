"""Synthetic mechanism tests, explicitly NOT satellite forecast skill evidence."""
from copy import deepcopy
from dataclasses import replace
from datetime import UTC, datetime, timedelta
import base64
import gzip
import hashlib
import json
from math import exp
from pathlib import Path
from types import SimpleNamespace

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


def test_cli_runs_empty_prospective_schedule_and_protects_existing_output(tmp_path, site, monkeypatch):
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
                                                                  change_during_read, source_kind):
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
    monkeypatch.setattr(cli, "study_reader", lambda _: reader)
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
