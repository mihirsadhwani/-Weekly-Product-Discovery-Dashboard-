"""Optional API.SH listing adapter. Never fall through to metered scraping."""
from datetime import datetime, timezone
from math import isfinite
from urllib.parse import parse_qs, urlsplit
import requests

# These exact category paths and the women’s keyword substitute were verified in the live playground.
CATEGORY_PATHS = {
    "tyy,4io": "mobiles", "clo": "clothing-and-accessories",
    "j9e": "home-and-kitchen", "g9b,ffi": "beauty-and-grooming",
    "6bo,b5g": "laptops", "ckf,czl": "televisions",
}
WEEKLY_MIN_PRICE = {"Mobiles": 1500, "Laptops": 8000, "TVs": 5000,
                    "Home_Kitchen": 300, "Beauty": 30, "Sports": 100,
                    "Men_Fashion": 100, "Women_Fashion": 100}
BAD_NAMES = {"add to compare", "add to cart", "buy now", "wishlist", "compare", "view details"}


def number(value, low=0, high=float('inf')):
    return (type(value) in (float, int) and isfinite(value) and low <= value <= high)


def normalize(item, category, weekly):
    if not isinstance(item, dict) or item.get("in_stock") is False or item.get("currency") != "INR":
        return None
    name, url, image = (item.get(k) for k in ("title", "url", "image"))
    if not all(isinstance(field, str) and field.strip() for field in (name, url, image)):
        return None
    try:
        link, photo = urlsplit(url), urlsplit(image)
        pid = parse_qs(link.query).get('pid', [''])[0]
        if (link.scheme != 'https' or link.netloc not in ('www.flipkart.com', 'flipkart.com')
                or '/p/' not in link.path or not pid or pid != item.get('id')
                or photo.scheme != 'https' or not photo.netloc.endswith('.flixcart.com')):
            return None
    except ValueError:
        return None
    price, mrp = item.get("price"), item.get("original_price")
    if not number(price, 1):
        return None
    discount = None
    if number(mrp, price + 1):
        actual = (mrp - price) * 100 / mrp
        badge = item.get("discount_percent")
        if badge is not None and (not number(badge, 0, 99) or abs(badge - actual) > 1):
            return None
        if weekly and actual < 5:
            return None
        discount = round(actual) if badge is None else badge
    elif weekly:
        return None
    else:
        mrp = None
    if name.strip().lower() in BAD_NAMES:
        return None
    if weekly:
        max_discount = 95 if category in ("Men_Fashion", "Women_Fashion") else 92 if category == "Beauty" else 85
        if price < WEEKLY_MIN_PRICE.get(category, 50) or discount > max_discount:
            return None
    rating, reviews = item.get('rating'), item.get('reviews_count')
    ratings = item.get('ratings_count')
    return dict(name=name.strip(), category=category, sub_category=category, price=price,
                original_price=mrp, discount_percent=discount,
                rating=rating if number(rating, 1, 5) else None,
                ratings_count=ratings if type(ratings) is int and ratings >= 0 else None,
                review_count=reviews if type(reviews) is int and reviews >= 0 else None,
                image_url=image, flipkart_url=url, _reviews=[], listing_source="api.sh",
                scraped_at=datetime.now(timezone.utc).isoformat())


def fetch_listings(key, categories, weekly, budget=None):
    results = {}
    for category, url in categories.items():
        query = parse_qs(urlsplit(url).query)
        expected_sid = None
        if weekly and category == "Women_Fashion":
            # The configured SID returns category not found; use the live-tested query instead.
            endpoint, params = "search", {"q": "women kurta saree dress ethnic wear"}
        elif "q" in query:
            endpoint, params = "search", {"q": query["q"][0]}
        else:
            expected_sid = query["sid"][0]
            category_url = (f"https://www.flipkart.com/{CATEGORY_PATHS[expected_sid]}/pr?sid={expected_sid}"
                            if expected_sid in CATEGORY_PATHS else url)
            endpoint, params = "category", {"url": category_url}
        params.update(sort="popularity" if weekly else "recency_desc", in_stock="true", fresh="1", raw="0")
        before = len(results)
        for page in (1, 2):
            if budget is not None:
                response = budget.get(endpoint, key, {**params, "page": page})
            else:
                response = requests.get(
                    "https://api.api.sh/flipkart/v1/" + endpoint,
                    params={**params, "page": page}, headers={"x-api-key": key},
                    timeout=120, allow_redirects=False,
                )
            if response.status_code != 200:
                raise RuntimeError(f"API.SH {category}: HTTP {response.status_code}")
            payload = response.json()
            if not isinstance(payload, dict) or not isinstance(payload.get("products"), list):
                raise RuntimeError("Invalid listing response")
            if payload.get("credits_used") != 1 or payload.get("cached") is not False:
                raise RuntimeError("Unexpected listing cost or cached response")
            if endpoint == "category" and payload.get("sid") != expected_sid:
                raise RuntimeError("Unexpected category")
            for item in payload["products"]:
                row = normalize(item, category, weekly)
                if row:
                    results.setdefault(item['id'], row)
                if not weekly and len(results) - before == 10:
                    break
            if len(results) - before >= 10 or payload.get("next_page") != 2:
                break
        print(f"{category}: {len(results)-before} unique products, {page} listing call(s)")
    return list(results.values())

