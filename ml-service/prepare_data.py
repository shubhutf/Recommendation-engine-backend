"""Turn real grocery transactions into "which product did the shopper switch to?" examples.

Source: The Complete Journey (dunnhumby / 84.51), via the completejourney R package.
Raw data is downloaded locally, ignored by Git and never redistributed from this repository.
"""
import argparse
import itertools
import json
import urllib.request
import warnings
from bisect import bisect_left
from collections import defaultdict
import numpy as np
import pandas as pd
from common import DATA, DAY, FEATURES, iso, write_json
from features import Profile, slate_features

BASE = "https://github.com/bradleyboehmke/completejourney/raw/master/data/"
RAW = DATA / "raw"
WARMUP_DAYS, SHELF_DAYS, MIN_OPTIONS = 56, 28, 4


def load():
    import rdata
    RAW.mkdir(parents=True, exist_ok=True)
    cached = RAW / "grocery.parquet"
    if cached.exists():
        return pd.read_parquet(cached)
    for name in ("transactions.rds", "products.rda"):
        if not (RAW / name).exists():
            print("Downloading", name)
            urllib.request.urlretrieve(BASE + name, RAW / name)
    with warnings.catch_warnings():
        warnings.simplefilter("ignore")
        sales = rdata.read_rds(RAW / "transactions.rds")
        products = rdata.read_rda(RAW / "products.rda")["products"]
    products = products[products.department.eq("GROCERY") & products.product_type.notna()]
    frame = sales[(sales.quantity > 0) & (sales.sales_value > 0)].merge(products, on="product_id")
    frame["price"] = frame.sales_value / frame.quantity
    frame = frame[["transaction_timestamp", "basket_id", "household_id", "store_id", "product_type", "product_id",
                   "manufacturer_id", "price"]].astype({c: str for c in ("basket_id", "household_id", "store_id",
                                                                      "product_type", "product_id", "manufacturer_id")})
    frame = frame.sort_values(["transaction_timestamp", "basket_id", "product_id"], kind="stable").reset_index(drop=True)
    frame.to_parquet(cached)
    return frame


def build(frame):
    """Walk through time once. State is updated only after a basket is scored, so features never see the future."""
    start = float(frame.transaction_timestamp.iloc[0])
    profiles, last_bought = defaultdict(Profile), {}
    shelf = defaultdict(dict)            # (store, type) -> product -> (last sold, price, brand)
    sold = defaultdict(list)             # product -> sale times, chain-wide
    rows, meta, counts = [], [], defaultdict(int)
    records = zip(*(frame[c].tolist() for c in frame.columns))
    for (now, basket), group in itertools.groupby(records, key=lambda r: (r[0], r[1])):
        group = list(group)
        household, store = group[0][2], group[0][3]
        bought = defaultdict(set)
        for r in group:
            bought[r[4]].add(r[5])
        for kind, basket_products in bought.items():
            previous = last_bought.get((household, kind))
            # A clear switch: one known usual product, and this time something else of the same type.
            if not previous or len(previous) != 1 or now - start < WARMUP_DAYS * DAY:
                continue
            usual_id = next(iter(previous))
            if usual_id in basket_products:
                counts["repeat_purchases"] += 1
                continue
            counts["switches"] += 1
            on_shelf = {p: v for p, v in shelf[(store, kind)].items() if now - v[0] <= SHELF_DAYS * DAY and p != usual_id}
            if len(on_shelf) < MIN_OPTIONS:
                counts["too_few_options"] += 1
                continue
            if not basket_products & on_shelf.keys():
                counts["choice_not_seen_on_shelf"] += 1
                continue
            candidates = [{"_id": p, "brand": v[2], "category": kind, "price": v[1]} for p, v in sorted(on_shelf.items())]
            source = {**products_seen[usual_id], "category": kind}
            stats = {}
            for c in candidates:
                times = sold[c["_id"]]
                end, week, fortnight = bisect_left(times, now), bisect_left(times, now - 7 * DAY), bisect_left(times, now - 14 * DAY)
                stats[c["_id"]] = (end - week, week - fortnight)
            features = slate_features(source, candidates, profiles[household], stats, now)
            request = f"{basket}:{kind}"
            for c, values in zip(candidates, features):
                gap = abs(c["price"] - source["price"]) / max(source["price"], 0.01)
                similarity = max(0.0, 1 - gap)
                if c["price"] < source["price"]:
                    similarity = min(1.0, similarity + 0.1)
                # The app's fixed rules; category and stock are constant here and this data has no star ratings.
                rules = round(0.4 + 0.2 * similarity + 0.2, 3)
                rows.append(values)
                meta.append((request, household, now, c["_id"], c["price"], sum(stats[c["_id"]]), rules, int(c["_id"] in basket_products)))
        for r in group:
            _, _, _, _, kind, product, brand, price = r
            profiles[household].add(product, kind, brand, price, now, 3)
            products_seen[product] = {"_id": product, "brand": brand, "price": price}
            shelf[(store, kind)][product] = (now, price, brand)
            sold[product].append(now)
        for kind, basket_products in bought.items():
            last_bought[(household, kind)] = basket_products
    examples = pd.DataFrame(np.asarray(rows, dtype=np.float32), columns=FEATURES)
    info = pd.DataFrame(meta, columns=["request", "household", "timestamp", "product", "price", "popularity", "rules", "label"])
    return pd.concat([info, examples], axis=1), dict(counts)


products_seen = {}

if __name__ == "__main__":
    argparse.ArgumentParser(description=__doc__).parse_args()
    frame = load()
    examples, counts = build(frame)
    examples.to_parquet(RAW / "examples.parquet")
    summary = {"source": "real", "name": "The Complete Journey (dunnhumby / 84.51)", "origin": BASE,
               "transactions": len(frame), "households": int(frame.household_id.nunique()), "products": int(frame.product_id.nunique()),
               "stores": int(frame.store_id.nunique()), "start": iso(frame.transaction_timestamp.min()), "end": iso(frame.transaction_timestamp.max()),
               "switch_requests": int(examples.request.nunique()), "examples": len(examples), "filtering": counts,
               "median_options": float(examples.groupby("request").size().median())}
    write_json(DATA / "real_summary.json", summary)
    print(json.dumps(summary, indent=2))
