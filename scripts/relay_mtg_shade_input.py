#!/usr/bin/env python3
"""Relay an existing MTG handoff using existing SSH access, never query a provider."""
from __future__ import annotations

import argparse
from datetime import UTC, datetime
import json
from pathlib import Path
import re
import shlex
import subprocess
import sys

if __package__ in (None, ""):
    sys.path.insert(0, str(Path(__file__).resolve().parents[1]))

from custom_components.adaptive_solar.core.archive import canonical_bytes
from custom_components.adaptive_solar.core.models import SiteConfig, utc_time
from custom_components.adaptive_solar.core.mtg_shade import MTG_SOURCE, parse_mtg_handoff
from scripts.collect_mtg_shade import transfer_handoff
from scripts.replay_paths import validate_output, write_output


def _unique(pairs):
    result = {}
    for key, value in pairs:
        if key in result:
            raise ValueError("duplicate relay JSON key")
        result[key] = value
    return result


def _validate_transport_handoff(payload, site):
    """Validate internal support, not availability against an intermediate clock.

    HA alone decides whether the preserved receipt is available at its current
    time. Even a one-second clock offset must not rewrite a source attempt as a
    transport failure. This does not relax HA's future/stale-input rejection.
    """
    attempt = payload
    if isinstance(payload, dict) and payload.get("schema") == "irradiance-live-capture-v1":
        attempts = payload.get("satellite")
        if isinstance(attempts, list) and len(attempts) == 1:
            attempt = attempts[0]
    validation_at = datetime.now(UTC)
    if isinstance(attempt, dict) and attempt.get("received_at") is not None:
        validation_at = max(validation_at, utc_time(datetime.fromisoformat(attempt["received_at"])))
    parse_mtg_handoff(payload, site, validation_at)


def relay(source_host, source_path, target_host, site, output, *, source_ssh_config=None, inputs=()):
    """Transport failure is explicit, not an indefinitely favorable last success."""
    if not re.fullmatch(r"[A-Za-z0-9_][A-Za-z0-9_.@-]{0,253}", source_host):
        raise ValueError("invalid relay source host")
    path = Path(source_path)
    if not path.is_absolute() or ".." in path.parts or ".storage" in path.parts:
        raise ValueError("invalid relay source path")
    source_options = []
    if source_ssh_config is not None:
        config = Path(source_ssh_config)
        if not config.is_absolute() or ".." in config.parts:
            raise ValueError("source SSH config must be an absolute path")
        source_options = ["-F", str(config)]
    protected = (*inputs, Path(source_ssh_config) if source_ssh_config is not None else Path.home() / ".ssh/config")
    # SSH consumes this configuration before the handoff is published. Preserve
    # it and caller inputs both before transport and during the final write,
    # including pathname/inode aliases introduced while SSH was running.
    validate_output(Path(output), path, protected)
    code = ("from pathlib import Path; import sys,stat; p=Path(" + repr(str(path)) + "); "
            "assert not any(x.is_symlink() for x in (p,*p.parents)); "
            "s=p.stat(); assert stat.S_ISREG(s.st_mode) and s.st_size<=262144; "
            "sys.stdout.buffer.write(p.read_bytes())")
    status = "ok"
    try:
        response = subprocess.run(["ssh", *source_options, "-o", "BatchMode=yes", "-o", "StrictHostKeyChecking=yes",
            "-o", "UpdateHostKeys=no", "-o", "ForwardAgent=no", "-o", "ConnectTimeout=5",
            source_host, "python3 -B -c " + shlex.quote(code)], capture_output=True, timeout=15, check=False)
        if response.returncode or len(response.stdout) > 262144:
            raise ValueError("relay source unavailable")
        payload = json.loads(response.stdout, object_pairs_hook=_unique)
        _validate_transport_handoff(payload, site)
    except (OSError, ValueError, TypeError, KeyError, AttributeError, OverflowError, RecursionError,
            subprocess.SubprocessError):
        status = "handoff_transport_error"
        payload = {"schema": "mtg-shade-handoff-v1", "source_id": MTG_SOURCE,
                   "site": {"latitude": site.latitude, "longitude": site.longitude},
                   "status": status, "error": status, "received_at": None, "intervals": [],
                   "observed_failure_at": datetime.now(UTC).isoformat()}
    write_output(canonical_bytes(payload).decode(), Path(output), path, protected)
    transfer_handoff(output, target_host)
    return status


def main(argv=None):
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--source-ssh", required=True, help="Existing source route/alias; uses user SSH config by default")
    parser.add_argument("--source-ssh-config", type=Path,
                        help="Explicit absolute source SSH config; /dev/null disables source aliases/proxies")
    parser.add_argument("--source-path", required=True)
    parser.add_argument("--target-ssh", required=True, help="Direct target (SSH config disabled); existing keys/known hosts only")
    parser.add_argument("--site-json", type=Path, required=True)
    parser.add_argument("--output", type=Path, required=True)
    args = parser.parse_args(argv)
    try:
        if args.site_json.stat().st_size > 65536 or ".storage" in args.output.parts:
            raise ValueError("invalid relay configuration")
        site = SiteConfig.from_dict(json.loads(args.site_json.read_bytes()))
        validate_output(args.output, Path(args.source_path), (args.site_json, args.source_ssh_config))
        status = relay(args.source_ssh, args.source_path, args.target_ssh, site, args.output,
                       source_ssh_config=args.source_ssh_config, inputs=(args.site_json,))
    except (OSError, ValueError, TypeError, KeyError, subprocess.SubprocessError):
        print("MTG relay failed; inspect service status.", file=sys.stderr)
        return 2
    print(json.dumps({"handoff_relay": status}))
    return int(status != "ok")


if __name__ == "__main__":
    raise SystemExit(main())
