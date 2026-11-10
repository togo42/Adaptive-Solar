"""Transport failure cannot guarantee a remote tombstone across a target outage."""
import asyncio
from datetime import datetime, timedelta
import json
import subprocess
from types import SimpleNamespace

import pytest

from custom_components.adaptive_solar.core.archive import canonical_bytes
from custom_components.adaptive_solar.core.mtg_shade import parse_mtg_handoff, read_mtg_handoff
from custom_components.adaptive_solar.core.physics import SolarPosition
from custom_components.adaptive_solar.core.shade_learning import evaluate_mtg_shade_step
from custom_components.adaptive_solar.core.shading import BeamShadeTable
from scripts import collect_mtg_shade as collector_cli
from scripts import relay_mtg_shade_input as relay_cli
from scripts.publish_mtg_shade_input import capture_to_handoff
from tests.test_mtg_collector import Session, _execute_public_writer
from tests.test_mtg_options import site
from tests.test_mtg_publisher import capture, persist

RECEIVED = datetime.fromisoformat(capture()["satellite"][0]["received_at"])
CELL_END = datetime.fromisoformat(capture()["satellite"][0]["latest_complete_end"])


@pytest.fixture(autouse=True)
def refuse_real_ssh(monkeypatch):
    def refused(*args, **kwargs):
        pytest.fail("R6 transport regression attempted a real subprocess")
    monkeypatch.setattr(subprocess, "run", refused)


def failed_capture():
    result = capture()
    # A genuinely later synthetic attempt, without inventing a provider receipt.
    for key in ("started_at", "finished_at"):
        result[key] = (datetime.fromisoformat(result[key])+timedelta(minutes=1)).isoformat()
    attempt = result["satellite"][0]
    attempt.update(requested_at=result["started_at"], status="transport_error", error="transport_error",
                   received_at=None, intervals=[], latest_complete_end=None)
    return result


@pytest.fixture
def target(tmp_path):
    configured = tmp_path/"config"
    path = configured/"adaptive_solar_inputs/mtg-latest.json"
    path.parent.mkdir(parents=True)
    path.write_bytes(canonical_bytes(capture_to_handoff(capture())))
    return configured, path


@pytest.mark.parametrize("route", ["direct", "relay"])
@pytest.mark.parametrize("failure", ["before_commit", "after_commit_timeout", "bad_ack", "mismatch_ack"])
def test_target_outage_and_unconfirmed_commit_are_not_the_same(tmp_path, monkeypatch, target, route, failure):
    configured, path = target
    old = path.read_bytes()
    new = canonical_bytes(capture_to_handoff(failed_capture()))
    output = tmp_path/"handoff.json"
    output.write_bytes(new)
    calls = []
    def transport(command, **kwargs):
        calls.append(command[-2])
        if command[-2] == "example-source":
            return SimpleNamespace(returncode=0, stdout=new)
        assert command[-2] == "example-target"
        if failure == "before_commit":
            raise subprocess.TimeoutExpired("ssh-not-executed", 15)
        response = _execute_public_writer(command, configured=configured, **kwargs)
        assert response.returncode == 0
        if failure == "after_commit_timeout":
            raise subprocess.TimeoutExpired("ssh-not-executed", 15)
        response.stdout = b"not-json" if failure == "bad_ack" else b'{"sha256":"wrong","bytes":0}'
        return response
    monkeypatch.setattr(subprocess, "run", transport)
    with pytest.raises((ValueError, subprocess.SubprocessError)):
        if route == "direct":
            collector_cli.transfer_handoff(output, "example-target")
        else:
            relay_cli.relay("example-source", "/source/mtg.json", "example-target", site(), output)
    assert calls == (["example-source", "example-target"] if route == "relay" else ["example-target"])
    assert path.read_bytes() == (old if failure == "before_commit" else new)
    assert output.read_bytes() == new  # Local failure publication is not remote-delivery proof.
    snapshot = read_mtg_handoff(str(path), site(), RECEIVED+timedelta(minutes=1))
    assert (snapshot.latest(RECEIVED+timedelta(minutes=1), RECEIVED+timedelta(minutes=1)) is not None) == (
        failure == "before_commit")
    assert not list(path.parent.glob(".mtg-*"))


@pytest.mark.parametrize("source_failure", ["nonzero", "timeout", "invalid_json"])
@pytest.mark.parametrize("target_available", [False, True])
def test_relay_source_tombstone_requires_successful_target_delivery(tmp_path, monkeypatch, target, source_failure, target_available):
    configured, path = target
    old = path.read_bytes()
    output = tmp_path/"relay.json"
    calls = []
    def transport(command, **kwargs):
        calls.append(command[-2])
        if command[-2] == "example-target":
            if not target_available:
                raise OSError("synthetic target outage")
            return _execute_public_writer(command, configured=configured, **kwargs)
        assert command[-2] == "example-source"
        if source_failure == "timeout":
            raise subprocess.TimeoutExpired("ssh-not-executed", 15)
        return SimpleNamespace(returncode=255 if source_failure == "nonzero" else 0, stdout=b"invalid-json")
    monkeypatch.setattr(subprocess, "run", transport)
    if target_available:
        assert relay_cli.relay("example-source", "/source/mtg.json", "example-target", site(), output) == "handoff_transport_error"
    else:
        with pytest.raises(OSError):
            relay_cli.relay("example-source", "/source/mtg.json", "example-target", site(), output)
    failed = json.loads(output.read_bytes())
    assert failed["status"] == failed["error"] == "handoff_transport_error"
    assert failed["received_at"] is None and failed["intervals"] == []
    assert datetime.fromisoformat(failed["observed_failure_at"]).utcoffset() is not None
    assert path.read_bytes() == (output.read_bytes() if target_available else old)
    assert calls == ["example-source", "example-target"]


def test_local_relay_publication_failure_never_reaches_target(tmp_path, monkeypatch, target):
    _, path = target
    old = path.read_bytes()
    calls = []
    def transport(command, **kwargs):
        calls.append(command[-2])
        return SimpleNamespace(returncode=0, stdout=old)
    def denied(*args):
        raise OSError("synthetic local write failure")
    monkeypatch.setattr(subprocess, "run", transport)
    monkeypatch.setattr(relay_cli, "write_output", denied)
    with pytest.raises(OSError):
        relay_cli.relay("example-source", "/source/mtg.json", "example-target", site(), tmp_path/"relay.json")
    assert calls == ["example-source"] and path.read_bytes() == old


@pytest.mark.parametrize("failure", ["guard", "collect", "persist", "publish", "transfer", "none"])
async def test_collector_failure_boundaries_preserve_local_vs_target_distinction(tmp_path, monkeypatch, target, failure):
    configured, path = target
    old = path.read_bytes()
    output = tmp_path/"local.json"
    output.write_bytes(old)
    value = failed_capture()
    order = []
    def guard(*args):
        order.append("guard")
        if failure == "guard":
            raise OSError("synthetic capacity failure")
    async def poll(*args, **kwargs):
        order.append("collect")
        if failure == "collect":
            raise TimeoutError("synthetic acquisition timeout")
        return value, []
    def save(captured, records):
        order.append("persist")
        if failure == "persist":
            raise OSError("synthetic archive failure")
        saved = persist(tmp_path, captured)
        return {"capture_path": str(saved.relative_to(tmp_path/"archive"))}
    real_publish = collector_cli.publish_capture
    def publish(source, destination):
        order.append("publish")
        if failure == "publish":
            raise OSError("synthetic publication failure")
        return real_publish(source, destination)
    def transport(command, **kwargs):
        order.append("transfer")
        if failure == "transfer":
            raise OSError("synthetic target outage")
        return _execute_public_writer(command, configured=configured, **kwargs)
    monkeypatch.setattr(collector_cli, "publish_capture", publish)
    monkeypatch.setattr(subprocess, "run", transport)
    collector = SimpleNamespace(aiohttp=SimpleNamespace(ClientTimeout=lambda **_: None, ClientSession=lambda **_: Session()),
                                collect_poll=poll)
    archive = SimpleNamespace(root=tmp_path/"archive", guard=guard, persist=save)
    args = (collector, {"satellite_interval_seconds": 600, "interval_seconds": 300}, {}, archive, output)
    if failure in {"guard", "collect", "persist", "publish"}:
        with pytest.raises((OSError, TimeoutError)):
            await collector_cli.run(*args, once=True, ssh_host="example-target")
    else:
        result = await collector_cli.run(*args, once=True, ssh_host="example-target")
        assert result == {"polls": 1, "satellite_attempts": 1, "transfer_errors": int(failure == "transfer")}
    published = failure in {"transfer", "none"}
    assert output.read_bytes() == (canonical_bytes(capture_to_handoff(value)) if published else old)
    assert path.read_bytes() == (output.read_bytes() if failure == "none" else old)
    assert order == ["guard", "collect", "persist", "publish", "transfer"][:len(order)]


@pytest.mark.parametrize("provider_failed", [False, True])
async def test_not_due_poll_retries_identical_published_bytes_without_new_attempt(tmp_path, monkeypatch, target, provider_failed):
    configured, path = target
    output = tmp_path/"local.json"
    due = []
    sent = []
    value = failed_capture() if provider_failed else capture()
    published = canonical_bytes(capture_to_handoff(value))
    class Finished(Exception):
        pass
    clock = SimpleNamespace(now=0.)
    async def sleep(seconds):
        clock.now += seconds
    async def poll(*args, satellite_due):
        if len(due) == 2:
            raise Finished
        due.append(satellite_due)
        return value if satellite_due else {**capture(), "satellite_poll_status": "not_due", "satellite": []}, []
    def save(captured, records):
        saved = persist(tmp_path, captured)
        return {"capture_path": str(saved.relative_to(tmp_path/"archive"))}
    def transport(command, **kwargs):
        sent.append(kwargs["input"])
        if len(sent) == 1:
            raise OSError("synthetic first delivery failure")
        return _execute_public_writer(command, configured=configured, **kwargs)
    monkeypatch.setattr(collector_cli, "asyncio", SimpleNamespace(get_running_loop=lambda: SimpleNamespace(time=lambda: clock.now),
        timeout=asyncio.timeout, sleep=sleep, to_thread=asyncio.to_thread))
    monkeypatch.setattr(subprocess, "run", transport)
    collector = SimpleNamespace(aiohttp=SimpleNamespace(ClientTimeout=lambda **_: None, ClientSession=lambda **_: Session()),
                                collect_poll=poll)
    archive = SimpleNamespace(root=tmp_path/"archive", guard=lambda *_: None, persist=save)
    with pytest.raises(Finished):
        await collector_cli.run(collector, {"interval_seconds": 300, "satellite_interval_seconds": 600},
                                {}, archive, output, ssh_host="example-target")
    assert due == [True, False] and sent == [published, published]
    assert path.read_bytes() == output.read_bytes() == published
    assert json.loads(published)["received_at"] == (None if provider_failed else RECEIVED.isoformat())


def test_relay_success_does_not_certify_collector_health_or_refresh_stale_input(tmp_path, monkeypatch, target):
    configured, path = target
    old = path.read_bytes()
    def transport(command, **kwargs):
        if command[-2] == "example-source":
            return SimpleNamespace(returncode=0, stdout=old)  # Readable even if collector has stopped.
        assert command[-2] == "example-target"
        return _execute_public_writer(command, configured=configured, **kwargs)
    monkeypatch.setattr(subprocess, "run", transport)
    assert relay_cli.relay("example-source", "/source/mtg.json", "example-target", site(), tmp_path/"relay.json") == "ok"
    assert path.read_bytes() == old
    expires = CELL_END+timedelta(minutes=30)
    snapshot = read_mtg_handoff(str(path), site(), expires)
    assert snapshot.received_at == RECEIVED and snapshot.latest(expires, expires)
    assert snapshot.latest(expires+timedelta(microseconds=1), expires+timedelta(microseconds=1)) is None
    assert snapshot.latest(RECEIVED+timedelta(minutes=30, microseconds=1), RECEIVED) is None
    with pytest.raises(ValueError, match="future satellite receipt"):
        parse_mtg_handoff(json.loads(old), site(), RECEIVED-timedelta(microseconds=1))


def test_retained_eligible_success_can_fill_first_quarter_without_a_new_learning_gate(target):
    _, path = target
    now = RECEIVED+timedelta(minutes=1)
    config = site()
    inputs = {"power_w": 500, "power_time": now, "ghi_w_m2": 500, "ghi_time": now, "curtailed_or_invalid": False}
    options = {"solar_position_fn": lambda *_: SolarPosition(30, 180, 60), "clear_sky_ghi_fn": lambda *_: 500,
               "reference_powers_fn": lambda *_: (100, 1000)}
    table = BeamShadeTable()
    snapshot = read_mtg_handoff(str(path), config, now)
    accepted = evaluate_mtg_shade_step(config, config.inverters[0], (), now, (), table, inputs, snapshot, **options)
    assert accepted["decision"]["accepted"]
    assert not table.record(config.inverters[0].id, 180, 30, now+timedelta(seconds=1), .9, as_of=now+timedelta(seconds=1))
    failed = parse_mtg_handoff(capture_to_handoff(failed_capture()), config, now)
    rejected = evaluate_mtg_shade_step(config, config.inverters[0], (), now, (), BeamShadeTable(), inputs, failed, **options)
    assert not rejected["decision"]["accepted"] and "no_reference" in rejected["decision"]["reasons"]
