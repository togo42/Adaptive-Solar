#!/usr/bin/env python3
"""Explicit offline satellite shadow comparison; no HTTP, collector or HA writes.

Read existing hash-bound forecast originals and the study collector's native
live captures (or its read-only export). Never instantiate the writable host
ArchiveStore. Plan, site and actual quality evidence remain private inputs.
"""
from __future__ import annotations

import argparse
import base64
from collections import Counter, defaultdict
from dataclasses import replace
from datetime import timedelta
import gzip
import hashlib
import importlib
from importlib.machinery import ModuleSpec
from io import StringIO
import json
from math import sqrt
from pathlib import Path
import sys
from types import ModuleType

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT))


def file_sha256(path):
    digest = hashlib.sha256()
    with path.open("rb") as stream:
        while chunk := stream.read(1024 * 1024):
            digest.update(chunk)
    return digest.hexdigest()


def local_code_pins():
    component = ROOT / "custom_components/adaptive_solar"
    paths = [*component.rglob("*.py"), component / "manifest.json",
             ROOT / "scripts/capture_actuals.py", ROOT / "scripts/replay_paths.py", Path(__file__).resolve()]
    return {path.relative_to(ROOT).as_posix(): file_sha256(path) for path in sorted(paths)}


class FreshCLIRequired(ValueError):
    """An import epoch/origin cannot be certified by reading current files."""


def module_origins(module):
    fields = vars(module) if isinstance(module, ModuleType) else {}
    spec = fields.get("__spec__")
    result = []
    for value in (fields.get("__file__"), spec.origin if isinstance(spec, ModuleSpec) else None):
        try:
            result.append(Path(value).resolve() if isinstance(value, str) else None)
        except (OSError, ValueError, RuntimeError):
            result.append(None)
    return tuple(result)


def implementation_modules(expected, prefix=None):
    """Include noncanonical aliases by file/spec origin, not just cache keys."""
    paths = set(expected.values())
    for name, module in list(sys.modules.items()):
        if isinstance(module, ModuleType) and vars(module) is globals():
            continue  # This CLI instance, including normal __main__ execution.
        if (name in expected or prefix and (name == prefix or name.startswith(prefix + "."))
                or any(origin in paths for origin in module_origins(module))):
            yield name, module


def validate_origins(expected, prefix=None):
    for name, module in implementation_modules(expected, prefix):
        spec = vars(module).get("__spec__") if isinstance(module, ModuleType) else None
        if (name not in expected or not isinstance(spec, ModuleSpec) or spec.name != name
                or vars(module).get("__name__") != name
                or module_origins(module) != (expected[name], expected[name])):
            raise FreshCLIRequired("Unexpected local implementation origin or alias")


# Capture *before* importing implementations. Disk pins cannot attest modules
# already present, even if their current files happen to match. Only main()
# enforces this: the pure archive/monitor reader API remains importable.
IMPORTED_CODE_PINS = local_code_pins()
LOCAL_MODULE_FILES = {name.removesuffix("/__init__.py").removesuffix(".py").replace("/", "."): ROOT / name
                      for name in IMPORTED_CODE_PINS if name.endswith(".py")}
LOCAL_PREFIX = "custom_components.adaptive_solar"
PREIMPORTED_IMPLEMENTATIONS = tuple(name for name, _ in implementation_modules(LOCAL_MODULE_FILES, LOCAL_PREFIX))

from custom_components.adaptive_solar.archive_export import software_provenance  # noqa: E402
from custom_components.adaptive_solar.core.archive import ArchiveStore, canonical_bytes  # noqa: E402
from custom_components.adaptive_solar.core.evaluation import (  # noqa: E402
    ActualRecord, EvaluationWindow, ForecastRecord, evaluate_forecasts,
)
from custom_components.adaptive_solar.core.models import Observation, SiteConfig  # noqa: E402
from custom_components.adaptive_solar.core.replay import hydrate_forecast, result_from_json, timestamp, timed_record  # noqa: E402
from custom_components.adaptive_solar.core.satellite_nowcast import (  # noqa: E402
    POLICY, PRODUCT, SatelliteAttempt, SatelliteCell, future_windows, shadow_forecast,
)
from scripts.capture_actuals import actual_records_from_captures  # noqa: E402
from scripts.replay_paths import validate_output  # noqa: E402

IMPORTED_IMPLEMENTATIONS = dict(implementation_modules(LOCAL_MODULE_FILES, LOCAL_PREFIX))
PLAN_SCHEMA = "satellite-nowcast-shadow-plan-v1"
MAX_INPUT = 256 * 1024 * 1024
STUDY_FILES = ("collect_irradiance_live.py", "collect_irradiance_sources.py", "irradiance_common.py")
_STUDY_IMPORT_PINS = {}
_STUDY_IMPORT_MODULES = {}


def validate_implementations():
    if PREIMPORTED_IMPLEMENTATIONS:
        raise FreshCLIRequired("Local implementations were imported before the CLI's first binding")
    validate_origins(LOCAL_MODULE_FILES, LOCAL_PREFIX)
    if any(sys.modules.get(name) is not module for name, module in IMPORTED_IMPLEMENTATIONS.items()):
        raise FreshCLIRequired("A bound local module instance was replaced")
    # Validate direct dependency ownership/identity, not code-object similarity.
    for module_name, names in (
        (LOCAL_PREFIX + ".archive_export", ("software_provenance",)),
        (LOCAL_PREFIX + ".core.archive", ("ArchiveStore", "canonical_bytes")),
        (LOCAL_PREFIX + ".core.evaluation", ("ActualRecord", "EvaluationWindow", "ForecastRecord", "evaluate_forecasts")),
        (LOCAL_PREFIX + ".core.models", ("Observation", "SiteConfig")),
        (LOCAL_PREFIX + ".core.replay", ("hydrate_forecast", "result_from_json", "timestamp", "timed_record")),
        (LOCAL_PREFIX + ".core.satellite_nowcast", ("SatelliteAttempt", "SatelliteCell", "future_windows", "shadow_forecast")),
        ("scripts.capture_actuals", ("actual_records_from_captures",)),
        ("scripts.replay_paths", ("validate_output",)),
    ):
        module = sys.modules.get(module_name)
        for name in names:
            value = globals()[name]
            if (not isinstance(module, ModuleType) or vars(module).get(name) is not value
                    or getattr(value, "__module__", None) != module_name):
                raise FreshCLIRequired("Local dependency belongs to another implementation")


def bounded_bytes(path):
    with path.open("rb") as stream:
        raw = stream.read(MAX_INPUT + 1)
    if len(raw) > MAX_INPUT:
        raise ValueError("Input exceeds bounded byte budget")
    return raw


def study_code_pins(checkout):
    return {name: file_sha256(checkout / "scripts" / name) for name in STUDY_FILES}


def read_json(path):
    with (gzip.open(path, "rb") if path.suffix == ".gz" else path.open("rb")) as stream:
        raw = stream.read(MAX_INPUT + 1)
    if len(raw) > MAX_INPUT:
        raise ValueError("Input exceeds bounded JSON budget")
    return json.loads(raw)


def forecast_events(originals, source):
    """Reuse the pure original-file validator WITHOUT constructor/index/locks."""
    found, expanded_bytes = {}, 0
    if not originals.is_dir():
        raise ValueError("Require existing frozen original directory")
    paths = sorted(set(originals.glob("*.json.gz")) | set(originals.glob("[0-9a-f][0-9a-f]/*.json.gz")))
    if len(paths) > 10000:
        raise ValueError("Too many original batches; use a bounded frozen export")
    for path in paths:
        # This existing method uses no instance fields and performs reads only.
        wrapper = ArchiveStore._read_original(None, path)
        expanded_bytes += len(canonical_bytes(wrapper))
        if expanded_bytes > MAX_INPUT:
            raise ValueError("Original input exceeds expanded byte budget")
        if wrapper["source"] != source:
            continue
        for original in wrapper["page"]["events"]:
            event = {**original, "source": source}
            key = event["generation"], event["event_id"]
            if key in found and found[key] != event:
                raise ValueError("Conflicting original forecast envelopes")
            found[key] = event
    events = list(found.values())
    return [hydrate_forecast(event, events) for event in events if event["kind"] == "forecast_issued"]


STUDY_CALLBACKS = {
    "export": ("digest", "validate_config", "normalize_satellite"),
    "live": ("digest", "validate_config", "normalize_satellite", "read_capture"),
}


def validate_study_implementations(checkout, *, input_mode="export"):
    expected = {"scripts." + name.removesuffix(".py"): checkout / "scripts" / name for name in STUDY_FILES}
    validate_origins(expected)
    if any(sys.modules.get(name) is not module for name, module in _STUDY_IMPORT_MODULES.get(checkout, {}).items()):
        raise FreshCLIRequired("A bound study module instance was replaced")
    module = sys.modules.get("scripts.collect_irradiance_live")
    for name in STUDY_CALLBACKS[input_mode]:
        function = getattr(module, name, None)
        owner = sys.modules.get(getattr(function, "__module__", None))
        if (not callable(function) or getattr(function, "__module__", None) not in expected or not isinstance(owner, ModuleType)
                or vars(owner).get(getattr(function, "__name__", None)) is not function):
            raise FreshCLIRequired("Study dependency belongs to another implementation")


def study_reader(checkout, *, input_mode="export"):
    """Import the EXISTING read-only parser, never copy/start another collector."""
    checkout = checkout.resolve()
    pins = study_code_pins(checkout)
    expected = {"scripts." + name.removesuffix(".py"): checkout / "scripts" / name for name in STUDY_FILES}
    previous = _STUDY_IMPORT_PINS.get(checkout)
    if previous is not None and previous != pins:
        raise ValueError("Study code changed since its first import")
    if previous is None and any(implementation_modules(expected)):
        raise FreshCLIRequired("Previously unpinned study implementations or aliases")
    if any(sys.modules.get(name) is not module for name, module in _STUDY_IMPORT_MODULES.get(checkout, {}).items()):
        raise FreshCLIRequired("A bound study module instance was replaced")
    sys.dont_write_bytecode = True  # The study checkout is explicitly read-only.
    sys.path.append(str(checkout))
    module = importlib.import_module("scripts.collect_irradiance_live")
    if Path(module.__file__).resolve() != checkout / "scripts/collect_irradiance_live.py":
        raise ValueError("Unexpected study collector import location")
    validate_study_implementations(checkout, input_mode=input_mode)
    if study_code_pins(checkout) != pins:
        raise ValueError("Study code changed during import")
    _STUDY_IMPORT_PINS[checkout] = pins
    _STUDY_IMPORT_MODULES[checkout] = {name: sys.modules[name] for name in expected if name in sys.modules}
    return module


def satellite_attempts(captures, site, reader):
    attempts = []
    for capture in captures:
        if capture["schema"] != reader.SCHEMA:
            raise ValueError("Not a prospective live capture")
        config = reader.validate_config(capture["config"])
        if reader.digest(config) != capture["config_sha256"]:
            raise ValueError("Satellite configuration hash mismatch")
        if config["site"] != {"latitude": site.latitude, "longitude": site.longitude, "timezone": site.timezone}:
            raise ValueError("Satellite/forecast site mismatch")
        started, finished = timestamp(capture["started_at"]), timestamp(capture["finished_at"])
        if capture["satellite_poll_status"] not in {"not_due", "performed"}:
            raise ValueError("Unknown satellite poll status")
        if len(capture["satellite"]) != int(capture["satellite_poll_status"] == "performed"):
            raise ValueError("Missing satellite attempt")
        for row in capture["satellite"]:
            requested = timestamp(row["requested_at"])
            completed = max(timestamp(value) for value in (row["received_at"], row.get("failed_at")) if value)
            if not started <= requested <= completed <= finished or row["source_id"] != PRODUCT:
                raise ValueError("Satellite timing/source mismatch")
            if row["status"] != (row["error"] or "ok"):
                raise ValueError("Satellite status mismatch")
            planned = timestamp(row["window_planned_at"])
            start = planned.replace(hour=0, minute=0, second=0, microsecond=0) - timedelta(days=1)
            params = {"latitude": site.latitude, "longitude": site.longitude,
                      "hourly": ",".join(reader.FIELDS.values()), "models": PRODUCT,
                      "temporal_resolution": "native", "timezone": "GMT", "timeformat": "iso8601",
                      "start_date": start.date().isoformat(), "end_date": planned.date().isoformat()}
            if (not config["satellite_enabled"] or not started <= planned <= requested
                    or row["request"] != {"method": "GET", "endpoint": reader.ENDPOINT, "parameters": params}):
                raise ValueError("Satellite request/site mismatch")
            if row["raw_body_base64"] is not None:
                raw = base64.b64decode(row["raw_body_base64"], validate=True)
                if (len(raw) != row["body_bytes"]
                        or hashlib.sha256(raw).hexdigest() != row["body_sha256"]):
                    raise ValueError("Satellite raw response hash mismatch")
            if not row["error"]:
                if row["http_status"] != 200 or row["raw_body_base64"] is None:
                    raise ValueError("Successful satellite attempt requires original HTTP body")
                expected = reader.normalize_satellite(raw, config, start, row["received_at"])
                if any(row[key] != value for key, value in expected.items()):
                    raise ValueError("Satellite original/normalized cell mismatch")
            elif row["intervals"]:
                raise ValueError("Failed satellite attempt retained a successful curve")
            # Retain null tail cells as publication-latency evidence. The core
            # chooses the last complete cell of THIS response only; the check
            # above also binds latest_complete_end to the original body.
            # A failed response is still a first-class attempt, not an old curve.
            cells = tuple(SatelliteCell(timestamp(cell["start"]), timestamp(cell["end"]),
                                        *(cell[key] for key in ("ghi", "dhi", "direct", "dni")))
                          for cell in row["intervals"]) if not row["error"] else ()
            attempts.append(SatelliteAttempt(requested, completed, cells, row["error"]))
    return attempts


def load_satellite(args, site):
    reader = study_reader(args.study_checkout, input_mode="live" if args.satellite_live_root else "export")
    if args.satellite_live_root:
        if not args.satellite_live_root.is_dir():
            raise ValueError("Require existing satellite live root")
        captures = [reader.read_capture(path) for path in sorted(args.satellite_live_root.glob("captures/*/*.json.gz"))]
    else:
        exported = read_json(args.satellite_export)
        captures = []
        for item in exported["full_original_satellite_due_captures"]:
            capture = item["original_capture"]
            if reader.digest(capture) != item["capture_sha256"]:
                raise ValueError("Exported live capture hash mismatch")
            captures.append(capture)
    return satellite_attempts(captures, site, reader)


def satellite_input_files(args):
    """Recompute original byte pins, including paths relative to the live root."""
    if args.satellite_live_root:
        root = args.satellite_live_root
        if not root.is_dir():
            raise ValueError("Require existing satellite live root")
        paths = sorted(root.glob("captures/*/*.json.gz"))
    else:
        root, paths = args.satellite_export.parent, [args.satellite_export]
    result = []
    for path in paths:
        digest, size = hashlib.sha256(), 0
        with path.open("rb") as stream:
            while chunk := stream.read(1024 * 1024):
                size += len(chunk)
                digest.update(chunk)
        result.append({"path": path.relative_to(root).as_posix(), "bytes": size, "sha256": digest.hexdigest()})
    return result


def latest_received_event(events):
    """Reject cross-generation receipt ties; local sequence is not ingest order.

    Kept local to this pinned comparison CLI, also used by the pure monitor.
    """
    events = list(events)
    if not events:
        return None
    received = max(timestamp(event["received_at"]) for event in events)
    tied = [event for event in events if timestamp(event["received_at"]) == received]
    if len(tied) > 1 and any(not event.get("generation") for event in tied):
        raise ValueError("Ambiguous latest forecast attempt without generation")
    if len({event.get("generation") for event in tied}) != 1:
        raise ValueError("Ambiguous latest forecast attempt across generations")
    chosen = max(tied, key=lambda event: event["sequence"])
    if any(event != chosen for event in tied if event["sequence"] == chosen["sequence"]):
        raise ValueError("Ambiguous latest forecast attempt within generation")
    return chosen


def compare(plan, site, events, attempts, actuals):
    if (plan.get("schema") != PLAN_SCHEMA or not isinstance(plan.get("origins"), list)
            or not 1 <= len(plan["origins"]) <= 4096):
        raise ValueError("Require explicit frozen shadow plan with origins")
    as_of = timestamp(plan["as_of"])
    tasks, seen = [], set()
    for origin in plan["origins"]:
        cutoff, inverter = timestamp(origin["cutoff"]), origin["inverter_id"]
        if cutoff > as_of or inverter not in {inv.id for inv in site.inverters} or (cutoff, inverter) in seen:
            raise ValueError("Invalid/duplicate planned origin or physical scope")
        seen.add((cutoff, inverter))
        windows = future_windows(cutoff, site.timezone)
        known = [event for event in events if timestamp(event["received_at"]) <= cutoff]
        event = latest_received_event(known)
        baseline = shadow = None
        diagnostic = {"status": "no_received_baseline", "eligible_baseline": False}
        if event is not None:
            payload = event["payload"]
            if SiteConfig.from_dict(payload["site"]).to_dict() != site.to_dict():
                raise ValueError("Original forecast differs from frozen site configuration")
            observations = tuple(timed_record(Observation, row, {"time"}) for row in payload["observations"])
            original = result_from_json(payload["result"])
            if original.issued_at != timestamp(payload["issued_at"]):
                raise ValueError("Original issue mismatch")
            original = replace(original, points=tuple(p for p in original.points if p.inverter_id == inverter))
            baseline, shadow, diagnostic = shadow_forecast(
                site, original, timestamp(event["received_at"]), cutoff, observations, attempts,
                boundaries=tuple(value for window in windows.values() for value in window))
            diagnostic.update(event_id=event["event_id"], generation=event["generation"],
                              baseline_received_at=event["received_at"], original_issued_at=payload["issued_at"])
        for horizon, (start, end) in windows.items():
            window = EvaluationWindow(cutoff, start, end, inverter)
            forecasts = []
            if diagnostic["eligible_baseline"]:
                for source, result in (("baseline", baseline), ("satellite_shadow", shadow)):
                    forecasts.extend(ForecastRecord(source, cutoff, p.start, p.end, p.inverter_id, p.power_w)
                                     for p in result.points if p.inverter_id == inverter)
            scored = evaluate_forecasts(forecasts, actuals, [window], as_of=as_of,
                                        sources=("baseline", "satellite_shadow"), timezone_name=site.timezone)
            metrics = {source: row["overall"] for source, row in scored["scores"].items()}
            tasks.append({"horizon": horizon, **window.to_dict(), "diagnostic": diagnostic,
                          "metrics": metrics, "excluded": scored["excluded"], "missing": scored["missing"]})
    strata = defaultdict(list)
    for task in tasks:
        strata[task["inverter_id"] + "|" + task["horizon"]].append(task)
    summaries = {}
    for name, rows in strata.items():
        paired = [row for row in rows if row["metrics"]["baseline"]["count"]]
        outcomes = Counter()
        scores = {}
        for row in paired:
            b = abs(row["metrics"]["baseline"]["energy_bias_kwh"])
            s = abs(row["metrics"]["satellite_shadow"]["energy_bias_kwh"])
            outcomes["neutral" if abs(b - s) < 1e-12 else "won" if s < b else "lost"] += 1
        for source in ("baseline", "satellite_shadow"):
            errors = [row["metrics"][source]["energy_bias_kwh"] for row in paired]
            weighted = [(row["metrics"][source]["bias_w"],
                         (timestamp(row["end"]) - timestamp(row["start"])).total_seconds()) for row in paired]
            duration = sum(seconds for _, seconds in weighted)
            scores[source] = {"task_energy_mae_kwh": sum(map(abs, errors)) / len(errors) if errors else None,
                              "task_energy_bias_kwh": sum(errors) / len(errors) if errors else None,
                              "task_energy_rmse_kwh": sqrt(sum(e * e for e in errors) / len(errors)) if errors else None,
                              "task_mean_power_mae_w": sum(abs(e) * s for e, s in weighted) / duration if duration else None,
                              "task_mean_power_rmse_w": sqrt(sum(e * e * s for e, s in weighted) / duration) if duration else None,
                              "task_mean_power_bias_w": sum(e * s for e, s in weighted) / duration if duration else None}
        summaries[name] = {"planned": len(rows), "paired": len(paired),
                           "outcomes": {key: outcomes[key] for key in ("won", "lost", "neutral")},
                           "statuses": dict(Counter(row["diagnostic"]["status"] for row in rows)), "scores": scores}
    return {"schema": POLICY, "operational_use": False, "statistical_acceptance": "not_evaluated",
            "accuracy_claim": "none", "tasks": tasks, "strata": summaries,
            "recommendation": "Keep shadow-only; archive qualified prospective pairs before judging benefit.",
            "limitations": ["Output-mean perturbation, not a physics rerun or cloud-motion model.",
                            "Short leads need whole original measured intervals; no clipped meter energy.",
                            "Task-weighted descriptive scores, not independent samples or acceptance gates.",
                            "Hashes prove integrity, not physical source quality or missing forecast attempts."]}


def main(argv=None):
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("plan", type=Path)
    parser.add_argument("--site-json", type=Path, required=True)
    parser.add_argument("--forecast-originals", type=Path, required=True, help="Existing originals/ directory, read only")
    parser.add_argument("--source", required=True)
    parser.add_argument("--study-checkout", type=Path, required=True)
    satellite = parser.add_mutually_exclusive_group(required=True)
    satellite.add_argument("--satellite-live-root", type=Path)
    satellite.add_argument("--satellite-export", type=Path)
    parser.add_argument("--actual-captures", type=Path, required=True)
    parser.add_argument("--output", type=Path, required=True)
    args = parser.parse_args(argv)
    inputs = (args.plan, args.site_json, args.forecast_originals, args.study_checkout,
              args.satellite_live_root, args.satellite_export, args.actual_captures, Path(__file__))
    try:
        validate_implementations()  # Before using even the local output validator.
        validate_output(args.output, args.forecast_originals, inputs)
        for directory in (args.study_checkout, args.satellite_live_root):
            if directory is not None:
                validate_output(args.output, directory, inputs)
        if args.output.exists():
            raise ValueError("Output must be new; existing evidence is never replaced")
        if local_code_pins() != IMPORTED_CODE_PINS:
            raise ValueError("Comparison code changed since import")
        parser_pins = study_code_pins(args.study_checkout)
        comparison_software = software_provenance()
        plan, site = read_json(args.plan), SiteConfig.from_dict(read_json(args.site_json))
        events = forecast_events(args.forecast_originals, args.source)
        satellite_files = satellite_input_files(args)
        attempts = load_satellite(args, site)
        actual_raw = bounded_bytes(args.actual_captures)
        # Match text-file universal newlines, including valid Unicode inside JSON
        # strings. Parsing and the reported byte hash use this exact snapshot.
        actual_captures = [json.loads(line) for line in StringIO(actual_raw.decode("utf-8"), newline=None)]
        actuals = [ActualRecord.from_dict(row) for row in actual_records_from_captures(
            actual_captures, as_of=timestamp(plan["as_of"]))]
        report = compare(plan, site, events, attempts, actuals)
        report["source"] = args.source
        report["input_inventory"] = {"forecast_events": len(events), "satellite_attempts": len(attempts),
                                     "satellite_failures": sum(bool(row.error) for row in attempts),
                                     "actual_intervals": len(actuals)}
        report["actual_capture_revision_exclusion_counts"] = dict(Counter(
            reason for capture in actual_captures
            if max(timestamp(capture["retrieved_at"]), timestamp(
                (capture["normalization"].get("quality_provenance") or {}).get("validated_at", capture["retrieved_at"]))) <= timestamp(plan["as_of"])
            for excluded in capture["normalization"]["excluded"]
            for reason in excluded["reasons"]))
        report["input_sha256"] = {"plan": hashlib.sha256(canonical_bytes(plan)).hexdigest(),
                                  "site": hashlib.sha256(canonical_bytes(site.to_dict())).hexdigest(),
                                  "forecast_events": hashlib.sha256(canonical_bytes(events)).hexdigest(),
                                  "actual_captures": hashlib.sha256(actual_raw).hexdigest()}
        report["script_sha256"] = IMPORTED_CODE_PINS["scripts/compare_satellite_nowcast.py"]
        report["comparison_software"] = comparison_software
        report["comparison_code_sha256"] = dict(IMPORTED_CODE_PINS)
        report["core_sha256"] = IMPORTED_CODE_PINS["custom_components/adaptive_solar/core/satellite_nowcast.py"]
        report["satellite_input_files"] = satellite_files
        report["input_sha256"]["satellite"] = (
            satellite_files[0]["sha256"] if args.satellite_export else
            hashlib.sha256(canonical_bytes(satellite_files)).hexdigest())
        report["study_parser_sha256"] = parser_pins
        body = json.dumps(report, sort_keys=True, indent=2, allow_nan=False) + "\n"
        if satellite_input_files(args) != satellite_files:
            raise ValueError("Satellite original files changed during comparison")
        if bounded_bytes(args.actual_captures) != actual_raw:
            raise ValueError("Actual capture bytes changed during comparison")
        if (local_code_pins() != IMPORTED_CODE_PINS or study_code_pins(args.study_checkout) != parser_pins
                or _STUDY_IMPORT_PINS.get(args.study_checkout.resolve(), parser_pins) != parser_pins):
            raise ValueError("Comparison or study code changed during comparison")
        validate_implementations()
        if args.study_checkout.resolve() in _STUDY_IMPORT_MODULES:
            validate_study_implementations(args.study_checkout.resolve(), input_mode="live" if args.satellite_live_root else "export")
        args.output.parent.mkdir(parents=True, exist_ok=True)
        # Exclusive creation also closes the existing-output race; never replace.
        with args.output.open("x", encoding="utf-8") as stream:
            stream.write(body)
        print(json.dumps({"planned_tasks": len(report["tasks"]), "accuracy_claim": "none"}))
        return 0
    except FreshCLIRequired:
        print("Shadow comparison requires a fresh CLI process: unbound local implementation imports/origins.", file=sys.stderr)
        return 2
    except (ValueError, OSError, KeyError, TypeError, ImportError) as error:
        print(f"Shadow comparison failed ({type(error).__name__}); verify private inputs.", file=sys.stderr)
        return 2


if __name__ == "__main__":
    raise SystemExit(main())
