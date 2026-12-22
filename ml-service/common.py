"""Paths, feature order and time helpers shared by training and serving."""
import json
from datetime import datetime, timezone
from pathlib import Path

ROOT = Path(__file__).resolve().parent
DATA = ROOT / "data"
ARTIFACTS = ROOT / "artifacts"
SCHEMA = "v2"
FEATURES = ["price_log_ratio", "price_gap", "price_rank", "same_brand", "brand_share_category", "brand_share_all",
            "usual_price_gap", "product_share", "bought_before", "days_since_bought", "popularity_share",
            "popularity_rank", "trend"]
WEIGHTS = {"CLICK": 1, "CART": 2, "PURCHASE": 3}
DAY = 86400


def timestamp(value):
    if isinstance(value, (int, float)):
        return float(value)
    return datetime.fromisoformat(value.replace("Z", "+00:00")).timestamp()


def iso(value):
    return datetime.fromtimestamp(value, timezone.utc).isoformat().replace("+00:00", "Z")


def read_json(path):
    return json.loads(Path(path).read_text(encoding="utf-8"))


def write_json(path, value):
    path = Path(path)
    path.parent.mkdir(parents=True, exist_ok=True)
    path.write_text(json.dumps(value, indent=2, allow_nan=False) + "\n", encoding="utf-8")
