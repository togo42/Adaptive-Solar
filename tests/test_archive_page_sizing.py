"""Compare incremental journal sizing against full candidate encoding."""
from datetime import UTC, datetime
from hashlib import sha256
import json
from uuid import uuid4

import pytest

from custom_components.adaptive_solar.core import archive
from custom_components.adaptive_solar.core.archive import (
    ArchiveError, ArchiveJournal, MAX_EVENT_BYTES, MAX_PAGE_BYTES, MAX_PAGE_EVENTS,
    canonical_bytes, parse_cursor, validate_envelope, validate_page,
)

NOW = datetime(2026, 12, 24, 10, tzinfo=UTC)


def original_page(journal, cursor, limit, max_bytes):
    """Original growing-page algorithm, including lookahead validation."""
    meta = journal.stats()
    gen = meta["generation"]
    oldest = meta["next_sequence"] - meta["events"]
    request = parse_cursor(cursor)
    start = request[1] if request and request[0] == gen else 0
    if start >= meta["next_sequence"]:
        raise ArchiveError("Cursor is ahead of archive journal")
    gap = None
    if request and request[0] != gen:
        gap = {"reason": "generation_changed", "from": 1, "to": oldest - 1}
    elif start < oldest - 1:
        gap = {"reason": "retention_or_overflow", "from": start + 1, "to": oldest - 1}
    position = max(start, oldest - 1)
    page = dict(schema=1, generation=gen, requested_cursor=cursor, oldest_sequence=oldest,
                next_cursor=f"{gen}:{position}", events=[], gap=gap)
    with journal._db() as db:
        for seq, raw in db.execute("SELECT sequence,raw FROM events WHERE sequence>? ORDER BY sequence LIMIT ?",
                                   (position, limit)):
            event = validate_envelope(json.loads(raw))
            candidate = {**page, "events": [*page["events"], event], "next_cursor": f"{gen}:{seq}"}
            if len(canonical_bytes(candidate)) > max_bytes:
                if not page["events"]:
                    raise ArchiveError("Page byte bound cannot fit next event; increase max_bytes")
                break
            page = candidate
    return validate_page(page)


def compare(journal, cursor, limit, max_bytes):
    try:
        expected = original_page(journal, cursor, limit, max_bytes)
    except ArchiveError as err:
        with pytest.raises(ArchiveError) as actual:
            journal.page(cursor, limit=limit, max_bytes=max_bytes)
        assert str(actual.value) == str(err)
    else:
        actual = journal.page(cursor, limit=limit, max_bytes=max_bytes)
        assert canonical_bytes(actual) == canonical_bytes(expected)
        assert len(canonical_bytes(actual)) <= max_bytes


def batch(start, count):
    return [("Wetter", {"☀": ["日本語", "🍂", None, True, 1.25e-9, -0.0, {"quoted": '"\\\n'}],
                        "x": "ä" * (30 + index % 20)}, NOW, f"Größe-{index}")
            for index in range(start, start + count)]


def test_exact_boundaries_digit_rollovers_unicode_and_noncanonical_storage(tmp_path):
    journal = ArchiveJournal(tmp_path)
    compare(journal, None, 1, 512)
    events = journal.append_many(batch(1, 102))
    gen = events[0]["generation"]
    # Older valid rows may contain extra whitespace, escaped unicode or a
    # different key order. Raw BLOB length would stop these pages too early.
    with journal._db() as db:
        for event in (events[8], events[99]):
            raw = json.dumps(event, ensure_ascii=True, indent=4).encode()
            assert len(raw) > len(canonical_bytes(event))
            db.execute("UPDATE events SET raw=? WHERE sequence=?", (raw, event["sequence"]))
    for cursor in (None, f"{gen}:7", f"{gen}:009", f"{gen}:９８", f"{gen}:102",
                   f"{gen}:103", f"{uuid4()}:3000"):
        compare(journal, cursor, 5, 512)
        if cursor == f"{gen}:103":
            continue
        for count in (1, 2, 3, 5):
            page = original_page(journal, cursor, count, MAX_PAGE_BYTES)
            size = len(canonical_bytes(page))
            for bound in (size - 1, size, size + 1):
                compare(journal, cursor, 5, max(512, bound))
            compare(journal, cursor, count, MAX_PAGE_BYTES)


def test_retention_and_generation_gap_metadata_count_towards_each_budget(tmp_path):
    journal = ArchiveJournal(tmp_path, max_events=6)
    journal.append_many(batch(1, 6))
    journal.append_many(batch(7, 6))
    gen = journal.stats()["generation"]
    for cursor in (None, f"{gen}:2", f"{gen}:6", f"{uuid4()}:1000"):
        for count in range(1, 7):
            exact = len(canonical_bytes(original_page(journal, cursor, count, MAX_PAGE_BYTES)))
            for bound in (exact - 1, exact):
                compare(journal, cursor, MAX_PAGE_EVENTS, bound)


@pytest.mark.parametrize("damage", ["checksum", "malformed", "sequence"])
def test_corrupt_envelope_and_discontinuous_final_page_fail_closed(tmp_path, damage):
    journal = ArchiveJournal(tmp_path)
    first, second = journal.append_many(batch(1, 2))
    exact = len(canonical_bytes(journal.page(limit=1)))
    if damage == "checksum":
        second["payload"]["x"] = "changed"
    elif damage == "malformed":
        del second["kind"]
    else:
        second["sequence"] = 3
        del second["sha256"]
        second["sha256"] = sha256(canonical_bytes(second)).hexdigest()
    with journal._db() as db:
        db.execute("UPDATE events SET raw=? WHERE sequence=2", (canonical_bytes(second),))
    assert journal.page(limit=1)["events"] == [first]
    # An invalid next envelope must be rejected even when it would not fit.
    bound = MAX_PAGE_BYTES if damage == "sequence" else exact
    with pytest.raises(ArchiveError):
        journal.page(limit=2, max_bytes=bound)
    compare(journal, None, 2, bound)


def test_event_and_page_hard_limits_are_independent(tmp_path):
    journal = ArchiveJournal(tmp_path)
    template = dict(schema=1, generation=journal.stats()["generation"], sequence=1, kind="chunk",
                    event_id="e1", received_at=NOW.isoformat(), payload={"x": ""}, sha256="0" * 64)
    value = "x" * (MAX_EVENT_BYTES - len(canonical_bytes(template)))
    journal.append_many([("chunk", {"x": value}, NOW, f"e{i}") for i in range(1, 5)])
    page = journal.page(max_bytes=MAX_PAGE_BYTES)
    assert len(page["events"]) == 3
    assert all(len(canonical_bytes(e)) == MAX_EVENT_BYTES for e in page["events"])
    compare(journal, None, 4, MAX_PAGE_BYTES)
    compare(journal, page["next_cursor"], 4, MAX_PAGE_BYTES)


def test_full_page_is_encoded_only_once_and_only_at_final_validation(tmp_path, monkeypatch):
    journal = ArchiveJournal(tmp_path)
    journal.append_many(batch(1, MAX_PAGE_EVENTS))
    sizes = []

    def trace(value):
        if isinstance(value, dict) and "events" in value and len(value["events"]) > 1:
            sizes.append(len(value["events"]))
        return canonical_bytes(value)

    monkeypatch.setattr(archive, "canonical_bytes", trace)
    page = journal.page(limit=MAX_PAGE_EVENTS, max_bytes=MAX_PAGE_BYTES)
    assert len(page["events"]) == MAX_PAGE_EVENTS
    assert sizes == [MAX_PAGE_EVENTS]
