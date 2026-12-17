"""Role-gated player physical data.

Production reads one opt-in JSON object in the existing private Data Scores bucket
(PHYSICAL_TARGET_BUCKET_KEY). PHYSICAL_TARGET_FILE is an alternative for local
previews; a signed-off small feed can also use bounded inline service variables.
Never serve the snapshot itself or fall back to names.
"""
import base64
import binascii
import gzip
import hashlib
import hmac
import io
import json
import logging
import math
import os
import re
import time
import zlib
from threading import Lock
from functools import lru_cache
from pathlib import Path

logger = logging.getLogger(__name__)
logger.setLevel(logging.INFO)  # the app defaults to ERROR; emit the non-sensitive readiness count

SCALE = {"championship_average": 100, "charlton_target": 110}
SNAPSHOT_VERSION = "skillcorner_championship_physical_v1"
SOURCE_LABEL = "SkillCorner"
METRIC_KEYS = frozenset(("distance", "hsr_distance", "sprint_distance", "sprints", "hi_distance",
                         "accelerations", "decelerations"))
S3_KEY_PATTERN = re.compile(r"published/physical/[a-zA-Z0-9][a-zA-Z0-9_.-]{0,100}\.json")
# Short-lived in-process copies; a backend restart always requires a fresh read.
REFRESH_SECONDS = 60
RETRY_SECONDS = 15
MAX_STALE_SECONDS = 15 * 60
MAX_SNAPSHOT_BYTES = 8 * 1024 * 1024
INLINE_PREFIX = "PHYSICAL_TARGET_INLINE_"
INLINE_DIGEST = INLINE_PREFIX + "SHA256"
MAX_INLINE_CHUNKS = 64
MAX_INLINE_CHARS = 8192


def _id(value):
    """Normalize only explicit positive, numeric IDs."""
    text = str(value) if isinstance(value, (str, int)) and not isinstance(value, bool) else ""
    return text.lstrip("0") if text.isascii() and text.isdecimal() and text.strip("0") else None


def _number(value):
    return (isinstance(value, (int, float)) and not isinstance(value, bool)
            and math.isfinite(value))


def _short_text(value):
    return value if isinstance(value, str) and len(value) <= 120 else None


def _scored_row(row, metrics, benchmarks, snapshot):
    if not isinstance(row, dict):
        return None
    position = _short_text(row.get("pos"))
    club = _short_text(row.get("club"))
    matches = row.get("matches")
    entries = row.get("metrics")
    refs = benchmarks.get(position)
    score = row.get("score")
    if (not club or not position or not isinstance(refs, dict) or not isinstance(entries, dict)
            or type(matches) is not int or matches < 1 or not _number(score)):
        return None
    breakdown = []
    for metric in metrics:
        key = metric["key"]
        entry, ref = entries.get(key), refs.get(key)
        if not isinstance(entry, dict) or not isinstance(ref, dict):
            return None
        value, points = entry.get("value"), entry.get("score")
        mean, target = ref.get("mean"), ref.get("target")
        if not all(_number(n) for n in (value, points, mean, target)) or target <= mean or value < 0:
            return None
        breakdown.append({**metric, "value": value, "score": points,
                          "mean": mean, "target": target, "target_met": value >= target})
    return {"club": club, "pos": position, "matches": matches, "score": score,
            "targets_met": sum(m["target_met"] for m in breakdown), "metrics": breakdown,
            "date_from": _short_text(row.get("date_from") or snapshot.get("data_from")),
            "date_to": _short_text(row.get("date_to") or snapshot.get("data_to")),
            "min_filtered_minutes": snapshot.get("min_filtered_minutes")
            if _number(snapshot.get("min_filtered_minutes")) else None}


def _index_snapshot(snapshot, strict=False):
    """Only honor manually verified identity fields emitted by the exporter."""
    if not isinstance(snapshot, dict) or snapshot.get("scale") != SCALE:
        raise ValueError("invalid physical target score scale")
    if snapshot.get("version") != SNAPSHOT_VERSION or snapshot.get("source") != SOURCE_LABEL:
        raise ValueError("unsupported physical snapshot provenance")
    raw_metrics = snapshot.get("metrics")
    benchmarks = snapshot.get("benchmarks")
    rows = snapshot.get("rows")
    if not isinstance(raw_metrics, list) or len(raw_metrics) != 7 or not isinstance(benchmarks, dict) or not isinstance(rows, list):
        raise ValueError("invalid physical target score snapshot")
    metrics = []
    for metric in raw_metrics:
        if not isinstance(metric, dict):
            raise ValueError("invalid physical metric")
        key, label, unit = (_short_text(metric.get(field)) for field in ("key", "label", "unit"))
        weight = metric.get("weight")
        if not key or not label or not unit or not _number(weight) or weight < 0:
            raise ValueError("invalid physical metric")
        metrics.append({"key": key, "label": label, "unit": unit, "weight": weight})
    total_weight = sum(m["weight"] for m in metrics)
    if len({m["key"] for m in metrics}) != 7 or not any(math.isclose(total_weight, n) for n in (1, 100)):
        raise ValueError("invalid physical metric weights")
    if strict and {m["key"] for m in metrics} != METRIC_KEYS:
        raise ValueError("invalid physical metric names")
    for metric in metrics:
        metric["weight"] *= 100 / total_weight
    by_canonical, by_impect = {}, {}
    for row in rows:
        if not isinstance(row, dict):
            continue
        canonical, impect = _id(row.get("player_id")), _id(row.get("impect_player_id"))
        if not (canonical or impect):
            continue
        result = _scored_row(row, metrics, benchmarks, snapshot)
        if result is None:
            if strict:
                raise ValueError("invalid verified row in physical snapshot")
            continue
        if canonical:
            by_canonical.setdefault(canonical, []).append((canonical, impect, result))
        if impect:
            by_impect.setdefault(impect, []).append((canonical, impect, result))
    if strict and not (by_canonical or by_impect):
        raise ValueError("physical snapshot has no verified rows")
    return by_canonical, by_impect


@lru_cache(maxsize=2)
def _load_file(filename, _mtime_ns, _size):
    return _index_snapshot(json.loads(Path(filename).read_text(encoding="utf-8")))


def _log_loaded(source, index):
    canonical, impect = index
    logger.info("Physical target %s snapshot loaded: %d canonical and %d provider IDs",
                source, len(canonical), len(impect))


def _read_bucket_snapshot(env, key):
    # Share the existing SDK configuration and credentials; no public URL or presigned URL is made.
    from services.data_scores import DataScores

    client, bucket = DataScores(env)._client()
    response = client.get_object(Bucket=bucket, Key=key)
    body = response["Body"]
    try:
        if response.get("ContentLength", 0) > MAX_SNAPSHOT_BYTES:
            raise ValueError("physical snapshot exceeds the size limit")
        data = body.read(MAX_SNAPSHOT_BYTES + 1)
        if len(data) > MAX_SNAPSHOT_BYTES:
            raise ValueError("physical snapshot exceeds the size limit")
        return _index_snapshot(json.loads(data), strict=True)
    finally:
        body.close()


def _access_or_object_removed(exc):
    # Fail closed on deletion, bad credentials, or a revoked permission (rather than serving stale data).
    response = getattr(exc, "response", {})
    code = str(response.get("Error", {}).get("Code", ""))
    status = response.get("ResponseMetadata", {}).get("HTTPStatusCode")
    return status in (400, 401, 403, 404) or code in {
        "AccessDenied", "NoSuchKey", "NoSuchBucket", "InvalidAccessKeyId", "ExpiredToken", "InvalidToken",
    }


class _BucketSnapshot:
    def __init__(self):
        self._lock = Lock()
        self._source = None
        self._index = None
        self._loaded_at = 0
        self._next_check = 0

    def current(self, env, key):
        source = (key, env.get("DATA_SCORES_BUCKET"), env.get("DATA_SCORES_ENDPOINT"),
                  env.get("DATA_SCORES_REGION"))
        with self._lock:
            now = time.monotonic()
            if source != self._source:
                self._source = source
                self._index = None
                self._loaded_at = self._next_check = 0
            if now >= self._next_check:
                try:
                    # Replace the index only after reading and validating one complete S3 object.
                    index = _read_bucket_snapshot(env, key)
                    self._index = index
                    _log_loaded("bucket", index)
                    self._loaded_at = time.monotonic()
                    self._next_check = self._loaded_at + REFRESH_SECONDS
                except Exception as exc:
                    if _access_or_object_removed(exc):
                        self._index = None
                    self._next_check = time.monotonic() + RETRY_SECONDS
                    logger.warning("Physical target bucket refresh failed: %s", type(exc).__name__)
            if self._index is not None and time.monotonic() - self._loaded_at <= MAX_STALE_SECONDS:
                return self._index
            return None


_bucket_snapshot = _BucketSnapshot()


@lru_cache(maxsize=1)
def _index_inline(expected_sha, chunks):
    compressed = base64.b64decode("".join(chunks), validate=True)
    if not hmac.compare_digest(hashlib.sha256(compressed).hexdigest(), expected_sha):
        raise ValueError("physical inline batch digest mismatch")
    with gzip.GzipFile(fileobj=io.BytesIO(compressed), mode="rb") as stream:
        data = stream.read(MAX_SNAPSHOT_BYTES + 1)
    if len(data) > MAX_SNAPSHOT_BYTES:
        raise ValueError("physical inline snapshot exceeds the size limit")
    snapshot = json.loads(data)
    if not isinstance(snapshot, dict) or set(snapshot) - {
        "version", "source", "scale", "metrics", "benchmarks", "rows",
        "data_from", "data_to", "min_filtered_minutes",
    }:
        raise ValueError("invalid inline physical snapshot fields")
    rows = snapshot.get("rows")
    if not isinstance(rows, list) or any(not isinstance(row, dict) or set(row) - {
        "player_id", "impect_player_id", "club", "pos", "matches", "score", "metrics",
        "date_from", "date_to", "targets_met", "target_met", "early_sample",
    } or not (_id(row.get("player_id")) or _id(row.get("impect_player_id"))) for row in rows):
        raise ValueError("inline physical feed requires only verified summary rows")
    metric_definitions, benchmarks = snapshot.get("metrics"), snapshot.get("benchmarks")
    if not isinstance(metric_definitions, list) or any(
        not isinstance(item, dict) or set(item) - {"key", "label", "unit", "weight"} for item in metric_definitions
    ) or not isinstance(benchmarks, dict) or any(
        not isinstance(group, dict) or set(group) != METRIC_KEYS or any(
            not isinstance(item, dict) or set(item) - {"mean", "sd", "target"} for item in group.values()
        ) for group in benchmarks.values()
    ):
        raise ValueError("invalid inline physical benchmarks")
    for row in rows:
        metrics = row.get("metrics")
        if not isinstance(metrics, dict) or set(metrics) != METRIC_KEYS or any(
            not isinstance(entry, dict) or set(entry) - {"value", "score", "target_met"}
            for entry in metrics.values()
        ):
            raise ValueError("invalid inline physical metric values")
    index = _index_snapshot(snapshot, strict=True)
    _log_loaded("inline", index)
    return index


_inline_lock = Lock()


def _inline_from_env(env):
    digest = env.get(INLINE_DIGEST)
    if not isinstance(digest, str) or not re.fullmatch(r"[0-9a-f]{64}", digest):
        raise ValueError("invalid inline physical digest")
    numbered = sorted(name[len(INLINE_PREFIX):] for name in env
                      if name.startswith(INLINE_PREFIX) and name != INLINE_DIGEST)
    if not numbered or len(numbered) > MAX_INLINE_CHUNKS or numbered != [
        f"{index:02d}" for index in range(1, 1 + len(numbered))
    ]:
        raise ValueError("invalid inline physical chunks")
    chunks = tuple(env[INLINE_PREFIX + i] for i in numbered)
    if any(not isinstance(chunk, str) or not 0 < len(chunk) <= MAX_INLINE_CHARS for chunk in chunks):
        raise ValueError("invalid inline physical chunk size")
    with _inline_lock:
        return _index_inline(digest, chunks)


def warm_inline_snapshot(env=os.environ):
    """Best-effort, local-only warmup. Do not access the bucket or a volume."""
    if env.get("PHYSICAL_TARGET_BUCKET_KEY") or env.get("PHYSICAL_TARGET_FILE"):
        return
    if not any(name.startswith(INLINE_PREFIX) for name in env):
        return
    try:
        _inline_from_env(env)
    except Exception as exc:
        logger.warning("Physical target inline warmup failed: %s", type(exc).__name__)


def target_for_player(cafc_player_id, impect_player_id, env=os.environ):
    filename = env.get("PHYSICAL_TARGET_FILE")
    key = env.get("PHYSICAL_TARGET_BUCKET_KEY")
    inline = any(name.startswith(INLINE_PREFIX) for name in env) if not key else False
    if not (filename or key or inline):
        return {"available": False, "reason": "not_configured", "rows": []}
    try:
        if key:
            if not S3_KEY_PATTERN.fullmatch(key):
                raise ValueError("invalid physical snapshot object key")
            index = _bucket_snapshot.current(env, key)
            if index is None:
                return {"available": False, "reason": "source_unavailable", "rows": []}
        elif inline:
            if filename:
                raise ValueError("configure either inline physical data or local file, not both")
            index = _inline_from_env(env)
        else:
            path = Path(filename)
            if not path.is_absolute():
                raise ValueError("PHYSICAL_TARGET_FILE must be absolute")
            stat = path.stat()
            index = _load_file(str(path), stat.st_mtime_ns, stat.st_size)
        canonical, impect = _id(cafc_player_id), _id(impect_player_id)
        by_canonical, by_impect = index
        matched = {}
        for row_canonical, row_impect, row in by_canonical.get(canonical, []) + by_impect.get(impect, []):
            # Never accept a match that contradicts the other available verified ID.
            if (canonical and row_canonical and row_canonical != canonical) or (
                    impect and row_impect and row_impect != impect):
                continue
            matched[id(row)] = row
        rows = sorted(matched.values(), key=lambda row: (-row["matches"], row["pos"], row["club"]))
        result = {"available": bool(rows), "reason": None if rows else "no_verified_match", "rows": rows}
        if rows:
            result["source"] = SOURCE_LABEL
        return result
    except (OSError, ValueError, TypeError, OverflowError, EOFError, binascii.Error, zlib.error) as exc:
        logger.warning("Physical target snapshot unavailable: %s", type(exc).__name__)
        return {"available": False, "reason": "source_unavailable", "rows": []}
