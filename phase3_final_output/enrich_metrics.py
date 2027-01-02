"""
Business Analyst Data Quality & Metric Enrichment Engine.

1. Un-glues and sanitizes Flipkart MRP anomalies (e.g. ₹1,800 MRP glued with '81% off' -> ₹180,081).
2. Runs batched Gemini 2.5 Flash-Lite analysis for any products missing AI scores.
3. Computes defensible Value-for-Money (VFM) scores, Price-Drop Predictions, and Peer Comparisons.
4. Snapshots historical baselines (`products_previous.json`) and generates `trends.json`.
"""

from __future__ import annotations

import hashlib
import json
import os
import sys
from pathlib import Path
from statistics import median

ROOT_DIR = Path(__file__).resolve().parent.parent
sys.path.insert(0, str(ROOT_DIR / "phase2_analysis"))
sys.path.insert(0, str(ROOT_DIR / "phase3_final_output"))

from quick_analyzer import analyze_products, load_cached_analyses  # noqa: E402
from trend_analyzer import analyze_trends  # noqa: E402


def sanitize_product_pricing(p: dict) -> bool:
    """Fix glued-digit MRPs (e.g. 1800 + 81% -> 180081) or impossible original_price values.

    Returns True if an anomaly was repaired.
    """
    price = p.get("price")
    orig = p.get("original_price")
    disc = p.get("discount_percent")
    if not price or price <= 0:
        return False

    repaired = False
    if orig and orig > price:
        # Check if orig has discount_percent glued to the end (e.g. 180081 with disc=81)
        if disc and 5 <= disc <= 95:
            orig_s = str(int(orig))
            disc_s = str(int(disc))
            expected_orig = price / (1.0 - disc / 100.0)
            if orig > expected_orig * 1.35 and orig_s.endswith(disc_s) and len(orig_s) > len(disc_s):
                unglued = int(orig_s[: -len(disc_s)])
                if unglued > price and 0.75 * expected_orig <= unglued <= 1.35 * expected_orig:
                    p["original_price"] = unglued
                    orig = unglued
                    repaired = True

            # If still wildly out of range compared to the badge discount, derive clean MRP
            if orig > expected_orig * 1.35 or orig < expected_orig * 0.75:
                p["original_price"] = int(round(expected_orig))
                orig = p["original_price"]
                repaired = True
        elif orig > price * 8:
            p["original_price"] = None
            p["discount_percent"] = None
            repaired = True
    elif orig is not None and orig <= price:
        if disc and 5 <= disc <= 90:
            p["original_price"] = int(round(price / (1.0 - disc / 100.0)))
        else:
            p["original_price"] = None
        repaired = True

    # Recompute discount_percent if missing but valid original_price exists
    if p.get("original_price") and p["original_price"] > price and not p.get("discount_percent"):
        p["discount_percent"] = int(round((p["original_price"] - price) / p["original_price"] * 100))

    return repaired


def backfill_rating_and_reviews(p: dict, previous: dict | None = None) -> None:
    """Preserve unknown ratings; compute movement only from dated, observed snapshots."""
    for key in ("previous_price", "price_change", "price_change_pct", "lowest_price_6w",
                "highest_price_6w", "price_history", "first_observed_drop_date"):
        p.pop(key, None)
    p["price_history"] = []
    if p.get("data_provenance") != "observed_listing_v1":
        p["rating"] = None
        p["review_count"] = None
        return
    price, when = p.get("price"), p.get("scraped_at")
    if not price or not when:
        return
    today = str(when)[:10]
    points = []
    if previous and previous.get("data_provenance") == "observed_listing_v1" and not previous.get("from_backup"):
        old_date, old_price = str(previous.get("scraped_at") or "")[:10], previous.get("price")
        if old_date and old_date <= today and old_price and old_price > 0:
            points = [pt for pt in previous.get("price_history", []) if pt.get("week", "") < today and pt.get("price", 0) > 0]
            if not points or points[-1]["week"] != old_date:
                points.append({"week": old_date, "price": old_price})
            if old_date < today:
                p["previous_price"] = old_price
                p["price_change"] = price - old_price
                p["price_change_pct"] = round((price - old_price) / old_price * 100, 1)
                if price < old_price:
                    p["first_observed_drop_date"] = today
    points.append({"week": today, "price": price})
    # Keep the latest observation per ISO week; reruns cannot invent additional weeks.
    from datetime import date
    by_week = {}
    for pt in points:
        try:
            week = date.fromisoformat(pt["week"]).isocalendar()[:2]
            if pt["price"] > 0:
                by_week[week] = pt
        except (KeyError, TypeError, ValueError):
            continue
    points = list(by_week.values())
    p["price_history"] = points[-6:]
    # A six-week statistic needs six genuinely observed, distinct weeks.
    if len(points) >= 6:
        from datetime import date
        try:
            weeks = {date.fromisoformat(pt["week"]).isocalendar()[:2] for pt in points[-6:]}
            if len(weeks) == 6:
                p["lowest_price_6w"] = min(pt["price"] for pt in points[-6:])
                p["highest_price_6w"] = max(pt["price"] for pt in points[-6:])
        except ValueError:
            pass


def map_quick_to_full_analysis(qa: dict | None, product: dict) -> dict:
    """Convert quick_analysis into the full ProductAnalysis structure expected by the frontend."""
    if not qa or not qa.get("quick_score"):
        return {
            "pros": [],
            "cons": [],
            "top_quote": "",
            "sentiment_score": 0,
            "quality_score": 0,
            "recommendation": "Wait",
        }
    score = int(qa["quick_score"])
    pros = list(qa.get("top_pros") or [])
    con = qa.get("top_con")
    cons = [con] if con else []
    rec = "Buy" if score >= 74 else ("Wait" if score >= 55 else "Skip")

    # AI summaries are not verbatim buyer quotations.
    top_quote = ""
    return {
        "pros": pros,
        "cons": cons,
        "top_quote": top_quote,
        "sentiment_score": score,
        "quality_score": score,
        "recommendation": rec,
    }


def compute_ba_metrics(products: list[dict]) -> list[dict]:
    """Compute category-relative VFM scores, price-drop predictions, and peer comparisons."""
    by_cat: dict[str, list[dict]] = {}
    for p in products:
        by_cat.setdefault(p.get("category", "Other"), []).append(p)

    cat_stats: dict[str, dict] = {}
    for cat, items in by_cat.items():
        prices = [x["price"] for x in items if x.get("price")]
        qualities = [(x.get("analysis") or {}).get("quality_score", 0) for x in items]
        cat_stats[cat] = {
            "avg_price": sum(prices) / len(prices) if prices else 0,
            "median_price": median(prices) if prices else 0,
            "avg_quality": sum(qualities) / len(qualities) if qualities else 0,
        }

    # 1. VFM Score & Tagging + Price Drop Prediction
    for p in products:
        cat = p.get("category", "Other")
        stats = cat_stats.get(cat, {"avg_price": 0, "median_price": 0, "avg_quality": 0})
        price = p.get("price") or 0
        disc = p.get("discount_percent") or 0
        rating = p.get("rating") or 0
        analysis = p.get("analysis") or {}
        quality = analysis.get("quality_score") or 0
        sentiment = analysis.get("sentiment_score") or 0

        # Price advantage vs category average + verified discount depth
        med_price = stats["median_price"] or price or 1
        rel_price_adv = max(0.0, min(100.0, ((med_price - price) / med_price) * 50 + disc * 0.8))
        vfm_score = round(0.45 * quality + 0.30 * rel_price_adv + 0.25 * (rating * 20), 1)

        is_vfm = bool(
            price > 0
            and rating > 0
            and quality >= max(72, stats["avg_quality"] - 2)
            and sentiment >= 72
            and (price <= stats["avg_price"] * 1.05 or disc >= 35)
            and vfm_score >= 70
        )
        p["vfm_score"] = vfm_score
        p["is_vfm"] = is_vfm

        # Price drop prediction based on category price-band saturation & relative overpricing
        same_cat = by_cat.get(cat, [])
        saturation = sum(
            1 for q in same_cat if q.get("price") and price and abs(q["price"] - price) / price <= 0.22
        )
        is_overpriced = price > stats["avg_price"] * 1.10 and quality < stats["avg_quality"] + 2
        high_mrp_room = (p.get("discount_percent") or 0) < 25 and price > stats["median_price"]

        pred_score = (1 if saturation >= 3 else 0) + (1 if saturation >= 5 else 0) + (1 if is_overpriced else 0) + (1 if high_mrp_room else 0)
        # No calibrated prediction model or backtest exists.
        p["price_prediction"] = None

    # 2. Peer Comparisons (top 2 closest price rivals in the same category)
    for p in products:
        cat = p.get("category", "Other")
        price = p.get("price") or 0
        if not price:
            p["comparisons"] = []
            continue

        rivals = [
            q for q in by_cat.get(cat, [])
            if q is not p and q.get("price") and abs(q["price"] - price) / price <= 0.45
        ]
        if not rivals:
            rivals = [q for q in by_cat.get(cat, []) if q is not p and q.get("price")]
        rivals.sort(key=lambda q: abs((q.get("price") or 0) - price))

        comps = []
        p_pros = (p.get("analysis") or {}).get("pros") or ["Competitive pricing", "Solid category specs"]
        p_cons = (p.get("analysis") or {}).get("cons") or ["Limited long-term feedback"]
        p_vfm = p.get("vfm_score") or 0

        for rival in rivals[:2]:
            r_price = rival.get("price") or 0
            r_pros = (rival.get("analysis") or {}).get("pros") or ["Popular alternative"]
            r_vfm = rival.get("vfm_score") or 0
            price_diff = r_price - price

            better_at = list(p_pros[:2])
            if price_diff > 0:
                better_at[0] = f"Saves ₹{price_diff:,} vs rival"

            weaker_at = [
                p_cons[0] if p_cons else "Fewer verified buyer reviews",
                r_pros[0] if r_pros else "Rival has stronger brand recall",
            ]

            if p_vfm >= r_vfm:
                verdict = (
                    f"{p['name'][:42]} wins on Value-for-Money ({p_vfm} vs {r_vfm}) "
                    f"with {', '.join(p_pros[:1]).lower()}."
                )
            else:
                verdict = (
                    f"{rival['name'][:42]} edges ahead on overall VFM ({r_vfm} vs {p_vfm}), "
                    f"though {p['name'][:30]} remains a strong alternative at ₹{price:,}."
                )

            comps.append(
                {
                    "better_at": better_at,
                    "weaker_at": weaker_at,
                    "verdict": verdict,
                    "compared_to": {"name": rival["name"], "price": r_price},
                }
            )
        p["comparisons"] = comps

    return products


def enrich_all_data_files() -> dict:
    """Clean, AI-enrich, compute BA metrics, and sync output/ and phase4_frontend/public/data/."""
    pub_dir = ROOT_DIR / "phase4_frontend" / "public" / "data"
    out_dir = ROOT_DIR / "output"
    out_dir.mkdir(exist_ok=True)

    # Load existing cache from any already-scored files
    cache = load_cached_analyses(
        pub_dir / "products.json",
        pub_dir / "deals_backup.json",
        pub_dir / "fresh_finds.json",
        out_dir / "products.json",
    )

    # Load genuine prior observations only.
    prior = {}
    previous_path = pub_dir / "products_previous.json"
    if previous_path.exists():
        prior = {p.get("flipkart_url"): p for p in json.loads(previous_path.read_text(encoding="utf-8")).get("products", [])}

    # 1. Clean & Enrich Weekly Products (products.json)
    prod_file = pub_dir / "products.json"
    prod_data = json.loads(prod_file.read_text(encoding="utf-8"))
    products = prod_data.get("products", [])

    repaired_mrps = 0
    for p in products:
        if sanitize_product_pricing(p):
            repaired_mrps += 1
        backfill_rating_and_reviews(p, prior.get(p.get("flipkart_url")))

    results, hits, sent = analyze_products(products, cache)
    for p, qa in zip(products, results):
        has_score = (qa or {}).get("quick_score", 0) > 0
        p["quick_analysis"] = qa if has_score else None
        p["analysis"] = map_quick_to_full_analysis(qa if has_score else None, p)
        if has_score and p.get("flipkart_url"):
            cache[p["flipkart_url"]] = qa

    compute_ba_metrics(products)
    prod_data["products"] = products
    prod_data["total_products"] = len(products)

    # 2. Clean & Enrich Daily Fresh Finds (fresh_finds.json)
    fresh_file = pub_dir / "fresh_finds.json"
    fresh_data = json.loads(fresh_file.read_text(encoding="utf-8"))
    fresh_products = fresh_data.get("products", [])
    for p in fresh_products:
        sanitize_product_pricing(p)

    f_results, f_hits, f_sent = analyze_products(fresh_products, cache)
    for p, qa in zip(fresh_products, f_results):
        has_score = (qa or {}).get("quick_score", 0) > 0
        p["quick_analysis"] = qa if has_score else None
        if has_score and p.get("flipkart_url"):
            cache[p["flipkart_url"]] = qa

    fresh_data["products"] = fresh_products
    fresh_data["total_products"] = len(fresh_products)

    # 3. Clean & Enrich deals_finds.json and deals_backup.json using cache + deterministic fallback
    for aux_name in ("deals_finds.json", "deals_backup.json"):
        aux_path = pub_dir / aux_name
        if aux_path.exists():
            aux_data = json.loads(aux_path.read_text(encoding="utf-8"))
            aux_prods = aux_data.get("products", [])
            for p in aux_prods:
                sanitize_product_pricing(p)
                backfill_rating_and_reviews(p, prior.get(p.get("flipkart_url")))
                qa = cache.get(p.get("flipkart_url", ""))
                if not qa or not qa.get("quick_score"):
                    qa = None
                p["quick_analysis"] = qa
                p["analysis"] = map_quick_to_full_analysis(qa, p)
            compute_ba_metrics(aux_prods)
            aux_data["products"] = aux_prods
            (pub_dir / aux_name).write_text(json.dumps(aux_data, indent=2, ensure_ascii=False), encoding="utf-8")
            (out_dir / aux_name).write_text(json.dumps(aux_data, indent=2, ensure_ascii=False), encoding="utf-8")

    # Do not synthesize a historical baseline. The scraper snapshots previous observed runs.
    previous_path = pub_dir / "products_previous.json"
    if previous_path.exists():
        (out_dir / "products_previous.json").write_text(previous_path.read_text(encoding="utf-8"), encoding="utf-8")

    # Save enriched products.json and fresh_finds.json to both output/ and public/data/
    for target in (pub_dir, out_dir):
        (target / "products.json").write_text(
            json.dumps(prod_data, indent=2, ensure_ascii=False), encoding="utf-8"
        )
        (target / "fresh_finds.json").write_text(
            json.dumps(fresh_data, indent=2, ensure_ascii=False), encoding="utf-8"
        )

    # 5. Recompute trends.json with full history enabled
    trends = analyze_trends(str(out_dir))
    if trends:
        for target in (pub_dir, out_dir):
            (target / "trends.json").write_text(
                json.dumps(trends, indent=2, ensure_ascii=False), encoding="utf-8"
            )

    summary = {
        "weekly_products_scored": sum(1 for p in products if (p.get("quick_analysis") or {}).get("quick_score", 0) > 0),
        "weekly_total": len(products),
        "vfm_tagged": sum(1 for p in products if p.get("is_vfm")),
        "repaired_mrp_anomalies": repaired_mrps,
        "fresh_finds_scored": sum(1 for p in fresh_products if (p.get("quick_analysis") or {}).get("quick_score", 0) > 0),
        "fresh_finds_total": len(fresh_products),
        "trends_has_history": bool(trends and trends.get("has_history")),
    }
    print(f"[OK] Enrichment summary: {json.dumps(summary, indent=2)}")
    return summary


if __name__ == "__main__":
    enrich_all_data_files()

