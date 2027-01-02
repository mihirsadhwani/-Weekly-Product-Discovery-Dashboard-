"""API.SH review collection, bounded by total scheduled request attempts."""
from collections import defaultdict, deque
from datetime import datetime, timezone
import requests
from urllib.parse import parse_qs, urlsplit

DAILY_CAP = 16
WEEKLY_CAP = 80

class Budget:
    def __init__(self, weekly=False):
        self.limit = WEEKLY_CAP if weekly else DAILY_CAP
        self.attempts = 0

    @property
    def remaining(self):
        return self.limit - self.attempts

    def get(self, endpoint, key, params):
        if self.remaining <= 0:
            raise RuntimeError("API.SH per-run request cap reached")
        self.attempts += 1  # even failed requests count conservatively
        return requests.get("https://api.api.sh/flipkart/v1/" + endpoint,
                            headers={"x-api-key": key}, params=params,
                            timeout=120, allow_redirects=False)

def pid(product):
    return parse_qs(urlsplit(product["flipkart_url"]).query).get("pid", [""])[0]

def extract_reviews(payload, product_id):
    if not isinstance(payload, dict) or payload.get("product_id") != product_id:
        raise ValueError("Unexpected review product")
    if type(payload.get("credits_used")) is not int or payload["credits_used"] != 1 or payload.get("cached") is not False:
        raise ValueError("Unexpected review cost or freshness")
    if not isinstance(payload.get("reviews"), list):
        raise ValueError("Invalid reviews response")
    texts = []
    for row in payload["reviews"]:
        if not isinstance(row, dict):
            continue
        body = row.get("text")
        if isinstance(body, str) and body.strip() and body.strip() not in texts:
            texts.append(body.strip()[:500])
    return texts[:10]

def collect_reviews(products, cache, key, budget, cache_lookup):
    # Preserve category coverage: round-robin among products requiring fresh reviews.
    groups = defaultdict(deque)
    for p in products:
        if (p.get("review_count") is not None and p["review_count"] < 2) or cache_lookup(p, cache):
            continue
        groups[p["category"]].append(p)
    # Prioritize products likely to have at least two actual reviews, within each category.
    for category, items in groups.items():
        groups[category] = deque(sorted(items, key=lambda p: p.get("review_count") or 0, reverse=True))
    errors = 0
    while budget.remaining and any(groups.values()):
        for items in groups.values():
            if not items or not budget.remaining:
                continue
            p = items.popleft()
            try:
                r = budget.get("reviews", key, {"id": pid(p), "page": 1, "sort": "recent", "fresh":"1", "raw":"0"})
                if r.status_code in (401, 402, 403, 429):
                    print("API.SH review access or quota unavailable; stopping review collection")
                    return
                if r.status_code != 200:
                    errors += 1
                    continue
                p["_reviews"] = extract_reviews(r.json(), pid(p))
            except (requests.RequestException, ValueError):
                errors += 1
    print(f"API.SH: {budget.attempts}/{budget.limit} request attempts, {errors} review errors")
