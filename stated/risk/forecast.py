"""Factor forecasts for an explicit sequence of trading closes."""

from dataclasses import asdict, dataclass
import math

import numpy as np

from .engine import Config, FactorModel, Peers, Sigma
from .settings import main
from ..features.imported import _stamp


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

    peer_blocks: tuple = ()

    def sigma(self):
        return Sigma(np.arange(len(self.securities)), self.exposures, self.factor_covariance,
                     self.specific_variance, self.horizon, Peers(list(self.peer_blocks)) if self.peer_blocks else None)

    def covariance(self):
        return self.exposures @ self.factor_covariance @ self.exposures.T + specific(
            self.specific_variance, self.peer_blocks)

    def export(self):
        """Reconstruct X F X' + D in security order, including correlated specific returns."""
        return {"model": "stated-factor-v2", "cutoff": self.close, "trading_days": self.horizon,
                "units": "squared fractional returns", "securities": list(self.securities),
                "factors": list(self.factors), "blocks": list(self.blocks), "exposures": self.exposures.tolist(),
                "factor_covariance": self.factor_covariance.tolist(), "specific_variance": self.specific_variance.tolist(),
                "peer_blocks": [[idx.tolist(), corr.tolist()] for idx, corr in self.peer_blocks],
                "settings": self.settings, "diagnostics": self.diagnostics}


def specific(variance, peer_blocks):
    result = np.diag(variance)
    for rows, correlation in peer_blocks:
        sd = np.sqrt(variance[rows])
        result[np.ix_(rows, rows)] = np.outer(sd, sd) * correlation
    return result


def _settings(config):
    defaults = asdict(Config())
    for name in ("new_level_edges", "ev_after_cuts", "move_cuts", "move_bands"):
        cuts = getattr(config, name)
        if (not isinstance(cuts, tuple) or any(not math.isfinite(x) or x <= 0 for x in cuts)
                or any(a >= b for a, b in zip(cuts, cuts[1:]))):
            raise ValueError(f"give increasing positive {name}")
    for name, value in asdict(config).items():
        if type(defaults[name]) is int and (type(value) is not int or value < 0):
            raise ValueError(f"expected a nonnegative integer {name}")
        if isinstance(defaults[name], (tuple, bool, str)):
            continue
        if type(value) not in (int, float) or not math.isfinite(value):
            raise ValueError(f"expected a finite {name}")
        if name == "corr_shrink":
            if not 0 <= value <= 1:
                raise ValueError("corr_shrink must be between zero and one")
        elif defaults[name] > 0 and value <= 0 and name not in {"peer_shrink", "peer_shrink_far", "peer_keep_floor"}:
            raise ValueError(f"expected a positive {name}")
    if config.unexp_past and (config.unexp_half_life <= 0 or not config.unexp_window):
        raise ValueError("the longer residual history needs a window and positive half-life")
    if config.var_update not in ("em", "score") or config.spec_update not in ("em", "out") or config.horizons != (1, 21):
        raise ValueError("use a supported update and horizons (1, 21)")
    if config.factor_warmup_days < 1 or config.new_stock_shrink_days < 1 or config.eig_floor > 1:
        raise ValueError("invalid warmup or eigenvalue floor")


def walk_forward(sessions, *, factors, blocks, config=None, inputs=None):
    """Yield both horizons at every close. Learn from the previous close's exposures only."""
    settings = main() if config is None else config
    _settings(settings)
    factors, blocks = tuple(factors), tuple(blocks)
    if (not factors or len(set(factors)) != len(factors) or len(blocks) != len(factors)
            or any(not isinstance(name, str) or not name for name in factors + blocks)):
        raise ValueError("give distinct factor names and a block for each")
    if inputs is None:
        sessions = list(sessions)
        mapping = dict.fromkeys(name for session in sessions for name in session.securities)
        indices = {name: index for index, name in enumerate(mapping)}
    else:
        indices = inputs.indices
    model = FactorModel(list(factors), list(blocks), len(indices), settings)
    if inputs is not None:
        inputs.initialize(model)
    previous, prior_day = None, None
    for t, session in enumerate(sessions):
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
            if inputs is not None and used < inputs.minimum:
                used = 0
            if used:
                subset = prior_indices[valid]
                event = inputs.event(t, subset) if inputs is not None and settings.use_events else None
                model.learn(subset, prior_x[valid], np.array(returns), event)
        idx = np.array([indices[name] for name in names], dtype=int)
        diagnostics = dict(session.diagnostics, updates=model.days, returns_used=used, missing_or_late=omitted,
                           without_history=int(np.sum(model.s_obs[idx] == 0)))
        if inputs is None:
            diagnostics["industry_inputs"] = {name: x[:, i].tolist() for i, name in enumerate(factors)
                                              if blocks[i] == "industry"}
        else:
            inputs.prepare(t, model, idx, x)
        for horizon in settings.horizons:
            expected = inputs.expected(t, idx, horizon, settings) if inputs is not None else {}
            estimate = model.forecast(idx, x, horizon, **expected)
            if inputs is not None and horizon == 1:
                inputs.remember(idx, estimate)
            F, d = estimate.F, estimate.d
            if (not np.all(np.isfinite(F)) or not np.all(np.isfinite(d)) or np.any(d < 0)
                    or not np.allclose(F, F.T, atol=1e-12, rtol=0) or np.linalg.eigvalsh(F).min() < -1e-12):
                raise ValueError(f"invalid covariance on {day}")
            n = len(model.unexplained(idx)[1])
            extra = len(F) - len(factors) - n
            labels = tuple(f"unnamed:{i+1}" for i in range(n)) + tuple(f"shared:{i+1}" for i in range(extra))
            groups = ("unnamed",) * n + ("peers",) * extra
            peers = () if estimate.R is None else tuple(estimate.R.blocks)
            for rows, corr in peers:
                if (not np.isfinite(corr).all() or not np.allclose(corr, corr.T, atol=1e-12, rtol=0)
                        or not np.allclose(corr.diagonal(), 1)):
                    raise ValueError(f"invalid peer correlations on {day}")
            options = asdict(settings)
            if inputs is not None:
                options.update(inputs.settings)
            yield Forecast(stamp.isoformat().replace("+00:00", "Z"), horizon, names, factors + labels,
                           blocks + groups, estimate.X.copy(), F, d, options, diagnostics.copy(), peers)
        previous, prior_day = (names, idx, x), day
