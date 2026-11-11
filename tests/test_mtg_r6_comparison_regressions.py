"""Task-mean errors are not native-piece errors; complete common support is strict."""
from dataclasses import replace
from datetime import UTC, datetime, timedelta
from math import sqrt

import pytest

from custom_components.adaptive_solar.archive_export import json_value
from custom_components.adaptive_solar.core.evaluation import ActualRecord
from custom_components.adaptive_solar.core.models import ForecastResult, Observation
from scripts import compare_satellite_nowcast as cli
from scripts.monitor_mtg_shade import _prediction
from tests.test_satellite_nowcast import T, event, original, plan, site as site

HOUR = timedelta(hours=1)


def issued(site, at=T, pieces=((0, 30, 900), (30, 60, 1100))):
    prototype = original().points[0]
    points = tuple(replace(prototype, start=at+timedelta(minutes=a), end=at+timedelta(minutes=b),
                           baseline_w=power, power_w=power, lower_w=None, upper_w=None) for a, b, power in pieces)
    result = event(site, ForecastResult(at, points), receipt=at)
    result["payload"].update(issued_at=at.isoformat(),
                             observations=[json_value(Observation(at, "i", ghi_w_m2=400))])
    return result


def actual(start=T, end=T+HOUR, power=1000, **kwargs):
    return ActualRecord(start, end, "i", power, kwargs.pop("observed_at", end), **kwargs)


def compare(site, events, actuals, origins=(T,)):
    frozen = plan()
    frozen.update(as_of=(max(origins)+timedelta(days=2)).isoformat(), origins=[
        {"cutoff": at.isoformat(), "inverter_id": "i"} for at in origins])
    return cli.compare(frozen, site, events, [], actuals)


def test_native_errors_cancel_only_inside_declared_task_mean(site):
    source = issued(site)
    report = compare(site, [source], [actual()])
    task = report["tasks"][0]
    summary = report["strata"]["i|0_60min"]
    for arm in ("baseline", "satellite_shadow"):
        assert task["metrics"][arm]["count"] == 1
        for key in ("mae_w", "rmse_w", "bias_w", "energy_bias_kwh"):
            assert task["metrics"][arm][key] == pytest.approx(0)
        for key in ("task_mean_power_mae_w", "task_mean_power_rmse_w", "task_energy_mae_kwh"):
            assert summary["scores"][arm][key] == pytest.approx(0)
    native = _prediction(source["payload"]["result"]["points"], [(T, T+HOUR, 1000)])
    assert native["power_mae_w"] == native["power_rmse_w"] == pytest.approx(0)
    separate_native = _prediction(source["payload"]["result"]["points"],
                                 [(T, T+HOUR/2, 1000), (T+HOUR/2, T+HOUR, 1000)])
    assert separate_native["power_mae_w"] == separate_native["power_rmse_w"] == pytest.approx(100)
    assert summary["outcomes"] == {"won": 0, "lost": 0, "neutral": 1}


def test_opposing_tasks_preserve_absolute_and_squared_errors(site):
    other = T+timedelta(days=1)
    report = compare(site, [issued(site, T, ((0, 60, 900),)), issued(site, other, ((0, 60, 1300),))],
                     [actual(), actual(other, other+HOUR)], (T, other))
    summary = report["strata"]["i|0_60min"]
    assert summary["paired"] == 2
    for score in summary["scores"].values():
        assert score["task_mean_power_mae_w"] == pytest.approx(200)
        assert score["task_mean_power_rmse_w"] == pytest.approx(sqrt(50000))
        assert score["task_mean_power_bias_w"] == pytest.approx(100)
        assert score["task_energy_mae_kwh"] == pytest.approx(.2)
        assert score["task_energy_rmse_kwh"] == pytest.approx(sqrt(.05))
        assert score["task_energy_bias_kwh"] == pytest.approx(.1)


@pytest.mark.parametrize("bad", ["partial", "gap", "crossing", "late", "curtailed", "invalid", "conflicting"])
def test_incomplete_or_invalid_actual_support_never_receives_full_task_weight(site, bad):
    rows = [actual()]
    if bad == "partial":
        rows = [actual(end=T+HOUR/2)]
    elif bad == "gap":
        rows = [actual(end=T+timedelta(minutes=29)), actual(start=T+HOUR/2)]
    elif bad == "crossing":
        rows = [actual(start=T-timedelta(seconds=1))]
    elif bad == "late":
        rows = [actual(observed_at=T+timedelta(days=3))]
    elif bad == "curtailed":
        rows = [actual(curtailed=True)]
    elif bad == "invalid":
        rows = [actual(power=None)]
    else:
        rows = [actual(), actual(power=900)]
    report = compare(site, [issued(site)], rows)
    task = report["tasks"][0]
    summary = report["strata"]["i|0_60min"]
    assert summary["planned"] == 1 and summary["paired"] == 0
    assert all(metrics["count"] == 0 for metrics in task["metrics"].values())
    assert all(value is None for scores in summary["scores"].values() for value in scores.values())


@pytest.mark.parametrize("missing_arm", ["baseline", "satellite_shadow"])
def test_one_missing_forecast_arm_excludes_both_from_the_common_pair(site, monkeypatch, missing_arm):
    real = cli.shadow_forecast
    def missing(*args, **kwargs):
        baseline, shadow, diagnostic = real(*args, **kwargs)
        if missing_arm == "baseline":
            baseline = ForecastResult(baseline.issued_at, ())
        else:
            shadow = ForecastResult(shadow.issued_at, ())
        return baseline, shadow, diagnostic
    # Only candidate construction is perturbed: actual evaluator/pairing stays real.
    monkeypatch.setattr(cli, "shadow_forecast", missing)
    report = compare(site, [issued(site)], [actual()])
    task = report["tasks"][0]
    assert task["missing"][0]["missing_sources"] == [missing_arm]
    assert all(metrics["count"] == 0 for metrics in task["metrics"].values())
    assert report["strata"]["i|0_60min"]["paired"] == 0


def test_complete_unequal_durations_weight_power_but_energy_is_equal_per_task(site):
    second = T+HOUR
    end = cli.future_windows(T, site.timezone)["rest_of_day"][1]
    hours = int((end-T)/HOUR)
    report = compare(site, [issued(site, T, ((0, hours*60, 1100),)),
                            issued(site, second, ((0, (hours-1)*60, 1300),))],
                     [actual(T+n*HOUR, T+(n+1)*HOUR) for n in range(hours)], (T, second))
    summary = report["strata"]["i|rest_of_day"]
    assert summary["paired"] == 2
    duration = hours+hours-1
    errors = (.1*hours, .3*(hours-1))
    for score in summary["scores"].values():
        assert score["task_mean_power_mae_w"] == pytest.approx((100*hours+300*(hours-1))/duration)
        assert score["task_mean_power_rmse_w"] == pytest.approx(sqrt((100**2*hours+300**2*(hours-1))/duration))
        assert score["task_energy_mae_kwh"] == pytest.approx(sum(errors)/2)
        assert score["task_energy_rmse_kwh"] == pytest.approx(sqrt(sum(e*e for e in errors)/2))


@pytest.mark.parametrize("date,hours", [("2026-03-29T00:00:00+01:00", 23), ("2026-10-25T00:00:00+02:00", 25)])
def test_complete_rest_day_keeps_true_utc_duration_on_both_dst_changes(site, date, hours):
    at = datetime.fromisoformat(date).astimezone(UTC)
    report = compare(site, [issued(site, at, ((0, hours*60, 1100),))],
                     [actual(at+n*HOUR, at+(n+1)*HOUR) for n in range(hours)], (at,))
    task = report["tasks"][-1]
    assert (datetime.fromisoformat(task["end"])-datetime.fromisoformat(task["start"]))/HOUR == hours
    summary = report["strata"]["i|rest_of_day"]
    assert summary["paired"] == 1
    for score in summary["scores"].values():
        assert score["task_mean_power_mae_w"] == score["task_mean_power_rmse_w"] == pytest.approx(100)
        assert score["task_energy_mae_kwh"] == pytest.approx(.1*hours)
