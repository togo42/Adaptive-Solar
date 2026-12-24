"""Committed journal status, retention, retries and producer error boundaries."""
from datetime import UTC, datetime, timedelta
import sqlite3
from types import SimpleNamespace

import pytest

from custom_components.adaptive_solar.archive_export import ArchiveExport, encoded
from custom_components.adaptive_solar.core.archive import ArchiveError, ArchiveJournal

NOW = datetime(2026, 12, 24, 11, tzinfo=UTC)


def event(index, size=1, stamp=NOW):
    return "source_report", {"raw": "ä" * size}, stamp, f"id-{index}"


def test_export_single_scan_and_locked_postcommit_status(tmp_path, monkeypatch):
    export = ArchiveExport(SimpleNamespace(config=SimpleNamespace(path=tmp_path.joinpath)), "single", enabled=True)
    journal = export.journal = ArchiveJournal(export.root, max_events=5)
    journal.append_many([event(i, 20_000) for i in range(5)])
    statements = []
    real_db = journal._db

    def traced_db():
        conn = real_db()
        conn.set_trace_callback(statements.append)
        return conn

    records = [(kind, encoded(payload), stamp, identifier)
               for kind, payload, stamp, identifier in (event(i) for i in range(5, 9))]
    for batch in (records, records, []):  # publication, idempotent retry, status only
        statements.clear()
        with monkeypatch.context() as patch:
            patch.setattr(journal, "_db", traced_db)
            status = export._write(batch)
        assert sum("sum(length(raw))" in sql.lower() for sql in statements) == 1
        if "COMMIT" in statements:
            assert statements.index("COMMIT") < statements.index("PRAGMA freelist_count")
            assert statements.count("SELECT sequence,length(raw) FROM events ORDER BY sequence") == 1
        else:
            assert not any(sql.startswith(("DELETE", "UPDATE", "INSERT")) for sql in statements)
        assert status == journal.stats()
        assert status["freelist_bytes"] > 0
        assert status["dropped_events"] == 4
        assert status["next_sequence"] == 10
        assert [row["sequence"] for row in journal.page()["events"]] == [5, 6, 7, 8, 9]


def test_committed_totals_match_reopened_file_after_time_byte_and_count_pruning(tmp_path):
    limits = dict(max_events=5, max_bytes=100_000, max_event_bytes=100_000, retention_hours=1)
    journal = ArchiveJournal(tmp_path, **limits)
    late = NOW - timedelta(hours=2)
    cutoff = NOW - timedelta(hours=1)
    for batch, dropped in (
        ([event(1, 1000, late), event(2, 1000, cutoff), event(3, 1000, late)], 0),
        ([event(4)], 1),  # Keep the exact cutoff and the backdated interior row.
        ([event(5), event(6), event(7), event(8)], 3),
        ([event(9, 48_800), event(10)], 5),
        ([event(11, 5000)], 9),
        ([event(12, 1, NOW + timedelta(hours=2))], 11),
    ):
        published, status = journal.append_many(batch, with_stats=True)
        assert status["dropped_events"] == dropped
        assert status["next_sequence"] == published[-1]["sequence"] + 1
        assert status["events"] == status["next_sequence"] - 1 - dropped
        assert status["disk_bytes"] == (tmp_path / "journal.sqlite3").stat().st_size
        assert status["event_bytes"] <= limits["max_bytes"]
        journal = ArchiveJournal(tmp_path, **limits)
        assert status == journal.stats()
        assert journal.append_many(batch, with_stats=True) == (published, status)
        assert journal.append_many(batch) == published
        page = journal.page()
        assert page["events"][-len(batch):] == published
        assert page["next_cursor"] == f'{status["generation"]}:{status["next_sequence"] - 1}'
        assert page["gap"] == (dict(reason="retention_or_overflow", **{"from": 1, "to": dropped}) if dropped else None)


def test_mixed_retry_rejected_and_separate_writer_included(tmp_path):
    journal = ArchiveJournal(tmp_path)
    first, _ = journal.append_many([event(1)], with_stats=True)
    writer = ArchiveJournal(tmp_path)
    writer.append(*event(2))
    expected = writer.stats()
    assert journal.append_many([event(1)], with_stats=True) == (first, expected)
    with pytest.raises(ArchiveError, match="partially known"):
        journal.append_many([event(1), event(3)], with_stats=True)
    with pytest.raises(ArchiveError, match="different content"):
        journal.append_many([event(1, 20)], with_stats=True)
    assert journal.stats() == expected


@pytest.mark.parametrize("fail_after_commit", [False, True])
async def test_worker_preserves_commit_and_gap_error_boundaries(hass, tmp_path, monkeypatch, fail_after_commit):
    hass.config.config_dir = str(tmp_path)
    export = ArchiveExport(hass, "worker", enabled=True)
    journal = export.journal = await hass.async_add_executor_job(lambda: ArchiveJournal(export.root, max_events=2))
    await hass.async_add_executor_job(journal.append, *event(1))
    export._status.update(dropped_events=3, last_error="pending_overflow", state="gap")
    real_db = journal._db

    def fail_db():
        conn = real_db()

        def authorize(action, arg, *_):
            target = ((sqlite3.SQLITE_PRAGMA, "freelist_count") if fail_after_commit
                      else (sqlite3.SQLITE_TRANSACTION, "COMMIT"))
            return sqlite3.SQLITE_DENY if (action, arg) == target else sqlite3.SQLITE_OK

        conn.set_authorizer(authorize)
        return conn

    export.record(*event(2))
    with monkeypatch.context() as patch:
        patch.setattr(journal, "_db", fail_db)
        export.activate()
        await export._worker
    assert export.status["last_error"] == "DatabaseError"
    assert export.status["state"] == "error"
    assert export.status["dropped_events"] == (3 if fail_after_commit else 4)
    assert export._reported_drops == (3 if fail_after_commit else 0)
    page = (await export.page())["page"]
    if fail_after_commit:
        assert [row["kind"] for row in page["events"]] == ["export_gap", "source_report"]
        assert page["events"][0]["payload"]["dropped_events_since_start"] == 3
        assert page["next_cursor"].endswith(":3")
        assert page["gap"]["to"] == 1
    else:
        assert [row["event_id"] for row in page["events"]] == ["id-1"]
        assert page["next_cursor"].endswith(":1")
        assert page["gap"] is None
    export.record(*event(3))
    result = await export.page(cursor=page["next_cursor"])
    appended = result["page"]["events"]
    assert result["status"]["state"] == "error"
    assert result["status"]["last_error"] == "DatabaseError"
    assert result["page"]["gap"] is None
    if fail_after_commit:
        assert [row["event_id"] for row in appended] == ["id-3"]
    else:
        assert [row["kind"] for row in appended] == ["export_gap", "source_report"]
        assert appended[0]["payload"]["dropped_events_since_start"] == 4
    assert await hass.async_add_executor_job(journal.verify)
    await export.close()


async def test_page_only_gap_publication_preserves_io_error_and_marker(hass, tmp_path, monkeypatch):
    hass.config.config_dir = str(tmp_path)
    export = ArchiveExport(hass, "empty", enabled=True)
    export._status.update(dropped_events=1, last_error="pending_overflow", state="gap")

    def fail_stats(*args):
        raise OSError("private path")

    with monkeypatch.context() as patch:
        patch.setattr(ArchiveJournal, "_stats", fail_stats)
        failed = await export.page()
    assert failed["page"] is None
    assert failed["status"]["last_error"] == "OSError"
    assert "private path" not in str(failed)
    assert export._reported_drops == 1
    export.record(*event(1, stamp=datetime.now(UTC)))
    export.activate()
    page = (await export.page())["page"]
    assert [row["kind"] for row in page["events"]] == ["export_gap", "source_report"]
    await export.close()
