"""The relay preserves attempts and makes its own transport failure explicit."""
from types import SimpleNamespace
from unittest.mock import patch

from custom_components.adaptive_solar.core.archive import canonical_bytes
from tests.test_mtg_options import site
from scripts.publish_mtg_shade_input import capture_to_handoff
from tests.test_mtg_publisher import capture
from scripts.relay_mtg_shade_input import relay


def test_relay_preserves_source_receipt_and_does_not_acquire(tmp_path):
    expected = capture_to_handoff(capture())
    output = tmp_path / "handoff.json"
    with patch("scripts.relay_mtg_shade_input.subprocess.run", return_value=SimpleNamespace(
            returncode=0, stdout=canonical_bytes(expected))) as ssh, patch(
            "scripts.relay_mtg_shade_input.transfer_handoff") as transfer:
        assert relay("example-host", "/source/mtg.json", "target", site(), output) == "ok"
    assert output.read_bytes() == canonical_bytes(expected)
    ssh.assert_called_once()
    transfer.assert_called_once_with(output, "target")


def test_relay_failure_replaces_success_with_explicit_non_satellite_receipt(tmp_path):
    import json
    output = tmp_path / "handoff.json"
    output.write_text('{"old":"success"}')
    with patch("scripts.relay_mtg_shade_input.subprocess.run", return_value=SimpleNamespace(
            returncode=255, stdout=b"")), patch("scripts.relay_mtg_shade_input.transfer_handoff"):
        assert relay("example-host", "/source/mtg.json", "target", site(), output) == "handoff_transport_error"
    actual = json.loads(output.read_bytes())
    assert actual["status"] == "handoff_transport_error"
    assert actual["received_at"] is None
    assert actual["observed_failure_at"]
    assert actual["intervals"] == []


def test_duplicate_receipt_keys_are_not_canonicalized_into_valid_evidence(tmp_path):
    import json
    expected = canonical_bytes(capture_to_handoff(capture()))
    duplicate = expected[:-1] + b',"received_at":"2026-11-08T10:20:01+00:00"}'
    output = tmp_path / "handoff.json"
    with patch("scripts.relay_mtg_shade_input.subprocess.run", return_value=SimpleNamespace(
            returncode=0, stdout=duplicate)), patch("scripts.relay_mtg_shade_input.transfer_handoff"):
        assert relay("example-host", "/source/mtg.json", "target", site(), output) == "handoff_transport_error"
    assert json.loads(output.read_bytes())["received_at"] is None
