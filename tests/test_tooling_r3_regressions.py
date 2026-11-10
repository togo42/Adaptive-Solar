"""Synthetic R3 tooling checks; no network, private inputs or productive writes."""
from copy import deepcopy
from datetime import timedelta
import json
from types import SimpleNamespace
from zoneinfo import ZoneInfo

import pytest

from scripts import compare_satellite_nowcast as compare_cli
from scripts import monitor_mtg_shade as monitor_cli
from scripts import relay_mtg_shade_input as relay_cli
from scripts import replay_archive as replay_cli
from tests.test_archive_replay import NOW, eps_request, site
from tests.test_ensemble_archive import eps_payload
from tests.test_mtg_monitor import inputs as monitor_inputs
from tests.test_mtg_options import site as relay_site
from tests.test_mtg_publisher import capture
from tests.test_satellite_nowcast import T, event, plan


@pytest.mark.parametrize("quorum,regional_count,selected", [
    (1.0, 50, "ecmwf_ifs025_ensemble"),
    (.99, 50, "ecmwf_ifs025_ensemble"),
    (.98, 50, "ecmwf_ifs_europe_ensemble"),
    (1.0, 51, "ecmwf_ifs_europe_ensemble"),
])
def test_real_eps_parser_enforces_requested_quorum_and_retains_explicit_lower_policy(
        tmp_path, quorum, regional_count, selected):
    from custom_components.adaptive_solar.core.archive import ArchiveJournal
    from scripts.capture_weather import archive_response

    journal = ArchiveJournal(tmp_path / "journal")
    manifests = []
    for product in ("dwd_icon_d2_eps", "ecmwf_ifs_europe_ensemble", "ecmwf_ifs025_ensemble"):
        raw = eps_payload(product)
        if product == "ecmwf_ifs_europe_ensemble" and regional_count == 50:
            raw["hourly"] = {key: value for key, value in raw["hourly"].items() if not key.endswith("_member50")}
        manifests.append(archive_response(journal, eps_request(product), json.dumps(raw).encode(), NOW,
                                         product=product, ensemble=True, http_status=200))
    report = replay_cli.weather_probabilities(manifests, journal.page(limit=100)["events"], site(), NOW,
                                              NOW, NOW + timedelta(hours=2), quorum=quorum, actual_kwh=4)
    assert report["diagnostics"]["ifs"]["selected_product"] == selected
    mixture = report["distributions"]["family_mixture"]
    assert all(not key.startswith("ecmwf_ifs_europe_ensemble:") for key in mixture["weights"]) == (
        selected != "ecmwf_ifs_europe_ensemble")
    assert mixture["member_count"] == 20 + (regional_count if selected.endswith("europe_ensemble") else 51)
    assert ("incomplete_cohort" in mixture["status"]) == (quorum == .98)
    assert "scores" in mixture
    selection = report["diagnostics"]["ifs"]["selection"]
    assert selection == ("first_complete_in_declared_priority" if quorum == 1 else
                         "first_quorum_satisfying_in_declared_priority")


def attempts():
    return [{"received_at": T.isoformat(), "generation": generation, "sequence": sequence,
             "event_id": generation, "payload": {"ensemble": True, "product": "test"},
             "kind": "host_weather_response"} for generation, sequence in (("old", 99), ("new", 1))]


@pytest.mark.parametrize("reverse", [False, True])
@pytest.mark.parametrize("module", [replay_cli, compare_cli])
def test_receipt_tie_rejects_cross_generation_instead_of_using_local_sequence(module, reverse):
    events = attempts()
    # Same instant with different ISO spellings must also tie.
    events[1]["received_at"] = T.astimezone(ZoneInfo("Europe/Berlin")).isoformat()
    with pytest.raises(ValueError, match="Ambiguous.*generations"):
        module.latest_received_event(events[::-1] if reverse else events)


@pytest.mark.parametrize("module", [replay_cli, compare_cli])
def test_selector_orders_only_latest_receipt_and_sequence_inside_one_generation(module):
    selector = module.latest_received_event
    events = attempts()
    assert selector([]) is None
    newer = {**events[1], "received_at": (T + timedelta(seconds=1)).isoformat()}
    assert selector([*events, newer]) == newer  # Superseded ambiguity is immaterial.
    same_generation = {**events[1], "generation": "old"}
    assert selector([events[0], same_generation, deepcopy(events[0])]) == events[0]
    conflict = {**events[0], "event_id": "different"}
    with pytest.raises(ValueError, match="Ambiguous.*within generation"):
        selector([events[0], conflict])
    unknown = {key: value for key, value in events[0].items() if key != "generation"}
    with pytest.raises(ValueError, match="Ambiguous.*without generation"):
        selector([unknown, {**unknown, "sequence": 1}])


@pytest.mark.parametrize("reverse", [False, True])
def test_weather_probability_api_rejects_generation_tie_before_physics(monkeypatch, reverse):
    events = attempts()
    monkeypatch.setattr(replay_cli, "member_results", lambda *_: pytest.fail("ambiguous weather reached physics"))
    with pytest.raises(ValueError, match="Ambiguous.*generations"):
        replay_cli.weather_probabilities(events[::-1] if reverse else events, [], site(), T, T, T + timedelta(hours=1))


def test_real_eps_generation_reset_does_not_hide_failed_attempt_behind_high_sequence(tmp_path):
    from custom_components.adaptive_solar.core.archive import ArchiveJournal
    from scripts.capture_weather import archive_response

    first, second = ArchiveJournal(tmp_path / "old"), ArchiveJournal(tmp_path / "new")
    product = "dwd_icon_d2_eps"
    archive_response(first, eps_request(product), b"failure", NOW - timedelta(seconds=1),
                     product=product, ensemble=True, http_status=503)
    success = archive_response(first, eps_request(product), json.dumps(eps_payload(product)).encode(), NOW,
                               product=product, ensemble=True, http_status=200)
    failure = archive_response(second, eps_request(product), b"failure", NOW,
                               product=product, ensemble=True, http_status=503)
    assert success["sequence"] > failure["sequence"]
    dependencies = first.page(limit=100)["events"] + second.page(limit=100)["events"]
    with pytest.raises(ValueError, match="Ambiguous.*generations"):
        replay_cli.weather_probabilities([success, failure], dependencies, site(), NOW,
                                        NOW, NOW + timedelta(hours=2))


@pytest.mark.parametrize("probabilities", [False, True])
def test_replay_cli_rejects_generation_tie_before_dependencies_or_report(tmp_path, monkeypatch, probabilities):
    events = attempts()
    store = SimpleNamespace(iter_events=lambda **_: iter(events))
    monkeypatch.setattr(replay_cli, "ArchiveStore", lambda _: store)
    monkeypatch.setattr(replay_cli, "_dependencies", lambda *_: pytest.fail("ambiguous selection reached dependencies"))
    config, output = tmp_path / "site.json", tmp_path / "report.json"
    config.write_text(json.dumps(site().to_dict()))
    argv = ["replay_archive.py", "--archive", str(tmp_path / "archive"), "--source", "synthetic",
            "--output", str(output), "--as-of", T.isoformat()]
    if probabilities:
        argv += ["--probabilities", "--site-json", str(config), "--start", T.isoformat(),
                 "--end", (T + timedelta(hours=1)).isoformat()]
    monkeypatch.setattr("sys.argv", argv)
    assert replay_cli.main() == 2
    assert not output.exists()


def test_replay_cli_reads_real_cross_generation_originals_and_refuses_before_dependencies(tmp_path, monkeypatch):
    from custom_components.adaptive_solar.core.archive import ArchiveJournal, ArchiveStore
    from custom_components.adaptive_solar.core.replay import timestamp
    from tests.test_archive_replay import forecast_bundle

    original, _, _ = forecast_bundle(tmp_path / "first")
    first = ArchiveJournal(tmp_path / "first/journal")
    second = ArchiveJournal(tmp_path / "second")
    newer = second.append("forecast_issued", original["payload"], timestamp(original["received_at"]), "new")
    assert newer["sequence"] < original["sequence"]
    archive = tmp_path / "archive"
    store = ArchiveStore(archive)
    cursor = store.ingest_page("synthetic", first.page(limit=100))
    store.ingest_page("synthetic", second.page(cursor=cursor, limit=100))
    before = {path: path.read_bytes() for path in (archive / "originals").rglob("*.gz")}
    monkeypatch.setattr(replay_cli, "_dependencies", lambda *_: pytest.fail("ambiguous original reached dependencies"))
    output = tmp_path / "report.json"
    monkeypatch.setattr("sys.argv", ["replay_archive.py", "--archive", str(archive), "--source", "synthetic",
                                     "--output", str(output)])
    assert replay_cli.main() == 2
    assert not output.exists()
    assert before == {path: path.read_bytes() for path in (archive / "originals").rglob("*.gz")}


@pytest.mark.parametrize("reverse", [False, True])
def test_monitor_rejects_generation_tie_without_scoring(reverse):
    frozen, events, measured = monitor_inputs()
    events[0].update(generation="old", sequence=99)
    newer = deepcopy(events[0])
    newer.update(generation="new", sequence=1, event_id="new")
    candidates = [events[0], newer]
    with pytest.raises(ValueError, match="Ambiguous.*generations"):
        monitor_cli.monitor(frozen, candidates[::-1] if reverse else candidates, measured)


@pytest.mark.parametrize("same_generation", [False, True])
def test_monitor_accepts_ordered_attempt_and_preserves_newer_failure(same_generation):
    frozen, events, measured = monitor_inputs()
    events[0].update(generation="old", sequence=99)
    newer = deepcopy(events[0])
    newer.update(generation="old" if same_generation else "new", sequence=100 if same_generation else 1,
                 event_id="selected")
    if not same_generation:
        newer["received_at"] = frozen["tasks"][0]["cutoff"]
    candidates = [newer, events[0]]
    report = monitor_cli.monitor(frozen, candidates, measured)
    assert report["rows"][0]["event_id"] == "selected"
    assert report["paired_tasks"] == 1
    newer["payload"].pop("mtg_shade")
    report = monitor_cli.monitor(frozen, candidates, measured)
    assert report["paired_tasks"] == 0
    assert report["rows"][0]["status"] == "latest_forecast_has_no_mtg_arms"


@pytest.mark.parametrize("reverse", [False, True])
def test_shadow_comparison_rejects_generation_tie_without_scores(reverse):
    config = site()
    old, new = event(config, sequence=99), event(config, sequence=1)
    new["generation"] = "new"
    candidates = [old, new]
    with pytest.raises(ValueError, match="Ambiguous.*generations"):
        compare_cli.compare(plan(), config, candidates[::-1] if reverse else candidates, [], [])


@pytest.mark.parametrize("same_generation", [False, True])
def test_shadow_comparison_accepts_only_orderable_latest_attempt(same_generation):
    config, frozen = site(), plan()
    old = event(config, sequence=99)
    new = event(config, sequence=100 if same_generation else 1)
    if not same_generation:
        new.update(generation="new", received_at=(T + timedelta(seconds=1)).isoformat())
        frozen["origins"][0]["cutoff"] = new["received_at"]
    report = compare_cli.compare(frozen, config, [new, old], [], [])
    assert {task["diagnostic"]["event_id"] for task in report["tasks"]} == {new["event_id"]}


@pytest.mark.parametrize("source_config", [None, "/dev/null", "/operator/ssh-config"])
def test_relay_preserves_source_alias_by_default_and_allows_explicit_config(tmp_path, monkeypatch, source_config):
    from custom_components.adaptive_solar.core.archive import canonical_bytes
    from scripts.publish_mtg_shade_input import capture_to_handoff

    expected = capture_to_handoff(capture())
    commands, targets = [], []

    def fake_ssh(command, **kwargs):
        commands.append(command)
        return SimpleNamespace(returncode=0, stdout=canonical_bytes(expected))

    monkeypatch.setattr(relay_cli.subprocess, "run", fake_ssh)
    monkeypatch.setattr(relay_cli, "transfer_handoff", lambda *args: targets.append(args))
    output = tmp_path / "handoff.json"
    assert relay_cli.relay("existing-source-alias", "/source/mtg.json", "user@direct-target", relay_site(), output,
                           source_ssh_config=source_config) == "ok"
    command, = commands
    assert (command[1:3] == ["-F", source_config]) if source_config else "-F" not in command
    assert "existing-source-alias" in command
    assert {"BatchMode=yes", "StrictHostKeyChecking=yes", "UpdateHostKeys=no", "ForwardAgent=no"} <= set(command)
    assert targets == [(output, "user@direct-target")]
    assert output.read_bytes() == canonical_bytes(expected)


def test_relay_uses_separate_source_alias_and_fixed_direct_target_route(tmp_path, monkeypatch):
    from custom_components.adaptive_solar.core.archive import canonical_bytes
    import hashlib
    from scripts.publish_mtg_shade_input import capture_to_handoff

    raw = canonical_bytes(capture_to_handoff(capture()))
    commands = []

    def fake_ssh(command, **kwargs):
        commands.append(command)
        if command[-2] == "source-alias":
            assert "-F" not in command
            return SimpleNamespace(returncode=0, stdout=raw)
        assert command[-2] == "user@target"
        assert command[1:3] == ["-F", "/dev/null"]
        assert kwargs["input"] == raw
        receipt = {"bytes": len(raw), "sha256": hashlib.sha256(raw).hexdigest()}
        return SimpleNamespace(returncode=0, stdout=json.dumps(receipt).encode())

    monkeypatch.setattr(relay_cli.subprocess, "run", fake_ssh)
    assert relay_cli.relay("source-alias", "/source/mtg.json", "user@target", relay_site(),
                           tmp_path / "handoff.json") == "ok"
    assert len(commands) == 2


def test_relay_cli_passes_explicit_source_config_without_changing_target(tmp_path, monkeypatch):
    config, output = tmp_path / "site.json", tmp_path / "output.json"
    config.write_text(json.dumps(relay_site().to_dict()))
    calls = []
    monkeypatch.setattr(relay_cli, "relay", lambda *args, **kwargs: calls.append((args, kwargs)) or "ok")
    assert relay_cli.main(["--source-ssh", "source-alias", "--source-path", "/source/handoff.json",
                           "--source-ssh-config", "/operator/source-config", "--target-ssh", "user@target",
                           "--site-json", str(config), "--output", str(output)]) == 0
    assert calls[0][0][0:3] == ("source-alias", "/source/handoff.json", "user@target")
    assert str(calls[0][1]["source_ssh_config"]) == "/operator/source-config"


@pytest.mark.parametrize("source_config", ["relative-config", "/operator/../config"])
def test_relay_rejects_ambiguous_config_path_before_any_transport(tmp_path, monkeypatch, source_config):
    monkeypatch.setattr(relay_cli.subprocess, "run", lambda *_a, **_kw: pytest.fail("unexpected SSH"))
    with pytest.raises(ValueError, match="absolute path"):
        relay_cli.relay("source", "/source/handoff.json", "target", relay_site(), tmp_path / "handoff.json",
                        source_ssh_config=source_config)


@pytest.mark.parametrize("alias", ["direct", "hardlink", "symlink"])
def test_relay_cli_preserves_source_config_before_any_transport(tmp_path, monkeypatch, alias):
    config, source = tmp_path / "site.json", tmp_path / "source.conf"
    config.write_text(json.dumps(relay_site().to_dict()))
    original = b"Host source-alias\n HostName source.invalid\n"
    source.write_bytes(original)
    output = source if alias == "direct" else tmp_path / "handoff.json"
    if alias == "hardlink":
        output.hardlink_to(source)
    elif alias == "symlink":
        output.symlink_to(source)
    monkeypatch.setattr(relay_cli.subprocess, "run", lambda *_a, **_kw: pytest.fail("unexpected SSH"))
    monkeypatch.setattr(relay_cli, "transfer_handoff", lambda *_a: pytest.fail("unexpected target transfer"))
    assert relay_cli.main(["--source-ssh", "source-alias", "--source-path", "/source/handoff.json",
                           "--source-ssh-config", str(source), "--target-ssh", "target",
                           "--site-json", str(config), "--output", str(output)]) == 2
    assert source.read_bytes() == original


def test_direct_relay_protects_explicit_source_configuration_before_ssh(tmp_path, monkeypatch):
    source = tmp_path / "source.conf"
    original = b"Host source\n HostName source.invalid\n"
    source.write_bytes(original)
    monkeypatch.setattr(relay_cli.subprocess, "run", lambda *_a, **_kw: pytest.fail("unexpected SSH"))
    with pytest.raises(ValueError, match="aliases an input"):
        relay_cli.relay("source", "/source/handoff.json", "target", relay_site(), source,
                        source_ssh_config=source)
    assert source.read_bytes() == original


def test_relay_protects_default_user_ssh_configuration(tmp_path, monkeypatch):
    monkeypatch.setenv("HOME", str(tmp_path))
    source = tmp_path / ".ssh/config"
    source.parent.mkdir()
    original = b"Host source\n HostName source.invalid\n"
    source.write_bytes(original)
    monkeypatch.setattr(relay_cli.subprocess, "run", lambda *_a, **_kw: pytest.fail("unexpected SSH"))
    with pytest.raises(ValueError, match="aliases an input"):
        relay_cli.relay("source", "/source/handoff.json", "target", relay_site(), source)
    assert source.read_bytes() == original


@pytest.mark.parametrize("protected_name", ["site.json", "source.conf"])
def test_relay_rechecks_inputs_when_ssh_introduces_output_alias(tmp_path, monkeypatch, protected_name):
    from custom_components.adaptive_solar.core.archive import canonical_bytes
    from scripts.publish_mtg_shade_input import capture_to_handoff

    config, source, output = tmp_path / "site.json", tmp_path / "source.conf", tmp_path / "handoff.json"
    config.write_text(json.dumps(relay_site().to_dict()))
    source.write_bytes(b"Host source\n HostName source.invalid\n")
    before = {path: path.read_bytes() for path in (config, source)}

    def source_transport(*_args, **_kwargs):
        output.hardlink_to(tmp_path / protected_name)
        return SimpleNamespace(returncode=0, stdout=canonical_bytes(capture_to_handoff(capture())))

    monkeypatch.setattr(relay_cli.subprocess, "run", source_transport)
    monkeypatch.setattr(relay_cli, "transfer_handoff", lambda *_a: pytest.fail("unexpected target transfer"))
    assert relay_cli.main(["--source-ssh", "source", "--source-path", "/source/handoff.json",
                           "--source-ssh-config", str(source), "--target-ssh", "target",
                           "--site-json", str(config), "--output", str(output)]) == 2
    assert {path: path.read_bytes() for path in before} == before
