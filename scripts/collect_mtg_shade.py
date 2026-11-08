#!/usr/bin/env python3
"""Reuse an explicitly pinned existing collector for the MTG learning handoff.

This replaces, never runs beside, its bounded live pilot. Network parsing and
immutable capture storage remain in that collector. A continuous supervised run
has no 48-hour expiry, but retains its archive/free-space guards. It never polls
or updates HA source entities beyond the explicitly selected read-only GETs.
"""
from __future__ import annotations

import argparse
import asyncio
import hashlib
import importlib
import json
from pathlib import Path
import re
import subprocess
import sys

if __package__ in (None, ""):
    sys.path.insert(0, str(Path(__file__).resolve().parents[1]))

from scripts.publish_mtg_shade_input import publish_capture
from scripts.replay_paths import validate_output

COLLECTOR_FILES = {"collect_irradiance_live.py", "collect_irradiance.py", "collect_irradiance_sources.py",
                   "irradiance_common.py", "replay_paths.py"}
REMOTE_PUBLISH = r'''
from pathlib import Path
import hashlib, json, os, stat, sys, tempfile
# /config is the administrator-selected HA root; an SSH app may expose it
# through an alias. Resolve only that root, never an input suffix or file.
config=Path('/config').resolve(strict=True)
root=config/'adaptive_solar_inputs'
assert not any(p.is_symlink() for p in (root,*root.parents))
root.mkdir(mode=0o700,exist_ok=True)
target=root/'mtg-latest.json'
assert not target.is_symlink()
if target.exists():
 info=target.stat()
 assert stat.S_ISREG(info.st_mode) and info.st_nlink==1
raw=sys.stdin.buffer.read(262145)
assert 0<len(raw)<=262144
value=json.loads(raw)
assert value['schema']=='mtg-shade-handoff-v1'
fd,name=tempfile.mkstemp(prefix='.mtg-',dir=root)
try:
 with os.fdopen(fd,'wb') as stream:
  stream.write(raw);stream.flush();os.fsync(stream.fileno())
 os.replace(name,target)
finally:
 if os.path.exists(name):os.unlink(name)
stored=target.read_bytes()
print(json.dumps({'sha256':hashlib.sha256(stored).hexdigest(),'bytes':len(stored)}))
'''


def load_collector(checkout, manifest):
    """Explicit operator-selected executable source; refuse changed helper bytes."""
    checkout = Path(checkout).resolve()
    if not isinstance(manifest, dict) or set(manifest) != COLLECTOR_FILES:
        raise ValueError("expected complete collector source pins")
    for name, expected in manifest.items():
        if not isinstance(expected, str) or not re.fullmatch(r"[0-9a-f]{64}", expected):
            raise ValueError("invalid collector source pin")
        if hashlib.sha256((checkout / "scripts" / name).read_bytes()).hexdigest() != expected:
            raise ValueError("collector source drift")
    sys.dont_write_bytecode = True
    # Both repositories have a scripts namespace. In particular the publisher
    # already imported OUR replay_paths. Load the pinned helper cohort together
    # and restore our module cache afterwards; the collector retains its own
    # original function references, matching the five hashes it archives.
    package = importlib.import_module("scripts")
    original_path = package.__path__
    names = {"scripts." + name[:-3] for name in COLLECTOR_FILES}
    previous = {name: sys.modules.get(name) for name in names}
    previous_attributes = {name.rsplit(".", 1)[1]: getattr(package, name.rsplit(".", 1)[1], None) for name in names}
    try:
        package.__path__ = [str(checkout / "scripts")]
        for name in names:
            sys.modules.pop(name, None)
        for name in previous_attributes:
            if hasattr(package, name):
                delattr(package, name)
        collector = importlib.import_module("scripts.collect_irradiance_live")
        for name in names:
            loaded = sys.modules.get(name)
            if loaded is None or Path(loaded.__file__).resolve() != checkout / (name.replace(".", "/") + ".py"):
                raise ValueError("unexpected collector helper import")
        return collector
    finally:
        package.__path__ = original_path
        for name, module in previous.items():
            if module is None:
                sys.modules.pop(name, None)
            else:
                sys.modules[name] = module
        for name, module in previous_attributes.items():
            if module is None:
                if hasattr(package, name):
                    delattr(package, name)
            else:
                setattr(package, name, module)


def transfer_handoff(output, host):
    """One bounded atomic SSH file transfer, using existing keys/known hosts only."""
    if not isinstance(host, str) or not re.fullmatch(r"[A-Za-z0-9_][A-Za-z0-9_.@-]{0,253}", host):
        raise ValueError("invalid handoff SSH host")
    import shlex

    raw = Path(output).read_bytes()
    if len(raw) > 262144:
        raise ValueError("handoff exceeds transfer bound")
    result = subprocess.run(["ssh", "-F", "/dev/null", "-o", "BatchMode=yes", "-o", "StrictHostKeyChecking=yes",
        "-o", "UpdateHostKeys=no", "-o", "ForwardAgent=no", "-o", "ConnectTimeout=5", host,
        "python3 -B -c " + shlex.quote(REMOTE_PUBLISH)], input=raw, capture_output=True, timeout=15, check=False)
    if result.returncode or len(result.stdout) > 1024:
        raise ValueError("handoff transfer failed")
    receipt = json.loads(result.stdout)
    if receipt != {"sha256": hashlib.sha256(raw).hexdigest(), "bytes": len(raw)}:
        raise ValueError("handoff transfer readback mismatch")


async def run(collector, config, auth, archive, output, *, once=False, ssh_host=None):
    """Keep one 600s satellite clock; no last-good substitution or hidden expiry."""
    loop = asyncio.get_running_loop()
    satellite_at, polls, attempts, transfer_errors = 0.0, 0, 0, 0
    timeout = collector.aiohttp.ClientTimeout(total=10, connect=5)
    async with collector.aiohttp.ClientSession(timeout=timeout, trust_env=False,
            headers={"Accept": "application/json", "Accept-Encoding": "identity"}) as client:
        while True:
            archive.guard(0)
            started = loop.time()
            due = started >= satellite_at
            async with asyncio.timeout(55):
                capture, records = await collector.collect_poll(client, config, auth, satellite_due=due)
            status = await asyncio.to_thread(archive.persist, capture, records)
            polls += 1
            if due:
                attempts += 1
                # Anchor cadence to the actual attempt's start, not its later
                # response. Otherwise any latency misses the 600s HA poll and
                # silently stretches a 300s/600s schedule to 900s.
                satellite_at = started + config["satellite_interval_seconds"]
                await asyncio.to_thread(publish_capture, archive.root / status["capture_path"], output)
            if ssh_host is not None and Path(output).is_file():
                try:
                    await asyncio.to_thread(transfer_handoff, output, ssh_host)
                except (OSError, ValueError, subprocess.SubprocessError):
                    transfer_errors += 1
                    print('{"handoff_transfer":"failed"}', flush=True)
            if once:
                return {"polls": polls, "satellite_attempts": attempts, "transfer_errors": transfer_errors}
            await asyncio.sleep(max(0, started + config["interval_seconds"] - loop.time()))


def main(argv=None):
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--collector-checkout", type=Path, required=True)
    parser.add_argument("--collector-manifest", type=Path, required=True)
    parser.add_argument("--config", type=Path, required=True)
    parser.add_argument("--archive", type=Path, required=True)
    parser.add_argument("--handoff-output", type=Path, required=True)
    parser.add_argument("--handoff-ssh", help="Existing SSH target; fixed remote adaptive_solar_inputs/mtg-latest.json")
    parser.add_argument("--once", action="store_true")
    parser.add_argument("--continuous", action="store_true", help="Explicitly authorize supervised operation without pilot expiry")
    args = parser.parse_args(argv)
    if args.once == args.continuous:
        parser.error("choose exactly one of --once and --continuous")
    try:
        for path in (args.collector_manifest, args.config):
            if path.stat().st_size > 65536:
                raise ValueError("configuration exceeds bound")
        checkout = args.collector_checkout.resolve()
        if (args.handoff_output.resolve().is_relative_to(checkout)
                or args.archive.resolve().is_relative_to(checkout)
                or ".storage" in args.handoff_output.parts):
            raise ValueError("collector source and HA storage are not output directories")
        validate_output(args.handoff_output, args.archive,
                        (args.config, args.collector_manifest, *(checkout / "scripts" / name for name in COLLECTOR_FILES)))
        collector = load_collector(checkout, json.loads(args.collector_manifest.read_bytes()))
        config = collector.validate_config(json.loads(args.config.read_bytes()))
        if not config["satellite_enabled"]:
            raise ValueError("MTG collection requires explicit satellite opt-in")
        auth = collector.credential()
        if collector.reflects_secret(collector.canonical(config), auth):
            raise ValueError("credential reflection")
        with collector.Archive(args.archive, args.config, config["max_archive_bytes"]) as archive:
            result = asyncio.run(run(collector, config, auth, archive, args.handoff_output,
                                      once=args.once, ssh_host=args.handoff_ssh))
        print(json.dumps(result))
        return int(result["transfer_errors"] != 0)
    except (OSError, ValueError, KeyError, TypeError, RuntimeError, TimeoutError):
        print("MTG collection stopped; inspect private configuration, capacity and service status.", file=sys.stderr)
        return 2


if __name__ == "__main__":
    raise SystemExit(main())
