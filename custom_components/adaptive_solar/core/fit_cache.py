"""Private, bounded reuse of deterministic sklearn fits for one coordinator."""
from __future__ import annotations

from collections import Counter
from contextlib import contextmanager
from datetime import datetime
from hashlib import sha256
import marshal

import numpy as np
from sklearn.ensemble import GradientBoostingRegressor
from sklearn.utils.validation import check_is_fitted

MAX_MODELS = 48
MAX_BYTES = 24 * 1024 * 1024


def _spec(model):
    """Only account for the small, seeded regression trees used by this learner."""
    if type(model) is not GradientBoostingRegressor:
        return None
    params = model.get_params()
    if any(type(value) not in (str, int, float, bool, type(None)) for value in params.values()):
        return None
    depth, trees = params["max_depth"], params["n_estimators"]
    if (type(params["random_state"]) is not int or params["warm_start"] or params["init"] is not None
            or type(depth) is not int or not 1 <= depth <= 16 or type(trees) is not int or trees <= 0):
        return None
    # Conservative accounting, not an RSS measurement. Reserve metadata per
    # ensemble and per tree plus space for a completely populated binary tree.
    nodes = (1 << (depth + 1)) - 1
    charge = 64 * 1024 + trees * (4 * 1024 + 128 * nodes)
    return tuple(sorted(params.items())), charge


def _signature(scope, spec, x, y, weights):
    # No object serialization or decoding. Marshal v2 frames the typed scalar
    # metadata for this in-process digest, with no identity-based references.
    digest = sha256(marshal.dumps((scope, spec), 2))
    for value, ndim in ((x, 2), (y, 1), (weights, 1)):
        array = np.asarray(value)
        if (array.dtype.kind != "f" or array.ndim != ndim or not array.flags.c_contiguous
                or not np.isfinite(array).all()):
            return None
        digest.update(marshal.dumps((array.dtype.str, array.shape), 2))
        digest.update(array.tobytes())
    return digest.digest()


class FitCache:
    """One completed generation and, during fit only, a private successor.

    Model instances are prediction-only once fitted. A candidate borrows the
    preceding dictionary without mutating it or retaining the old learner.
    """

    def __init__(self):
        self._models: dict[bytes, GradientBoostingRegressor] = {}
        self._pending: dict[bytes, GradientBoostingRegressor] | None = None
        self._as_of: datetime | None = None
        self.stats = Counter()
        self.bytes_used = 0

    @property
    def size(self):
        return len(self._models)

    def candidate(self):
        following = FitCache()
        following._models = self._models
        following._as_of = self._as_of
        following.bytes_used = self.bytes_used
        return following

    @contextmanager
    def generation(self, as_of):
        """Rotate per actual fit, including repeated calls on the same learner."""
        if self._as_of is not None and as_of < self._as_of:
            self._models = {}
        self.stats.clear()
        self._pending = {}
        self.bytes_used = 0
        complete = False
        try:
            yield
            complete = True
        finally:
            self._models = self._pending if complete else {}
            self._pending = None
            self._as_of = as_of if complete else None
            if not complete:
                self.bytes_used = 0

    def fit(self, scope, model, x, y, weights):
        """Reuse only an identical completed fit. Never hide sklearn failures."""
        cached = key = None
        try:
            spec = _spec(model)
            if spec is not None and self._pending is not None:
                key = _signature(scope, spec, x, y, weights)
            if key is not None:
                previous = self._models.get(key)
                if previous is not None and _spec(previous) == spec:
                    cached = previous
        except Exception:
            self.stats["errors"] += 1
            key = None
        if key is None:
            self.stats["bypasses"] += 1
        else:
            self.stats["hits" if cached is not None else "misses"] += 1
        if cached is None:
            model.fit(x, y, sample_weight=weights)
        else:
            model = cached
        if key is not None:
            try:
                self._retain(key, model, spec[1])
            except Exception:
                self.stats["errors"] += 1
        return model

    def _retain(self, key, model, charge):
        if key in self._pending:
            return
        if len(self._pending) >= MAX_MODELS or self.bytes_used + charge > MAX_BYTES:
            self.stats["capacity_skips"] += 1
            return
        check_is_fitted(model, ("estimators_", "n_features_in_"))
        self._pending[key] = model
        self.bytes_used += charge
