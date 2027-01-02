"""Keep scheduled listing requests bounded and snapshots complete."""
from collections import Counter
from urllib.parse import parse_qs, urlsplit

import requests


def product_id(row):
    url = row.get("flipkart_url") or ""
    return parse_qs(urlsplit(url).query).get("pid", [url])[0]


def validated_rows(rows, categories, minimum):
    """Prefer the latest observation. Never silently publish a missing category."""
    unique = {}
    for row in rows:
        pid = product_id(row)
        price = row.get('price')
        if (pid and row.get('name') and row.get('category') in categories
                and isinstance(price, (int, float)) and price > 0):
            unique[pid] = row
    counts = Counter(r["category"] for r in unique.values())
    short = {cat: counts[cat] for cat in categories if counts[cat] < minimum}
    if short:
        raise RuntimeError(f"Incomplete listing coverage {short}. Keeping the last published snapshot.")
    return list(unique.values())


def limited_listing(url, key):
    # 31 x 4 daily + 5 x 8 weekly = 164 scheduled requests. A single attempt
    # at <=5 credits per request budgets up to 820, excluding manual runs.
    try:
        response = requests.get(
            "https://api.scraperapi.com",
            params={"api_key": key, "url": url, "country_code": "in", "max_cost": 5},
            timeout=75, allow_redirects=False,
        )
    except requests.RequestException as exc:
        # Request exceptions may include the API key in their URL.
        raise RuntimeError(f"Listing request failed ({type(exc).__name__})") from None
    cost = response.headers.get("sa-credit-cost", "")
    print(f"Listing HTTP {response.status_code}, credits: {cost if cost.isdigit() else 'unknown'}")
    if response.status_code != 200:
        raise RuntimeError("Listing provider unavailable or over budget. Stopping without retries.")
    return response.text
