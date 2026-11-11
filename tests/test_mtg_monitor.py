"""Compact shade monitoring compares whole common support and retains losses."""
from copy import deepcopy
from dataclasses import replace
from datetime import timedelta
import hashlib
from itertools import product
import json

import pytest

from custom_components.adaptive_solar.const import MEASUREMENT_CONTRACT
from custom_components.adaptive_solar.core.archive import ArchiveJournal, ArchiveStore, canonical_bytes
from custom_components.adaptive_solar.core.models import InverterConfig, SiteConfig, StringConfig
from custom_components.adaptive_solar.core.replay import timestamp
from custom_components.adaptive_solar.core.shading import BeamShadeTable
from custom_components.adaptive_solar.snapshots import config_fingerprints
from scripts.monitor_mtg_shade import ARMS, _prediction, main, monitor


def inputs():
    site = SiteConfig(52, 13, "Europe/Berlin", (StringConfig("s", "dc", 5, 30, 180),),
                      (InverterConfig("dc", max_output_kw=5, output_type="dc",
                                      energy_entity_id="sensor.synthetic_energy"),))
    plan = {"schema": "mtg-shade-monitor-plan-v1", "as_of": "2026-11-08T12:00:00+00:00", "tasks": [
        {"cutoff": "2026-11-08T09:00:00+00:00", "start": "2026-11-08T09:00:00+00:00",
         "end": "2026-11-08T10:00:00+00:00", "inverter_id": "dc",
         "history_fingerprint": config_fingerprints(site)[1]}]}
    points = [{"start": "2026-11-08T09:00:00+00:00", "end": "2026-11-08T10:00:00+00:00", "power_w": 1000, "inverter_id": "dc"}]
    event = {"received_at": "2026-11-08T08:59:00+00:00", "sequence": 1, "event_id": "original",
        "payload": {"issued_at": "2026-11-08T08:58:59+00:00", "site": site.to_dict(),
            "software": {"source_sha256": "a" * 64},
            "mtg_shade": {"inverter_id": "dc", "configuration": {"inverter_id": "dc"},
                "output_type": "dc", "measurement_boundary": "dc_charge_controller_output", "arms": {
                name: {"points": deepcopy(points), "table": BeamShadeTable().to_dict(),
                       "windows": BeamShadeTable().window_diagnostics("dc", as_of=timestamp(plan["tasks"][0]["cutoff"])),
                       "decision": None if name == "no_profile" else {"accepted": False}}
                for name in ARMS}}}}
    intervals = [{"start": "2026-11-08T09:00:00+00:00", "end": "2026-11-08T09:30:00+00:00",
                  "energy_kwh": .5, "observed_at": "2026-11-08T09:30:00+00:00", "inverter_id": "dc",
                  "measurement_contract": MEASUREMENT_CONTRACT, "continuity_id": "before"},
                 {"start": "2026-11-08T09:31:00+00:00", "end": "2026-11-08T10:00:00+00:00",
                  "energy_kwh": 29 / 60, "observed_at": "2026-11-08T10:00:00+00:00", "inverter_id": "dc",
                  "measurement_contract": MEASUREMENT_CONTRACT, "continuity_id": "after", "boundary_reason": "recovery"}]
    for row in intervals:
        row["source_binding"] = {"schema": 1, "energy_entity_id": "sensor.synthetic_energy",
                                 "config_sha256": hashlib.sha256(canonical_bytes(site.to_dict())).hexdigest(),
                                 "producer_sha256": "a" * 64}
    return plan, [event], {"captured_at": plan["as_of"], "intervals": intervals}


def test_partial_support_retains_native_energy_duration_and_freezes_tables():
    plan, events, measured = inputs()
    before = deepcopy((plan, events, measured))
    report = monitor(plan, events, measured)
    row = report["rows"][0]
    assert row["status"] == "partial_support"
    assert row["primary_support_eligible"]
    assert row["measured_seconds"] == 3540
    assert row["missing_seconds"] == 60
    assert row["coverage"] == pytest.approx(59 / 60)
    assert row["actual_kwh"] == pytest.approx(59 / 60)
    assert row["arms"]["output_mtg"]["power_mae_w"] == pytest.approx(0)
    assert report["support_groups"]["partial"]["comparisons"]["output_raw"] == {"wins": 0, "losses": 0, "ties": 1}
    assert report["support_groups"]["primary"]["paired_tasks"] == 1
    assert report["support_groups"]["complete"]["paired_tasks"] == 0
    assert (plan, events, measured) == before


def test_loss_is_reported_and_native_crossing_delta_is_not_split():
    plan, events, measured = inputs()
    events[0]["payload"]["mtg_shade"]["arms"]["output_mtg"]["points"][0]["power_w"] = 500
    row = monitor(plan, events, measured)
    assert row["support_groups"]["partial"]["comparisons"]["output_raw"]["losses"] == 1
    measured["intervals"][0]["start"] = "2026-11-08T08:59:00+00:00"
    row = monitor(plan, events, measured)["rows"][0]
    assert not row["primary_support_eligible"]
    assert row["actual_kwh"] == pytest.approx(29 / 60)
    assert row["measured_seconds"] == 29 * 60


def test_latest_forecast_without_mtg_does_not_rescue_old_success():
    plan, events, measured = inputs()
    newer = deepcopy(events[0])
    newer.update(received_at="2026-11-08T09:00:00+00:00", sequence=2)
    newer["payload"].pop("mtg_shade")
    report = monitor(plan, [*events, newer], measured)
    assert report["paired_tasks"] == 0
    assert report["rows"][0]["status"] == "latest_forecast_has_no_mtg_arms"


def test_future_measurement_capture_cannot_backdate_availability():
    plan, events, measured = inputs()
    measured["captured_at"] = "2026-11-08T12:00:01+00:00"
    with pytest.raises(ValueError, match="captured after"):
        monitor(plan, events, measured)


def test_future_origins_remain_in_planned_denominator_without_scoring():
    plan, events, measured = inputs()
    plan["tasks"][0].update(cutoff="2026-11-09T09:00:00+00:00", start="2026-11-09T09:00:00+00:00",
                             end="2026-11-09T10:00:00+00:00")
    result = monitor(plan, events, measured)
    assert result["planned_tasks"] == 1
    assert result["paired_tasks"] == 0
    assert result["rows"][0]["status"] == "origin_not_reached"


@pytest.mark.parametrize("coalesced", [False, True])
def test_future_native_receipt_is_not_scored_even_in_an_earlier_capture(coalesced):
    plan, events, measured = inputs()
    part = measured["intervals"][0]
    part["observed_at"] = "2026-11-08T12:00:01+00:00"
    if coalesced:
        part["measurement_parts"] = [[part[key] for key in ("start", "end", "observed_at", "energy_kwh")]]
    row = monitor(plan, events, measured)["rows"][0]
    assert "observation_not_yet_available" in row["measurement_reasons"]
    assert row["measured_seconds"] == 29 * 60
    assert row["actual_kwh"] == pytest.approx(29 / 60)
    assert not row["primary_support_eligible"]


@pytest.mark.parametrize("gap,eligible", [(288, True), (289, False)])
def test_restday_primary_support_respects_absolute_single_gap_budget(gap, eligible):
    plan, events, measured = inputs()
    start = timestamp(plan["tasks"][0]["start"])
    end = start + timedelta(hours=3)
    plan["tasks"][0]["end"] = end.isoformat()
    for arm in events[0]["payload"]["mtg_shade"]["arms"].values():
        arm["points"][0]["end"] = end.isoformat()
    prototype = measured["intervals"][0]
    measured["intervals"] = []
    for a, stop, phase in ((start, start + timedelta(hours=1), "before"),
                           (start + timedelta(hours=1, seconds=gap), end, "after")):
        while a < stop:
            b = min(a + timedelta(minutes=1), stop)
            measured["intervals"].append({**prototype, "start": a.isoformat(), "end": b.isoformat(),
                "observed_at": b.isoformat(), "energy_kwh": (b - a).total_seconds() / 3600,
                "continuity_id": phase})
            a = b
    row = monitor(plan, events, measured)["rows"][0]
    assert row["primary_support_eligible"] is eligible
    assert row["missing_seconds"] >= gap
    if eligible:
        assert row["measured_seconds"] == 10800 - gap
        assert row["actual_kwh"] == pytest.approx((10800 - gap) / 3600)


def test_complete_primary_partial_counters_keep_symmetric_losses_and_gains_separate():
    plan, events, measured = inputs()
    # Three distinct target windows: complete win, eligible partial loss and
    # low-coverage partial win. Missing energy is not invented in any group.
    start = timestamp(plan["tasks"][0]["start"])
    end = start + timedelta(hours=3)
    plan["as_of"] = measured["captured_at"] = end.isoformat()
    task = plan["tasks"][0]
    plan["tasks"] = [{**task, "start": (start + timedelta(hours=i)).isoformat(),
                      "end": (start + timedelta(hours=i + 1)).isoformat()} for i in range(3)]
    prototype = measured["intervals"][0]
    measured["intervals"] = []
    for i, minutes in enumerate((60, 59, 30)):
        a = start + timedelta(hours=i)
        b = a + timedelta(minutes=minutes)
        measured["intervals"].append({**prototype, "start": a.isoformat(), "end": b.isoformat(),
                                       "observed_at": b.isoformat(), "energy_kwh": minutes / 60})
    for name, arm in events[0]["payload"]["mtg_shade"]["arms"].items():
        powers = (1000, 500, 1000) if name == "output_mtg" else (500, 1000, 500)
        arm["points"] = [{"start": task["start"], "end": task["end"], "power_w": power, "inverter_id": "dc"}
                         for task, power in zip(plan["tasks"], powers)]
    report = monitor(plan, events, measured)
    assert report["paired_tasks"] == 3
    assert "comparisons" not in report  # No mixed-support headline win count.
    expected = {"complete": (1, 1, 0), "primary": (2, 1, 1), "partial": (2, 1, 1)}
    for group, (paired, wins, losses) in expected.items():
        summary = report["support_groups"][group]
        assert summary["paired_tasks"] == paired
        for reference in ("no_profile", "output_raw"):
            assert summary["comparisons"][reference] == {"wins": wins, "losses": losses, "ties": 0}
    partial = report["support_groups"]["partial"]
    assert partial["scores"]["output_mtg"]["task_energy_mae_kwh"] == pytest.approx(59 / 240)
    assert partial["scores"]["output_raw"]["task_energy_mae_kwh"] == pytest.approx(.125)
    assert report["statistical_acceptance"] == "not_evaluated"


@pytest.mark.parametrize("minutes,eligible", [(29, False), (30, True)])
def test_primary_support_requires_minimum_original_target_duration(minutes, eligible):
    plan, events, measured = inputs()
    end = timestamp(plan["tasks"][0]["start"]) + timedelta(minutes=minutes)
    plan["tasks"][0]["end"] = end.isoformat()
    part = measured["intervals"][0]
    measured["intervals"] = [{**part, "end": end.isoformat(), "observed_at": end.isoformat(),
                              "energy_kwh": minutes / 60}]
    result = monitor(plan, events, measured)
    assert result["rows"][0]["status"] == "complete"
    assert result["rows"][0]["primary_support_eligible"] is eligible


def test_cli_reads_real_hash_originals_and_publishes_separate_partial_scores(tmp_path, monkeypatch):
    plan, events, measured = inputs()
    journal = ArchiveJournal(tmp_path / "journal")
    journal.append("forecast_issued", events[0]["payload"], timestamp(events[0]["received_at"]), "original")
    store = ArchiveStore(tmp_path / "archive")
    store.ingest_page("test", journal.page())
    originals = tmp_path / "archive/originals"
    before = {path: path.read_bytes() for path in originals.rglob("*.gz")}
    monkeypatch.setattr(ArchiveStore, "__init__", lambda *_: pytest.fail("Monitor must not open a writable archive"))
    plan_path, measured_path, output = (tmp_path / name for name in ("plan.json", "measurements.json", "report.json"))
    plan_path.write_text(json.dumps(plan))
    measured_path.write_text(json.dumps(measured))
    assert main([str(plan_path), "--forecast-originals", str(originals), "--source", "test",
                 "--measurements", str(measured_path), "--output", str(output)]) == 0
    result = json.loads(output.read_text())
    assert result["support_groups"]["complete"]["paired_tasks"] == 0
    assert result["support_groups"]["partial"]["paired_tasks"] == 1
    assert result["rows"][0]["actual_kwh"] == pytest.approx(59 / 60)
    assert before == {path: path.read_bytes() for path in originals.rglob("*.gz")}


@pytest.mark.parametrize("split_forecast", [False, True])
def test_whole_native_delta_error_does_not_invent_measurements_at_forecast_boundaries(split_forecast):
    plan, events, measured = inputs()
    start = timestamp(plan["tasks"][0]["start"])
    end = start + timedelta(minutes=10)
    plan["tasks"][0]["end"] = end.isoformat()
    prototype = measured["intervals"][0]
    measured["intervals"] = [{**prototype, "end": end.isoformat(), "observed_at": end.isoformat(), "energy_kwh": .25}]
    middle = start + timedelta(minutes=5)
    curve = ([(start, middle, 0), (middle, end, 3000)] if split_forecast else [(start, end, 1500)])
    for arm in events[0]["payload"]["mtg_shade"]["arms"].values():
        arm["points"] = [{"start": a.isoformat(), "end": b.isoformat(), "power_w": value, "inverter_id": "dc"} for a, b, value in curve]
    before = deepcopy((plan, events, measured))
    report = monitor(plan, events, measured)
    assert report["rows"][0]["status"] == "complete"
    for value in report["rows"][0]["arms"].values():
        assert value["forecast_kwh"] == pytest.approx(.25)
        assert value["energy_bias_kwh"] == pytest.approx(0)
        assert value["power_mae_w"] == value["power_rmse_w"] == pytest.approx(0)
    assert (plan, events, measured) == before


def test_distinct_native_delta_errors_keep_absolute_squared_and_duration_weights():
    start = timestamp("2026-11-08T09:00:00+00:00")
    points = [{"start": (start + timedelta(minutes=a)).isoformat(),
               "end": (start + timedelta(minutes=b)).isoformat(), "power_w": power, "inverter_id": "dc"}
              for a, b, power in ((0, 5, 0), (5, 10, 2000), (10, 30, 1000))]
    result = _prediction(points, [(start, start + timedelta(minutes=10), 500),
                                  (start + timedelta(minutes=10), start + timedelta(minutes=30), 2000)])
    assert result["forecast_kwh"] == pytest.approx(.5)
    assert result["power_mae_w"] == pytest.approx((500 * 600 + 1000 * 1200) / 1800)
    assert result["power_rmse_w"] == pytest.approx(((500 ** 2 * 600 + 1000 ** 2 * 1200) / 1800) ** .5)
    # Only forecast energy can be integrated: a missing interior cell means
    # the indivisible original delta cannot be compared at all.
    assert _prediction(points[1:], [(start, start + timedelta(minutes=10), 500)]) is None


@pytest.mark.parametrize("coalesced", [False, True])
def test_original_measurement_parts_keep_their_own_errors_after_coalescing(coalesced):
    plan, events, measured = inputs()
    start = timestamp(plan["tasks"][0]["start"])
    middle, end = start + timedelta(minutes=5), start + timedelta(minutes=10)
    plan["tasks"][0]["end"] = end.isoformat()
    template = measured["intervals"][0]
    pieces = [{**template, "start": a.isoformat(), "end": b.isoformat(), "observed_at": b.isoformat(),
               "energy_kwh": .125, "continuity_id": "native"} for a, b in ((start, middle), (middle, end))]
    measured["intervals"] = pieces
    if coalesced:
        measured["intervals"] = [{**pieces[0], "end": end.isoformat(), "observed_at": end.isoformat(), "energy_kwh": .25,
                                  "measurement_parts": [[p[key] for key in ("start", "end", "observed_at", "energy_kwh")]
                                                        for p in pieces]}]
    for arm in events[0]["payload"]["mtg_shade"]["arms"].values():
        arm["points"] = [{"start": a.isoformat(), "end": b.isoformat(), "power_w": power, "inverter_id": "dc"}
                         for a, b, power in ((start, middle, 0), (middle, end, 3000))]
    result = monitor(plan, events, measured)
    for value in result["rows"][0]["arms"].values():
        assert value["energy_bias_kwh"] == pytest.approx(0)
        assert value["power_mae_w"] == value["power_rmse_w"] == pytest.approx(1500)


@pytest.mark.parametrize("field,value", [("schema", 2), ("schema", True), ("energy_entity_id", "sensor.other"),
                                        ("config_sha256", "b" * 64), ("producer_sha256", "b" * 64)])
def test_explicit_source_pin_contradictions_cannot_form_a_pair(field, value):
    plan, events, measured = inputs()
    for part in measured["intervals"]:
        part["source_binding"][field] = value
    result = monitor(plan, events, measured)
    assert result["paired_tasks"] == 0
    row = result["rows"][0]
    assert row["status"] == "contradictory_measurement_identity"
    assert row["measurement_identity_counts"] == {"contradictory": 2}
    assert "contradictory_interval_source_binding" in row["measurement_reasons"]


@pytest.mark.parametrize("field", ["all", "schema", "energy_entity_id", "config_sha256", "producer_sha256"])
def test_missing_source_pin_evidence_remains_unknown_and_unpaired(field):
    plan, events, measured = inputs()
    for part in measured["intervals"]:
        if field == "all":
            del part["source_binding"]
        else:
            del part["source_binding"][field]
    row = monitor(plan, events, measured)["rows"][0]
    assert row["status"] == "unknown_measurement_identity"
    assert row["measurement_identity_counts"] == {"unknown": 2}
    assert row["arms"] == {}


@pytest.mark.parametrize("binding", [None, False, [], "unknown"])
def test_malformed_explicit_source_bindings_are_contradictions(binding):
    plan, events, measured = inputs()
    for part in measured["intervals"]:
        part["source_binding"] = binding
    row = monitor(plan, events, measured)["rows"][0]
    assert row["status"] == "contradictory_measurement_identity"
    assert "invalid_interval_source_binding" in row["measurement_reasons"]


@pytest.mark.parametrize("missing", [False, True])
def test_rejected_whole_source_delta_does_not_erase_independent_bound_support(missing):
    plan, events, measured = inputs()
    if missing:
        measured["intervals"][1].pop("source_binding")
    else:
        measured["intervals"][1]["source_binding"]["energy_entity_id"] = "sensor.other"
    row = monitor(plan, events, measured)["rows"][0]
    assert row["status"] == "partial_support"
    assert row["measured_seconds"] == 1800
    assert row["actual_kwh"] == .5
    assert row["measurement_identity_counts"] == {"matched": 1, "unknown" if missing else "contradictory": 1}
    assert not row["primary_support_eligible"]


@pytest.mark.parametrize("changed", ["latitude", "energy", "cap", "geometry"])
def test_latest_site_or_meter_change_never_rescues_an_older_matching_forecast(changed):
    plan, events, measured = inputs()
    newer = deepcopy(events[0])
    newer.update(received_at=plan["tasks"][0]["cutoff"], sequence=2, event_id="latest_other_identity")
    site = SiteConfig.from_dict(newer["payload"]["site"])
    if changed == "latitude":
        site = replace(site, latitude=53)
    elif changed == "energy":
        site = replace(site, inverters=(replace(site.inverters[0], energy_entity_id="sensor.other"),))
    elif changed == "cap":
        site = replace(site, inverters=(replace(site.inverters[0], max_output_kw=4),))
    else:
        site = replace(site, strings=(replace(site.strings[0], tilt_deg=40),))
    newer["payload"]["site"] = site.to_dict()
    result = monitor(plan, [events[0], newer], measured)
    assert result["paired_tasks"] == 0
    assert result["rows"][0]["event_id"] == "latest_other_identity"
    assert result["rows"][0]["status"] == "contradictory_forecast_measurement_identity"


def test_missing_planned_physical_identity_is_not_inferred_from_a_successful_pair():
    plan, events, measured = inputs()
    del plan["tasks"][0]["history_fingerprint"]
    row = monitor(plan, events, measured)["rows"][0]
    assert row["status"] == "unknown_planned_measurement_identity"
    assert row["arms"] == {}


@pytest.mark.parametrize("value", [False, [], "a", "Z" * 64])
def test_malformed_planned_physical_identity_fails_input_validation(value):
    plan, events, measured = inputs()
    plan["tasks"][0]["history_fingerprint"] = value
    with pytest.raises(ValueError, match="physical history fingerprint"):
        monitor(plan, events, measured)


@pytest.mark.parametrize("missing", ["energy_entity", "software"])
def test_missing_forecast_measurement_provenance_remains_unknown(missing):
    plan, events, measured = inputs()
    if missing == "software":
        events[0]["payload"].pop("software")
    else:
        site = SiteConfig.from_dict(events[0]["payload"]["site"])
        site = replace(site, inverters=(replace(site.inverters[0], energy_entity_id=None),))
        events[0]["payload"]["site"] = site.to_dict()
        plan["tasks"][0]["history_fingerprint"] = config_fingerprints(site)[1]
    row = monitor(plan, events, measured)["rows"][0]
    assert row["status"] == "unknown_forecast_measurement_identity"
    assert row["arms"] == {}


def test_future_or_unrelated_source_contradictions_do_not_invalidate_past_support():
    plan, events, measured = inputs()
    future = deepcopy(measured["intervals"][0])
    future["observed_at"] = "2026-11-08T12:00:01+00:00"
    future["source_binding"]["energy_entity_id"] = "sensor.other"
    unrelated = deepcopy(future)
    unrelated.update(start="2026-11-08T07:00:00+00:00", end="2026-11-08T08:00:00+00:00",
                     observed_at="2026-11-08T08:00:00+00:00")
    measured["intervals"].extend((future, unrelated))
    row = monitor(plan, events, measured)["rows"][0]
    assert row["status"] == "partial_support"
    assert row["measurement_identity_counts"] == {"matched": 2}
    assert row["measurement_identity_reasons"] == []
    assert row["actual_kwh"] == pytest.approx(59 / 60)


def bind_site(plan, events, measured, site):
    events[0]["payload"]["site"] = site.to_dict()
    target = next((inv for inv in site.inverters if inv.id == plan["tasks"][0]["inverter_id"]), None)
    if target is not None:
        events[0]["payload"]["mtg_shade"].update(output_type=target.output_type,
                                                   measurement_boundary=target.measurement_boundary)
    plan["tasks"][0]["history_fingerprint"] = config_fingerprints(site)[1]
    for part in measured["intervals"]:
        part["source_binding"]["config_sha256"] = hashlib.sha256(canonical_bytes(site.to_dict())).hexdigest()


@pytest.mark.parametrize("change", ["removed", "renamed"])
@pytest.mark.parametrize("future", [False, True])
def test_stage_presence_is_checked_after_latest_source_attempt_without_old_rescue(change, future):
    plan, events, measured = inputs()
    original = SiteConfig.from_dict(events[0]["payload"]["site"])
    if change == "removed":
        other = InverterConfig("other", max_output_kw=5, output_type="dc", energy_entity_id="sensor.other")
        other_string = StringConfig("other", "other", 5, 30, 180)
        original = replace(original, inverters=(*original.inverters, other), strings=(*original.strings, other_string))
        bind_site(plan, events, measured, original)
        changed = replace(original, inverters=(other,), strings=(other_string,))
    else:
        changed = replace(original, inverters=(replace(original.inverters[0], id="renamed"),),
                          strings=(replace(original.strings[0], inverter_id="renamed"),))
    newer = deepcopy(events[0])
    cutoff = timestamp(plan["tasks"][0]["cutoff"])
    newer.update(event_id="removed_or_renamed", sequence=2,
                 received_at=(cutoff + timedelta(seconds=int(future))).isoformat())
    newer["payload"]["site"] = changed.to_dict()
    result = monitor(plan, [newer, events[0]], measured)
    row = result["rows"][0]
    assert row["event_id"] == ("original" if future else "removed_or_renamed")
    assert result["paired_tasks"] == int(future)
    if not future:
        assert row["status"] == "latest_forecast_has_no_target_stage"
        assert row["arms"] == {}


def test_nonexistent_planned_stage_is_explicitly_unpaired():
    plan, events, measured = inputs()
    plan["tasks"][0]["inverter_id"] = "nonexistent"
    row = monitor(plan, events, measured)["rows"][0]
    assert row["event_id"] == "original"
    assert row["status"] == "latest_forecast_has_no_target_stage"
    assert row["arms"] == {}


@pytest.mark.parametrize("invalid", [None, False, [], "", " dc"])
def test_invalid_planned_stage_identifier_fails_input_validation(invalid):
    plan, events, measured = inputs()
    plan["tasks"][0]["inverter_id"] = invalid
    with pytest.raises(ValueError, match="fixed forecast task"):
        monitor(plan, events, measured)


def test_duplicate_stage_configuration_is_rejected_without_old_forecast_rescue():
    plan, events, measured = inputs()
    newer = deepcopy(events[0])
    newer.update(received_at=plan["tasks"][0]["cutoff"], sequence=2, event_id="duplicate_stages")
    newer["payload"]["site"]["inverters"].append(deepcopy(newer["payload"]["site"]["inverters"][0]))
    with pytest.raises(ValueError):
        monitor(plan, [events[0], newer], measured)


def cap_inputs(output_type="dc", shape="native", energy=1):
    plan, events, measured = inputs()
    site = SiteConfig.from_dict(events[0]["payload"]["site"])
    site = replace(site, inverters=(InverterConfig("dc", max_output_kw=5, output_type=output_type,
                                                  energy_entity_id="sensor.synthetic_energy"),))
    bind_site(plan, events, measured, site)
    part = {**measured["intervals"][0], "end": plan["tasks"][0]["end"],
            "observed_at": plan["tasks"][0]["end"], "energy_kwh": energy}
    if shape == "opaque":
        for field in ("measurement_contract", "continuity_id", "boundary_reason"):
            part.pop(field, None)
    elif shape == "coalesced":
        middle = timestamp(part["start"]) + timedelta(minutes=30)
        part["measurement_parts"] = [[part["start"], middle.isoformat(), middle.isoformat(), energy / 2],
                                     [middle.isoformat(), part["end"], part["end"], energy / 2]]
    measured["intervals"] = [part]
    return plan, events, measured


@pytest.mark.parametrize("output_type", ["ac", "dc"])
@pytest.mark.parametrize("shape", ["opaque", "native", "coalesced"])
@pytest.mark.parametrize("energy,accepted", [(5.5, True), (5.50000001, False), (10, False)])
def test_each_whole_measurement_respects_exact_bound_output_cap_without_clipping(output_type, shape, energy, accepted):
    plan, events, measured = cap_inputs(output_type, shape, energy)
    before = deepcopy(measured)
    result = monitor(plan, events, measured)
    row = result["rows"][0]
    assert result["paired_tasks"] == int(accepted)
    if accepted:
        assert row["status"] == "complete" and row["primary_support_eligible"]
        assert row["actual_kwh"] == energy
        assert row["measurement_energy_rejections"] == 0
    else:
        assert row["status"] == "implausible_measurements"
        assert row["measurement_energy_rejections"] == (2 if shape == "coalesced" else 1)
        assert "energy_above_bound_output_cap" in row["measurement_reasons"]
        assert row["arms"] == {}
    assert measured == before


@pytest.mark.parametrize("shape", ["opaque", "native", "coalesced"])
@pytest.mark.parametrize("energy", [-.1, float("nan"), float("inf"), True, False])
def test_corrupt_numeric_energy_is_rejected_before_any_scores(shape, energy):
    plan, events, measured = cap_inputs(shape=shape)
    measured["intervals"][0]["energy_kwh"] = energy
    with pytest.raises(ValueError):
        monitor(plan, events, measured)


def test_overcap_native_part_cannot_hide_inside_a_plausible_coalesced_mean():
    plan, events, measured = cap_inputs(shape="coalesced")
    part = measured["intervals"][0]
    middle = timestamp(part["start"]) + timedelta(minutes=1)
    part["measurement_parts"] = [[part["start"], middle.isoformat(), middle.isoformat(), .2],
                                 [middle.isoformat(), part["end"], part["end"], .8]]
    before = deepcopy(measured)
    row = monitor(plan, events, measured)["rows"][0]
    assert row["status"] == "partial_support" and row["primary_support_eligible"]
    assert row["measurement_energy_rejections"] == 1
    assert row["measured_seconds"] == 3540
    assert row["actual_kwh"] == .8
    assert "energy_above_bound_output_cap" in row["measurement_reasons"]
    assert measured == before


def test_identical_native_duplicates_do_not_double_count_measured_duration_or_energy():
    plan, events, measured = cap_inputs()
    measured["intervals"].append(deepcopy(measured["intervals"][0]))
    events[0]["generation"] = "same-generation"
    result = monitor(plan, [events[0], deepcopy(events[0])], measured)
    row = result["rows"][0]
    assert row["status"] == "complete"
    assert row["measured_seconds"] == 3600
    assert row["actual_kwh"] == 1


@pytest.mark.parametrize("invalid_energy", [2, 10])
@pytest.mark.parametrize("reverse", [False, True])
def test_conflicting_measurements_cannot_rescue_the_older_valid_value_after_cap_exclusion(invalid_energy, reverse):
    plan, events, measured = cap_inputs()
    measured["intervals"].append({**deepcopy(measured["intervals"][0]), "energy_kwh": invalid_energy})
    if reverse:
        measured["intervals"].reverse()
    result = monitor(plan, events, measured)
    row = result["rows"][0]
    assert result["paired_tasks"] == 0
    assert "overlapping_measurements" in row["measurement_reasons"]
    assert row["arms"] == {}


@pytest.mark.parametrize("overcap", [False, True])
def test_crossing_delta_uses_its_whole_duration_for_cap_and_is_never_clipped_to_target(overcap):
    plan, events, measured = cap_inputs()
    start = timestamp(plan["tasks"][0]["start"])
    middle = start + timedelta(minutes=1)
    template = measured["intervals"][0]
    measured["intervals"] = [
        {**deepcopy(template), "start": (start - timedelta(minutes=1)).isoformat(), "end": middle.isoformat(),
         "observed_at": middle.isoformat(), "energy_kwh": 5000 * 1.1 * 120 / 3600000 + int(overcap) * .001},
        {**deepcopy(template), "start": middle.isoformat(), "energy_kwh": 59 / 60},
    ]
    row = monitor(plan, events, measured)["rows"][0]
    assert row["status"] == "partial_support"
    assert row["measurement_energy_rejections"] == int(overcap)
    assert row["measured_seconds"] == 3540
    assert row["actual_kwh"] == pytest.approx(59 / 60)


def test_future_overcap_revision_cannot_revoke_available_native_support():
    plan, events, measured = cap_inputs()
    future = {**deepcopy(measured["intervals"][0]), "energy_kwh": 10,
              "observed_at": "2026-11-08T12:00:01+00:00"}
    measured["intervals"].append(future)
    row = monitor(plan, events, measured)["rows"][0]
    assert row["status"] == "complete"
    assert row["measurement_energy_rejections"] == 0
    assert row["actual_kwh"] == 1


@pytest.mark.parametrize("name", ARMS)
@pytest.mark.parametrize("mode", ["overlapping", "complementary", "foreign_only"])
def test_foreign_arm_points_never_overlap_or_complete_the_selected_stage_support(name, mode):
    plan, events, measured = inputs()
    arm = events[0]["payload"]["mtg_shade"]["arms"][name]
    foreign = {**deepcopy(arm["points"][0]), "inverter_id": "other", "power_w": 9000}
    if mode == "complementary":
        arm["points"][0]["end"] = "2026-11-08T09:30:00+00:00"
        foreign["start"] = "2026-11-08T09:30:00+00:00"
    if mode == "foreign_only":
        arm["points"] = []
    arm["points"].append(foreign)
    before = deepcopy((plan, events, measured))
    result = monitor(plan, events, measured)
    row = result["rows"][0]
    assert row["foreign_arm_points"][name] == 1
    assert result["paired_tasks"] == int(mode != "foreign_only")
    if mode != "foreign_only":
        assert row["status"] == "partial_support"
        assert row["arms"][name]["power_mae_w"] == pytest.approx(0)
        assert row["arms"][name]["forecast_kwh"] == pytest.approx(59 / 60 if mode == "overlapping" else .5)
    else:
        assert row["status"] == "missing_common_forecast_support"
        assert row["arms"] == {}
    assert (plan, events, measured) == before


@pytest.mark.parametrize("name", ARMS)
@pytest.mark.parametrize("identity", [None, False, 0, [], {}, "", " dc", "dc "])
def test_each_arm_requires_an_explicit_valid_point_stage_id(name, identity):
    plan, events, measured = inputs()
    point = events[0]["payload"]["mtg_shade"]["arms"][name]["points"][0]
    if identity is None:
        del point["inverter_id"]
    else:
        point["inverter_id"] = identity
    with pytest.raises(ValueError, match="explicit stage IDs"):
        monitor(plan, events, measured)


def test_duplicate_target_cells_remain_ambiguous_after_foreign_stage_filtering():
    plan, events, measured = inputs()
    arm = events[0]["payload"]["mtg_shade"]["arms"]["output_mtg"]
    arm["points"].extend((deepcopy(arm["points"][0]), {**arm["points"][0], "inverter_id": "other"}))
    with pytest.raises(ValueError, match="ambiguous forecast interval support"):
        monitor(plan, events, measured)


@pytest.mark.parametrize("where", ["configuration", "arm", "windows", "decision", "nested_window", "nested_decision"])
def test_explicit_foreign_metadata_identity_is_not_published_as_target_evidence(where):
    plan, events, measured = inputs()
    mtg = events[0]["payload"]["mtg_shade"]
    arm = mtg["arms"]["output_mtg"]
    if where == "configuration":
        mtg[where]["inverter_id"] = "other"
    elif where == "arm":
        arm["inverter_id"] = "other"
    elif where.startswith("nested_"):
        arm["windows" if where == "nested_window" else "decision"]["nested"] = [{"inverter_id": "other"}]
    else:
        arm[where]["inverter_id"] = "other"
    with pytest.raises(ValueError, match="contradictory MTG metadata stage"):
        monitor(plan, events, measured)


@pytest.mark.parametrize("field", ["inverters", "released", "unqualified_legacy"])
def test_foreign_stage_table_membership_cannot_be_attached_to_target_arm(field):
    plan, events, measured = inputs()
    events[0]["payload"]["mtg_shade"]["arms"]["output_mtg"]["table"][field] = {"other": {}}
    with pytest.raises(ValueError, match="contradictory MTG table stage"):
        monitor(plan, events, measured)


@pytest.mark.parametrize("field,value", [("output_type", "ac"), ("measurement_boundary", "ac_inverter_output")])
def test_top_level_mtg_output_identity_must_match_the_bound_forecast_stage(field, value):
    plan, events, measured = inputs()
    events[0]["payload"]["mtg_shade"][field] = value
    with pytest.raises(ValueError, match="contradictory MTG output boundary"):
        monitor(plan, events, measured)


def test_unscored_multistage_raw_checkpoint_does_not_masquerade_as_arm_metadata():
    plan, events, measured = inputs()
    mtg = events[0]["payload"]["mtg_shade"]
    mtg["raw_result"] = {"points": [{"inverter_id": "other", "power_w": 9000}]}
    result = monitor(plan, events, measured)
    assert result["paired_tasks"] == 1
    assert result["rows"][0]["foreign_arm_points"] == dict.fromkeys(ARMS, 0)


def quarter_inputs(shape="native"):
    plan, events, measured = cap_inputs()
    start = timestamp(plan["tasks"][0]["start"])
    template = measured["intervals"][0]
    pieces = [{**deepcopy(template), "start": (start + timedelta(minutes=15 * index)).isoformat(),
               "end": (start + timedelta(minutes=15 * (index + 1))).isoformat(),
               "observed_at": (start + timedelta(minutes=15 * (index + 1))).isoformat(),
               "energy_kwh": (index + 1) / 8} for index in range(4)]
    if shape == "opaque":
        for part in pieces:
            for key in ("measurement_contract", "continuity_id", "boundary_reason"):
                part.pop(key, None)
    measured["intervals"] = pieces
    if shape == "coalesced":
        measured["intervals"] = [{**pieces[0], "end": pieces[-1]["end"], "observed_at": pieces[-1]["observed_at"],
                                  "energy_kwh": sum(part["energy_kwh"] for part in pieces),
                                  "measurement_parts": [[part[key] for key in ("start", "end", "observed_at", "energy_kwh")]
                                                        for part in pieces]}]
    return plan, events, measured, pieces


def mask_forecasts(events, pieces, masks):
    for name, mask, power in zip(ARMS, masks, (1000, 900, 1100), strict=True):
        events[0]["payload"]["mtg_shade"]["arms"][name]["points"] = [
            {"start": part["start"], "end": part["end"], "inverter_id": "dc", "power_w": power}
            for index, part in enumerate(pieces) if mask & (1 << index)]


def test_all_three_arm_support_masks_preserve_exact_common_original_deltas_and_task_denominator():
    plan, events, measured, pieces = quarter_inputs()
    for masks in product(range(16), repeat=3):
        mask_forecasts(events, pieces, masks)
        result = monitor(plan, events, measured)
        row = result["rows"][0]
        common = masks[0] & masks[1] & masks[2]
        selected = [index for index in range(4) if common & (1 << index)]
        assert result["planned_tasks"] == 1
        assert result["paired_tasks"] == bool(common), masks
        assert row["forecast_unpaired_deltas"] == 4 - len(selected)
        assert row["forecast_unpaired_seconds"] == 900 * (4 - len(selected))
        assert row["forecast_unpaired_kwh"] == pytest.approx(sum((i + 1) / 8 for i in range(4) if i not in selected))
        assert row["forecast_missing_by_arm"] == dict(zip(ARMS, (4 - mask.bit_count() for mask in masks), strict=True))
        if not common:
            assert row["status"] == "missing_common_forecast_support" and row["arms"] == {}
            continue
        assert row["status"] == ("complete" if common == 15 else "partial_support")
        assert row["measured_seconds"] == 900 * len(selected)
        assert row["coverage"] == len(selected) / 4
        assert row["actual_kwh"] == pytest.approx(sum((i + 1) / 8 for i in selected))
        assert row["primary_support_eligible"] == (common == 15)
        for name, power in zip(ARMS, (1000, 900, 1100), strict=True):
            errors = [power - (i + 1) * 500 for i in selected]
            assert row["arms"][name]["forecast_kwh"] == pytest.approx(power * len(selected) / 4000)
            assert row["arms"][name]["power_mae_w"] == pytest.approx(sum(map(abs, errors)) / len(errors))
            assert row["arms"][name]["power_rmse_w"] == pytest.approx((sum(e * e for e in errors) / len(errors)) ** .5)
        assert result["support_groups"]["complete"]["paired_tasks"] == (common == 15)
        assert result["support_groups"]["partial"]["paired_tasks"] == (common != 15)


@pytest.mark.parametrize("shape", ["opaque", "native", "coalesced"])
@pytest.mark.parametrize("missing_arm", ARMS)
def test_gap_inside_one_original_delta_excludes_only_that_whole_delta_for_all_arms(shape, missing_arm):
    plan, events, measured, pieces = quarter_inputs(shape)
    mask_forecasts(events, pieces, (15, 15, 15))
    events[0]["payload"]["mtg_shade"]["arms"][missing_arm]["points"][0]["start"] = "2026-11-08T09:01:00+00:00"
    before = deepcopy((plan, events, measured))
    row = monitor(plan, events, measured)["rows"][0]
    assert row["status"] == "partial_support"
    assert row["measured_seconds"] == 2700 and row["coverage"] == .75
    assert row["actual_kwh"] == 1.125  # No invented14-minute remainder of delta1.
    assert row["forecast_unpaired_seconds"] == 900 and row["forecast_unpaired_kwh"] == .125
    assert row["forecast_missing_by_arm"][missing_arm] == 1
    assert not row["primary_support_eligible"]
    assert (plan, events, measured) == before


@pytest.mark.parametrize("shape", ["opaque", "native", "coalesced"])
def test_disconnected_forecast_islands_do_not_discard_other_common_whole_deltas(shape):
    plan, events, measured, pieces = quarter_inputs(shape)
    mask_forecasts(events, pieces, (15, 5, 15))
    row = monitor(plan, events, measured)["rows"][0]
    assert row["status"] == "partial_support"
    assert row["measured_seconds"] == 1800
    assert row["actual_kwh"] == .5
    assert row["common_max_gap_seconds"] == 900
    assert "common_forecast_gap_exceeded" in row["measurement_reasons"]
    assert not row["primary_support_eligible"]


def test_largest_unforecasted_measurement_block_cannot_hide_smaller_common_block():
    plan, events, measured = cap_inputs()
    start = timestamp(plan["tasks"][0]["start"])
    end = start + timedelta(hours=2)
    plan["tasks"][0]["end"] = end.isoformat()
    template = measured["intervals"][0]
    measured["intervals"].append({**deepcopy(template), "start": (start + timedelta(minutes=90)).isoformat(),
                                  "end": end.isoformat(), "observed_at": end.isoformat(), "energy_kwh": .5})
    for arm in events[0]["payload"]["mtg_shade"]["arms"].values():
        arm["points"][0].update(start=(start + timedelta(minutes=90)).isoformat(), end=end.isoformat())
    row = monitor(plan, events, measured)["rows"][0]
    assert row["status"] == "partial_support"
    assert row["measured_seconds"] == 1800 and row["coverage"] == .25
    assert row["actual_kwh"] == .5
    assert row["forecast_unpaired_deltas"] == 1 and row["forecast_unpaired_seconds"] == 3600


@pytest.mark.parametrize("edge", ["left", "right"])
@pytest.mark.parametrize("seconds,eligible", [(180, True), (181, False)])
def test_primary_edges_are_recomputed_from_actual_common_delta_support(edge, seconds, eligible):
    plan, events, measured = cap_inputs()
    start, end = (timestamp(plan["tasks"][0][key]) for key in ("start", "end"))
    cut = start + timedelta(seconds=seconds) if edge == "left" else end - timedelta(seconds=seconds)
    template = measured["intervals"][0]
    measured["intervals"] = [{**deepcopy(template), "start": a.isoformat(), "end": b.isoformat(),
                              "observed_at": b.isoformat(), "energy_kwh": (b - a).total_seconds() / 3600}
                             for a, b in ((start, cut), (cut, end))]
    for arm in events[0]["payload"]["mtg_shade"]["arms"].values():
        arm["points"][0].update(start=(cut if edge == "left" else start).isoformat(),
                                end=(end if edge == "left" else cut).isoformat())
    row = monitor(plan, events, measured)["rows"][0]
    assert row["status"] == "partial_support"
    assert row["measured_seconds"] == 3600 - seconds
    assert row["primary_support_eligible"] is eligible


@pytest.mark.parametrize("gap,eligible", [(288, True), (289, False)])
def test_primary_internal_gap_is_rechecked_after_whole_delta_forecast_intersection(gap, eligible):
    plan, events, measured = cap_inputs()
    start = timestamp(plan["tasks"][0]["start"])
    end = start + timedelta(hours=2)
    left, right = start + timedelta(seconds=3456), start + timedelta(seconds=3456 + gap)
    plan["tasks"][0]["end"] = end.isoformat()
    template = measured["intervals"][0]
    measured["intervals"] = [{**deepcopy(template), "start": a.isoformat(), "end": b.isoformat(),
                              "observed_at": b.isoformat(), "energy_kwh": (b - a).total_seconds() / 3600}
                             for a, b in ((start, left), (left, right), (right, end))]
    for arm in events[0]["payload"]["mtg_shade"]["arms"].values():
        arm["points"] = [{"start": a.isoformat(), "end": b.isoformat(), "inverter_id": "dc", "power_w": 1000}
                         for a, b in ((start, left), (right, end))]
    row = monitor(plan, events, measured)["rows"][0]
    assert row["status"] == "partial_support"
    assert row["measured_seconds"] == 7200 - gap and row["coverage"] > .92
    assert row["common_max_gap_seconds"] == gap
    assert row["primary_support_eligible"] is eligible


@pytest.mark.parametrize("excluded", ["identity", "cap", "conflict", "future"])
def test_forecast_missingness_cannot_rescue_or_reclassify_ineligible_measurements(excluded):
    plan, events, measured = inputs()
    if excluded == "identity":
        measured["intervals"][0]["source_binding"]["energy_entity_id"] = "sensor.other"
    elif excluded == "cap":
        measured["intervals"][0]["energy_kwh"] = 10
    elif excluded == "conflict":
        measured["intervals"].append({**deepcopy(measured["intervals"][0]), "energy_kwh": .6})
    else:
        measured["intervals"][0]["observed_at"] = "2026-11-08T12:00:01+00:00"
    for arm in events[0]["payload"]["mtg_shade"]["arms"].values():
        arm["points"][0]["start"] = measured["intervals"][1]["start"]
    row = monitor(plan, events, measured)["rows"][0]
    assert row["status"] == "partial_support"
    assert row["measured_seconds"] == 1740 and row["actual_kwh"] == pytest.approx(29 / 60)
    assert row["forecast_unpaired_deltas"] == 0
    assert not row["primary_support_eligible"]


@pytest.mark.parametrize("shape", ["opaque", "native", "coalesced"])
@pytest.mark.parametrize("missing_microseconds", [0, 1])
def test_irregular_native_partition_uses_exact_duration_before_decimal_output(shape, missing_microseconds):
    plan, events, measured = cap_inputs(shape="opaque" if shape == "opaque" else "native")
    start = timestamp(plan["tasks"][0]["start"])
    delta = timedelta(seconds=1230, microseconds=100000)
    end = start + 3 * delta
    plan["tasks"][0]["end"] = end.isoformat()
    template = measured["intervals"][0]
    pieces = [{**deepcopy(template), "start": (start + i * delta).isoformat(),
               "end": (start + (i + 1) * delta).isoformat(),
               "observed_at": (start + (i + 1) * delta).isoformat(), "energy_kwh": .3}
              for i in range(3)]
    pieces[0]["start"] = (start + timedelta(microseconds=missing_microseconds)).isoformat()
    measured["intervals"] = pieces
    if shape == "coalesced":
        measured["intervals"] = [{**pieces[0], "end": end.isoformat(), "observed_at": end.isoformat(),
                                  "energy_kwh": sum(piece["energy_kwh"] for piece in pieces),
                                  "measurement_parts": [[piece[key] for key in ("start", "end", "observed_at", "energy_kwh")]
                                                        for piece in pieces]}]
    for arm in events[0]["payload"]["mtg_shade"]["arms"].values():
        arm["points"][0]["end"] = end.isoformat()
    row = monitor(plan, events, measured)["rows"][0]
    assert row["status"] == ("complete" if not missing_microseconds else "partial_support")
    assert row["missing_seconds"] == missing_microseconds / 1000000
    assert row["measured_seconds"] == (end - start - timedelta(microseconds=missing_microseconds)).total_seconds()
    assert row["coverage"] == (end - start - timedelta(microseconds=missing_microseconds)) / (end - start)
    assert row["coverage"] == 1 if not missing_microseconds else row["coverage"] < 1
    assert row["forecast_unpaired_seconds"] == 0


@pytest.mark.parametrize("earlier_partitioned", [False, True])
def test_equal_common_duration_ranking_is_independent_of_native_partition_roundoff(earlier_partitioned):
    plan, events, measured = cap_inputs()
    start = timestamp(plan["tasks"][0]["start"])
    duration = timedelta(seconds=999, microseconds=900000)
    second = start + duration + timedelta(minutes=10)
    end = second + duration
    plan["tasks"][0]["end"] = end.isoformat()
    template = measured["intervals"][0]
    pieces = []
    for block, base in enumerate((start, second)):
        count = 3 if (block == 0) == earlier_partitioned else 1
        for i in range(count):
            a, b = base + i * duration / count, base + (i + 1) * duration / count
            pieces.append({**deepcopy(template), "start": a.isoformat(), "end": b.isoformat(),
                           "observed_at": b.isoformat(), "energy_kwh": (.25 if block == 0 else .3) / count})
    measured["intervals"] = pieces
    for arm in events[0]["payload"]["mtg_shade"]["arms"].values():
        arm["points"][0]["end"] = end.isoformat()
    row = monitor(plan, events, measured)["rows"][0]
    assert row["actual_kwh"] == .25
    assert row["measured_seconds"] == row["unselected_common_seconds"] == 999.9
