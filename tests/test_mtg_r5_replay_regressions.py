"""MTG exports keep RAW replay separate from published curves and RAW fits."""
from copy import deepcopy
from contextlib import nullcontext
from dataclasses import replace
from datetime import timedelta
import hashlib
import json
from pathlib import Path
import sys
from unittest.mock import patch
from uuid import uuid4

from freezegun import freeze_time
import pytest

from custom_components.adaptive_solar.coordinator import AdaptiveSolarCoordinator
from custom_components.adaptive_solar.core.archive import ArchiveStore, canonical_bytes
from custom_components.adaptive_solar.core.replay import hydrate_forecast, reconstruct_state, replay_forecast
from custom_components.adaptive_solar.core.shade_learning import ShadeLearningPolicy
from custom_components.adaptive_solar.core.shade_replay import ShadeCandidate, replay_shading, replay_shading_stream
from custom_components.adaptive_solar.core.shading import feature_solar_angles
from custom_components.adaptive_solar.core.support_evaluation import evaluate_support, frozen_from_events
from custom_components.adaptive_solar.weather import parse_forecast
from scripts.capture_weather import flush_journal
from tests.test_mtg_shade import NOW, handoff
from tests.test_mtg_shade_coordinator import instance, put_handoff, sources
from tests.test_support_evaluation import frozen
from tests.test_weather import payload as raw_weather


@pytest.fixture
async def native_mtg(hass, tmp_path, request):
    """Real coordinator/physics/export, two stages and two consecutive issues."""
    hass.config.config_dir = str(tmp_path)
    failure = request.param == "failure"
    template, entry = instance(hass, export=True, output_type="dc" if failure else request.param)
    site = replace(template.site,
        inverters=(*template.site.inverters, replace(template.site.inverters[0], id="other",
            power_entity_id="sensor.other_power", energy_entity_id="sensor.other_energy")),
        strings=(*template.site.strings, replace(template.site.strings[0], id="other-string", inverter_id="other")))
    active = AdaptiveSolarCoordinator(hass, entry, site, template.client)
    await template.async_close()
    with freeze_time(NOW, real_asyncio=True) as clock:
        raw = raw_weather(start=NOW.replace(minute=0) - timedelta(hours=1), count=8)
        weather = parse_forecast(raw, "best_match", NOW, site)
        receipt_id = str(uuid4())
        active.export.record("weather_response", {"model": "best_match", "status": "available", "raw_response": raw},
                             NOW, receipt_id)
        active.client.receipt_ids = {"best_match": receipt_id}
        active.client.async_forecasts.return_value = (weather,)
        # Ensure published MTG differs numerically, not just in status labels.
        for point in active.engine.forecast((weather,), NOW).points:
            angles = feature_solar_angles(point.features)
            if point.inverter_id == "dc" and angles is not None and angles[1] > 0:
                for day, minute in ((2, 30), (2, 15), (2, 0), (1, 15), (1, 0)):
                    at = NOW - timedelta(days=day, minutes=minute)
                    active._mtg_shading.record("dc", *angles, at, .2, as_of=at)
        active.async_commit_setup()
        for offset in (0, 5):
            now = NOW + timedelta(minutes=offset)
            clock.move_to(now)
            sources(hass)
            hass.states.async_set("sensor.other_power", "1000", {"unit_of_measurement": "W"})
            put_handoff(hass, handoff(now))
            with patch.object(active, "_calculate_mtg", side_effect=RuntimeError) if failure else nullcontext():
                await active._async_update_data()
        events = [{**event, "source": "ha:synthetic"} for event in (await active.export.page())["page"]["events"]]
        issued = [event for event in events if event["kind"] == "forecast_issued"]
        assert len(issued) == 2
        payload = hydrate_forecast(issued[0], events)["payload"]
        raw_points = payload["mtg_shade"]["raw_result"]["points"]
        if failure:
            assert payload["mtg_shade"]["arms"] == {}
            assert payload["mtg_shade"]["active_phase"] == "original_raw_error_fallback"
            assert payload["result"]["points"] == raw_points
        else:
            assert set(payload["mtg_shade"]["arms"]) == {"no_profile", "output_raw", "output_mtg"}
            assert any(p["baseline_w"] != r["baseline_w"] for p, r in zip(payload["result"]["points"], raw_points))
        await active.async_close()
    yield active, issued, events


@pytest.mark.parametrize("native_mtg", ["ac", "dc", "failure"], indirect=True)
async def test_native_mtg_raw_chain(native_mtg):
    _, issued, events = native_mtg
    before = canonical_bytes(events)
    candidate = ShadeCandidate("raw-control", ShadeLearningPolicy().version)
    report = replay_shading(issued, events, candidates=(candidate,))
    streamed = list(replay_shading_stream(((event, events) for event in issued), candidates=(candidate,)))
    assert report["baseline"]["accepted"] and streamed[-1]["baseline"]["accepted"]
    assert report["curve_scope"] == streamed[-1]["curve_scope"] == "original_raw_checkpoint_only"
    assert report["published_mtg_replay"] == "not_evaluated"
    assert [row["step_sequence"] for row in report["steps"]] == [1, 2]
    for row in report["steps"]:
        assert set(row["baseline"]["decisions"]) == {"dc", "other"}
        assert row["baseline"]["decisions_match"] and row["baseline"]["state_match"]
        assert row["baseline"]["original_forecast"]["accepted"]
        assert row["baseline"]["original_forecast"]["curve_scope"] == "original_raw_checkpoint_only"
        assert row["candidates"]["raw-control"]["curve_scope"] == "raw_shading_candidate_nwp_only"
    assert canonical_bytes(events) == before


@pytest.mark.parametrize("native_mtg", ["ac", "dc"], indirect=True)
async def test_native_mtg_actual_shade_cli(native_mtg, hass, tmp_path):
    import asyncio

    active, _, _ = native_mtg
    store = ArchiveStore(tmp_path / "archive")
    await hass.async_add_executor_job(flush_journal, active.export.journal, store, "ha:synthetic")
    await hass.async_add_executor_job(store.pin, "mtg-frozen")
    output = tmp_path / "shade-report.jsonl"
    process = await asyncio.create_subprocess_exec(sys.executable, str(Path("scripts/replay_shading.py").resolve()),
        "--archive", str(store.root), "--source", "ha:synthetic", "--dataset", "mtg-frozen", "--output", str(output),
        stdout=asyncio.subprocess.PIPE, stderr=asyncio.subprocess.PIPE)
    stdout, stderr = await process.communicate()
    assert process.returncode == 0, (stdout.decode(), stderr.decode())
    rows = [json.loads(line) for line in output.read_text().splitlines()]
    assert [r["step_sequence"] for r in rows[:-1]] == [1, 2]
    assert rows[-1]["baseline"]["accepted"]
    assert rows[-1]["curve_scope"] == "original_raw_checkpoint_only"


@pytest.mark.parametrize("native_mtg", ["dc", "failure"], indirect=True)
async def test_native_mtg_support_import_and_cli_reject_whole_scope(native_mtg, tmp_path, monkeypatch):
    from scripts.analyze_learning_support import main

    _, issued, events = native_mtg
    source, output = tmp_path / "events.json", tmp_path / "support.json"
    source.write_bytes(canonical_bytes(events))
    before = source.read_bytes()
    output.write_text("previous report\n")
    monkeypatch.setattr(sys, "argv", ["analyze_learning_support.py", "--events-json", str(source),
        "--event-id", issued[0]["event_id"], "--as-of", issued[-1]["received_at"], "--output", str(output)])
    assert main() == 2
    assert output.read_text() == "previous report\n" and source.read_bytes() == before
    with pytest.raises(ValueError, match="MTG.*RAW"):
        frozen_from_events(events, [event["event_id"] for event in issued], as_of=issued[-1]["received_at"])

    # An admissible first record must not hide a later conflicting origin.
    raw_event = deepcopy(hydrate_forecast(issued[0], events))
    raw_event["event_id"] = "synthetic-legacy-raw"
    raw_event["sequence"] += 100
    raw_event["payload"]["result"] = raw_event["payload"].pop("mtg_shade")["raw_result"]
    raw_event["sha256"] = hashlib.sha256(canonical_bytes({
        key: value for key, value in raw_event.items() if key not in {"sha256", "source"}})).hexdigest()
    mixed = [*events, raw_event]
    assert frozen_from_events(mixed, [raw_event["event_id"]], as_of=issued[-1]["received_at"])["tasks"]
    with pytest.raises(ValueError, match="MTG.*RAW"):
        frozen_from_events(mixed, [raw_event["event_id"], issued[-1]["event_id"]], as_of=issued[-1]["received_at"])


@pytest.mark.parametrize("native_mtg", ["dc"], indirect=True)
async def test_raw_replay_is_explicit_and_never_certifies_published_mtg(native_mtg):
    _, issued, events = native_mtg
    with pytest.raises(ValueError, match="MTG forecast replay is not supported"):
        replay_forecast(issued[0], events)
    report = replay_forecast(issued[0], events, curve_scope="raw_checkpoint")
    assert report["baseline"]["accepted"]
    assert report["baseline"]["curve_scope"] == "original_raw_checkpoint_only"
    payload = hydrate_forecast(issued[0], events)["payload"]
    assert report["input_sha256"] == hashlib.sha256(canonical_bytes({
        "payload": payload,
        "state": reconstruct_state(issued[0], events),
    })).hexdigest()
    changed = deepcopy(hydrate_forecast(issued[0], events))
    changed["payload"]["mtg_shade"]["raw_result"]["points"][0]["baseline_w"] += 10
    assert not replay_forecast(changed, events, curve_scope="raw_checkpoint")["baseline"]["accepted"]
    changed["payload"]["mtg_shade"].pop("raw_result")
    with pytest.raises(ValueError, match="RAW result"):
        replay_forecast(changed, events, curve_scope="raw_checkpoint")


@pytest.mark.parametrize("location", ["root", "fit", "task", "provenance"])
@pytest.mark.parametrize("marker", ["mtg_shade", "baseline_scope"])
def test_manual_support_conflict_rejected_before_any_fit(location, marker):
    payload = frozen(trained=False)
    if location == "root":
        record = payload
    elif location == "provenance":
        payload["provenance"] = [{"event_id": "first-raw"}, {"event_id": "later-mtg"}]
        record = payload["provenance"][1]
    else:
        key = {"fit": "fits", "task": "tasks"}[location]
        payload[key].append(deepcopy(payload[key][0]))
        record = payload[key][1]
    record[marker] = {} if marker == "mtg_shade" else "output_mtg"
    with patch("custom_components.adaptive_solar.core.support_evaluation.SupportGuardLearner.fit") as fit:
        with pytest.raises(ValueError, match="MTG.*RAW|RAW.*scope"):
            evaluate_support(payload)
        fit.assert_not_called()


def test_manual_support_explicit_raw_scope_preserves_legacy_result():
    payload = frozen(trained=False)
    expected = evaluate_support(payload)
    payload["baseline_scope"] = "original_raw"
    payload["fits"][0]["baseline_scope"] = "original_raw"
    payload["tasks"][0]["baseline_scope"] = "original_raw"
    actual = evaluate_support(payload)
    # The input checksum legitimately changes; numerical/default output does not.
    expected.pop("input_sha256")
    actual.pop("input_sha256")
    expected["fit_reports"]["fit1"].pop("input_sha256")
    actual["fit_reports"]["fit1"].pop("input_sha256")
    assert actual == expected


@pytest.mark.parametrize("native_mtg", ["dc"], indirect=True)
async def test_raw_chain_preserves_rejections_and_never_borrows_published_result(native_mtg):
    _, issued, events = native_mtg
    with pytest.raises(ValueError, match="step chain"):
        replay_shading(issued[1:], events)
    with pytest.raises(ValueError, match="replay state chunks"):
        replay_shading(issued, [event for event in events if event["kind"] != "forecast_state_chunk"])
    with pytest.raises(ValueError, match="weather receipt"):
        replay_shading(issued, [event for event in events if event["kind"] != "weather_response"])
    changed = deepcopy(hydrate_forecast(issued[0], events))
    changed["payload"]["mtg_shade"].pop("raw_result")
    with pytest.raises(ValueError, match="RAW result"):
        replay_shading([changed], events)
    changed["payload"]["mtg_shade"]["raw_result"] = deepcopy(changed["payload"]["result"])
    # A valid published MTG result is not a substitute for the missing RAW arm.
    report = replay_shading([changed], events)
    assert not report["baseline"]["accepted"]
    assert not report["steps"][0]["baseline"]["original_forecast"]["matched"]


@pytest.mark.parametrize("scope", [None, "output_mtg", "output_raw", "raw", "", False])
@pytest.mark.parametrize("location", ["root", "fit", "task"])
def test_manual_support_cannot_relabel_an_unsupported_arm_as_raw(scope, location):
    payload = frozen(trained=False)
    record = payload if location == "root" else payload[{"fit": "fits", "task": "tasks"}[location]][0]
    record["baseline_scope"] = scope
    with pytest.raises(ValueError, match="RAW baseline scope"):
        evaluate_support(payload)


def test_mtg_like_stage_identifier_is_not_curve_metadata():
    payload = frozen(trained=False)
    payload["fits"][0]["output_caps_w"] = {"mtg_shade": 2000}
    payload["tasks"][0]["inverter_id"] = "mtg_shade"
    payload["actuals"][0]["inverter_id"] = "mtg_shade"
    assert evaluate_support(payload)["evaluation"]["paired_intervals"] == 1


def test_frozen_input_cli_rejects_later_manual_scope_conflict(tmp_path, monkeypatch):
    from scripts.analyze_learning_support import main

    payload = frozen(trained=False)
    payload["tasks"].append({**payload["tasks"][0], "baseline_scope": "output_mtg"})
    source, output = tmp_path / "manual.json", tmp_path / "manual-report.json"
    source.write_bytes(canonical_bytes(payload))
    before = source.read_bytes()
    monkeypatch.setattr(sys, "argv", ["analyze_learning_support.py", "--input", str(source), "--output", str(output)])
    assert main() == 2
    assert not output.exists() and source.read_bytes() == before


@pytest.mark.parametrize("provenance", ["legacy caller note", {"note": "legacy"}, ["legacy note", {"note": "legacy"}]])
def test_legacy_opaque_provenance_does_not_change_scope_or_scores(provenance):
    payload = frozen(trained=False)
    expected = evaluate_support(payload)
    payload["provenance"] = provenance
    actual = evaluate_support(payload)
    for report in (expected, actual):
        report.pop("input_sha256")
        report.pop("provenance")
    assert actual == expected


def test_single_provenance_object_cannot_hide_a_scope_conflict():
    payload = frozen(trained=False)
    payload["provenance"] = {"baseline_scope": "output_mtg"}
    with pytest.raises(ValueError, match="RAW baseline scope"):
        evaluate_support(payload)


@pytest.mark.parametrize("marker", [{"baseline_scope": "output_mtg"}, {"mtg_shade": {}}])
@pytest.mark.parametrize("shape", ["list", "tuple", "nested_list", "nested_tuple", "mixed"])
def test_provenance_collection_conflicts_match_json_roundtrip_before_fit(marker, shape):
    payload = frozen(trained=False)
    shapes = {
        "list": ["opaque note", marker],
        "tuple": ("opaque note", marker),
        "nested_list": ["opaque note", [marker]],
        "nested_tuple": ("opaque note", (marker,)),
        "mixed": ["opaque note", ([], ["nested note", marker])],
    }
    payload["provenance"] = shapes[shape]
    decoded = json.loads(canonical_bytes(payload))
    assert canonical_bytes(payload) == canonical_bytes(decoded)
    for value in (payload, decoded):
        with patch("custom_components.adaptive_solar.core.support_evaluation.SupportGuardLearner.fit") as fit:
            with pytest.raises(ValueError, match="MTG.*RAW|RAW.*scope"):
                evaluate_support(value)
            fit.assert_not_called()


@pytest.mark.parametrize("provenance", [
    (), [], "opaque note", None, ("opaque note",), ["opaque note"],
    ({"baseline_scope": "original_raw"},),
    ("opaque note", [(), ({"baseline_scope": "original_raw"},)]),
])
def test_allowed_provenance_collections_have_canonical_roundtrip_equivalence(provenance):
    payload = frozen(trained=False)
    payload["provenance"] = provenance
    original = canonical_bytes(payload)
    report = evaluate_support(payload)
    assert canonical_bytes(report) == canonical_bytes(evaluate_support(json.loads(original)))
    assert canonical_bytes(payload) == original


@pytest.mark.parametrize("container", [list, tuple])
@pytest.mark.parametrize("name", ["fits", "tasks", "fit_samples", "actuals", "attempts", "schedule", "events", "provenance"])
def test_list_contract_bounds_apply_equally_to_tuple_collections(container, name):
    from custom_components.adaptive_solar.core.support_evaluation import _list

    allowed = container([None, None])
    assert _list(allowed, name, 2) is allowed
    with pytest.raises(ValueError, match=f"oversized {name}"):
        _list(container([None, None, None]), name, 2)


@pytest.mark.parametrize("container", [list, tuple])
@pytest.mark.parametrize("field", ["fits", "tasks", "provenance", "nested_provenance"])
def test_oversized_scope_collections_fail_before_any_fit(container, field, monkeypatch):
    from custom_components.adaptive_solar.core import support_evaluation

    payload = frozen(trained=False)
    monkeypatch.setattr(support_evaluation, "MAX_TASKS", 2)
    monkeypatch.setattr(support_evaluation, "MAX_FITS", 2)
    if field == "nested_provenance":
        # Each collection individually fits, but their combined item budget does not.
        payload["provenance"] = container([container(["one"]), container(["two"])])
    elif field == "provenance":
        payload[field] = container(["one", "two", "three"])
    else:
        payload[field] = container([payload[field][0]] * 3)
    with patch("custom_components.adaptive_solar.core.support_evaluation.SupportGuardLearner.fit") as fit:
        with pytest.raises(ValueError, match="oversized"):
            evaluate_support(payload)
        fit.assert_not_called()


def test_all_supported_evaluation_collections_accept_canonical_tuple_equivalents():
    payload = frozen(trained=False)
    task = payload["tasks"][0]
    payload["attempts"] = [{"issued_at": task["issued_at"], "available_at": task["issued_at"],
                            "inverter_id": task["inverter_id"]}]
    payload["schedule"] = [{"cutoff": task["issued_at"], **{key: task[key] for key in ("start", "end", "inverter_id")}}]
    payload["provenance"] = [{"baseline_scope": "original_raw"}]

    def tuples(value):
        if isinstance(value, dict):
            return {key: tuples(item) for key, item in value.items()}
        if isinstance(value, list):
            return tuple(tuples(item) for item in value)
        return value

    as_tuples = tuples(payload)
    assert canonical_bytes(as_tuples) == canonical_bytes(payload)
    assert canonical_bytes(evaluate_support(as_tuples)) == canonical_bytes(evaluate_support(payload))


def test_native_support_event_collections_accept_canonical_tuple_equivalents(tmp_path):
    from tests.test_archive_replay import forecast_bundle

    event, events, _ = forecast_bundle(tmp_path)
    expected = frozen_from_events(events, [event["event_id"]], as_of=event["received_at"])
    actual = frozen_from_events(tuple(events), (event["event_id"],), as_of=event["received_at"])
    assert canonical_bytes(actual) == canonical_bytes(expected)
