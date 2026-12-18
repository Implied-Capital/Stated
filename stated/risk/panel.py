"""Build conventional risk inputs from trading calendars, dated mappings, returns and features."""

from collections import defaultdict
from copy import deepcopy
from dataclasses import asdict, dataclass, replace

import numpy as np

from ..analytics.exposures import ExposureSpec, exposures
from ..analytics.market import closes, decisions, _returns
from .forecast import Session, walk_forward


@dataclass(frozen=True)
class Panel:
    factors: tuple[str, ...]
    blocks: tuple[str, ...]
    sessions: tuple[Session, ...]
    components: tuple[dict, ...] = ()

    def extend(self, component, **changes):
        """Keep the construction order, even when an optional input has no eligible readings."""
        return replace(self, components=(*self.components, component), **changes)

    def forecasts(self, *, config=None):
        for forecast in walk_forward(self.sessions, factors=self.factors, blocks=self.blocks, config=config):
            settings = dict(forecast.settings, components=deepcopy(list(self.components)))
            yield replace(forecast, settings=settings)


def _specs(store, names, specs):
    return {name: dict(asdict(spec), definition_id=store.read_feature(spec.feature).id)
            for name, spec in zip(names, specs, strict=True)}


def _style(column):
    """Standardize observed listings only. Neutral loadings on missing inputs carry a separate diagnostic."""
    observed = [item.value for item in column if item.value is not None]
    mean = np.mean(observed) if observed else 0
    scale = np.std(observed) if observed else 0
    return np.array([(item.value - mean) / scale if item.value is not None and scale else 0 for item in column])


def panel(store, *, calendar, membership, tradability, returns, convention,
          industries: dict[str, ExposureSpec], styles: dict[str, ExposureSpec]):
    """Create market, industry and style columns from dated inputs without inferring a universe."""
    if any(not isinstance(key, str) or not key.strip() for key in (*industries, *styles)):
        raise ValueError("give each industry and style a name")
    factors = ("market", *("industry:" + key for key in industries), *("style:" + key for key in styles))
    blocks = ("market",) + ("industry",) * len(industries) + ("style",) * len(styles)
    calendar_days = closes(store, calendar)
    if not calendar_days:
        raise ValueError("supply a nonempty calendar")
    selected = []
    exclusions = defaultdict(dict)
    positions = defaultdict(list)
    for row in decisions(store, calendar=calendar, membership=membership, tradability=tradability):
        if row.excluded:
            exclusions[row.date][row.security_id] = row.excluded
        else:
            positions[row.date].append(len(selected))
            selected.append(row)
    columns = [exposures(store, spec, selected) for spec in (*industries.values(), *styles.values())]
    outcomes = defaultdict(dict)
    for (day, security), (_, value, known) in _returns(store, calendar_days, returns, convention).items():
        outcomes[day][security] = value, known
    sessions = []
    for day, close in calendar_days.items():
        indices = positions[day]
        securities = tuple(selected[i].security_id for i in indices)
        loadings = [np.ones(len(indices))]
        missing, readings = {}, {}
        for name, block, values in zip(factors[1:], blocks[1:], columns, strict=True):
            items = [values[i] for i in indices]
            missing[name] = {item.decision.security_id: item.reason for item in items if item.reason}
            readings[name] = {item.decision.security_id: item.member_id or item.reading_id for item in items
                              if item.value is not None}
            if block == "style":
                loadings.append(_style(items))
            else:
                if any(item.value is not None and not 0 <= item.value <= 1 for item in items):
                    raise ValueError(f"industry exposure outside [0, 1] for {name} on {day}")
                loadings.append(np.array([item.value if item.value is not None else 0.0 for item in items]))
        x = np.column_stack(loadings)
        totals = x[:, 1:1 + len(industries)].sum(axis=1)
        if np.any(totals > 1.005):
            raise ValueError(f"overlapping industry shares on {day}")
        diagnostics = {"excluded": exclusions[day], "missing": missing, "readings": readings,
                       "unclassified": [s for s, total in zip(securities, totals) if total == 0],
                       "convention": convention, "issuers": [selected[i].issuer_id for i in indices]}
        sessions.append(Session(close.isoformat().replace("+00:00", "Z"), securities, x, outcomes[day], diagnostics))
    columns = _specs(store, factors[1:], (*industries.values(), *styles.values()))
    return Panel(factors, blocks, tuple(sessions), ({"kind": "dated_features", "columns": columns},))
