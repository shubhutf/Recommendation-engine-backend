"""Ranking metrics, simple baselines and household-level confidence intervals."""
import numpy as np
import pandas as pd

K = 3


def per_request(frame, scores):
    """NDCG@3, Hit@3 and MRR per request. Ties break on product ID, never on the label."""
    data = pd.DataFrame({"request": frame.request.to_numpy(), "household": frame.household.to_numpy(),
                         "product": frame["product"].to_numpy(), "label": frame.label.to_numpy(), "score": np.asarray(scores, dtype=float)})
    data = data.sort_values(["request", "score", "product"], ascending=[True, False, True], kind="stable")
    data["rank"] = data.groupby("request").cumcount() + 1
    data["gain"] = np.where(data["rank"] <= K, data.label / np.log2(data["rank"] + 1), 0.0)
    data["hit"] = (data["rank"] <= K) & (data.label > 0)
    data["reciprocal"] = np.where(data.label > 0, 1 / data["rank"], 0.0)
    result = data.groupby("request").agg(household=("household", "first"), dcg=("gain", "sum"), hit=("hit", "max"),
                                         mrr=("reciprocal", "max"), positives=("label", "sum"))
    ideal = np.cumsum(1 / np.log2(np.arange(2, K + 2)))
    result["ndcg"] = result.dcg / ideal[np.minimum(result.positives.to_numpy(), K).astype(int) - 1]
    return result


def baselines(frame, seed=0):
    popularity = frame.popularity.to_numpy(float)
    return {
        "random": np.random.default_rng(seed).random(len(frame)),
        "cheapest": -frame.price.to_numpy(float),
        "rules": frame.rules.to_numpy(float),
        "most_popular": popularity,
        # The bar that matters: what the shopper bought most before, then what is popular.
        "bought_before_then_popular": frame.product_share.to_numpy(float) * 1e6 + popularity,
    }


def means(result):
    return {"ndcg_at_3": float(result.ndcg.mean()), "hit_at_3": float(result.hit.mean()), "mrr": float(result.mrr.mean())}


def difference(model, other, rounds=2000, seed=42):
    """Paired difference in NDCG@3. Whole households are resampled, because one household's requests are related."""
    delta = pd.DataFrame({"household": model.household, "d": model.ndcg - other.ndcg.reindex(model.index)})
    grouped = delta.groupby("household").d.agg(["sum", "size"]).to_numpy(float)
    rng = np.random.default_rng(seed)
    picks = rng.integers(0, len(grouped), (rounds, len(grouped)))
    samples = grouped[picks, 0].sum(1) / grouped[picks, 1].sum(1)
    return {"ndcg_gain": float(delta.d.mean()), "ci95": [float(x) for x in np.quantile(samples, [0.025, 0.975])]}


def evaluate(frame, predictions):
    results = {"model": per_request(frame, predictions), **{name: per_request(frame, s) for name, s in baselines(frame).items()}}
    chosen = frame[frame.label > 0].groupby("request").bought_before.max()
    new = chosen.index[chosen == 0]
    return {"requests": len(results["model"]), "households": int(frame.household.nunique()),
            "engines": {name: means(r) for name, r in results.items()},
            "model_vs": {name: difference(results["model"], r) for name, r in results.items() if name != "model"},
            "new_to_shopper": {"requests": len(new), "engines": {name: means(r.loc[new]) for name, r in results.items()}}}
