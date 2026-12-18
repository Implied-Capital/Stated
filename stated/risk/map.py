"""Export a small local website map from saved forecasts and supplied display metadata."""

import json
from pathlib import Path
from tempfile import TemporaryDirectory

import numpy as np

from ..utils.dates import _day
from .forecast import specific


def _positions(correlation):
    # Classical scaling of standardized returns. Choose a deterministic sign for each axis.
    centered = correlation - correlation.mean(axis=0)
    centered -= centered.mean(axis=1, keepdims=True)
    values, vectors = np.linalg.eigh(centered)
    coords = vectors[:, -2:] * np.sqrt(np.maximum(values[-2:], 0))
    for column in coords.T:
        if column[np.argmax(np.abs(column))] < 0:
            column *= -1
    return coords / max(np.abs(coords).max(), 1e-12)


def _links(parts, mix, keep):
    # Rank the rounded numbers that the browser actually displays, for each endpoint.
    ranks = [[] for _ in mix]
    for i, j in zip(*np.triu_indices(len(mix), k=1)):
        weights = [round(float(block[i, j]) * 100) for block in parts]
        strength = sum(weights)
        if strength <= 0:
            continue
        overlap = np.minimum(mix[i], mix[j])
        edge = (int(i), int(j), *weights, round(float(overlap.sum()) * 100), int((overlap > 0).sum()))
        for name in (i, j):
            ranks[name].append((-strength, edge))
    return sorted({edge for row in ranks for _, edge in sorted(row)[:keep]})


def snapshot(forecast, companies, *, keep=8, mix_factors=()):
    """One-day candidate forecast in, a single date in the website's packed format out."""
    if type(keep) is not int or keep < 1 or forecast["trading_days"] != 1:
        raise ValueError("supply a one-session forecast and positive link count")
    day = _day(forecast["cutoff"][:10], "forecast date")
    securities = forecast["securities"]
    if len(securities) < 2 or len(set(securities)) != len(securities):
        raise ValueError("supply at least two distinct securities")
    indices = {security: i for i, security in enumerate(companies)}
    X = np.array(forecast["exposures"], dtype=float)
    F = np.array(forecast["factor_covariance"], dtype=float)
    d = np.array(forecast["specific_variance"], dtype=float)
    residual = specific(d, forecast.get("peer_blocks", ()))
    covariance = X @ F @ X.T + residual
    variance = covariance.diagonal()
    if not np.isfinite(covariance).all() or np.any(variance <= 0) or np.any(d < 0):
        raise ValueError("expected finite covariance and positive variances")
    scale = np.sqrt(np.outer(variance, variance))
    coords = _positions(covariance / scale)
    nodes = []
    for i, name in enumerate(securities):
        company = companies[name]
        cap = company["cap"]
        if not np.isfinite(cap) or cap < 0 or _day(company["as_of"], "company date") > day:
            raise ValueError(f"invalid capitalization or future company facts for {name}")
        nodes.append([indices[name], *[round(float(v) * 1000) for v in coords[i]], round(cap, 1),
                      round(float(np.sqrt(252 * variance[i])) * 1000), round(float(d[i] / variance[i]) * 100)])

    columns = {name: [] for name in ("industry", "style", "mix", "deal", "unnamed")}
    for i, (factor, block) in enumerate(zip(forecast["factors"], forecast["blocks"], strict=True)):
        if block == "tail":
            block = "style"
        if factor in mix_factors and block == "industry":
            columns["mix"].append(i)
        elif block in ("industry", "style", "unnamed"):
            columns[block].append(i)
        elif block == "peers":
            columns["deal" if factor.startswith("deal:") else "unnamed"].append(i)
        elif block != "market":
            raise ValueError(f"unexpected block {block}")
    if len(columns["mix"]) != len(mix_factors):
        raise ValueError("name each revenue factor once and use industry columns")
    # Risk loadings may be rescaled by the estimator. Overlap uses the reported shares.
    raw = forecast["diagnostics"].get("industry_inputs", {})
    mix = np.column_stack([raw.get(forecast["factors"][i], X[:, i]) for i in columns["mix"]]) if mix_factors else X[:, :0]
    if not mix_factors and "business_mix" in forecast["diagnostics"]:
        mix = np.asarray(forecast["diagnostics"]["business_mix"])
    if (mix < 0).any() or (mix.sum(axis=1) > 1.005).any():
        raise ValueError("invalid revenue allocation")
    parts = [np.maximum(0, X[:, idx] @ F[np.ix_(idx, idx)] @ X[:, idx].T / scale)
             for idx in columns.values()]
    parts[-1] += np.maximum(0, (residual - np.diag(d)) / scale)
    links = _links(parts, mix, keep)
    deals = []
    for i, j, _, _, _, deal, *_ in links:
        if deal:
            for item in forecast["diagnostics"].get("deals", []):
                if {item["buyer"], item["seller"]} == {securities[i], securities[j]}:
                    deals.append([i, j, companies[item["buyer"]]["name"], companies[item["seller"]]["name"],
                                  item["quote"]])
    return {"date": day, "nodes": nodes, "links": links, "deals": deals}


def generate(report, metadata, output, *, keep=8):
    """Use an explicit list of dates and a fresh destination. Never replace historical snapshots."""
    output = Path(output)
    if output.exists() or output.is_symlink():
        raise FileExistsError(output)
    companies = metadata["companies"]
    dates = [_day(day, "map date") for day in metadata["dates"]]
    if not dates or sorted(set(dates)) != dates:
        raise ValueError("give distinct increasing map dates")
    index, shards = [], [{} for _ in range(16)]
    for i, company in enumerate(companies.values()):
        index.append([company[key] for key in ("ticker", "name", "sector", "industry")])
        reports = company.get("reports", [])
        if reports:
            stamps = [_day(date, "first eligible date") for date, _ in reports]
            if stamps != sorted(set(stamps)) or stamps[-1] > dates[-1]:
                raise ValueError("supply ordered report dates through the last map")
            shards[i % 16][str(i)] = reports

    with TemporaryDirectory(dir=output.parent) as tmp:
        folder = Path(tmp)

        def write(name, data):
            (folder / name).write_text(json.dumps(data, separators=(",", ":"), allow_nan=False), encoding="utf-8")

        for date in dates:
            record = json.loads((Path(report) / f"{date}-1.json").read_bytes())
            result = snapshot(record["candidate"], companies, keep=keep, mix_factors=metadata["mix_factors"])
            if result["date"] != date:
                raise ValueError("mismatched forecast date")
            write(date + ".json", result)
        for i, shard in enumerate(shards):
            write(f"mix-{i:02d}.json", shard)
        write("index.json", {"dates": dates, "companies": index})
        folder.rename(output)
