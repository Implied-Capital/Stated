"""Pending cash and stock consideration, from the dated acquisition disclosures."""

from datetime import datetime
import math

from .structure import _extend, _pairs, _relationships
from ..analytics.market import _before


def _fractions(member, buyer, session, prices):
    cash = member.get("cash_usd_per_share", member.get("cash_per_share"))
    shares = member.get("shares_per_share")
    if member.get("status") != "proposed" or member.get("announced", "9999") > session.close[:10]:
        return None, "not_proposed"
    if any(type(n) not in (int, float) or not math.isfinite(n) or n < 0 for n in (cash, shares)):
        return None, "incomplete_terms"
    if cash and member.get("currency") != "USD":
        return None, "unsupported_currency"
    if not cash and not shares:
        return None, "empty_terms"
    if not cash or not shares:
        return float(bool(shares)), None
    quote = prices.get((session.close[:10], buyer))
    if quote is None:
        return None, "missing_price"
    price, available = quote
    if not _before(available, datetime.fromisoformat(session.close)):
        return None, "late_price"
    if type(price) not in (float, int) or not math.isfinite(price) or price <= 0:
        raise ValueError("give positive USD prices")
    stock = price * shares
    if not math.isfinite(cash + stock):
        raise ValueError("nonfinite deal consideration")
    return stock / (cash + stock), None


def deals(store, panel, pairs, *, prices, identity="id"):
    """Separate common stock consideration from cash-leg uncertainty specific to the target."""
    lookup = _relationships(store, "proposed_acquisitions", identity)
    names = [f"deal:{leg}:{key}" for key in pairs for leg in ("stock", "cash")]
    if len(set(pairs.values())) != len(pairs) or any(p.subject == p.other for p in pairs.values()):
        raise ValueError("choose distinct directed pairs of different issuers")

    def build(session, info, x):
        info["deals"] = list(info.get("deals", ()))
        for column, pair in enumerate(pairs.values()):
            labels = names[2*column:2*column+2]
            match, reason = lookup(session, pair, "acquisition_target")
            if match:
                buyer, seller, member = match
                bidder, target = session.securities[buyer], session.securities[seller]
                fraction, reason = _fractions(member, bidder, session, prices)
            if reason:
                for i, issuer in enumerate(info["issuers"]):
                    if issuer in (pair.subject, pair.other):
                        for label in labels:
                            info["missing"][label][session.securities[i]] = reason
                continue
            if fraction:
                x[buyer, 2*column] = 1.0
                x[seller, 2*column] = fraction
            x[seller, 2*column+1] = 1 - fraction
            for label in labels:
                info["readings"][label].update({bidder: member["id"], target: member["id"]})
            info["deals"].append({"buyer": bidder, "seller": target, "stock_fraction": fraction,
                                  "member": member["id"], "announced": member["announced"],
                                  "buyer_price_usd": prices.get((session.close[:10], bidder)) if 0 < fraction < 1 else None,
                                  "quote": member["citations"][0].get("quote", "")})

    component = _pairs(store, "proposed_acquisitions", identity, pairs)
    return _extend(panel, names, "peers", build, component)
