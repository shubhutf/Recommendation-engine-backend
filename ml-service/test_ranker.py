import json
import math
import numpy as np
import pandas as pd
import pytest
from fastapi.testclient import TestClient
import model_store
import prepare_data
from common import ARTIFACTS, DATA, FEATURES, iso, read_json
from evaluate import baselines, difference, per_request
from features import Profile, ranks, slate_features

NOW = 1_700_000_000.0
A = {"_id": "a", "brand": "x", "category": "Dairy", "price": 100.0, "availableQuantity": 5}
B = {"_id": "b", "brand": "x", "category": "Dairy", "price": 50.0, "availableQuantity": 5}
C = {"_id": "c", "brand": "y", "category": "Dairy", "price": 200.0, "availableQuantity": 5}


def event(product, when, kind="PURCHASE"):
    return {"eventType": kind, "timestamp": iso(when), "productSnapshot": product}


def features(history=(), stats=None, scale=1):
    s = lambda p: {**p, "price": p["price"] * scale}
    profile = Profile.from_history([{**e, "productSnapshot": s(e["productSnapshot"])} for e in history], NOW)
    return [dict(zip(FEATURES, r)) for r in slate_features(s(A), [s(B), s(C)], profile, stats or {}, NOW)]


def test_events_at_or_after_prediction_time_are_ignored():
    assert str(features([event(B, NOW), event(B, NOW + 60)])) == str(features())
    known = features([event(B, NOW - 86400)])[0]
    assert known["bought_before"] == 1 and known["product_share"] == 1 and known["days_since_bought"] == pytest.approx(1, abs=1e-3)


def test_features_do_not_depend_on_currency_or_event_volume():
    history = [event(B, NOW - 100), event(C, NOW - 50, "CLICK")]
    small, big = features(history, {"b": (2, 1)}), features(history, {"b": (2, 1)}, scale=85)
    for x, y in zip(small, big):
        assert all(x[f] == pytest.approx(y[f], nan_ok=True) for f in FEATURES)
    assert features(stats={"b": (2, 2), "c": (1, 1)})[0]["popularity_share"] == pytest.approx(features(stats={"b": (200, 200), "c": (100, 100)})[0]["popularity_share"])


def test_ranks_handle_ties():
    assert ranks([1, 1, 3]) == [0.25, 0.25, 1.0]


def test_prepared_examples_only_offer_products_seen_earlier():
    day, start = 86400, 1.48e9
    sale = lambda d, basket, house, product, price=1.0: (start + d * day, basket, house, "s", "MILK", product, "brand" + product, price)
    rows = [sale(0, "0", "h", "usual")] + [sale(60 + i / 10, f"o{i}", f"other{i}", p) for i, p in enumerate("abcd")]
    rows += [sale(62, "switch", "h", "a"), sale(63, "later", "other", "e")]
    columns = ["transaction_timestamp", "basket_id", "household_id", "store_id", "product_type", "product_id", "manufacturer_id", "price"]
    examples, counts = prepare_data.build(pd.DataFrame(rows, columns=columns))
    switch = examples[examples.request == "switch:MILK"]
    assert sorted(switch["product"]) == ["a", "b", "c", "d"]   # "e" is sold later, "usual" is the one being replaced
    assert switch.set_index("product").label.to_dict() == {"a": 1, "b": 0, "c": 0, "d": 0}
    assert switch.bought_before.sum() == 0                      # this purchase itself is not history
    assert counts["switches"] == 1


def test_metrics_on_a_known_case_and_ties_ignore_labels():
    frame = pd.DataFrame({"request": ["r"] * 4, "household": ["h"] * 4, "product": list("abcd"), "label": [0, 1, 0, 0]})
    second = per_request(frame, [4, 3, 2, 1]).iloc[0]
    assert second.ndcg == pytest.approx(1 / math.log2(3)) and second.hit and second.mrr == 0.5
    assert per_request(frame, [1, 1, 1, 1]).iloc[0].mrr == 0.5  # ordered by product ID, not by the answer
    assert difference(per_request(frame, [1, 4, 0, 0]), per_request(frame, [4, 3, 2, 1]))["ndcg_gain"] > 0


def test_saved_evaluation_is_real_and_includes_the_strong_baseline():
    report, metadata = read_json(ARTIFACTS / "evaluation.json"), read_json(ARTIFACTS / "metadata.json")
    assert report["source"] == metadata["training_source"] == "real" and report["model_version"] == metadata["version"]
    assert "bought_before_then_popular" in report["metrics"]["engines"]
    assert metadata["split"]["train"]["end"] < metadata["split"]["validation"]["start"]
    assert metadata["split"]["validation"]["end"] < metadata["split"]["test"]["start"]


@pytest.fixture
def client(monkeypatch):
    monkeypatch.delenv("MODEL_BUCKET", raising=False)
    from app import app
    with TestClient(app) as c:
        yield c


def test_service_prefers_a_product_the_shopper_bought_before(client):
    others = [{**C, "_id": str(i), "price": 100 + i} for i in range(4)]
    body = {"source": A, "candidates": [B, *others], "asOf": iso(NOW), "history": [event(B, NOW - 5 * 86400)] * 3}
    result = client.post("/score", json=body).json()
    assert max(result["scores"], key=lambda r: r["score"])["productId"] == "b"
    assert result["trainingSource"] == "real"


@pytest.mark.parametrize("change", [{"candidates": [{**B, "availableQuantity": 0}]}, {"candidates": [B, B]}, {"candidates": [A]},
                                    {"candidates": [{**B, "category": "Tea"}]}, {"asOf": "yesterday"}, {"candidates": [{**B, "price": 0}]}])
def test_service_rejects_bad_requests(client, change):
    assert client.post("/score", json={"source": A, "candidates": [B], "asOf": iso(NOW), **change}).status_code == 422


def test_service_token(client, monkeypatch):
    monkeypatch.setenv("ML_SERVICE_TOKEN", "test-token")
    body = {"source": A, "candidates": [B], "asOf": iso(NOW)}
    assert client.post("/score", json=body).status_code == 401
    assert client.post("/score", json=body, headers={"X-ML-Token": "test-token"}).status_code == 200


def test_model_loads_from_s3_and_a_corrupt_upload_falls_back(monkeypatch):
    import boto3
    from moto import mock_aws
    for key, value in {"AWS_ACCESS_KEY_ID": "test", "AWS_SECRET_ACCESS_KEY": "test", "AWS_DEFAULT_REGION": "us-east-1", "MODEL_BUCKET": "models"}.items():
        monkeypatch.setenv(key, value)
    with mock_aws():
        s3 = boto3.client("s3")
        s3.create_bucket(Bucket="models")
        assert model_store.load_model()[2] == "bundled (S3 failed)"
        for name in ("metadata.json", "ranker.ubj"):
            s3.put_object(Bucket="models", Key=f"models/current/{name}", Body=(ARTIFACTS / name).read_bytes())
        assert model_store.load_model()[2] == "s3://models/models/current"
        s3.put_object(Bucket="models", Key="models/current/ranker.ubj", Body=b"corrupt")
        assert model_store.load_model()[2] == "bundled (S3 failed)"


@pytest.mark.skipif(not (DATA / "raw/examples.parquet").exists(), reason="needs the downloaded dataset")
def test_serving_model_reproduces_the_saved_test_metric():
    import xgboost as xgb
    from train import split
    test = split(pd.read_parquet(DATA / "raw/examples.parquet"))[2]
    booster, metadata, _ = model_store.load_model()
    scores = booster.predict(xgb.DMatrix(test[FEATURES].to_numpy(np.float32), feature_names=FEATURES), iteration_range=(0, metadata["trees"]))
    saved = read_json(ARTIFACTS / "evaluation.json")["metrics"]["engines"]["model"]["ndcg_at_3"]
    assert per_request(test, scores).ndcg.mean() == pytest.approx(saved, abs=1e-6)
