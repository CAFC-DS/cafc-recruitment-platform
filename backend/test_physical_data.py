import json
import unittest
from pathlib import Path
from types import SimpleNamespace
from unittest.mock import patch

from services.physical_data import SCALE, _index_snapshot, _load_file, parse_legacy_physical, target_for_player


def snapshot(rows):
    metrics = [
        dict(key=str(i), label="Fixture metric " + str(i), unit="m" if i < 4 else "count", weight=1 / 7)
        for i in range(7)
    ]
    return {"scale": SCALE, "metrics": metrics, "benchmarks": {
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

    def test_legacy_skillcorner_remains_separate_and_latest_first(self):
        old = parse_legacy_physical({"rows": {
            "a": dict(player_id=23, pos="fbwb", season="25/26", matches=14, physical=107),
            "23|Championship|26/27|fbwb": dict(player_id=23.0, pos="fbwb", season="26/27", matches=12.0, physical=109),
            "c": dict(player_id=23, pos="winger", season="26/27", matches=12, physical=115, position_basis="secondary_all_matches"),
            "d": dict(player_id=83, pos="fbwb", season="26/27", matches=1, physical=None),
        }})
        self.assertEqual([r["score"] for r in old[23]], [109, 107])
        self.assertNotIn(83, old)


if __name__ == "__main__":
    unittest.main()
