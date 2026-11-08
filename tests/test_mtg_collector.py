"""The production runner reuses one collector and only transfers real receipts."""
from pathlib import Path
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
