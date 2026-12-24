"""Differential checks for one generation of exact residual estimator reuse."""
from dataclasses import replace
from datetime import timedelta
from weakref import ref

import numpy as np
import pytest
from sklearn.ensemble import GradientBoostingRegressor

from custom_components.adaptive_solar.core import fit_cache
from custom_components.adaptive_solar.core.fit_cache import FitCache
from custom_components.adaptive_solar.core.learning import ResidualLearner
from tests.test_learning import EPOCH, status_regime_rows, synthetic_days
from tests.test_mtg_r6_calibration_regressions import EPOCH as APRIL
from tests.test_mtg_r6_calibration_regressions import calibration_rows, samples

SCOPE = ("stage", "nwp", ("f1", "f2"))


def booster(**params):
    return GradientBoostingRegressor(**{"random_state": 0, "max_depth": 3, "n_estimators": 3, **params})


def arrays():
    return (np.arange(48, dtype=float).reshape(24, 2), np.arange(24, dtype=float) ** 2,
            np.linspace(1., 2., 24))


def fit_once(cache, *, scope=SCOPE, estimator=None, inputs=None, when=EPOCH):
    with cache.generation(when):
        return cache.fit(scope, estimator if estimator is not None else booster(), *(inputs or arrays()))


@pytest.mark.parametrize("change", ["x", "y", "weights", "order", "x_dtype", "y_dtype", "weight_dtype",
                                     "stage", "regime", "columns", "seed", "rate", "leaves", "sign_zero"])
def test_any_effective_training_input_change_refits(change):
    original = FitCache()
    model = fit_once(original)
    unchanged = original.candidate()
    assert fit_once(unchanged) is model
    assert unchanged.stats == {"hits": 1}
    x, y, weights = arrays()
    scope, params = SCOPE, {}
    if change == "x":
        x[7, 1] = np.nextafter(x[7, 1], np.inf)
    elif change == "y":
        y[12] = np.nextafter(y[12], np.inf)
    elif change == "weights":
        weights[3] = np.nextafter(weights[3], np.inf)
    elif change == "order":
        x, y, weights = (value[::-1].copy() for value in (x, y, weights))
    elif change == "x_dtype":
        x = x.astype("float32")
    elif change == "y_dtype":
        y = y.astype("float32")
    elif change == "weight_dtype":
        weights = weights.astype("float32")
    elif change == "stage":
        scope = ("other", *SCOPE[1:])
    elif change == "regime":
        scope = (SCOPE[0], "ghi", SCOPE[2])
    elif change == "columns":
        scope = (*SCOPE[:2], ("f2", "f1"))
    elif change == "seed":
        params["random_state"] = 1
    elif change == "rate":
        params["learning_rate"] = 0.3
    elif change == "leaves":
        params["min_samples_leaf"] = 3
    else:
        x[0, 0] = -0.0
    candidate = original.candidate()
    current = fit_once(candidate, scope=scope, estimator=booster(**params), inputs=(x, y, weights))
    assert current is not model and candidate.stats == {"misses": 1}
    reference = booster(**params).fit(x, y, sample_weight=weights)
    np.testing.assert_array_equal(current.predict(x), reference.predict(x))
    assert fit_once(original.candidate()) is model


def test_shape_framing_distinguishes_identical_byte_streams():
    x, y, w = arrays()
    spec = fit_cache._spec(booster())
    key = fit_cache._signature(SCOPE, spec, x, y, w)
    assert key and key != fit_cache._signature(SCOPE, spec, x.reshape(12, 4), y, w)


@pytest.mark.parametrize("case", ["unseeded", "warm_start", "subclass", "object", "params_error", "store_error"])
def test_cache_problems_fall_back_to_normal_sklearn(case, monkeypatch):
    x, y, weights = arrays()
    model = booster()
    if case == "unseeded":
        model.set_params(random_state=None)
    elif case == "warm_start":
        model.set_params(warm_start=True)
    elif case == "subclass":
        class OtherBooster(GradientBoostingRegressor):
            pass
        model = OtherBooster(random_state=0)
    elif case == "object":
        x = x.astype(object)
    elif case == "params_error":
        real = model.get_params

        def unavailable_once(*args, **kwargs):
            monkeypatch.setattr(model, "get_params", real)
            raise RuntimeError("signature unavailable")

        monkeypatch.setattr(model, "get_params", unavailable_once)
    else:
        def broken(*args):
            raise MemoryError("retention unavailable")

        monkeypatch.setattr(FitCache, "_retain", broken)
    cache = FitCache()
    assert fit_once(cache, estimator=model, inputs=(x, y, weights)) is model
    assert np.isfinite(model.predict(x)).all()
    assert cache.size == cache.bytes_used == cache.stats["hits"] == 0
    if case.endswith("_error"):
        assert cache.stats["errors"] == 1
    if case != "store_error":
        assert cache.stats["bypasses"] == 1


@pytest.mark.parametrize("limit", ["models", "bytes"])
def test_budget_does_not_skip_fitting_and_successors_release_unneeded_models(monkeypatch, limit):
    cost = 64 * 1024 + 100 * (4096 + 15 * 128)
    monkeypatch.setattr(fit_cache, "MAX_MODELS" if limit == "models" else "MAX_BYTES",
                        1 if limit == "models" else cost)
    cache = FitCache()
    x, y, w = arrays()
    with cache.generation(EPOCH):
        first = ref(cache.fit(SCOPE, booster(n_estimators=100), x, y, w))
        skipped = cache.fit(SCOPE, booster(n_estimators=100), x, y + 1, w)
    assert first() is not None and np.isfinite(skipped.predict(x)).all()
    assert cache.size == 1 and cache.bytes_used == cost
    assert cache.stats == {"misses": 2, "capacity_skips": 1}
    next_cache = cache.candidate()
    del cache
    fit_once(next_cache)
    assert first() is None
    assert next_cache.size == 1 and next_cache.stats == {"misses": 1}


def test_generation_isolation_clock_rollback_and_failure(monkeypatch):
    cache = FitCache()
    first = fit_once(cache)
    assert fit_once(FitCache()) is not first
    assert fit_once(cache.candidate(), when=EPOCH - timedelta(microseconds=1)) is not first
    candidate = cache.candidate()

    def fail(*args, **kwargs):
        raise RuntimeError("sklearn fit error")

    with monkeypatch.context() as patch:
        patch.setattr(GradientBoostingRegressor, "fit", fail)
        with pytest.raises(RuntimeError, match="sklearn fit error"), candidate.generation(EPOCH):
            assert candidate.fit(SCOPE, booster(), *arrays()) is first
            candidate.fit(SCOPE, booster(random_state=1), *arrays())
    assert candidate.size == candidate.bytes_used == 0
    assert fit_once(candidate) is not first
    assert fit_once(cache.candidate()) is first


def compare(learner, rows, at):
    expected_details, actual_details = {}, {}
    uncached = ResidualLearner().fit(rows, at, diagnostics=expected_details)
    learner.fit(rows, at, diagnostics=actual_details)
    assert actual_details == expected_details
    assert learner.status == uncached.status
    for row in rows:
        args = row.inverter_id, row.features, row.baseline_w, 2000.
        assert learner.predict(*args) == uncached.predict(*args)


@pytest.mark.parametrize("regime", ["nwp", "ghi"])
def test_main_and_causal_submodel_hits_still_check_exact_receipt_before_calibration(regime):
    rows = samples(36, regime=regime)
    issue = calibration_rows(rows)[0].issued_at
    learner = ResidualLearner()
    learner.fit_cache = FitCache()
    for delta, hours in ((0, 60), (1, 59)):
        report_time = issue + timedelta(microseconds=delta)
        revised = [replace(row, observed_at=report_time)
                   if APRIL + timedelta(days=9) <= row.start < APRIL + timedelta(days=18)
                   else row for row in rows]
        compare(learner, revised, APRIL + timedelta(days=28))
        assert learner.fit_cache.stats == ({"hits": 2} if delta else {"misses": 2})
        assert learner.status["wr"]["lead_bins"]["24-48h"]["calibration_target_hours"] == hours


def test_shade_curtailment_and_target_changes_recompute_full_diagnostics_and_gates():
    rows = status_regime_rows("nwp")
    at = EPOCH + timedelta(days=50)
    learner = ResidualLearner()
    learner.fit_cache = FitCache()
    learner.fit(rows, at)
    first = learner._models["wr", "nwp"][0]
    assert learner.status["wr"]["lead_bins"]["0-6h"]["calibration_target_hours"] > 0
    revised = [replace(row, features={**row.features, "beam_shade_factor": .5})
               if row.start >= EPOCH + timedelta(days=40) else row for row in rows]
    revised[-1] = replace(revised[-1], curtailed=True)
    compare(learner, revised, at)
    assert learner._models["wr", "nwp"][0] is first
    assert learner.fit_cache.stats == {"hits": 1}
    assert learner.status["wr"]["lead_bins"]["0-6h"]["calibration_target_hours"] == 0
    assert learner.status["wr"]["rejected_rows"] == 1
    compare(learner, status_regime_rows("nwp", active=False), at)
    assert learner.fit_cache.stats == {"hits": 1}
    assert learner.status["wr"]["state"] == "rejected_validation"
    assert not learner._models
    revised[0] = replace(revised[0], actual_w=123)
    compare(learner, revised, at)
    assert learner.fit_cache.stats == {"misses": 1}
    learner.fit(synthetic_days(count=1), at)
    assert not learner._models and learner.fit_cache.size == 0
