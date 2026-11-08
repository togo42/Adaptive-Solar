"""The production runner reuses one collector and only transfers real receipts."""
import builtins
import asyncio
from contextlib import redirect_stdout
import io
import json
from pathlib import Path
import shlex
from types import SimpleNamespace
from unittest.mock import AsyncMock, MagicMock, patch

import pytest

from scripts.collect_mtg_shade import COLLECTOR_FILES, load_collector, run, transfer_handoff


class Session:
    async def __aenter__(self):
        return self

    async def __aexit__(self, *args):
        pass


@pytest.mark.parametrize("failure", [False, True])
async def test_one_poll_persists_before_publishing_including_failure(tmp_path, failure):
    ordered = []
    capture = {"satellite": [{"status": "transport_error" if failure else "ok"}]}
    collector = SimpleNamespace(aiohttp=SimpleNamespace(ClientTimeout=lambda **_: None,
                                ClientSession=lambda **_: Session()),
                                collect_poll=AsyncMock(return_value=(capture, [])))
    def persist(value, records):
        assert value == capture
        ordered.append("persist")
        return {"capture_path": "capture.json.gz"}
    def publish(path, output):
        assert path == tmp_path / "archive/capture.json.gz"
        ordered.append("publish")
        output.write_text("{}")
        return True
    archive = SimpleNamespace(root=tmp_path / "archive", guard=MagicMock(), persist=persist)
    output = tmp_path / "handoff.json"
    with patch("scripts.collect_mtg_shade.publish_capture", side_effect=publish), patch(
            "scripts.collect_mtg_shade.transfer_handoff", side_effect=lambda *_: ordered.append("transfer")):
        result = await run(collector, {"satellite_interval_seconds": 600, "interval_seconds": 300},
                           {}, archive, output, once=True, ssh_host="example-host")
    assert result == {"polls": 1, "satellite_attempts": 1, "transfer_errors": 0}
    assert ordered == ["persist", "publish", "transfer"]
    collector.collect_poll.assert_awaited_once()
    assert collector.collect_poll.call_args.kwargs == {"satellite_due": True}


def test_ssh_transfer_never_accepts_command_injection_or_unknown_receipt(tmp_path):
    path = tmp_path / "handoff.json"
    path.write_text("{}")
    with patch("scripts.collect_mtg_shade.subprocess.run") as process:
        with pytest.raises(ValueError):
            transfer_handoff(path, "host;bad")
        process.assert_not_called()
        process.return_value = SimpleNamespace(returncode=0, stdout=b'{"sha256":"wrong","bytes":2}')
        with pytest.raises(ValueError, match="readback"):
            transfer_handoff(path, "example-host")
        command = process.call_args.args[0]
        assert "StrictHostKeyChecking=yes" in command
        assert "ForwardAgent=no" in command
        assert process.call_args.kwargs["input"] == b"{}"


def test_public_runner_does_not_embed_installation_or_credentials():
    source = Path("scripts/collect_mtg_shade.py").read_text()
    assert "192.168." not in source
    assert "HA_TOKEN" not in source
    assert ".storage/" not in source


def test_pinned_collector_uses_pinned_helpers_not_publishers_module(tmp_path):
    import hashlib
    import sys
    from scripts import replay_paths

    scripts = tmp_path / "scripts"
    scripts.mkdir()
    for name in COLLECTOR_FILES:
        (scripts / name).write_text("PIN = 'collector-cohort'\n")
    (scripts / "collect_irradiance_live.py").write_text(
        "from scripts.replay_paths import PIN\n"
        "from scripts import collect_irradiance, collect_irradiance_sources, irradiance_common\n")
    manifest = {name: hashlib.sha256((scripts / name).read_bytes()).hexdigest() for name in COLLECTOR_FILES}
    original = sys.modules["scripts.replay_paths"]
    collector = load_collector(tmp_path, manifest)
    assert collector.PIN == "collector-cohort"
    assert sys.modules["scripts.replay_paths"] is original is replay_paths


def _execute_public_writer(command, *, input, configured, **kwargs):
    """Execute the exact emitted remote script; only /config is mapped locally."""
    remote = shlex.split(command[-1])
    assert remote[:3] == ['python3', '-B', '-c'] and len(remote) == 4
    output = io.StringIO()
    original_import = builtins.__import__

    def imports(name, *args, **kw):
        if name == 'pathlib':
            def sandbox_path(value):
                if value == '/config':
                    return configured
                if value == '/config/adaptive_solar_inputs':
                    return configured / 'adaptive_solar_inputs'
                return Path(value)
            return SimpleNamespace(Path=sandbox_path)
        if name == 'sys':
            return SimpleNamespace(stdin=SimpleNamespace(buffer=io.BytesIO(input)))
        return original_import(name, *args, **kw)

    try:
        with redirect_stdout(output):
            exec(remote[3], {'__builtins__': {**vars(builtins), '__import__': imports}})
    except (AssertionError, OSError, ValueError, KeyError) as error:
        return SimpleNamespace(returncode=1, stdout=b'', stderr=type(error).__name__.encode())
    return SimpleNamespace(returncode=0, stdout=output.getvalue().encode(), stderr=b'')


@pytest.mark.parametrize('alias', [False, True])
def test_real_public_ssh_writer_trusts_only_fixed_config_root(tmp_path, alias):
    real = tmp_path / 'real-config'
    real.mkdir()
    configured = tmp_path / 'config-alias' if alias else real
    if alias:
        configured.symlink_to(real, target_is_directory=True)
    source = tmp_path / 'source.json'
    raw = json.dumps({'schema': 'mtg-shade-handoff-v1', 'received_at': '2026-11-08T10:11:12Z'}).encode()
    source.write_bytes(raw)
    with patch('scripts.collect_mtg_shade.subprocess.run',
               side_effect=lambda command, **kw: _execute_public_writer(command, configured=configured, **kw)):
        transfer_handoff(source, 'example-host')
    target = real / 'adaptive_solar_inputs/mtg-latest.json'
    assert target.read_bytes() == source.read_bytes() == raw
    assert target.stat().st_mode & 0o777 == 0o600
    assert not list(target.parent.glob('.mtg-*'))


@pytest.mark.parametrize('unsafe', ['suffix_symlink', 'file_symlink', 'hardlink', 'wrong_schema'])
def test_public_ssh_writer_preserves_suffix_and_file_guards(tmp_path, unsafe):
    real = tmp_path / 'real-config'
    real.mkdir()
    configured = tmp_path / 'config-alias'
    configured.symlink_to(real, target_is_directory=True)
    outside = tmp_path / 'outside'
    outside.mkdir()
    original = outside / 'original.json'
    original.write_bytes(b'original data')
    folder = real / 'adaptive_solar_inputs'
    if unsafe == 'suffix_symlink':
        folder.symlink_to(outside, target_is_directory=True)
    else:
        folder.mkdir()
    target = folder / 'mtg-latest.json'
    if unsafe == 'file_symlink':
        target.symlink_to(original)
    elif unsafe == 'hardlink':
        target.hardlink_to(original)
    else:
        target.write_bytes(b'previous data')
    before = target.read_bytes()
    source = tmp_path / 'source.json'
    source.write_text(json.dumps({'schema': 'wrong' if unsafe == 'wrong_schema' else 'mtg-shade-handoff-v1'}))
    with patch('scripts.collect_mtg_shade.subprocess.run',
               side_effect=lambda command, **kw: _execute_public_writer(command, configured=configured, **kw)):
        with pytest.raises(ValueError, match='transfer failed'):
            transfer_handoff(source, 'example-host')
    assert target.read_bytes() == before
    assert original.read_bytes() == b'original data'
    assert not list(folder.glob('.mtg-*'))


@pytest.mark.parametrize('failed_attempt', [False, True])
async def test_response_latency_does_not_stretch_satellite_clock_to_three_ha_polls(tmp_path, monkeypatch, failed_attempt):
    from scripts import collect_mtg_shade as runner

    class Finished(Exception):
        pass

    clock = SimpleNamespace(now=0.0)
    calls = []

    async def sleep(seconds):
        clock.now += seconds

    async def poll(*args, satellite_due):
        if len(calls) == 3:
            raise Finished
        calls.append((clock.now, satellite_due))
        clock.now += 2.0  # Nonzero real acquisition/response latency.
        return {'status': 'transport_error' if failed_attempt else 'ok'}, []

    monkeypatch.setattr(runner, 'asyncio', SimpleNamespace(
        get_running_loop=lambda: SimpleNamespace(time=lambda: clock.now), timeout=asyncio.timeout,
        sleep=sleep, to_thread=asyncio.to_thread))
    collector = SimpleNamespace(aiohttp=SimpleNamespace(ClientTimeout=lambda **_: None, ClientSession=lambda **_: Session()),
                                collect_poll=poll)
    archive = SimpleNamespace(root=tmp_path, guard=MagicMock(),
                              persist=lambda *_: {'capture_path': 'synthetic-capture.json.gz'})
    monkeypatch.setattr(runner, 'publish_capture', lambda *_: True)
    with pytest.raises(Finished):
        await runner.run(collector, {'interval_seconds': 300, 'satellite_interval_seconds': 600},
                         {}, archive, tmp_path / 'output.json')
    assert calls == [(0.0, True), (300.0, False), (600.0, True)]
