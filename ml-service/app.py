"""Internal scoring service. Only the Node API calls it; browsers never do."""
import hmac
import os
from contextlib import asynccontextmanager
import numpy as np
import xgboost as xgb
from fastapi import FastAPI, Header, HTTPException
from pydantic import BaseModel, ConfigDict, Field
from common import FEATURES, timestamp
from features import Profile, slate_features
from model_store import load_model

runtime = {}


@asynccontextmanager
async def lifespan(app):
    if os.getenv("ENVIRONMENT") == "production" and not os.getenv("ML_SERVICE_TOKEN"):
        raise RuntimeError("ML_SERVICE_TOKEN is required in production")
    booster, metadata, origin = load_model()
    runtime.update(model=booster, metadata=metadata, origin=origin)
    yield
    runtime.clear()


app = FastAPI(title="Restock ranker", lifespan=lifespan)


class Product(BaseModel):
    model_config = ConfigDict(extra="ignore")
    id: str = Field(alias="_id")
    category: str
    brand: str
    price: float = Field(gt=0, allow_inf_nan=False)
    availableQuantity: float = 0


class Event(BaseModel):
    eventType: str
    timestamp: str
    productSnapshot: Product | None = None


class ScoreRequest(BaseModel):
    source: Product
    candidates: list[Product] = Field(min_length=1, max_length=200)
    history: list[Event] = Field(default_factory=list, max_length=1000)
    globalStats: dict[str, dict[str, float]] = Field(default_factory=dict)
    asOf: str


@app.get("/health")
def health():
    return {"ready": bool(runtime), "modelVersion": runtime.get("metadata", {}).get("version"), "modelSource": runtime.get("origin")}


@app.post("/score")
def score(body: ScoreRequest, x_ml_token: str = Header(default="")):
    token = os.getenv("ML_SERVICE_TOKEN", "")
    if token and not hmac.compare_digest(x_ml_token.encode(), token.encode()):
        raise HTTPException(401, "Invalid service token")
    if len({c.id for c in body.candidates}) != len(body.candidates):
        raise HTTPException(422, "Duplicate candidates")
    if any(c.category != body.source.category or c.availableQuantity <= 0 or c.id == body.source.id for c in body.candidates):
        raise HTTPException(422, "Candidates must be in stock, in the same category and not the product itself")
    try:
        now = timestamp(body.asOf)
        profile = Profile.from_history([e.model_dump(by_alias=True) for e in body.history], now)
    except ValueError as error:
        raise HTTPException(422, "Invalid timestamp") from error
    stats = {pid: (s.get("recent", 0), s.get("previous", 0)) for pid, s in body.globalStats.items()}
    rows = slate_features(body.source.model_dump(by_alias=True), [c.model_dump(by_alias=True) for c in body.candidates], profile, stats, now)
    matrix = xgb.DMatrix(np.asarray(rows, dtype=np.float32), feature_names=FEATURES)
    # Use only the trees chosen by early stopping.
    scores = runtime["model"].predict(matrix, iteration_range=(0, runtime["metadata"]["trees"]))
    return {"modelVersion": runtime["metadata"]["version"], "trainingSource": runtime["metadata"]["training_source"],
            "scores": [{"productId": c.id, "score": float(s)} for c, s in zip(body.candidates, scores)]}
