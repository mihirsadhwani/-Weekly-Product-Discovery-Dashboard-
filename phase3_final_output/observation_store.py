"""Preserve genuine observations across weeks, even after a product leaves the top 80."""
from datetime import date, timedelta
import json

def valid(row):
    try:
        return (row.get("data_provenance") == "observed_listing_v1"
                and not row.get("from_backup")
                and type(row.get("price")) in (int, float) and row["price"] > 0
                and date.fromisoformat(row["scraped_at"][:10]) <= date.today())
    except (KeyError, TypeError, ValueError):
        return False

def load_observations(out_dir, identity):
    latest = {}
    for name in ("price_observations.json", "deals_backup.json", "products.json"):
        try:
            rows = json.loads((out_dir / name).read_text(encoding="utf-8")).get("products", [])
        except (OSError, ValueError):
            continue
        for row in rows:
            if not valid(row):
                continue
            key = identity(row)
            if key and row["scraped_at"] >= latest.get(key, {}).get("scraped_at", ""):
                latest[key] = row
    return latest

def save_observations(out_dir, prior, products, identity):
    merged = dict(prior)
    for row in products:
        key = identity(row)
        if key and valid(row) and row["scraped_at"] >= merged.get(key, {}).get("scraped_at", ""):
            merged[key] = row
    cutoff = (date.today() - timedelta(days=84)).isoformat()
    rows = [{k: row.get(k) for k in ("flipkart_url", "price", "scraped_at", "data_provenance", "price_history")}
            for row in merged.values() if valid(row) and row["scraped_at"][:10] >= cutoff]
    target = out_dir / "price_observations.json"
    tmp = target.with_suffix(".tmp")
    tmp.write_text(json.dumps({"products": rows}, ensure_ascii=False), encoding="utf-8")
    tmp.replace(target)
