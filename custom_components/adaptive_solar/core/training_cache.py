"""One private, closed prefix of a coordinator's chronological training join."""
from __future__ import annotations

from collections import Counter, defaultdict
from dataclasses import dataclass, field, replace
from datetime import datetime
from hashlib import sha256
import marshal

from .measurement import MeasuredBlock
from .models import TrainingSample, utc_time


@dataclass
class JoinState:
    """Only derived results survive. Expanded rows and indexes are per pass."""

    regular: list[TrainingSample] = field(default_factory=list)
    endpoints: dict[str, list[TrainingSample]] = field(default_factory=dict)
    pending: dict[str, MeasuredBlock | None] = field(default_factory=dict)
    outcomes: dict[tuple, set[str]] = field(default_factory=lambda: defaultdict(set))
    accepted: dict[str, set[tuple]] = field(default_factory=lambda: defaultdict(set))
    stored: dict[str, tuple[int, int, list]] = field(default_factory=dict)

    def continuation(self):
        # Published TrainingSamples, measured blocks and merged span lists are
        # read-only. Appending this cycle must never modify the cached prefix.
        return JoinState(
            self.regular.copy(), {key: values.copy() for key, values in self.endpoints.items()},
            self.pending.copy(), defaultdict(set, {k: v.copy() for k, v in self.outcomes.items()}),
            defaultdict(set, {k: v.copy() for k, v in self.accepted.items()}), self.stored.copy(),
        )


@dataclass
class JoinCache:
    """Worker-local candidate, committed only with the successful forecast."""

    key: bytes | None = None
    prefix: JoinState | None = None
    stats: Counter = field(default_factory=Counter)

    def candidate(self):
        return replace(self, stats=self.stats.copy())

    def lookup(self, key: bytes | None):
        if key is not None and key == self.key and self.prefix is not None:
            self.stats["hits"] += 1
            self.stats["reused_samples"] += len(self.prefix.regular) + sum(map(len, self.prefix.endpoints.values()))
            return self.prefix
        if self.prefix is not None:
            self.stats["invalidations"] += 1
        self.key, self.prefix = key, None
        self.stats["bypasses" if key is None else "misses"] += 1
        return None


def closed_prefix(archive, intervals, as_of: datetime, output_caps):
    """Prove that neither an overlap nor a target spans the split.

    Move UTC midnight back to the start of any meter row straddling
    midnight. Both inputs must then consist of two contiguous partitions
    preserving their original order. Endpoint candidates still carry across
    this boundary. For ambiguous overlaps use the complete reference path.
    """
    midnight = utc_time(as_of).replace(hour=0, minute=0, second=0, microsecond=0)
    boundary = midnight
    for row in intervals:
        if utc_time(datetime.fromisoformat(row["end"])) > midnight:
            boundary = min(boundary, utc_time(datetime.fromisoformat(row["start"])))

    def count(rows, *, meters):
        size = 0
        for position, row in enumerate(rows):
            start = utc_time(datetime.fromisoformat(row["start"]))
            end = utc_time(datetime.fromisoformat(row["end"]))
            if end <= start:
                return 0
            if start >= boundary:
                continue
            if end > boundary or position != size:
                return 0
            # expand_interval validates the declared maximum receipt of every
            # coalesced row on a miss. Future labels can never enter this cache.
            if meters and utc_time(datetime.fromisoformat(row["observed_at"])) > as_of:
                return 0
            size += 1
        return size

    origins, meters = count(archive, meters=False), count(intervals, meters=True)
    if not origins or not meters:
        return None
    # In-process digest only, never persisted or decoded. Version 2 preserves
    # numeric types, nested containers and order without reference sharing.
    # Hash one row at a time to avoid an extra history-sized allocation.
    try:
        digest = sha256(marshal.dumps((boundary.isoformat(), output_caps, origins, meters), 2))
        for rows, size in ((archive, origins), (intervals, meters)):
            for position in range(size):
                digest.update(marshal.dumps(rows[position], 2))
    except (ValueError, TypeError, OverflowError):
        return None
    return digest.digest(), origins, meters
