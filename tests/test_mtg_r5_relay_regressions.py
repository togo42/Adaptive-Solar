"""Relay clocks cannot rewrite internally valid attempts or refresh receipts."""
from copy import deepcopy
from datetime import UTC, datetime, timedelta
import json
from types import SimpleNamespace

import pytest

from custom_components.adaptive_solar.core.archive import canonical_bytes
from custom_components.adaptive_solar.core.mtg_shade import parse_mtg_handoff
from scripts import relay_mtg_shade_input as relay_cli
from scripts.publish_mtg_shade_input import capture_to_handoff
from tests.test_mtg_options import site
from tests.test_mtg_publisher import capture


RECEIVED = datetime(2026, 11, 8, 10, 20, 1, tzinfo=UTC)


def relay_clock(monkeypatch, at):
    class Clock(datetime):
        @classmethod
        def now(cls, tz=None):
            return at.astimezone(tz) if tz is not None else at.replace(tzinfo=None)

    monkeypatch.setattr(relay_cli, "datetime", Clock)


@pytest.mark.parametrize("clock_offset", [-60, -1, 0, 60, 86400])
@pytest.mark.parametrize("failed_attempt", [False, True])
def test_relay_preserves_valid_attempt_independently_of_its_clock(
    tmp_path, monkeypatch, clock_offset, failed_attempt,
):
    original = capture_to_handoff(capture())
    if failed_attempt:
        original.update(status="http_error", error="http_error", intervals=[], latest_complete_end=None)
    frozen = deepcopy(original)
    relay_clock(monkeypatch, RECEIVED + timedelta(seconds=clock_offset))
    monkeypatch.setattr(relay_cli.subprocess, "run", lambda *_a, **_kw: SimpleNamespace(
        returncode=0, stdout=canonical_bytes(original)))
    transfers = []
    monkeypatch.setattr(relay_cli, "transfer_handoff", lambda p, host: transfers.append((p.read_bytes(), host)))
    output = tmp_path / "handoff.json"
    assert relay_cli.relay("source", "/source/handoff.json", "target", site(), output) == "ok"
    assert output.read_bytes() == canonical_bytes(frozen)
    assert original == frozen and transfers == [(canonical_bytes(frozen), "target")]
    with pytest.raises(ValueError, match="future satellite receipt"):
        parse_mtg_handoff(json.loads(output.read_bytes()), site(), RECEIVED - timedelta(seconds=1))
    actual = parse_mtg_handoff(json.loads(output.read_bytes()), site(), RECEIVED)
    assert actual.status == ("latest_attempt_failed" if failed_attempt else "ok")
    assert actual.received_at == RECEIVED


def test_cli_preserves_future_receipt_without_refresh_or_clock_tolerance(tmp_path, monkeypatch):
    original = capture_to_handoff(capture())
    relay_clock(monkeypatch, RECEIVED - timedelta(seconds=60))
    monkeypatch.setattr(relay_cli.subprocess, "run", lambda *_a, **_kw: SimpleNamespace(
        returncode=0, stdout=canonical_bytes(original)))
    monkeypatch.setattr(relay_cli, "transfer_handoff", lambda *_a: None)
    config, output = tmp_path / "site.json", tmp_path / "handoff.json"
    config.write_text(json.dumps(site().to_dict()))
    assert relay_cli.main(["--source-ssh", "source", "--source-path", "/source/handoff.json",
                           "--target-ssh", "target", "--site-json", str(config), "--output", str(output)]) == 0
    assert json.loads(output.read_bytes()) == original


@pytest.mark.parametrize("corrupt", ["site", "partition", "cell_receipt", "missing_receipt"])
def test_relay_clock_independence_does_not_accept_inconsistent_input(tmp_path, monkeypatch, corrupt):
    original = capture_to_handoff(capture())
    if corrupt == "site":
        original["site"]["latitude"] += 1
    elif corrupt == "partition":
        original["intervals"][0]["direct"] = 0
    elif corrupt == "cell_receipt":
        original["intervals"][0]["available_at"] = (RECEIVED - timedelta(seconds=1)).isoformat()
    else:
        original["received_at"] = None
    relay_clock(monkeypatch, RECEIVED - timedelta(seconds=60))
    monkeypatch.setattr(relay_cli.subprocess, "run", lambda *_a, **_kw: SimpleNamespace(
        returncode=0, stdout=canonical_bytes(original)))
    monkeypatch.setattr(relay_cli, "transfer_handoff", lambda *_a: None)
    output = tmp_path / "handoff.json"
    assert relay_cli.relay("source", "/source/handoff.json", "target", site(), output) == "handoff_transport_error"
    assert json.loads(output.read_bytes())["received_at"] is None


@pytest.mark.parametrize("corrupt", ["overflow_receipt", "null_request", "null_capture_config", "deep_json"])
def test_cli_publishes_failed_latest_attempt_for_parser_shape_failures(tmp_path, monkeypatch, corrupt):
    payload = capture_to_handoff(capture())
    if corrupt == "overflow_receipt":
        payload["received_at"] = "9999-12-31T23:59:59-01:00"
    elif corrupt == "null_request":
        payload.pop("site")
        payload["request"] = None
    elif corrupt == "null_capture_config":
        payload = capture()
        payload["config"] = None
    raw = b"[" * 100000 + b"]" * 100000 if corrupt == "deep_json" else canonical_bytes(payload)
    monkeypatch.setattr(relay_cli.subprocess, "run", lambda *_a, **_kw: SimpleNamespace(returncode=0, stdout=raw))
    forwarded = []
    monkeypatch.setattr(relay_cli, "transfer_handoff", lambda p, host: forwarded.append((p.read_bytes(), host)))
    config, output = tmp_path / "site.json", tmp_path / "handoff.json"
    config.write_text(json.dumps(site().to_dict()))
    output.write_bytes(canonical_bytes(capture_to_handoff(capture())))
    assert relay_cli.main(["--source-ssh", "source", "--source-path", "/source/handoff.json",
                           "--target-ssh", "target", "--site-json", str(config), "--output", str(output)]) == 1
    failed = json.loads(output.read_bytes())
    assert failed["status"] == failed["error"] == "handoff_transport_error"
    assert failed["received_at"] is None and failed["intervals"] == [] and failed["observed_failure_at"]
    assert forwarded == [(output.read_bytes(), "target")]
