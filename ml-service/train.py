"""Train on earlier weeks, choose settings on later weeks, then score the final weeks once."""
import hashlib
import importlib.metadata
import json
from datetime import datetime, timezone
import numpy as np
import pandas as pd
import xgboost as xgb
from common import ARTIFACTS, DATA, FEATURES, SCHEMA, iso, read_json, write_json
from evaluate import evaluate, means, per_request

SEARCH = [{"max_depth": d, "min_child_weight": w} for d in (3, 5, 7) for w in (5, 30)]


def split(examples):
    times = np.sort(examples.groupby("request").timestamp.first().to_numpy())
    a, b = times[int(len(times) * 0.6)], times[int(len(times) * 0.8)]
    parts = [examples[examples.timestamp < a], examples[(examples.timestamp >= a) & (examples.timestamp < b)], examples[examples.timestamp >= b]]
    return [p.sort_values(["timestamp", "request", "product"], kind="stable") for p in parts]


def fit(train, validation, columns, **settings):
    model = xgb.XGBRanker(objective="rank:ndcg", eval_metric="ndcg@3", tree_method="hist", n_estimators=1000, learning_rate=0.05,
                          subsample=0.9, colsample_bytree=0.8, reg_lambda=3, early_stopping_rounds=40, random_state=42, n_jobs=4, **settings)
    qid = lambda f: pd.factorize(f.request)[0]
    model.fit(train[columns], train.label, qid=qid(train), eval_set=[(validation[columns], validation.label)], eval_qid=[qid(validation)], verbose=False)
    return model


if __name__ == "__main__":
    examples = pd.read_parquet(DATA / "raw" / "examples.parquet")
    train, validation, test = split(examples)
    selection, best = [], None
    for settings in SEARCH:
        model = fit(train, validation, FEATURES, **settings)
        score = means(per_request(validation, model.predict(validation[FEATURES])))["ndcg_at_3"]
        selection.append({**settings, "trees": int(model.best_iteration) + 1, "validation_ndcg_at_3": score})
        if best is None or score > best[0]:
            best = (score, model, settings)
    _, model, settings = best
    results = evaluate(test, model.predict(test[FEATURES]))
    # Which kinds of signal matter? Retrain without each group, same settings.
    groups = {"purchase history": ["brand_share_category", "brand_share_all", "usual_price_gap", "product_share", "bought_before", "days_since_bought"],
              "popularity": ["popularity_share", "popularity_rank", "trend"], "price": ["price_log_ratio", "price_gap", "price_rank", "usual_price_gap"]}
    ablation = {}
    for name, dropped in groups.items():
        kept = [f for f in FEATURES if f not in dropped]
        m = fit(train, validation, kept, **settings)
        ablation[f"without {name}"] = means(per_request(test, m.predict(test[kept])))["ndcg_at_3"]
    model.save_model(ARTIFACTS / "ranker.ubj")
    digest = hashlib.sha256((ARTIFACTS / "ranker.ubj").read_bytes()).hexdigest()
    importance = sorted(({"feature": f, "importance": float(v)} for f, v in zip(FEATURES, model.feature_importances_)), key=lambda r: -r["importance"])
    parts = {n: {"requests": int(p.request.nunique()), "rows": len(p), "start": iso(p.timestamp.min()), "end": iso(p.timestamp.max())}
             for n, p in (("train", train), ("validation", validation), ("test", test))}
    limitation = ("Real purchases from one US grocery retailer in 2017. Offline ranking of products recently sold in the same store; "
                  "it does not prove that shoppers in this app would click or buy more.")
    metadata = {"version": f"v2-{digest[:8]}", "feature_schema": SCHEMA, "trained_at": datetime.now(timezone.utc).isoformat(), "training_source": "real",
                "objective": "rank:ndcg", "score_semantics": "ranking score; only the order within one request is meaningful", "features": FEATURES,
                "model_sha256": digest, "settings": settings, "trees": int(model.best_iteration) + 1, "model_selection": selection,
                "feature_importance": importance, "dataset": read_json(DATA / "real_summary.json"), "split": parts, "minimum_history": 5,
                "packages": {n: importlib.metadata.version(n) for n in ("xgboost", "numpy", "pandas")}}
    write_json(ARTIFACTS / "metadata.json", metadata)
    write_json(ARTIFACTS / "evaluation.json", {"model_version": metadata["version"], "source": "real", "limitation": limitation, "metrics": results, "ablation_ndcg_at_3": ablation})
    print(json.dumps({"selection": selection, "results": results, "ablation": ablation, "importance": importance[:6]}, indent=1))
