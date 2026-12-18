"""An optional shared direction estimated from trailing cross-sectional residuals."""

from collections import deque
from dataclasses import replace

import numpy as np

from ..features.imported import _stamp


def _residuals(previous, current):
    """Fit the exposures in place at the start of this interval, using only timely outcomes."""
    seen, values = [], []
    close = _stamp(current.close)[1]
    for i, name in enumerate(previous.securities):
        if name in current.returns:
            value, known = current.returns[name]
            if value is not None and close is not None and _stamp(known)[1] == close:
                seen.append(i)
                values.append(value)
    if not seen:
        return {}
    x = previous.exposures[seen]
    beta, _, rank, _ = np.linalg.lstsq(x, values, rcond=None)
    if len(seen) <= rank + 1:
        return {}
    residual = np.asarray(values) - x @ beta
    return {previous.securities[i]: value for i, value in zip(seen, residual)}


def unnamed(panel, *, window=60):
    """Track the leading residual direction, with zero exposure until the full window is observed."""
    if type(window) is not int or window < 3:
        raise ValueError("use at least three trading sessions")
    factor = "unnamed:residual"
    if factor in panel.factors:
        raise ValueError("residual component already present")
    history = deque(maxlen=window)
    previous, reference = None, {}
    sessions = []
    for current in panel.sessions:
        if previous is not None:
            history.append(_residuals(previous, current))
        previous = current
        names = current.securities
        eligible = [i for i, name in enumerate(names) if len(history) == window and all(name in row for row in history)]
        x = np.zeros(len(names))
        reason = "insufficient_history"
        if len(eligible) >= 2:
            residuals = np.array([[row[names[i]] for i in eligible] for row in history])
            residuals -= residuals.mean(axis=0)
            _, values, directions = np.linalg.svd(residuals, full_matrices=False)
            if values[0] > 1e-12 and values[0] - values[1] > 1e-10 * values[0]:
                x[eligible] = directions[0] * np.sqrt(len(eligible))
                alignment = sum(x[i] * reference.get(names[i], 0) for i in eligible)
                if (alignment or x[np.argmax(np.abs(x))]) < 0:
                    x *= -1
                reference = dict(zip(names, x))
                reason = None
            else:
                reason = "no_distinct_direction"
        missing = {name: reason or "incomplete_window" for i, name in enumerate(names)
                   if reason or i not in eligible}
        info = dict(current.diagnostics, residual_window=window, residual_eligible=len(eligible),
                    missing=current.diagnostics.get("missing", {}) | {factor: missing})
        sessions.append(replace(current, exposures=np.column_stack((current.exposures, x)), diagnostics=info))
    return panel.extend({"kind": "residuals", "window": window}, sessions=tuple(sessions),
                        factors=panel.factors + (factor,), blocks=panel.blocks + ("unnamed",))
