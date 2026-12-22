"""One feature function, used for both training and live scoring.

Every feature is a ratio, share, rank or log difference. None depends on the currency or on
how many events a shop has, because the model is trained on one retailer and served on another.
"""
import math
from collections import defaultdict
from common import DAY, FEATURES, WEIGHTS, timestamp

NAN = float("nan")


class Profile:
    """What a shopper has done so far. Training adds events as time passes; serving replays them."""

    def __init__(self):
        self.brands = defaultdict(float)
        self.total = 0.0
        self.categories = {}

    def add(self, product_id, category, brand, price, when, weight):
        self.brands[brand] += weight
        self.total += weight
        c = self.categories.setdefault(category, {"total": 0.0, "log_price": 0.0, "brands": defaultdict(float),
                                                  "products": defaultdict(float), "last": {}})
        c["total"] += weight
        c["log_price"] += weight * math.log(max(price, 0.01))
        c["brands"][brand] += weight
        c["products"][product_id] += weight
        c["last"][product_id] = max(when, c["last"].get(product_id, when))

    @classmethod
    def from_history(cls, history, now):
        profile = cls()
        for event in history:
            product, weight = event.get("productSnapshot"), WEIGHTS.get(event.get("eventType"))
            when = timestamp(event["timestamp"])
            # Strictly earlier only: nothing from the prediction moment onwards may leak in.
            if product and weight and when < now:
                profile.add(str(product["_id"]), product["category"], product["brand"], float(product["price"]), when, weight)
        return profile


def ranks(values):
    """Average rank scaled to 0..1, so slates of different sizes are comparable."""
    n = len(values)
    if n == 1:
        return [0.5]
    ordered = sorted(values)
    first, count = {}, defaultdict(int)
    for i, v in enumerate(ordered):
        first.setdefault(v, i)
        count[v] += 1
    return [(first[v] + (count[v] - 1) / 2) / (n - 1) for v in values]


def slate_features(source, candidates, profile, stats, now):
    """source/candidates: dicts with _id, brand, category, price. stats: id -> (last 7 days, 7 days before)."""
    source_log = math.log(max(float(source["price"]), 0.01))
    logs = [math.log(max(float(c["price"]), 0.01)) for c in candidates]
    recent_previous = [stats.get(str(c["_id"]), (0, 0)) for c in candidates]
    popularity = [a + b for a, b in recent_previous]
    total_popularity = sum(popularity)
    price_ranks, popularity_ranks = ranks(logs), ranks(popularity)
    mine = profile.categories.get(source["category"])
    usual = mine["log_price"] / mine["total"] if mine else source_log
    rows = []
    for i, c in enumerate(candidates):
        pid, brand = str(c["_id"]), c["brand"]
        last = mine["last"].get(pid) if mine else None
        recent, previous = recent_previous[i]
        rows.append([
            logs[i] - source_log, abs(logs[i] - source_log), price_ranks[i], float(brand == source["brand"]),
            mine["brands"].get(brand, 0.0) / mine["total"] if mine else 0.0,
            profile.brands.get(brand, 0.0) / profile.total if profile.total else 0.0,
            abs(logs[i] - usual),
            mine["products"].get(pid, 0.0) / mine["total"] if mine else 0.0,
            float(last is not None), (now - last) / DAY if last is not None else NAN,
            popularity[i] / total_popularity if total_popularity else 1 / len(candidates),
            popularity_ranks[i], (recent - previous) / (popularity[i] + 1)])
    assert not rows or len(rows[0]) == len(FEATURES)
    return rows
