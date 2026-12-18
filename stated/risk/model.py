"""The tuned model, driven by supplied closes. No implicit files or vendor feeds."""

from copy import copy, deepcopy
from dataclasses import asdict

import numpy as np

from ..features.imported import _stamp
from . import settings
from .forecast import Session, _settings, walk_forward
from .graded import GradedExposures
from .styles import StandardExposures

STYLES = ("size", "beta", "residual_vol", "momentum", "reversal", "liquidity",
          "dividend_yield", "value", "earnings_yield", "leverage", "profitability", "growth")


class MainModel:
    """One row per close. Each run gets fresh learning, schedule and option state."""

    def __init__(self, panel, closes, *, convention, mix=None, schedule=None, events=None,
                 options=None, deals=None, styles=STYLES, minimum=50, option_dates=True):
        self.panel = panel
        self.closes = tuple(closes)
        self.convention = convention
        self.styles = tuple(styles)
        if type(minimum) is not int or minimum < 1:
            raise ValueError("give a positive minimum return count")
        self.minimum = minimum
        self.option_dates = option_dates
        self.mix, self.schedule, self.events = mix, schedule, events
        self.options, self.deals = options, deals
        if mix is not None and (mix.panel is not panel or mix.closes not in (None, self.closes)):
            raise ValueError("use the same panel and closes for business mix")
        if (events is None) != (schedule is None) or (options is not None and schedule is None):
            raise ValueError("pair realized events with an as-of schedule, also required for options")
        if schedule is not None and hasattr(schedule, "base"):
            from .schedule import trading_days
            days = trading_days()[schedule.base:schedule.base + schedule.T].to_numpy(dtype="datetime64[D]")
            if schedule.S != panel.S or not np.array_equal(days, panel.dates):
                raise ValueError("align the schedule with the market panel")
        if events is not None and (events.shape != (panel.T, panel.S) or not np.isfinite(events).all()):
            raise ValueError("give a complete realized event matrix")
        if not convention or not self.closes or len(self.closes) != panel.T:
            raise ValueError("specify a return convention and one close per trading date")
        if (len(set(map(str, panel.sec_ids))) != panel.S or
                any(len(a) != panel.S for a in (panel.company, panel.tickers, panel.industry, panel.group, panel.sector))):
            raise ValueError("use unique security IDs and one classification per security")
        if (any(a.shape != (panel.T, panel.S) for a in (panel.ret, panel.cap, panel.member, *panel.chars.values()))
                or panel.member.dtype != bool or not panel.member.any(axis=1).all() or np.isinf(panel.ret).any()
                or not np.all(np.isfinite(panel.cap[panel.member]) & (panel.cap[panel.member] > 0))):
            raise ValueError("invalid market panel dimensions, membership, returns or capitalization")
        if not set(self.styles) <= panel.chars.keys() or len(set(self.styles)) != len(self.styles):
            raise ValueError("supply each requested style or select an explicit subset")
        if np.any(panel.dates[1:] <= panel.dates[:-1]):
            raise ValueError("trading dates must increase")
        for date, close in zip(panel.dates, self.closes):
            day, stamp = _stamp(close)
            if stamp is None or day != str(date.astype("datetime64[D]")):
                raise ValueError("each close must match its trading date in UTC")
        self.sessions = self._sessions()

    def _sessions(self):
        p = self.panel
        rows = []
        for t, close in enumerate(self.closes):
            idx = p.live(t)
            names = tuple(map(str, p.sec_ids[idx]))
            outcomes = {str(p.sec_ids[i]): (float(p.ret[t, i]), close)
                        for i in np.flatnonzero(np.isfinite(p.ret[t]))}
            info = {"convention": self.convention, "issuers": list(map(str, p.company[idx]))}
            rows.append(Session(close, names, np.empty((len(idx), 0)), outcomes, info))
        return tuple(rows)

    def forecasts(self, *, config=None):
        run = _Inputs(self)
        expo = run.exposures

        def sessions():
            for t, row in enumerate(self.sessions):
                idx, x = expo.at(t)
                info = row.diagnostics.copy()
                if run.mix is not None:
                    info["business_mix"] = run.mix.at(t)[idx].tolist()
                    readings = {}
                    for j, security in zip(idx, row.securities):
                        for key, record in run.mix.evidence.get(j, {}).items():
                            readings.setdefault(key, {})[security] = record
                    info["readings"] = readings
                yield Session(row.close, row.securities, x, row.returns, info)

        return walk_forward(sessions(), factors=expo.names, blocks=expo.blocks, inputs=run, config=config)

    def scorecard(self, *, config=None, name="main", **kwargs):
        """Use the original research scorecard with non-overlapping longer windows."""
        from .portfolios import Portfolios
        from .scorecard import run_model
        run = _Inputs(self)
        if self.minimum != 50:
            raise ValueError("the research scorecard requires the original 50-return minimum")
        config = config or settings.main()
        _settings(config)
        portfolios = Portfolios(self.panel, tilts=list(self.styles))
        return run_model(self.panel, run.exposures, config, portfolios, name,
                         events=self.events, schedule=run.schedule, option_layer=run.options, deal_layer=run.deals,
                         option_cut=run.options.has_reading if run.options else None, deal_cut=run.deal_cut,
                         peer_close=run.closeness if run.mix else None, **kwargs)


class _Inputs:
    def __init__(self, source):
        p = self.panel = source.panel
        self.indices = {str(name): i for i, name in enumerate(p.sec_ids)}
        self.minimum = source.minimum
        self.schedule, self.events = deepcopy(source.schedule), source.events
        self.mix = copy(source.mix)
        if self.mix is not None:
            self.mix._reset()
        styles = list(source.styles)
        self.exposures = StandardExposures(p, styles=styles, tails=styles, knot=settings.TAILS_V1["knot"])
        self.settings = {"styles": styles, "tail_knot": settings.TAILS_V1["knot"], "minimum": self.minimum,
                         "scheduled": self.schedule is not None, "attribution": "other_issuers"}
        if self.mix is not None:
            self.exposures = GradedExposures(self.exposures, self.mix, **settings.MEMBERSHIP_V1)
            self.settings["business"] = dict(settings.MEMBERSHIP_V1, **settings.CLOSENESS_V1,
                                             blend=self.mix.blend, lines=list(self.mix.keys))
        self.options = self.deals = self.deal_cut = None
        if source.options is not None:
            from .options import OptionConfig, OptionLayer
            cfg = OptionConfig(**settings.OPTIONS_V3, dates=source.option_dates)
            self.options = OptionLayer(source.options, p.T, p.S, 2, cfg)
            self.options.schedule = self.schedule
            self.settings["options"] = asdict(cfg)
        if source.deals is not None:
            from .acquisitions import DealLayer, pending
            self.deals = DealLayer(p, source.deals, **settings.DEALS_V1)
            self.deal_cut = pending(p, source.deals)
            self.settings["deals"] = settings.DEALS_V1.copy()

    def initialize(self, model):
        model.set_issuers(np.unique(self.panel.company, return_inverse=True)[1])
        model.set_peer_parents(self.exposures.peer_parents)

    def event(self, t, idx):
        return None if self.events is None else self.events[t, idx] != 0

    def closeness(self, t):
        return self.mix.closeness(t, **settings.CLOSENESS_V1)

    def prepare(self, t, model, idx, x):
        if self.mix is not None:
            model.set_peer_closeness(self.closeness(t))
        if self.deals is not None:
            self.deals.apply(t, model)
        if self.options is not None:
            cap = self.panel.cap[t, idx].astype(float)
            top = np.argsort(-cap, kind="stable")[:500]
            self.benchmark = np.zeros(len(idx))
            self.benchmark[top] = cap[top] / cap[top].sum()
            self.options.apply(t, model, idx, x, self.benchmark)

    def remember(self, idx, estimate):
        if self.options is not None:
            self.options.remember_day(idx, estimate.stock_var(), float(estimate.portfolio_var(self.benchmark)[0]))

    def expected(self, t, idx, horizon, config):
        if self.schedule is None or not config.use_events:
            return {}
        def count(days):
            if days <= 0:
                return np.zeros(len(idx))
            values = self.schedule.expected(t, idx, days)
            if not np.isfinite(values).all() or (values < 0).any() or values.shape != (len(idx),):
                raise ValueError("invalid expected event counts")
            return values
        result = {"n_events": count(horizon)}
        if horizon > 1 and config.ev_after:
            result["n_after"] = np.stack([count(horizon - k) for k in range(1, config.ev_after + 1)])
        return result
