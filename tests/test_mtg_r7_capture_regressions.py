"""Recorder topology, source-quality consumers and maximal DST capture ranges."""
from copy import deepcopy
from datetime import datetime, timedelta
from zoneinfo import ZoneInfo

import pytest

from custom_components.adaptive_solar.core.actual_quality import build_quality
from scripts import capture_actuals as actuals
from tests.test_actual_quality import quality_case, run_case
from tests.test_capture_actuals import START, capture, mask


DECLARATIONS = {"hourly_aggregation": "independent_outputs", "measurement_boundary": "ac_inverter_output",
                "measurement_boundary_evidence": "verified synthetic independent output boundaries"}


@pytest.mark.parametrize("missing", sorted(DECLARATIONS))
def test_multi_statistic_mapping_requires_every_boundary_declaration(missing):
    mapping = {"inverter_id": "roof", "statistic_ids": ["sensor.a", "sensor.b"], **DECLARATIONS}
    del mapping[missing]
    with pytest.raises(actuals.CaptureError):
        actuals.parse_mapping({"mappings": [mapping]})


@pytest.mark.parametrize("key,value", [("hourly_aggregation", "shared_output_unlimited"),
                                      ("measurement_boundary", "array_input"),
                                      ("measurement_boundary_evidence", " ")])
def test_single_and_multiple_statistics_validate_present_declarations(key, value):
    for identifiers in (["sensor.a"], ["sensor.a", "sensor.b"]):
        with pytest.raises(actuals.CaptureError):
            actuals.parse_mapping({"mappings": [{"inverter_id": "roof", "statistic_ids": identifiers,
                                                 **DECLARATIONS, key: value}]})


def test_multi_statistic_raw_and_normalized_capture_preserve_boundary_provenance():
    template = capture()
    mapping = {"inverter_id": "roof", "statistic_ids": ["sensor.a", "sensor.b"], **DECLARATIONS}
    metadata = [{**template["raw"]["metadata"][0], "statistic_id": key} for key in mapping["statistic_ids"]]
    statistics = {key: deepcopy(template["raw"]["statistics"]["sensor.energy"]) for key in mapping["statistic_ids"]}
    raw = actuals.build_raw_capture(metadata, statistics, [mapping], START, START + timedelta(hours=2),
                                   START + timedelta(hours=3))
    normalized = actuals.normalize_capture(raw, mask(), normalized_at=START + timedelta(hours=4))
    assert raw["raw"]["mappings"] == normalized["raw"]["mappings"] == [mapping]
    assert {row["power_w"] for row in normalized["normalization"]["records"]} == {2000}
    assert actuals.actual_records_from_captures([normalized])[0]["power_w"] == 2000
    legacy = deepcopy(raw)
    legacy["raw"]["mappings"][0] = {"inverter_id": "roof", "statistic_ids": mapping["statistic_ids"]}
    with pytest.raises(actuals.CaptureError):
        actuals.normalize_capture(legacy, mask(), normalized_at=START + timedelta(hours=4))


def test_quality_adapter_accepts_single_declarations_and_rejects_configuration_conflicts():
    case = quality_case()
    case[2][0].update(DECLARATIONS)
    assert run_case(case)["summary"]["roof"]["qualified_hours"] == 2
    case[2][0]["measurement_boundary"] = "dc_charge_controller_output"
    with pytest.raises(ValueError, match="boundary disagrees"):
        run_case(case)
    case[2][0].update(DECLARATIONS)
    case[2][0]["statistic_ids"].append("sensor.second")
    with pytest.raises(ValueError, match="one original statistic"):
        run_case(case)


@pytest.mark.parametrize("month,day,hours", [(3, 1, 767), (10, 1, 769)])
def test_maximum_local_32_day_recorder_and_quality_ranges_preserve_dst(month, day, hours):
    start = datetime(2026, month, day, tzinfo=ZoneInfo("Europe/Berlin"))
    end = start + timedelta(days=32)
    a, b = actuals.target_bounds(start, end)
    assert (b - a).total_seconds() == hours * 3600
    # Empty source evidence remains unqualified, but the valid range is accepted.
    result = build_quality([], {"schema": "adaptive-solar-actual-quality-bindings-v1", "bindings": []},
                           [{"inverter_id": "roof", "statistic_ids": ["sensor.energy"]}],
                           start=a, end=b, as_of=b, generated_at=b + timedelta(hours=1))
    assert result["summary"]["roof"]["qualified_hours"] == 0
    with pytest.raises(actuals.CaptureError):
        actuals.target_bounds(a, a + timedelta(hours=770))
