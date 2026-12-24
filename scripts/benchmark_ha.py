"""Offline HA coordinator benchmark. Run one frozen entry per fresh Linux process."""

from __future__ import annotations

import argparse
import asyncio
from collections import Counter
from contextlib import closing
from datetime import datetime, timedelta
from hashlib import sha256
from itertools import count
import json
from pathlib import Path
import re
import resource
import shutil
import sqlite3
import tempfile
from time import perf_counter, process_time, thread_time
from types import SimpleNamespace
from unittest.mock import patch
from uuid import UUID

from homeassistant.core import HomeAssistant, State
from homeassistant.helpers import storage

from custom_components.adaptive_solar import archive_export as export, coordinator as module
from custom_components.adaptive_solar.core.archive import validate_envelope
from custom_components.adaptive_solar.core.models import SiteConfig
from custom_components.adaptive_solar.core.replay import hydrate_forecast, timestamp, weather_from_json


def digest(value):
    return sha256(export.encoded(value).encode()).hexdigest()


def io():
    return Counter({k: int(v) for k, v in (s.split(":") for s in Path("/proc/self/io").read_text().splitlines())})


def rss():
    return int(Path("/proc/self/status").read_text().split("VmRSS:")[1].split()[0])


class Clock(datetime):
    """Advance only coordinator cutoffs, never the loop or performance clocks."""

    instant: datetime

    @classmethod
    def now(cls, tz=None):
        return cls.instant.astimezone(tz)


class Weather:
    def __init__(self, payload):
        self.items = tuple(map(weather_from_json, payload["weather"]))
        self.receipt_ids = payload["weather_receipt_ids"]
        self.errors = payload["weather_errors"]

    async def async_forecasts(self, now):
        if any(item.issued_at > now for item in self.items):
            raise ValueError("future weather")
        return self.items


def state(hass, raw):
    entity = raw["entity_id"]
    old = hass.states.get(entity)
    new = None
    if raw["state"] is not None:
        times = {k: timestamp(raw[k]) for k in ("last_changed", "last_updated", "last_reported")}
        new = State(entity, raw["state"], raw["attributes"], **times)
        hass.states._states[entity] = new
    else:
        hass.states._states.pop(entity, None)
    return dict(entity_id=entity, old_state=old, new_state=new)


def report(c, raw):
    data = state(c.hass, raw)
    event = SimpleNamespace(event_type=raw["event_type"], time_fired=timestamp(raw["event_received_at"]), data=data)
    if event.event_type == "state_changed":
        c._async_state_changed(event)
    elif event.event_type == "state_reported":
        data["last_reported"] = timestamp(raw["last_reported"])
        c._async_state_reported(event)
    else:
        raise ValueError("unknown event")


def journal_hash(root):
    h = sha256()
    kinds = Counter()
    uri = (Path(root) / "journal.sqlite3").as_uri() + "?mode=ro"
    with closing(sqlite3.connect(uri, uri=True)) as db:
        for i, (raw,) in enumerate(db.execute("SELECT raw FROM events ORDER BY sequence"), 1):
            event = validate_envelope(json.loads(raw))
            if event["sequence"] != i:
                raise ValueError("non-contiguous journal")
            kinds[event["kind"]] += 1
            del event["generation"], event["sha256"]
            h.update(export.encoded(event).encode())
    return h.hexdigest(), kinds


async def run(folder, root, entry_id, start, duration, audit):
    Clock.instant = start
    options = json.loads((folder / "entries.json").read_bytes())[entry_id]["options"]
    site = SiteConfig.from_dict(options["site"])
    entry = SimpleNamespace(entry_id=entry_id, options=options, data={}, async_on_unload=lambda f: None)
    inputs = [folder / "entries.json", folder / (entry_id + ".jsonl")]
    for path in [
        *folder.glob(".storage/adaptive_solar." + entry_id + ".*"),
        *folder.glob("adaptive_solar_inputs/*.json"),
    ]:
        target = root / path.relative_to(folder)
        target.parent.mkdir(exist_ok=True)
        shutil.copyfile(path, target)
        inputs.append(path)
    hashes = {str(f.relative_to(folder)): sha256(f.read_bytes()).hexdigest() for f in inputs}
    events = [validate_envelope(json.loads(line)) for line in inputs[1].read_bytes().splitlines()]
    if any(
        a["sequence"] + 1 != b["sequence"] or a["generation"] != b["generation"] for a, b in zip(events, events[1:])
    ):
        raise ValueError("input gap")
    forecasts = [e for e in events if e["kind"] == "forecast_issued" and timestamp(e["received_at"]) <= start]
    seed = hydrate_forecast(forecasts[-1], events)["payload"]
    client = Weather(seed)
    hass = HomeAssistant(str(root))
    for raw in seed["shade_learning"]["raw_state_snapshot"].values():
        state(hass, raw)
    queue = []
    end = start + timedelta(seconds=duration)
    for event in events:
        at = timestamp(event["received_at"])
        if event["kind"] == "source_report" and timestamp(seed["issued_at"]) < at <= end:
            if at <= start:
                state(hass, event["payload"])
            else:
                queue.append((at, event["payload"]))
    del events, forecasts
    queue.extend((start + timedelta(seconds=t), None) for t in range(300, duration + 1, 300))
    queue.sort(key=lambda pair: pair[0])
    writes, cycles, saves, checks = [], [], [], []
    phase = {}
    prepare = storage.json_helper.prepare_save_json

    def serialize(data, **kw):
        t = thread_time()
        mode, value = prepare(data, **kw)
        writes.append((data["key"].split(".")[-1], len(value), thread_time() - t))
        return mode, value

    def timed(fn, name):
        def measured(*args, **kwargs):
            t, w = thread_time(), perf_counter()
            result = fn(*args, **kwargs)
            phase.setdefault(name, []).append((thread_time() - t, perf_counter() - w))
            return result

        return measured

    storage.json_helper.prepare_save_json = serialize
    module.join_training = timed(module.join_training, "join")
    module.replay_events = timed(module.replay_events, "replay")
    module.ResidualLearner.fit = timed(module.ResidualLearner.fit, "fit")
    producer = export.software_provenance()
    if not options.get("archive_export") or not options.get("mtg_shade", {}).get("enabled"):
        raise ValueError("expected enabled MTG and archive export")
    # Make the producer field constant *only* in this disposable local journal.
    module.software_provenance = lambda: {**producer, "source_sha256": seed["software"]["source_sha256"]}
    delays = []
    loop = asyncio.get_running_loop()

    def tick(last):
        now = loop.time()
        delays.append(max(0, now - last - 0.005))
        loop.call_later(0.005, tick, now)

    async def drain():
        if c.export._worker:
            await c.export._worker
        if c._comparison_save_task:
            await c._comparison_save_task
        if c.export.status["last_error"] or c.export.status["dropped_events"]:
            raise ValueError("archive failure")

    def profile_parts():
        # Optional separate audit. Re-read the actual pair after every deadline.
        if hasattr(c, "_read_primary_history"):
            payload, _ = c._read_primary_history()
        else:
            payload = c._read_history_store(c._store)
        rows = {}
        for key, value in payload.items():
            if key == "supersedes_history_delta_sha256":
                continue
            t = thread_time()
            _, raw = prepare({"data": {key: value}})
            rows[key] = (len(raw), thread_time() - t, digest(value))
        return rows

    async def flush():
        before = io()
        t, w = process_time(), perf_counter()
        offset = len(writes)
        if hasattr(c, "_async_flush_history"):
            await c._async_flush_history()
        else:
            await c._store._async_callback_delayed_write()
        saves.append(dict(cpu=process_time() - t, wall=perf_counter() - w, io=io() - before, writes=writes[offset:]))

        if audit:
            parts = await hass.async_add_executor_job(profile_parts)
            if {k: v[2] for k, v in parts.items()} != {k: digest(v) for k, v in c._stored().items()}:
                raise ValueError("unconfirmed history")
            saves[-1]["parts"] = parts

    async def cycle(first=False):
        phase.clear()
        pos = len(delays)
        t, w = process_time(), perf_counter()
        result = await c._async_update_data()
        cpu, wall = process_time() - t, perf_counter() - w
        if first:
            c.async_start_tracking()
            c.async_commit_setup()
        await drain()
        await asyncio.sleep(0)
        if c.resource_diagnostics["fit_error"]:
            raise ValueError("fit failed")
        cache = getattr(c._learner, "fit_cache", None)
        fit_cache = {}
        if cache is not None and "fit" in phase:
            fit_cache = dict(cache.stats, size=cache.size, bytes_used=cache.bytes_used)
        cycles.append(
            dict(
                cpu=cpu,
                wall=wall,
                drained_wall=perf_counter() - w,
                rss=rss(),
                loop_max=max(delays[pos:], default=0),
                phases={k: list(v) for k, v in phase.items()},
                resources=c.resource_diagnostics.copy(),
                parts=c._measurement_part_count,
                cache=dict(getattr(getattr(c, "_join_cache", None), "stats", {})),
                fit_cache=fit_cache,
            )
        )
        checks.append(
            (
                result,
                c.learner_status,
                c._fit_signature,
                c._training_snapshot,
                c.resource_diagnostics["fit_count"],
                c.resource_diagnostics["fit_reuse_count"],
            )
        )

    tick(loop.time())
    initial = io()
    started, cpu = perf_counter(), process_time()
    c = module.AdaptiveSolarCoordinator(hass, entry, site, client)
    await c.async_restore()
    restored = perf_counter() - started
    if not c._store_writable or not c.archive or not c.intervals:
        raise ValueError("expected populated history")
    c._selected_archive = timed(c._selected_archive, "archive")
    c.engine.forecast = timed(c.engine.forecast, "engine")
    await cycle(True)
    due = start + timedelta(seconds=30)
    for at, raw in [*queue, (end, {})]:
        if due and due <= at:
            Clock.instant = due
            await flush()
            await c._mtg_store._async_callback_delayed_write()
            due = None
        Clock.instant = at
        if raw is None:
            await cycle()
        elif raw:
            report(c, raw)
            await drain()
        if due is None and c._save_pending:
            due = at + timedelta(seconds=30)
    await c._mtg_store._async_callback_delayed_write()
    await asyncio.sleep(0.006)
    metrics = dict(
        audit=audit,
        restore=restored,
        cpu=process_time() - cpu,
        wall=perf_counter() - started,
        io=io() - initial,
        rss=rss(),
        peak=resource.getrusage(resource.RUSAGE_SELF).ru_maxrss,
        loop_max=max(delays),
        loop_p99=sorted(delays)[int(len(delays) * 0.99)],
        writes=list(writes),
        saves=saves,
        cycles=cycles,
    )
    before = io()
    t = perf_counter()
    await c.async_close()
    metrics["close"] = dict(wall=perf_counter() - t, io=io() - before, writes=writes[len(metrics["writes"]) :])
    # Output hashing and restart verification deliberately outside timed workload.
    journal, counts = journal_hash(c.export.root)
    if counts["forecast_issued"] != len(cycles):
        raise ValueError("missing forecast export")
    final = c._stored()
    hashes_after = {str(f.relative_to(folder)): sha256(f.read_bytes()).hexdigest() for f in inputs}
    if hashes_after != hashes:
        raise ValueError("changed inputs")
    other = module.AdaptiveSolarCoordinator(hass, entry, site, client)
    t = perf_counter()
    await other.async_restore()
    metrics["restart_restore"] = perf_counter() - t
    if digest(other._stored()) != digest(final) or digest(other._stored_mtg()) != digest(c._stored_mtg()):
        raise ValueError("restart mismatch")
    await other.async_close()
    return dict(
        input=hashes,
        start=start.isoformat(),
        duration=duration,
        producer=producer,
        metrics=metrics,
        equality=dict(
            cycles=[digest(x) for x in checks],
            journal=journal,
            kinds=counts,
            mtg=digest(c._stored_mtg()),
            history={k: digest(v) for k, v in final.items()},
        ),
    )


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("folder", type=Path)
    parser.add_argument("entry_id")
    parser.add_argument("start", type=timestamp)
    parser.add_argument("--seconds", type=int, default=660)
    parser.add_argument("--audit-saves", action="store_true", help="extra disk readbacks, exclude timings")
    parser.add_argument("--compare", type=Path)
    args = parser.parse_args()
    if not re.fullmatch("[a-zA-Z0-9_-]+", args.entry_id) or args.seconds <= 0:
        parser.error("invalid entry or duration")
    ids = count(1)

    def uid():
        return UUID(int=next(ids))

    work = Path(__file__).resolve().parents[1] / "artifacts"
    if work.is_symlink() or work.resolve().is_relative_to(args.folder.resolve()):
        parser.error("unsafe scratch root")
    work.mkdir(exist_ok=True)
    with (
        tempfile.TemporaryDirectory(dir=work) as tmp,
        patch.object(module, "datetime", Clock),
        patch.object(module, "uuid4", uid),
        patch.object(export, "uuid4", uid),
    ):
        result = asyncio.run(
            run(args.folder, Path(tmp).resolve(), args.entry_id, args.start, args.seconds, args.audit_saves)
        )
    print(json.dumps(result, sort_keys=True))
    if args.compare:
        baseline = json.loads(args.compare.read_bytes())
        if baseline["producer"]["libraries"] != result["producer"]["libraries"]:
            raise SystemExit("library mismatch")
        for key in ("input", "start", "duration", "equality"):
            if result[key] != baseline[key]:
                raise SystemExit(f"mismatch: {key}")


if __name__ == "__main__":
    main()
