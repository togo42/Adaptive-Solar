#!/usr/bin/env python3
"""Publish the existing collector's last MTG attempt; no network acquisition.

Call after a persisted irradiance-live-capture-v1 capture. A not_due HA-only
capture leaves the handoff unchanged. A failed MTG attempt replaces success.
The output contains no HA states, credentials or raw response body.
"""
from __future__ import annotations

import argparse
from datetime import datetime
import gzip
import hashlib
import json
from pathlib import Path
import re
import sys

if __package__ in (None, ""):
    sys.path.insert(0, str(Path(__file__).resolve().parents[1]))

from custom_components.adaptive_solar.core.archive import canonical_bytes
from custom_components.adaptive_solar.core.models import utc_time
from custom_components.adaptive_solar.core.mtg_shade import MAX_CELLS, MAX_HANDOFF_BYTES, MTG_SOURCE
from scripts.replay_paths import write_output

MAX_CAPTURE_BYTES = 16 * 1024 * 1024


def _time(value):
    return utc_time(datetime.fromisoformat(value))


def capture_to_handoff(capture):
    """Retain the original attempt, including partial tail cells and failures."""
    if not isinstance(capture, dict) or capture.get("schema") != "irradiance-live-capture-v1":
        raise ValueError("unsupported collector capture")
    if capture.get("satellite_poll_status") == "not_due" and capture.get("satellite") == []:
        return None
    attempts = capture.get("satellite")
    if capture.get("satellite_poll_status") != "performed" or not isinstance(attempts, list) or len(attempts) != 1:
        raise ValueError("expected exactly one MTG attempt")
    attempt = attempts[0]
    if not isinstance(attempt, dict) or attempt.get("source_id") != MTG_SOURCE:
        raise ValueError("unexpected satellite source")
    site = capture["config"]["site"]
    location = {key: site[key] for key in ("latitude", "longitude")}
    if any(type(value) not in (int, float) for value in location.values()):
        raise ValueError("invalid satellite site")
    requested, finished = _time(attempt["requested_at"]), _time(capture["finished_at"])
    if not _time(capture["started_at"]) <= requested <= finished:
        raise ValueError("invalid satellite attempt times")
    if attempt.get("received_at") is not None and not requested <= _time(attempt["received_at"]) <= finished:
        raise ValueError("invalid satellite receipt")
    rows = attempt.get("intervals")
    if not isinstance(rows, list) or len(rows) > MAX_CELLS:
        raise ValueError("satellite interval bound exceeded")
    fields = ("start", "end", "available_at", "unit", "ghi", "dhi", "direct", "dni")
    result = {"schema": "mtg-shade-handoff-v1", "site": location,
              **{key: attempt.get(key) for key in ("source_id", "status", "error", "requested_at",
                                                   "received_at", "latest_complete_end", "body_sha256")},
              "intervals": [{key: row[key] for key in fields} for row in rows]}
    if len(canonical_bytes(result)) > MAX_HANDOFF_BYTES:
        raise ValueError("MTG handoff exceeds bound")
    return result


def read_capture(path):
    """Verify persisted immutable collector bytes before removing private fields."""
    path = Path(path)
    if (any(part.is_symlink() for part in (path, *path.parents)) or not path.is_file()
            or not re.fullmatch(r"[0-9a-f]{64}\.json\.gz", path.name)
            or path.stat().st_size > MAX_CAPTURE_BYTES):
        raise ValueError("unsafe capture file")
    with gzip.open(path, "rb") as stream:
        raw = stream.read(MAX_CAPTURE_BYTES + 1)
    if len(raw) > MAX_CAPTURE_BYTES or hashlib.sha256(raw).hexdigest() != path.name[:-8]:
        raise ValueError("collector capture hash mismatch")
    capture = json.loads(raw)
    if canonical_bytes(capture) != raw:
        raise ValueError("noncanonical collector capture")
    return capture


def publish_capture(capture_path, output):
    capture_path, output = Path(capture_path), Path(output)
    if ".storage" in output.parts or any(part.is_symlink() for part in (output, *output.parents)):
        raise ValueError("unsafe MTG output path")
    handoff = capture_to_handoff(read_capture(capture_path))
    if handoff is None:
        return False
    # The source archive remains immutable. Real receipt times are not refreshed
    # by publication or transfer to HA, even when the same attempt is sent twice.
    write_output(canonical_bytes(handoff).decode(), output, capture_path.parents[2], (capture_path,))
    return True


def main(argv=None):
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--capture", type=Path, required=True)
    parser.add_argument("--output", type=Path, required=True)
    args = parser.parse_args(argv)
    try:
        published = publish_capture(args.capture, args.output)
    except (OSError, ValueError, TypeError, KeyError, RecursionError):
        print("MTG handoff publication failed; no source data or exception text exported.", file=sys.stderr)
        return 2
    print(json.dumps({"published": published}))
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
