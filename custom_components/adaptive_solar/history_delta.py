"""One bounded cumulative delta over a rollback-readable history_v2 checkpoint.

All functions run on detached snapshots. No HA or I/O dependencies: restore()
also reconstructs the logical history from the two offline Store data objects.
"""
from __future__ import annotations

from dataclasses import dataclass
from hashlib import sha256
import json

from .const import MAX_ARCHIVE_ROWS, MAX_TRAINING_ROWS

MAX_DELTA_BYTES = 1024 * 1024
MAX_DELTA_WRITES = 120
SUPERSEDES = "supersedes_history_delta_sha256"
_ROWS = {"archive": MAX_ARCHIVE_ROWS, "intervals": MAX_TRAINING_ROWS}
_VARIABLE = {"daily_snapshots", "daily_snapshot_provenance", "daily_snapshot_curves", "beam_shade_v1"}


def _encoded(value) -> bytes:
    return json.dumps(value, sort_keys=True, ensure_ascii=False, allow_nan=False, separators=(",", ":")).encode()


def checkpoint_digest(data: dict) -> str:
    """Canonical JSON lines, with bounded row batches to avoid a whole-file buffer."""
    digest = sha256(_encoded({key: value for key, value in data.items() if key not in _ROWS}))
    for key in _ROWS:
        rows = data[key]
        digest.update(b"\n" + _encoded([key, len(rows)]))
        for start in range(0, len(rows), 64):
            digest.update(b"\n" + _encoded(rows[start:start + 64]))
    return digest.hexdigest()


def _changes(old: list, current: list) -> list:
    """Encode unchanged runs by [first, stop), other rows literally in order.

    Published rows, including their nested parts/features, are immutable. Both
    snapshots own strong references throughout, so object IDs cannot be reused.
    Corrections and merged measurements always replace the affected row.
    """
    positions = {id(row): i for i, row in enumerate(old)}
    pieces = []
    for row in current:
        index = positions.get(id(row))
        if index is None:
            pieces.append(row)
        elif pieces and isinstance(pieces[-1], list) and pieces[-1][1] == index:
            pieces[-1][1] += 1
        else:
            pieces.append([index, index + 1])
    return pieces


def _expand(old: list, pieces: list, limit: int) -> list:
    if not isinstance(pieces, list) or not isinstance(old, list) or max(len(old), len(pieces)) > limit:
        raise ValueError("unbounded history delta")
    rows = []
    for part in pieces:
        if isinstance(part, dict) and len(rows) < limit:
            rows.append(part)
        elif (isinstance(part, list) and len(part) == 2 and all(type(i) is int for i in part)
              and 0 <= part[0] < part[1] <= len(old) and len(rows) + part[1] - part[0] <= limit):
            rows.extend(old[part[0]:part[1]])
        else:
            raise ValueError("invalid history delta row or range")
    return rows


def delta_digest(delta: dict) -> str:
    """Reject damaged or unknown overlays, including orphaned stale writes."""
    if (set(delta) != {"checkpoint_sha256", "changes", "sha256"} or not isinstance(delta["changes"], dict)
            or delta["changes"].keys() - _VARIABLE - _ROWS.keys()):
        raise ValueError("unrecognized history delta")
    raw = _encoded({k: v for k, v in delta.items() if k != "sha256"})
    if len(raw) > MAX_DELTA_BYTES or sha256(raw).hexdigest() != delta["sha256"]:
        raise ValueError("history delta checksum or size mismatch")
    return delta["sha256"]


def restore(primary: dict | None, delta: dict | None) -> dict | None:
    """Reconstruct before applying the normal history schema and validation gates."""
    if delta is None:
        return primary
    if primary is None:
        raise ValueError("missing history checkpoint")
    if delta_digest(delta) == primary.get(SUPERSEDES):
        # A crash after replacing the checkpoint but before removing its old
        # delta is harmless. No other mismatched pair may silently lose rows.
        return primary
    if checkpoint_digest(primary) != delta["checkpoint_sha256"]:
        raise ValueError("wrong history checkpoint")
    current = dict(primary)
    for key, value in delta["changes"].items():
        current[key] = _expand(primary[key], value, _ROWS[key]) if key in _ROWS else value
    return current


@dataclass(frozen=True, slots=True)
class Checkpoint:
    """State acknowledged on disk, never a speculative in-flight replacement."""

    data: dict
    digest: str | None = None
    last_delta: str | None = None
    writes: int = 0

    def plan(self, current: dict, force: bool) -> tuple[dict | None, Checkpoint] | None:
        """Return None for a checkpoint, (None, self) for a redundant write."""
        if self.data.keys() - {SUPERSEDES} != current.keys():
            return None
        changes = {}
        for key, value in current.items():
            previous = self.data[key]
            if key in _ROWS:
                if len(previous) != len(value) or any(a is not b for a, b in zip(previous, value)):
                    changes[key] = _changes(previous, value)
            elif _encoded(previous) != _encoded(value):
                if key not in _VARIABLE:
                    return None  # Configuration or learning contract changed.
                changes[key] = value
        if not changes and self.last_delta is None:
            return None, self
        if force:
            return None
        digest = self.digest or checkpoint_digest(self.data)
        body = {"checkpoint_sha256": digest, "changes": changes}
        raw = _encoded(body)
        checksum = sha256(raw).hexdigest()
        if checksum == self.last_delta:
            return None, self
        if self.writes >= MAX_DELTA_WRITES or len(raw) > MAX_DELTA_BYTES:
            return None
        return {**body, "sha256": checksum}, Checkpoint(self.data, digest, checksum, self.writes + 1)
