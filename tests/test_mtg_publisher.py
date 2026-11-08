"""Handoff uses the existing immutable attempt, never a new receipt or request."""
from copy import deepcopy
import gzip
import hashlib
import json

import pytest

from custom_components.adaptive_solar.core.archive import canonical_bytes
from scripts.publish_mtg_shade_input import capture_to_handoff, main, publish_capture, read_capture


def capture():
    return {"schema": "irradiance-live-capture-v1", "started_at": "2026-11-08T10:20:00+00:00",
            "finished_at": "2026-11-08T10:20:02+00:00", "satellite_poll_status": "performed",
            "config": {"site": {"latitude": 52, "longitude": 13, "timezone": "Europe/Berlin"}},
            "entities": [{"private_state": "do_not_publish"}],
            "satellite": [{"source_id": "dwd_sis_europe_africa_v4", "status": "ok", "error": None,
                "requested_at": "2026-11-08T10:20:00+00:00", "received_at": "2026-11-08T10:20:01+00:00",
                "latest_complete_end": "2026-11-08T10:10:00+00:00", "body_sha256": "a" * 64,
                "raw_body_base64": "never_publish", "intervals": [
                    {"start": "2026-11-08T10:00:00+00:00", "end": "2026-11-08T10:10:00+00:00",
                     "available_at": "2026-11-08T10:20:01+00:00", "unit": "W/m²",
                     "ghi": 300, "dhi": 100, "direct": 200, "dni": 450}]}]}


def persist(tmp_path, value):
    body = canonical_bytes(value)
    path = tmp_path / "archive" / "captures" / "2026-11" / (hashlib.sha256(body).hexdigest() + ".json.gz")
    path.parent.mkdir(parents=True, exist_ok=True)
    path.write_bytes(gzip.compress(body, mtime=0))
    return path


def test_projection_has_no_private_states_and_preserves_receipts():
    original = capture()
    frozen = deepcopy(original)
    handoff = capture_to_handoff(original)
    assert original == frozen
    assert "never_publish" not in json.dumps(handoff)
    assert "do_not_publish" not in json.dumps(handoff)
    assert handoff["received_at"] == original["satellite"][0]["received_at"]
    assert handoff["intervals"] == original["satellite"][0]["intervals"]
    assert handoff["site"] == {"latitude": 52, "longitude": 13}


def test_failed_attempt_replaces_success_but_not_due_keeps_it(tmp_path):
    value = capture()
    output = tmp_path / "handoff.json"
    assert publish_capture(persist(tmp_path, value), output)
    old = output.read_bytes()
    value.update(satellite_poll_status="not_due", satellite=[])
    assert not publish_capture(persist(tmp_path, value), output)
    assert output.read_bytes() == old
    failed = capture()
    failed["satellite"][0].update(status="transport_error", error="transport_error", received_at=None,
                                  intervals=[], latest_complete_end=None)
    assert publish_capture(persist(tmp_path, failed), output)
    assert json.loads(output.read_bytes())["status"] == "transport_error"
    assert json.loads(output.read_bytes())["intervals"] == []


def test_hash_mismatch_and_input_output_alias_do_not_overwrite(tmp_path):
    path = persist(tmp_path, capture())
    before = path.read_bytes()
    with pytest.raises(ValueError):
        publish_capture(path, path)
    assert path.read_bytes() == before
    path.write_bytes(gzip.compress(b"{}", mtime=0))
    with pytest.raises(ValueError, match="hash mismatch"):
        read_capture(path)


@pytest.mark.parametrize("change", [
    {"received_at": "2026-11-08T10:19:00+00:00"},
    {"received_at": "2026-11-08T10:21:00+00:00"},
    {"source_id": "different"},
])
def test_wrong_source_or_receipt_rejected(change):
    value = capture()
    value["satellite"][0].update(change)
    with pytest.raises(ValueError):
        capture_to_handoff(value)


def test_cli_is_local_only_and_fails_safely(tmp_path, capsys):
    path = persist(tmp_path, capture())
    output = tmp_path / "handoff.json"
    assert main(["--capture", str(path), "--output", str(output)]) == 0
    assert json.loads(capsys.readouterr().out) == {"published": True}
    assert main(["--capture", str(path), "--output", str(tmp_path / ".storage" / "bad.json")]) == 2
    assert not (tmp_path / ".storage").exists()
