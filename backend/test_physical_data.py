import base64
import gzip
import hashlib
import json
import unittest
from io import BytesIO
from pathlib import Path
from types import SimpleNamespace
from unittest.mock import Mock, patch

from services import physical_data as physical
from services.physical_data import SCALE, _index_snapshot, _load_file, target_for_player


def snapshot(rows):
    metrics = [
        dict(key=str(i), label="Fixture metric " + str(i), unit="m" if i < 4 else "count", weight=1 / 7)
        for i in range(7)
    ]
    return {"version": physical.SNAPSHOT_VERSION, "source": physical.SOURCE_LABEL,
            "scale": SCALE, "metrics": metrics, "benchmarks": {
        "RB/RWB": {m["key"]: {"mean": 10, "target": 11, "sd": 1} for m in metrics},
    }, "data_to": "2026-10-04", "min_filtered_minutes": 80, "rows": rows}


def row(**fields):
    return {"name": "Not an identity key", "club": "Example FC", "pos": "RB/RWB",
            "matches": 8, "score": 110, "targets_met": 99,
            "metrics": {str(i): {"value": 11 if i < 3 else 10, "score": 111.1} for i in range(7)},
            **fields}


class PhysicalDataTest(unittest.TestCase):
    def match(self, rows, canonical=None, impect=None):
        _load_file.cache_clear()
        with patch.object(Path, "stat", return_value=SimpleNamespace(st_mtime_ns=100, st_size=500)), patch.object(
                Path, "read_text", return_value=json.dumps(snapshot(rows))):
            return target_for_player(canonical, impect, {"PHYSICAL_TARGET_FILE": "/private/physical.json"})

    def test_only_explicit_numeric_identifiers_can_match(self):
        result = self.match([row(player_id="001"), row(impect_player_id=12), row(name="123")], "1", 12)
        self.assertEqual(len(result["rows"]), 2)
        self.assertEqual(self.match([row(name="123", player_id=True)], 123, 1)["reason"], "no_verified_match")

    def test_dual_match_is_deduplicated_and_disagreement_is_rejected(self):
        result = self.match([row(player_id="1", impect_player_id="2")], 1, 2)
        self.assertEqual(len(result["rows"]), 1)
        self.assertEqual(self.match([row(player_id=2, impect_player_id=2)], 1, 2)["rows"], [])
        self.assertEqual(self.match([row(player_id=1, impect_player_id=1)], 1, 2)["rows"], [])

    def test_public_response_fields_include_numbers_not_private_identity(self):
        target = self.match([row(impect_player_id=2, ssi_player_id="private")], None, 2)["rows"][0]
        self.assertNotIn("ssi_player_id", target)
        self.assertNotIn("name", target)
        self.assertEqual(target["targets_met"], 3)
        self.assertEqual(target["date_to"], "2026-10-04")
        self.assertAlmostEqual(sum(m["weight"] for m in target["metrics"]), 100)

    def test_absent_malformed_and_unavailable_are_not_zero(self):
        self.assertEqual(target_for_player(1, None, {})["reason"], "not_configured")
        self.assertEqual(target_for_player(1, None, {"PHYSICAL_TARGET_FILE": "relative"})["reason"], "source_unavailable")
        self.assertEqual(self.match([row(player_id=1, score=None)], 1)["rows"], [])
        with self.assertRaises(ValueError):
            _index_snapshot({"scale": {"championship_average": 90, "charlton_target": 100}})



def production_snapshot():
    keys = sorted(physical.METRIC_KEYS)
    data = snapshot([])
    data["version"] = physical.SNAPSHOT_VERSION
    data["metrics"] = [dict(metric, key=key) for metric, key in zip(data["metrics"], keys)]
    data["benchmarks"]["RB/RWB"] = {key: {"mean": 10, "target": 11, "sd": 1} for key in keys}
    data["rows"].append({
        "player_id": 120, "impect_player_id": 95, "club": "Fixture FC", "pos": "RB/RWB",
        "matches": 5, "score": 110, "metrics": {key: {"value": 11, "score": 110} for key in keys},
    })
    return data


def inline_env(payload):
    compressed = gzip.compress(json.dumps(payload).encode("utf-8"), mtime=0)
    b64 = base64.b64encode(compressed).decode("ascii")
    digest = hashlib.sha256(compressed).hexdigest()
    env = {physical.INLINE_DIGEST: digest}
    for i, offset in enumerate(range(0, len(b64), 140), 1):
        env[physical.INLINE_PREFIX + f"{i:02d}"] = b64[offset:offset + 140]
    return env


class PhysicalTransportTest(unittest.TestCase):
    def setUp(self):
        physical._index_inline.cache_clear()
        self.cache = physical._BucketSnapshot()
        self.env = {"PHYSICAL_TARGET_BUCKET_KEY": "published/physical/physical_target.json",
                    "DATA_SCORES_BUCKET": "fixture"}

    def test_valid_inline_indexes_only_verified_players_and_logs_once(self):
        env = inline_env(production_snapshot())
        with self.assertLogs(physical.logger, level="INFO") as log:
            first = target_for_player(120, 95, env)
            self.assertEqual(target_for_player(None, 95, env), first)
            self.assertFalse(target_for_player(120, 96, env)["available"])
        self.assertEqual(len(log.output), 1)
        self.assertIn("1 canonical and 1 provider IDs", log.output[0])
        self.assertNotIn("120", log.output[0])
        self.assertNotIn("Fixture FC", log.output[0])
        self.assertNotIn(physical.INLINE_PREFIX, log.output[0])
        self.assertEqual(first["rows"][0]["score"], 110)
        self.assertNotIn("player_id", first["rows"][0])

    def test_startup_warms_inline_only_and_shares_request_cache(self):
        env = inline_env(production_snapshot())
        with patch.object(physical, "_read_bucket_snapshot") as bucket, self.assertLogs(
                physical.logger, level="INFO") as log:
            physical.warm_inline_snapshot({**env, **self.env})
            physical.warm_inline_snapshot({})
            physical.warm_inline_snapshot(env)
            self.assertTrue(target_for_player(120, 95, env)["available"])
            bucket.assert_not_called()
        self.assertEqual(len(log.output), 1)
        with self.assertLogs(physical.logger, level="WARNING") as failed:
            physical.warm_inline_snapshot({**env, physical.INLINE_DIGEST: "0" * 64})
        self.assertTrue(any("warmup failed" in line for line in failed.output))

    def test_inline_invalid_integrity_and_chunk_validation(self):
        env = inline_env(production_snapshot())
        pref = physical.INLINE_PREFIX
        for changed in (
            {**env, physical.INLINE_DIGEST: "0" * 64},
            {k: v for k, v in env.items() if k != pref + "01"},
            {**env, pref + "09": "AAAA"},
            {**env, pref + "01": "A" * (physical.MAX_INLINE_CHARS + 1)},
            {**env, pref + "01": "**"},
            {**env, "PHYSICAL_TARGET_FILE": "/local/duplicate.json"},
        ):
            self.assertEqual(target_for_player(120, 95, changed)["reason"], "source_unavailable")
        with patch.object(physical, "MAX_SNAPSHOT_BYTES", 5):
            self.assertEqual(target_for_player(120, 95, env)["reason"], "source_unavailable")

    def test_inline_rejects_names_unknown_version_and_unverified_identity(self):
        for field, value in (("name", "do not include"), ("ssi_player_id", "raw"), ("appearances", [])):
            snapshot = production_snapshot()
            snapshot["rows"][0][field] = value
            self.assertEqual(target_for_player(120, 95, inline_env(snapshot))["reason"], "source_unavailable")
        snapshot = production_snapshot()
        snapshot["version"] = "unrecognized"
        self.assertEqual(target_for_player(120, 95, inline_env(snapshot))["reason"], "source_unavailable")
        snapshot = production_snapshot()
        snapshot["rows"][0].pop("player_id")
        snapshot["rows"][0].pop("impect_player_id")
        self.assertEqual(target_for_player(120, 95, inline_env(snapshot))["reason"], "source_unavailable")

    def test_all_sources_require_skillcorner_provenance(self):
        good = production_snapshot()
        snapshot_without_source = dict(good)
        del snapshot_without_source["source"]
        cases = [
            {**good, "version": "ssi_championship_physical_v1"},
            {**good, "source": "SSI"},
            snapshot_without_source,
        ]
        for invalid in cases:
            with self.subTest(version=invalid.get("version"), source=invalid.get("source")):
                _load_file.cache_clear()
                with patch.object(Path, "stat", return_value=SimpleNamespace(st_mtime_ns=100, st_size=500)), patch.object(
                        Path, "read_text", return_value=json.dumps(invalid)):
                    result = target_for_player(120, 95, {"PHYSICAL_TARGET_FILE": "/private/physical.json"})
                    self.assertEqual(result["reason"], "source_unavailable")
                    self.assertNotIn("source", result)
                result = target_for_player(120, 95, inline_env(invalid))
                self.assertEqual(result["reason"], "source_unavailable")
                self.assertNotIn("source", result)
                body = BytesIO(json.dumps(invalid).encode("utf-8"))
                client = Mock()
                client.get_object.return_value = {"Body": body}
                with patch("services.data_scores.DataScores") as scores:
                    scores.return_value._client.return_value = (client, "fixture")
                    with self.assertRaisesRegex(ValueError, "unsupported physical snapshot provenance"):
                        physical._read_bucket_snapshot(self.env, self.env["PHYSICAL_TARGET_BUCKET_KEY"])
                self.assertTrue(body.closed)

    def test_skillcorner_source_is_only_returned_with_usable_linked_data(self):
        env = inline_env(production_snapshot())
        self.assertEqual(target_for_player(120, 95, env)["source"], "SkillCorner")
        self.assertNotIn("source", target_for_player(None, 91, env))

    def test_bucket_preferred_never_falls_through_on_failure(self):
        env = {**inline_env(production_snapshot()), **self.env}
        with patch.object(physical, "_bucket_snapshot", self.cache), patch.object(
                physical, "_read_bucket_snapshot", side_effect=RuntimeError("private data")):
            with self.assertLogs(physical.logger, level="WARNING") as log:
                self.assertEqual(target_for_player(120, 95, env)["reason"], "source_unavailable")
            self.assertNotIn("private data", "\n".join(log.output))
        self.assertEqual(target_for_player(120, 95, {
            **env, "PHYSICAL_TARGET_BUCKET_KEY": "published/latest.json",
        })["reason"], "source_unavailable")

    def test_bucket_refresh_stale_window_and_required_access(self):
        now = [10]
        first = _index_snapshot(production_snapshot(), strict=True)
        class Denied(Exception):
            response = {"Error": {"Code": "AccessDenied"}, "ResponseMetadata": {"HTTPStatusCode": 403}}
        key = self.env["PHYSICAL_TARGET_BUCKET_KEY"]
        with patch.object(physical.time, "monotonic", side_effect=lambda: now[0]), patch.object(
            physical, "_read_bucket_snapshot", side_effect=[first, ConnectionError(), Denied()]
        ) as loader:
            self.assertIs(self.cache.current(self.env, key), first)
            now[0] += 1
            self.assertIs(self.cache.current(self.env, key), first)
            self.assertEqual(loader.call_count, 1)
            now[0] += physical.REFRESH_SECONDS
            self.assertIs(self.cache.current(self.env, key), first)
            now[0] += physical.RETRY_SECONDS
            self.assertIsNone(self.cache.current(self.env, key))
        with patch.object(physical.time, "monotonic", side_effect=lambda: now[0]), patch.object(
            physical, "_read_bucket_snapshot", side_effect=[first, ConnectionError()]
        ):
            now[0] += physical.RETRY_SECONDS
            self.assertIs(self.cache.current(self.env, key), first)
            now[0] += physical.MAX_STALE_SECONDS + 1
            self.assertIsNone(self.cache.current(self.env, key))

    def test_bucket_reader_requests_one_private_object_and_closes_body(self):
        body = BytesIO(json.dumps(production_snapshot()).encode("utf-8"))
        client = Mock()
        client.get_object.return_value = {"Body": body}
        with patch("services.data_scores.DataScores") as scores:
            scores.return_value._client.return_value = (client, "fixture")
            index = physical._read_bucket_snapshot(self.env, self.env["PHYSICAL_TARGET_BUCKET_KEY"])
            client.get_object.assert_called_once_with(Bucket="fixture", Key="published/physical/physical_target.json")
            self.assertIn("120", index[0])
            self.assertTrue(body.closed)


if __name__ == "__main__":
    unittest.main()
