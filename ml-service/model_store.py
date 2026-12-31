"""Load the ranker from S3 when MODEL_BUCKET is set, otherwise from the copy bundled in the image."""
import hashlib
import json
import logging
import os
import xgboost as xgb
from common import ARTIFACTS, FEATURES, SCHEMA

log = logging.getLogger("uvicorn.error")


def read_local():
    return (ARTIFACTS / "metadata.json").read_bytes(), (ARTIFACTS / "ranker.ubj").read_bytes()


def read_s3(bucket, prefix):
    import boto3
    from botocore.config import Config
    s3 = boto3.client("s3", endpoint_url=os.getenv("S3_ENDPOINT") or None, config=Config(connect_timeout=5, read_timeout=20, retries={"max_attempts": 3}))
    return tuple(s3.get_object(Bucket=bucket, Key=f"{prefix}/{name}")["Body"].read() for name in ("metadata.json", "ranker.ubj"))


def verified(metadata_bytes, model_bytes):
    metadata = json.loads(metadata_bytes)
    if metadata["feature_schema"] != SCHEMA or metadata["features"] != FEATURES:
        raise RuntimeError("Model was trained with a different feature list")
    if hashlib.sha256(model_bytes).hexdigest() != metadata["model_sha256"]:
        raise RuntimeError("Model checksum mismatch")
    booster = xgb.Booster()
    booster.load_model(bytearray(model_bytes))
    return booster, metadata


def load_model():
    bucket, prefix = os.getenv("MODEL_BUCKET"), os.getenv("MODEL_PREFIX", "models/current").strip("/")
    if bucket:
        try:
            return (*verified(*read_s3(bucket, prefix)), f"s3://{bucket}/{prefix}")
        except Exception as error:  # A bad or missing upload must not take recommendations down.
            log.warning("S3 model rejected (%s: %s); using the bundled model", type(error).__name__, error)
            return (*verified(*read_local()), "bundled (S3 failed)")
    return (*verified(*read_local()), "bundled")
