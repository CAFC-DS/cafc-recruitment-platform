"""GBE and ESC pills from FMDB records: the approved rules, FMDB disagreement, and the GBE breakdown."""
import json
import os
import sys
from datetime import date
from unittest.mock import MagicMock

import pytest

sys.path.insert(0, os.path.dirname(os.path.dirname(os.path.abspath(__file__))))
from services.fmdb_eligibility import FmdbEligibility, esc_pill, gbe_pill, gbe_sections, summarise

TODAY = date(2026, 12, 18)


def rec(status="FAIL", points=0, qualified=False, exemption=None, band=6, country="Netherlands", second=None,
        esc_status="NOT_ELIGIBLE", criteria=(), dob="2004-02-04", esc_reason=None):
    return {
        "gbe": {"status": status, "qualified": qualified, "exemptionReason": exemption,
                "accuracy": {"level": "HIGH", "percentage": 100},
                "detail": {"status": {"totalPoints": None if status == "EXEMPT" else points, "maxPoints": 60,
                                      "period": "2027-Winter"}}},
        "esc": {"status": esc_status, "reason": esc_reason, "criteria": list(criteria)},
        "country": country, "second_country": second, "band": band, "competition": "Eredivisie", "dob": dob,
    }


def crit(key="domesticSeniorCompetition", applies=True, met=False, matches=0, required=5):
    return {"key": key, "applies": applies, "met": met, "matches": matches, "requiredMatches": required}


@pytest.mark.parametrize("kwargs, key", [
    (dict(status="EXEMPT", exemption="nationality", country="Scotland"), "exempt"),
    (dict(status="EXEMPT", exemption="residency", country="Brazil"), "exempt"),
    (dict(status="FAIL", country="Portugal", second="England"), "exempt"),          # second nationality counts
    (dict(status="FAIL", country="Republic of Ireland"), "exempt"),                 # FMDB's name for Ireland
    (dict(status="PASS", points=15), "pass"),
    (dict(status="AUTO_PASS", points=10, qualified=True), "pass"),                  # qualified with < 15 points
    (dict(status="PANEL", points=12), "borderline"),
    (dict(status="PANEL", points=14, band=4), "borderline"),
    (dict(status="FAIL", points=3, band=3), "borderline"),                          # low points, Band 1-3 league
    (dict(status="PANEL", points=11, band=4), "unlikely"),
    (dict(status="FAIL", points=0, band=6), "unlikely"),
])
def test_gbe_rules_first_match_wins(kwargs, key):
    assert gbe_pill(rec(**kwargs))["key"] == key


def test_no_gbe_pill_without_gbe_data():
    assert gbe_pill({"gbe": None}) is None
    assert gbe_pill({"gbe": {"status": None}}) is None


def test_disagreement_mark_follows_fmdb_status():
    agree = gbe_pill(rec(status="PANEL", points=14, band=2))
    assert not agree["disagrees"] and agree["fmdb_label"] == "Panel"
    panel_low = gbe_pill(rec(status="PANEL", points=10, band=4))   # FMDB's panel starts at 10, ours at 12
    assert panel_low["key"] == "unlikely" and panel_low["disagrees"]
    fail_band = gbe_pill(rec(status="FAIL", points=4, band=2))
    assert fail_band["key"] == "borderline" and fail_band["disagrees"]
    british = gbe_pill(rec(status="FAIL", country="Spain", second="Wales"))
    assert british["key"] == "exempt" and british["disagrees"]


def test_gbe_hover_gives_points_band_and_accuracy():
    lines = gbe_pill(rec(status="PANEL", points=14, band=2))["lines"]
    assert lines == ["14 of 60 points (15 to pass)", "Eredivisie · Band 2", "FMDB accuracy: High (100%)"]
    exempt = gbe_pill(rec(status="EXEMPT", exemption="nationality", country="Scotland", band=5))["lines"]
    assert exempt[0] == "FMDB exemption: British or Irish nationality" and "Nationality: Scotland" in exempt


def test_esc_pass_possible_and_unlikely():
    met = rec(status="PASS", points=20, esc_status="ELIGIBLE", criteria=[crit(met=True, matches=9)])
    assert esc_pill(met, gbe_pill(met), TODAY)["key"] == "pass"
    part = rec(esc_status="NOT_ELIGIBLE", criteria=[crit(matches=3)])
    pill = esc_pill(part, gbe_pill(part), TODAY)
    assert pill["key"] == "possible" and pill["lines"][0] == "Partly: 5 domestic senior matches, 3 of 5"
    young = rec(esc_status="NOT_ELIGIBLE", band=5, dob="2005-01-01")
    assert esc_pill(young, gbe_pill(young), TODAY)["key"] == "possible"
    old_band6 = rec(esc_status="NOT_ELIGIBLE", band=6, dob="2005-01-01")
    assert esc_pill(old_band6, gbe_pill(old_band6), TODAY)["key"] == "unlikely"
    # A criterion that does not apply to him is ignored even when met.
    na = rec(esc_status="NOT_ELIGIBLE", criteria=[crit(applies=False, met=True, matches=6)])
    assert esc_pill(na, gbe_pill(na), TODAY)["key"] == "unlikely"


def test_no_esc_pill_when_esc_does_not_apply():
    r = rec(esc_status="NOT_APPLICABLE", dob="1998-12-05", band=1, criteria=[crit(met=True, matches=6)],
            esc_reason="Not a Youth Player: ESC only applies to players born on or after 2003-01-01")
    assert esc_pill(r, gbe_pill(r), TODAY) is None


def test_no_esc_pill_when_exempt_or_no_esc_status():
    exempt = rec(status="EXEMPT", exemption="nationality", country="England", esc_status="EXEMPT")
    assert esc_pill(exempt, gbe_pill(exempt), TODAY) is None
    second = rec(status="FAIL", country="Ghana", second="England", esc_status="ELIGIBLE", criteria=[crit(met=True)])
    assert esc_pill(second, gbe_pill(second), TODAY) is None
    none = rec(esc_status=None)
    assert esc_pill(none, gbe_pill(none), TODAY) is None


DETAIL = {
    "accuracy": {"level": "LOW", "percentage": 76}, "status": "PANEL", "qualified": False, "exemptionReason": None,
    "detail": {
        "internationalAppearances": {"appearances": 0, "totalCompetitiveFixtures": 0, "competitivePercentage": 0,
                                     "fifaRanking": 60, "maxPoints": 10, "pointsAwarded": 0},
        "domesticMinutes": {"band": "Band 2", "maxPoints": 12, "percentageOfAvailableMinutes": 39, "pointsAwarded": 4,
                            "totalAppearances": 13, "totalAvailableMinutes": 2889, "totalMinutesPlayed": 1117},
        "continentalMinutes": {"band": "Band 2", "maxPoints": 10, "percentageOfAvailableMinutes": 21, "pointsAwarded": 0,
                               "totalAppearances": 3, "totalAvailableMinutes": 1144, "totalMinutesPlayed": 200},
        "currentClub": {"league": {"band": "Band 2", "name": "Eredivisie"}, "maxPoints": 12, "pointsAwarded": 10},
        "lastClub": {"continentalProgression": {"competition": None, "maxPoints": 10, "pointsAwarded": 0},
                     "league": {"band": "Band 2", "name": "Eredivisie"},
                     "leaguePosition": {"maxPoints": 6, "pointsAwarded": 0, "position": 13},
                     "maxPoints": 16, "pointsAwarded": 0},
        "player": {"currentClub": "AZ"},
        "status": {"maxPoints": 60, "outcome": "Panel", "period": "2027-Winter", "reason": None, "totalPoints": 14},
    },
}


def test_gbe_sections_follow_fmdb_layout_with_points_per_line_and_section():
    sections = gbe_sections(DETAIL)
    assert [(s["key"], s["points"], s["max"]) for s in sections] == [
        ("international", 0, 10), ("domestic", 4, 12), ("continental", 0, 10), ("current_club", 10, 12),
        ("last_club", 0, 16)]
    assert sum(s["max"] for s in sections) == 60
    domestic = sections[1]["lines"][0]
    assert domestic["value"] == "1,117 of 2,889 minutes (39%)" and domestic["points"] == 4 and domestic["max"] == 12
    last = sections[4]["lines"]
    assert last[0]["value"] == "13th in Eredivisie (Band 2)" and last[0]["max"] == 6
    assert last[1]["value"] == "No continental competition" and last[1]["max"] == 10


def test_summarise_detail_reports_total_and_checks_sections_add_up():
    r = rec(status="PANEL", points=14, band=2)
    r["gbe"] = DETAIL
    out = summarise(r, TODAY, detail=True)
    assert out["gbe"]["key"] == "borderline"
    b = out["breakdown"]
    assert b["total"] == 14 and b["pass_mark"] == 15 and b["max"] == 60 and b["sections_match_total"]
    assert b["club"] == "AZ" and b["accuracy"] == "Low (76%)"


def test_reader_is_off_without_a_schema_and_never_queries():
    reader = FmdbEligibility(schema="", links_table="", snapshot_file="")
    cursor = MagicMock()
    assert reader.for_players(cursor, [1, 2]) == {} and reader.for_player(cursor, 1) is None
    cursor.execute.assert_not_called()


def test_reader_rejects_unsafe_names():
    with pytest.raises(ValueError):
        FmdbEligibility(schema="FMDB; DROP TABLE X", links_table="")


def test_reader_batches_one_query_and_caches():
    reader = FmdbEligibility(schema="FMDB_RAW_DEV", links_table="CAFC_DB.DEV.LINKS")
    r = rec(status="PASS", points=20, band=1)
    cursor = MagicMock()
    cursor.fetchall.return_value = [("impect", 90, "99", "Player", json.dumps(r["gbe"]), json.dumps(r["esc"]), "Italy",
                                     None, "1", "Serie A", "2004-02-04")]
    keys = [reader.row_key(None, 90), reader.row_key(8, 80), reader.row_key(None, None)]
    first = reader.for_players(cursor, keys)
    assert set(first) == {("impect", 90)} and first[("impect", 90)]["gbe"]["key"] == "pass"
    sql, params = cursor.execute.call_args[0]
    assert "CAFC_DB.FMDB_RAW_DEV.PLAYERS" in sql and "CAFC_DB.DEV.LINKS" in sql
    assert "CAFC_DB.CORE.PLAYER_IDENTITIES" in sql and "SOURCE_SYSTEM = 'IMPECT'" in sql
    assert json.loads(params[0]) == [["cafc", 8], ["impect", 90]]
    assert reader.for_players(cursor, keys) == first
    assert cursor.execute.call_count == 1  # both keys cached, the unlinked one too


def test_row_key_prefers_the_cafc_id():
    assert FmdbEligibility.row_key(7, 70) == ("cafc", 7)
    assert FmdbEligibility.row_key(None, 70) == ("impect", 70)
    assert FmdbEligibility.row_key(None, None) is None


def test_snapshot_serves_pills_by_cafc_and_impect_id(tmp_path):
    import gzip
    path = tmp_path / "snap.ndjson.gz"
    lewis = summarise(rec(status="PANEL", points=14, band=2), TODAY, detail=True)
    other = summarise(rec(status="EXEMPT", exemption="nationality", country="Scotland"), TODAY, detail=True)
    with gzip.open(path, "wt", encoding="utf-8") as f:
        f.write(json.dumps({"built_at": "2026-12-18T15:00:00+00:00", "source": "test", "players": 2}) + "\n")
        f.write(f"7\t70,71\t{json.dumps(lewis)}\n8\t\t{json.dumps(other)}\n")
    reader = FmdbEligibility(schema="", links_table="", snapshot_file=str(path))
    cursor = MagicMock()
    assert reader.enabled
    profile = reader.for_player(cursor, 7)
    assert profile["gbe"]["key"] == "borderline" and profile["breakdown"]["total"] == 14
    assert profile["as_of"] == "2026-12-18T15:00:00+00:00"
    rows = reader.for_players(cursor, [("impect", 71), ("cafc", 8), ("impect", 99)])
    assert set(rows) == {("impect", 71), ("cafc", 8)}
    assert rows[("impect", 71)]["gbe"]["key"] == "borderline" and rows[("impect", 71)]["breakdown"] is None
    assert rows[("cafc", 8)]["gbe"]["key"] == "exempt"
    cursor.execute.assert_not_called()  # the snapshot needs no Snowflake


def test_live_schema_wins_over_the_snapshot(tmp_path):
    path = tmp_path / "snap.ndjson.gz"
    path.write_bytes(b"")
    assert FmdbEligibility(schema="FMDB_RAW", links_table="", snapshot_file=str(path)).snapshot is None


def test_snapshot_from_a_bucket_reloads_only_on_a_new_upload(tmp_path):
    import gzip, io
    from services.fmdb_eligibility import FmdbSnapshot

    def blob(points):
        out = summarise(rec(status="PANEL", points=points, band=2), TODAY, detail=True)
        return gzip.compress((json.dumps({"built_at": f"b{points}", "players": 1}) + "\n"
                              + f"7\t70\t{json.dumps(out)}\n").encode())

    class Bucket:
        tag, data, fetches = "a", blob(12), 0

        def etag(self):
            return self.tag

        def fetch(self):
            Bucket.fetches += 1
            return io.BytesIO(self.data)

    bucket = Bucket()
    snap = FmdbSnapshot(bucket)
    assert snap.get(("impect", 70))["gbe"]["points"] == 12
    snap._refresh()  # same upload: not fetched again
    assert Bucket.fetches == 1
    bucket.tag, bucket.data = "b", blob(14)
    snap._refresh()
    assert snap.get(("cafc", 7))["gbe"]["points"] == 14 and snap.meta["built_at"] == "b14"


def test_snapshot_that_cannot_load_serves_nothing():
    from services.fmdb_eligibility import FmdbSnapshot

    class Broken:
        def etag(self):
            raise OSError("bucket down")

    assert FmdbSnapshot(Broken()).get(("cafc", 7)) is None


def test_pills_carry_the_users_names_and_rules():
    out = summarise(rec(status="FAIL", points=4, band=6, esc_status="NOT_ELIGIBLE", dob="2006-01-01",
                        criteria=[{"key": "domesticSeniorCompetition", "applies": True, "met": False,
                                   "matches": 2, "requiredMatches": 5}]), TODAY)
    assert out["gbe"]["label"] == "GBE Unlikely" and out["gbe"]["rule"] == "FMDB 0-11"
    assert out["esc"]["label"] == "ESC Borderline"
    assert out["esc"]["rule"].startswith("Ticks part of the criteria")


def test_an_older_snapshot_is_served_with_todays_names(tmp_path):
    import gzip
    old = summarise(rec(status="FAIL", points=4, band=6), TODAY, detail=True)
    old["esc"] = {"key": "possible", "label": "ESC Route Possible", "lines": [], "fmdb_status": "NOT_ELIGIBLE"}
    old["gbe"].pop("rule", None)
    path = tmp_path / "old.ndjson.gz"
    with gzip.open(path, "wt", encoding="utf-8") as f:
        f.write(json.dumps({"built_at": "old", "players": 1}) + "\n" + f"7\t\t{json.dumps(old)}\n")
    got = FmdbEligibility(schema="", links_table="", snapshot_file=str(path)).for_player(MagicMock(), 7)
    assert got["esc"]["label"] == "ESC Borderline" and got["gbe"]["rule"] == "FMDB 0-11"
