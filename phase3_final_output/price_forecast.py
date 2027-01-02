"""Experimental one-week momentum signal based on actual SKU observations."""
from datetime import date
from math import isfinite
from statistics import median

def forecast_price_drop(product):
    if product.get("data_provenance") != "observed_listing_v1" or product.get("from_backup"):
        return None
    try:
        as_of = date.fromisoformat(product["scraped_at"][:10])
        current = product["price"]
        if type(current) not in (int, float) or not isfinite(current) or current <= 0:
            return None
        by_week = {}
        for item in product.get("price_history") or []:
            when = date.fromisoformat(item["week"])
            price = item["price"]
            if when > as_of or type(price) not in (int, float) or not isfinite(price) or price <= 0:
                return None
            week = when.isocalendar()[:2]
            if week not in by_week or when > by_week[week][0]:
                by_week[week] = (when, price)
        observations = sorted(by_week.values())
        if len(observations) < 3 or observations[-1] != (as_of, current):
            return None
        recent = observations[-3:]
        changes = []
        for (d1, p1), (d2, p2) in zip(recent, recent[1:]):
            interval = (d2 - d1).days
            if not 5 <= interval <= 10:
                return None
            changes.append(((p2 / p1) ** (7 / interval) - 1) * 100)
        trend = median(changes)
        likely = all(change <= -2 for change in changes) and -25 <= trend <= -2
        return {"likely": likely, "confidence": "low",
                "estimated_drop_pct": f"{abs(trend):.1f}%" if likely else "Not indicated",
                "timeframe": "Next 7 days", "method": "observed_momentum_v1",
                "observation_count": len(recent), "as_of": as_of.isoformat(), "calibrated": False}
    except (KeyError, TypeError, ValueError, OverflowError, ZeroDivisionError):
        return None
