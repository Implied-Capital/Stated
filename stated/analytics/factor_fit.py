"""One paired cross-sectional regression, independent of the graph and return source."""

from collections import Counter
from dataclasses import dataclass
import math


@dataclass(frozen=True)
class Sample:
    security_id: str
    exposure: float | None
    outcome: float | None
    controls: tuple[float | None, ...] = ()
    weight: float | None = 1.0


@dataclass(frozen=True)
class Fit:
    eligible: int
    covered: int
    used: int
    missing: dict[str, int]
    failure: str | None = None
    factor_return: float | None = None
    baseline_error: float | None = None
    augmented_error: float | None = None
    incremental_r2: float | None = None
    overlap_r2: float | None = None
    correlations: tuple[float, ...] = ()
    baseline_coefficients: tuple[float, ...] = ()
    augmented_coefficients: tuple[float, ...] = ()
    center: float = 0.0
    scale: float = 1.0


def _finite(value):
    import numpy as np

    return isinstance(value, (float, int, np.integer, np.floating)) and not isinstance(value, bool) and math.isfinite(value)


def _paired(rows, count):
    missing = Counter()
    selected = []
    seen = set()
    for row in rows:
        if not row.security_id or row.security_id in seen:
            raise ValueError("expected one observation per security")
        seen.add(row.security_id)
        if len(row.controls) != count:
            raise ValueError("controls must match the baseline in order and number")
        fields = {"exposure": row.exposure, "return": row.outcome, "weight": row.weight}
        fields.update({f"control_{i}": x for i, x in enumerate(row.controls)})
        invalid = [name for name, value in fields.items() if not _finite(value)]
        if "weight" not in invalid and row.weight <= 0:
            invalid.append("weight")
        if invalid:
            missing.update(invalid)
        else:
            selected.append(row)
    return selected, missing


def _solve(design, target):
    import numpy as np

    # Unit-norm columns make the rank check insensitive to the choice of exposure units.
    norms = np.linalg.norm(design, axis=0)
    if np.any(norms == 0):
        return "rank_deficient"
    scaled = design / norms
    coefficients, _, rank, singular = np.linalg.lstsq(scaled, target, rcond=None)
    if rank != design.shape[1]:
        return "rank_deficient"
    if singular[-1] < 1e-8 * singular[0]:
        return "unstable"
    return coefficients / (norms[:, None] if target.ndim == 2 else norms)


def fit(rows, *, controls: int, normalize=False) -> Fit:
    """An intercept and the same complete observations and weights in both fits.

    For a separately supplied residual return, choose zero controls. Errors are
    weighted mean squares. The R² increment uses total centered return variance.
    """
    import numpy as np

    if type(controls) is not int or controls < 0 or type(normalize) is not bool:
        raise ValueError("choose a nonnegative control count and a boolean normalization flag")
    rows = list(rows)
    paired, missing = _paired(rows, controls)
    counts = len(rows), len(rows) - missing["exposure"], len(paired), dict(missing)
    if any(missing[f"control_{i}"] == len(rows) for i in range(controls)) and rows:
        return Fit(*counts, "missing_baseline")
    if len(paired) <= controls + 2:
        return Fit(*counts, "insufficient_observations")
    x = np.array([row.exposure for row in paired], dtype=float)
    if np.all(x == 0):
        return Fit(*counts, "zero_exposure")
    if np.all(x == x[0]):
        return Fit(*counts, "constant_exposure")
    y = np.array([row.outcome for row in paired], dtype=float)
    b = np.array([(1.0, *row.controls) for row in paired], dtype=float)
    w = np.array([row.weight for row in paired], dtype=float)
    try:
        with np.errstate(over="raise", invalid="raise", divide="raise"):
            w /= w.sum()
            root = np.sqrt(w)
            mean = w @ x
            center = x - mean
            variance = w @ (center ** 2)
            if not variance > 0 or not np.all(w > 0):
                return Fit(*counts, "unstable")
            if normalize:
                x = center / np.sqrt(variance)
            baseline = b * root[:, None]
            augmented = np.column_stack((baseline, x * root))
            joint = _solve(baseline, np.column_stack((y, center)) * root[:, None])
            if isinstance(joint, str):
                return Fit(*counts, joint + "_baseline")
            initial, projection = joint.T
            residual = center * root - baseline @ projection
            overlap = float(np.clip(1 - residual @ residual / variance, 0, 1))
            controls_centered = b[:, 1:] - w @ b[:, 1:]
            correlations = tuple(map(float, ((w * center) @ controls_centered)
                                     / np.sqrt(variance * (w @ (controls_centered ** 2)))))
            final = _solve(augmented, y * root)
            if isinstance(final, str):
                return Fit(*counts, final, overlap_r2=overlap, correlations=correlations)
            target = root * y
            error0 = np.sum((target - baseline @ initial) ** 2)
            error1 = np.sum((target - augmented @ final) ** 2)
            total = w @ ((y - w @ y) ** 2)
            if total == 0 or np.ptp(y) == 0:
                return Fit(*counts, "constant_returns")
            delta = (error0 - error1) / total
            if not np.all(np.isfinite([final[-1], error0, error1, delta, overlap, *correlations])):
                return Fit(*counts, "unstable")
            return Fit(*counts, None, float(final[-1]), float(error0), float(error1), float(delta),
                       overlap, correlations, tuple(map(float, initial)), tuple(map(float, final)),
                       float(mean) if normalize else 0.0, math.sqrt(variance) if normalize else 1.0)
    except (FloatingPointError, np.linalg.LinAlgError):
        return Fit(*counts, "unstable")
