"""Scheduled results and pooled excess risk relative to a saved conventional model."""

from bisect import bisect_right
from dataclasses import dataclass, replace
from datetime import datetime
import json

import numpy as np

from ..utils.dates import _day
from ..features import _available, _values
from ..analytics.market import _before
from ..features.imported import _entities, _stamp
from .panel import Panel


def schedules(store, panel, feature, *, calendar, identity="id"):
    """Resolve the next affected trading session known at each close, including revisions."""
    dates = [_day(day, "calendar") for day in calendar]
    if not dates or sorted(set(dates)) != dates or identity.lower() in ("ticker", "tickers"):
        raise ValueError("use an ordered trading calendar and a stable issuer ID")
    definition = store.read_feature(feature)
    if definition.type != "date":
        raise ValueError("use a date feature for the next affected trading session")
    index = _entities(store, [identity])
    history = {}
    for subject, _, record, day, encoded in _values(store, definition.id):
        history.setdefault(subject, []).append((day, record, json.loads(encoded)["value"]))
    known = {}
    sessions = []
    previous = None
    for session in panel.sessions:
        close = datetime.fromisoformat(session.close)
        day = session.close[:10]
        cursor = bisect_right(dates, day)
        if (not cursor or dates[cursor - 1] != day or previous is not None and cursor != previous + 1
                or store.as_of and day > store.as_of):
            raise ValueError("match consecutive trading dates within the cutoff")
        previous = cursor
        events, gaps = {}, {}
        for name, issuer in zip(session.securities, session.diagnostics["issuers"], strict=True):
            subjects = [key for key, start in index.get((issuer,), ()) if start <= day]
            if len(subjects) != 1:
                gaps[name] = "unmatched_or_ambiguous_issuer"
                continue
            for date, record, target in reversed(history.get(subjects[0], ())):
                if date > day:
                    continue
                if record not in known:
                    known[record] = _available(store, store._record_key(record), date)
                if not known[record]:
                    gaps[name] = "unknown_availability"
                    break
                if not _before(known[record], close):
                    continue
                if not target or target <= day:
                    gaps[name] = "unknown_or_elapsed"
                elif target not in dates:
                    gaps[name] = "outside_calendar"
                else:
                    events[name] = {"session": target, "ahead": dates.index(target) - cursor + 1,
                                    "reading": record, "available": known[record]}
                break
            else:
                gaps[name] = "no_eligible_reading"
        info = dict(session.diagnostics, events=events, schedule_gaps=gaps, calendar_remaining=len(dates) - cursor)
        sessions.append(replace(session, diagnostics=info))
    component = {"kind": "schedule", "definition_id": definition.id, "identity": identity}
    return panel.extend(component, sessions=tuple(sessions))


@dataclass(frozen=True)
class Results:
    panel: Panel
    peers: dict
    prior_count: int = 10

    @property
    def sessions(self):
        return self.panel.sessions

    def forecasts(self, *, config=None):
        """Estimate only from previous next-session forecasts and outcomes known at the next close."""
        if type(self.prior_count) is not int or self.prior_count < 1:
            raise ValueError("use a positive prior count")
        if any(source in targets or len(set(targets)) != len(targets) for source, targets in self.peers.items()):
            raise ValueError("use distinct peers other than the reporting issuer")
        count = links = 0
        excess = cross = denominator = 0.0
        prior = None
        base = iter(self.panel.forecasts(config=config))
        for session in self.sessions:
            if prior:
                returns = {name: value for name, (value, known) in session.returns.items()
                           if value is not None and _stamp(known)[1] == _stamp(session.close)[1]}
                for name, item in prior.diagnostics["events"].items():
                    if item["ahead"] != 1 or name not in returns:
                        continue
                    idx = prior.securities.index(name)
                    beta = prior.exposures[idx] @ prior.factor_covariance
                    var = beta @ prior.exposures[idx] + prior.specific_variance[idx]
                    count += 1
                    excess += returns[name] ** 2 - var
                    for target in self.peers.get(name, ()):
                        if target in prior.securities and target in returns:
                            j = prior.securities.index(target)
                            cov = beta @ prior.exposures[j]
                            if prior.peer_blocks:
                                cov = prior.covariance()[idx, j]
                            cross += returns[name] * returns[target] - cov
                            denominator += returns[name] ** 2
                            links += 1
            variance = float(max(0, excess / (self.prior_count + count)))
            spill = float(np.clip(cross / denominator, -1, 1) * links / (links + self.prior_count)) if denominator else 0.
            if not np.isfinite([variance, spill, excess, cross, denominator]).all():
                raise ValueError("nonfinite event estimate")
            for _ in (1, 21):
                current = next(base)
                if current.horizon == 1:
                    prior = current
                yield self._apply(current, variance, spill, count, links)

    def _apply(self, forecast, variance, spill, count, links):
        events = forecast.diagnostics["events"]
        active = [name for name, item in events.items() if item["ahead"] <= forecast.horizon]
        info = dict(forecast.diagnostics, event_observations=count, event_variance=variance,
                    spillover=spill, peer_observations=links, active_events=active)
        settings = dict(forecast.settings, event_prior=self.prior_count, event_peers={k: list(v) for k, v in self.peers.items()})
        if not active:
            return replace(forecast, diagnostics=info, settings=settings)
        names = tuple("results:" + name for name in active)
        if set(names).intersection(forecast.factors):
            raise ValueError("reserved results factor name")
        readings = dict(info.get("readings", {}))
        x = np.zeros((len(forecast.securities), len(active)))
        for j, name in enumerate(active):
            x[forecast.securities.index(name), j] = 1
            readings[names[j]] = {name: events[name]["reading"]}
            for target in self.peers.get(name, ()):
                if target in forecast.securities:
                    x[forecast.securities.index(target), j] = spill
                    readings[names[j]][target] = events[name]["reading"]
        F = np.pad(forecast.factor_covariance, ((0, len(active)), (0, len(active))))
        F[-len(active):, -len(active):] = variance * np.eye(len(active))
        return replace(forecast, factors=forecast.factors + names, blocks=forecast.blocks + ("peers",) * len(active),
                       exposures=np.column_stack((forecast.exposures, x)), factor_covariance=F,
                       diagnostics=dict(info, readings=readings), settings=settings)
