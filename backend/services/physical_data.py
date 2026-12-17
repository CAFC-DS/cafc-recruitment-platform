"""Role-gated player physical data from two distinct sources.

The new score is opt-in via PHYSICAL_TARGET_FILE, an absolute path to
a server-only scored sidecar. Never serve that file or fall back to player names.
The existing SkillCorner score is read from the private Scout app snapshot.
"""
import json
import logging
import math
import os
from functools import lru_cache
from pathlib import Path

logger = logging.getLogger(__name__)

SCALE = {"championship_average": 100, "charlton_target": 110}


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
    legacy = row.get("legacy")
    if not isinstance(legacy, dict) or not _number(legacy.get("score")):
        legacy = None
    else:
        legacy = {"score": legacy["score"], "position": _short_text(legacy.get("position")),
                  "season": _short_text(legacy.get("season")), "league": _short_text(legacy.get("league")),
                  "matches": legacy.get("matches") if type(legacy.get("matches")) is int and legacy["matches"] > 0 else None}
    return {"club": club, "pos": position, "matches": matches, "score": score, "legacy": legacy,
            "targets_met": sum(m["target_met"] for m in breakdown), "metrics": breakdown,
            "date_from": _short_text(row.get("date_from") or snapshot.get("data_from")),
            "date_to": _short_text(row.get("date_to") or snapshot.get("data_to")),
            "min_filtered_minutes": snapshot.get("min_filtered_minutes")
            if _number(snapshot.get("min_filtered_minutes")) else None}


def _index_snapshot(snapshot):
    """Only honor manually verified identity fields emitted by the exporter."""
    if not isinstance(snapshot, dict) or snapshot.get("scale") != SCALE:
        raise ValueError("invalid physical target score scale")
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
        if not key or not label or not unit or not _number(weight) or weight <= 0:
            raise ValueError("invalid physical metric")
        metrics.append({"key": key, "label": label, "unit": unit, "weight": weight})
    total_weight = sum(m["weight"] for m in metrics)
    if len({m["key"] for m in metrics}) != 7 or not any(math.isclose(total_weight, n) for n in (1, 100)):
        raise ValueError("invalid physical metric weights")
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
            continue
        if canonical:
            by_canonical.setdefault(canonical, []).append((canonical, impect, result))
        if impect:
            by_impect.setdefault(impect, []).append((canonical, impect, result))
    return by_canonical, by_impect


@lru_cache(maxsize=2)
def _load_file(filename, _mtime_ns, _size):
    return _index_snapshot(json.loads(Path(filename).read_text(encoding="utf-8")))


def target_for_player(cafc_player_id, impect_player_id, env=os.environ):
    filename = env.get("PHYSICAL_TARGET_FILE")
    if not filename:
        return {"available": False, "reason": "not_configured", "rows": []}
    try:
        path = Path(filename)
        if not path.is_absolute():
            raise ValueError("PHYSICAL_TARGET_FILE must be absolute")
        stat = path.stat()
        canonical, impect = _id(cafc_player_id), _id(impect_player_id)
        by_canonical, by_impect = _load_file(str(path), stat.st_mtime_ns, stat.st_size)
        matched = {}
        for row_canonical, row_impect, row in by_canonical.get(canonical, []) + by_impect.get(impect, []):
            # Never accept a match that contradicts the other available verified ID.
            if (canonical and row_canonical and row_canonical != canonical) or (
                    impect and row_impect and row_impect != impect):
                continue
            matched[id(row)] = row
        rows = sorted(matched.values(), key=lambda row: (-row["matches"], row["pos"], row["club"]))
        return {"available": bool(rows), "reason": None if rows else "no_verified_match", "rows": rows}
    except (OSError, ValueError, TypeError, OverflowError) as exc:
        logger.warning("Physical target snapshot unavailable: %s", type(exc).__name__)
        return {"available": False, "reason": "source_unavailable", "rows": []}


def parse_legacy_physical(payload):
    """Player/position/season SkillCorner summaries; ignore optional malformed rows."""
    rows = payload.get("rows") if isinstance(payload, dict) else None
    if not isinstance(rows, dict):
        return {}
    by_player = {}
    for row_key, row in rows.items():
        if not isinstance(row, dict) or row.get("position_basis") == "secondary_all_matches":
            continue
        key_id = _id(row_key.split("|", 1)[0]) if isinstance(row_key, str) and "|" in row_key else None
        raw_id = row.get("player_id")
        # pandas keeps missing IDs in float columns; packaged sidecar keys are lossless integers.
        if isinstance(raw_id, float) and raw_id.is_integer():
            raw_id = int(raw_id)
        row_id = _id(raw_id)
        if key_id and row_id and key_id != row_id:
            continue
        player_id = key_id or row_id
        score, position, season, matches = (row.get(key) for key in ("physical", "pos", "season", "matches"))
        if not player_id or not _number(score) or not _short_text(position) or not _short_text(season):
            continue
        by_player.setdefault(int(player_id), []).append({
            "score": score, "position": position, "season": season,
            "club": _short_text(row.get("club")), "league": _short_text(row.get("league")),
            "matches": int(matches) if _number(matches) and matches > 0 and int(matches) == matches else None,
        })
    def recency(row):
        # Calendar-year seasons (2026) and split seasons (26/27) are both present.
        # Sort by starting year, then count the longer split season as newer.
        parts = row["season"].split("/")
        year = int(parts[0]) if parts[0].isdigit() else 0
        return (year + 2000 if 0 < year < 100 else year, len(parts), row["matches"] or 0)
    for entries in by_player.values():
        entries.sort(key=recency, reverse=True)
    return by_player
