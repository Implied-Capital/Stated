"""Exercise the full model with invented market data, filings, option quotes and deal terms."""

import numpy as np
import pandas as pd

from stated.risk.business import BusinessMix
from stated.risk.model import MainModel, STYLES
from stated.risk.schedule import Schedule, trading_days
from stated.risk.scorecard import summarize
from stated.risk.universe import Panel


def simulation(days=145, n=62):
    rng = np.random.default_rng(725)
    start = 1220
    dates = trading_days()[start:start + days].to_numpy(dtype="datetime64[D]")
    ids = np.array([f"S{i}" for i in range(n)])
    company = np.arange(n)
    company[1] = 0  # Two share classes of one issuer.
    group = np.arange(n) % 5
    member = np.ones((days, n), bool)
    member[:30, -2:] = False
    ret = rng.normal(0, .016, (days, n)) + rng.normal(0, .008, (days, 1))
    ret[:, 1] = ret[:, 0] + rng.normal(0, .002, days)
    ret[:, :10] += rng.normal(0, .03, (days, 1))
    ret[21, 3] = .20
    panel = Panel(dates, ids, ids, company, ret, member, rng.lognormal(10, 1, ret.shape),
                  group.astype(str), group.astype(str), (group % 2).astype(str),
                  {name: rng.normal(size=ret.shape) for name in STYLES})
    mix = BusinessMix(panel, ["A", "B", "C"], [
        (t, i, rng.dirichlet(np.ones(3))) for t in [0, 90] if t < days for i in range(n - 4)
    ])

    # Release history includes rows before the simulated market starts.
    releases = pd.DataFrame([dict(unit=i, row=r, late=False) for i in range(n)
                             for r in range(30 + company[i] % 63, start + days, 63)])
    notices = pd.DataFrame([dict(unit=a.unit, known=a.row - 10, when="before", row_open=a.row,
                                 row_close=a.row + 1, standing=False, table=False, kind="release",
                                 accession="example") for a in releases.itertuples() if a.unit % 3 == 0])
    schedule = Schedule(dates, ids, releases=releases, notices={"all": notices})
    events = np.zeros(ret.shape, bool)
    live = releases[releases.row >= start]
    events[live.row - start, live.unit] = True

    prices = np.full(ret.shape, 40.)
    prices[:, 3] = 50.
    deals = pd.DataFrame([dict(col=3, acq_col=5, start=15, end=45, cash=40., ratio=.4,
                               stock_value=0., choice=False, p_pre=43., base=14)])
    deals.attrs["close"] = prices
    # Column n denotes the index. Realized variance and event counts mature at expiry.
    options = pd.DataFrame([
        dict(tau=t, u_row=t + 5, col=i, n_days=6, nu_fair=.002, rv=.0018, rv_first=.0002,
             events_after=int(events[t + 1:t + 6, i].any()) if i < n else 0,
             event_today=int(events[t, i]) if i < n else 0, atm_total_var=.0021)
        for t in range(6, days - 5, 3) for i in [0, 4, 6, n]
    ])
    closes = [str(d) + "T21:00:00Z" for d in dates]
    return MainModel(panel, closes, convention="simulation", mix=mix, schedule=schedule,
                     events=events, options=options, deals=deals)


if __name__ == "__main__":
    model = simulation()
    forecasts = list(model.forecasts())
    for forecast in forecasts[-2:]:
        print(forecast.close, forecast.horizon, "days", forecast.covariance()[:2, :2])
    scores = summarize(model.scorecard(score_from=60))
    print("One-day stock results", scores["single@1"])
