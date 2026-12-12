"""Conventional factor forecasts for an explicit sequence of trading closes."""

from dataclasses import asdict, dataclass
import math

import numpy as np

from .engine import Config, FactorModel
from ..table_features import _stamp


@dataclass(frozen=True)
class Session:
    close: str
    securities: tuple[str, ...]
    exposures: np.ndarray
    # Outcomes ending at this close for listings in the previous session, including exits.
    returns: dict[str, tuple[float | None, str]]
    diagnostics: dict


@dataclass(frozen=True)
class Forecast:
    close: str
    horizon: int
    securities: tuple[str, ...]
    factors: tuple[str, ...]
    blocks: tuple[str, ...]
    exposures: np.ndarray
    factor_covariance: np.ndarray
    specific_variance: np.ndarray
    settings: dict
    diagnostics: dict

    def covariance(self):
        return self.exposures @ self.factor_covariance @ self.exposures.T + np.diag(self.specific_variance)

    def export(self):
        """Reconstruct the covariance with X F X' + diag(d), in the supplied security order."""
        return {"model": "stated-conventional-v1", "cutoff": self.close, "trading_days": self.horizon,
                "units": "squared fractional returns", "securities": list(self.securities),
                "factors": list(self.factors), "blocks": list(self.blocks), "exposures": self.exposures.tolist(),
                "factor_covariance": self.factor_covariance.tolist(), "specific_variance": self.specific_variance.tolist(),
                "settings": self.settings, "diagnostics": self.diagnostics}


def _settings(config):
    for name, value in asdict(config).items():
        if name in ("var_update", "horizons"):
            continue
        if type(value) not in (int, float) or not math.isfinite(value):
            raise ValueError(f"expected a finite {name}")
        if name == "corr_shrink":
            if not 0 <= value <= 1:
                raise ValueError("corr_shrink must be between zero and one")
        elif value <= 0:
            raise ValueError(f"expected a positive {name}")
    if config.var_update != "em" or config.horizons != (1, 21):
        raise ValueError("use the em update and horizons (1, 21)")
    if config.factor_warmup_days < 1 or config.new_stock_shrink_days < 1 or config.eig_floor > 1:
        raise ValueError("invalid warmup or eigenvalue floor")


def walk_forward(sessions, *, factors, blocks, config=None):
    """Yield both horizons at every close. Learn from the previous close's exposures only."""
    settings = Config() if config is None else config
    _settings(settings)
    factors, blocks = tuple(factors), tuple(blocks)
    if (not factors or len(set(factors)) != len(factors) or len(blocks) != len(factors)
            or any(not isinstance(name, str) or not name for name in factors + blocks)):
        raise ValueError("give distinct factor names and a block for each")
    sessions = list(sessions)
    mapping = dict.fromkeys(name for session in sessions for name in session.securities)
    indices = {name: index for index, name in enumerate(mapping)}
    model = FactorModel(list(factors), list(blocks), len(indices), settings)
    previous, prior_day = None, None
    for session in sessions:
        day, stamp = _stamp(session.close)
        if stamp is None or prior_day and day <= prior_day:
            raise ValueError("use increasing trading closes on distinct UTC days")
        names = tuple(session.securities)
        if len(set(names)) != len(names) or any(not isinstance(name, str) or not name.strip() for name in names):
            raise ValueError("each security needs a distinct ID")
        x = np.array(session.exposures, dtype=float, copy=True)
        if x.shape != (len(names), len(factors)) or not np.isfinite(x).all():
            raise ValueError("give finite exposures with one row per security and one column per factor")
        used = 0
        omitted = 0
        if previous is not None:
            prior_names, prior_indices, prior_x = previous
            valid, returns = [], []
            for pos, name in enumerate(prior_names):
                if name not in session.returns:
                    continue
                value, known = session.returns[name]
                release, moment = _stamp(known)
                if release < day or moment and moment < stamp:
                    raise ValueError(f"{name} return predates the closing price on {day}")
                if value is None or moment is None or moment > stamp:
                    continue
                if isinstance(value, bool) or not math.isfinite(value):
                    raise ValueError(f"invalid return for {name} on {day}")
                valid.append(pos)
                returns.append(value)
            used = len(valid)
            omitted = len(prior_names) - used
            if used:
                model.learn(prior_indices[valid], prior_x[valid], np.array(returns))
        idx = np.array([indices[name] for name in names], dtype=int)
        diagnostics = dict(session.diagnostics, updates=model.days, returns_used=used, missing_or_late=omitted,
                           without_history=int(np.sum(model.s_obs[idx] == 0)))
        for horizon in settings.horizons:
            estimate = model.forecast(idx, x, horizon)
            F, d = estimate.F, estimate.d
            if (not np.all(np.isfinite(F)) or not np.all(np.isfinite(d)) or np.any(d < 0)
                    or not np.allclose(F, F.T, atol=1e-12, rtol=0) or np.linalg.eigvalsh(F).min() < -1e-12):
                raise ValueError(f"invalid covariance on {day}")
            yield Forecast(stamp.isoformat().replace("+00:00", "Z"), horizon, names, factors, blocks,
                           x.copy(), F, d, asdict(settings), diagnostics.copy())
        previous, prior_day = (names, idx, x), day
