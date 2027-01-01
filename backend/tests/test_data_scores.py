"""Data scores: unpacking the packaged scout page, the CH bands, and who may read them."""
import asyncio
import base64
import gzip
import json
import os
import sys
from unittest.mock import MagicMock, patch

import pytest
from fastapi import HTTPException

sys.path.insert(0, os.path.dirname(os.path.dirname(os.path.abspath(__file__))))
import main
from services.data_scores import SIMILAR_LEAGUES, DataScores, band, band_name, parse_page

COLUMNS = ["id", "name", "club", "league", "season", "age", "min", "ch", "chLo", "chHi", "fc", "fcLo", "fcHi", "t", "rel", "relN"]


def blob(name, obj):
    """The way data-scoring python/package_scout.py embeds a blob."""
    text = base64.b64encode(gzip.compress(json.dumps(obj).encode())).decode()
    return f'<script type="application/octet-stream" id="d-{name}">{text}</script>'


def page(positions):
    meta = {"columns": COLUMNS, "positions": {p: {"label": p.upper()} for p in positions}}
    body = [blob("meta", meta), blob("league_view", {"leagues": []})]
    for p, rows in positions.items():  # rows -> columns, as packaged
        body.append(blob(p, [[r[i] for r in rows] for i in range(len(COLUMNS))]))
    return "<html>" + "".join(body) + "</html>"


ROWS = {
    "cb": [[7, "A", "Club A", "Championship", "24/25", 25, 3000, 110.4, 105, 115, 108, 100, 116, 2025.0, 109.0, 1],
           [7, "A", "Club B", "Championship", "25/26", 26, 900, 103.2, 96, 110, 104, 97, 112, 2026.0, 107.6, 2],
           [8, "B", "Club C", "League One", "25/26", 22, 2000, 91.5, 85, 98, 95, 88, 102, 2026.0, 93.0, 3]],
    "dm": [[7, "A", "Club B", "Championship", "25/26", 26, 1800, 117.0, 110, 123, 115, 107, 122, 2026.0, 112.5, 1]],
}


def test_parse_page_ignores_blobs_that_are_not_position_tables():
    # The scout page gained a d-physical blob (a plain dict) on 2026-11-04; future blobs must not break the read.
    html = page(ROWS).replace("</html>", blob("physical", {"meta": {"players": 1}, "rows": [[7, 1]]}) + blob("something_new", [1, 2, 3]) + "</html>")
    index = parse_page(html)
    assert sorted(index.by_player) == [7, 8]
    assert {row["position"] for row in index.rows(7)} == {"CB", "DM"}


def test_parse_page_reads_column_major_blobs_by_embedded_column_names():
    index = parse_page(page(ROWS))
    assert sorted(index.by_player) == [7, 8]
    assert [(r["position"], r["season"], r["ch"]) for r in index.rows(7)] == [("CB", "24/25", 110.4), ("CB", "25/26", 103.2), ("DM", "25/26", 117.0)]
    assert index.rows(8) == [{"season": "25/26", "t": 2026.0, "league": "League One", "club": "Club C", "min": 2000, "ch": 91.5,
                              "chLo": 85.0, "chHi": 98.0, "fc": 95.0, "fcLo": 88.0, "fcHi": 102.0, "rel": 93.0, "relN": 3,
                              "position": "CB"}]
    assert index.rows(999) == []


def test_missing_scores_come_back_as_none():
    rows = {"cb": [[9, "C", "Club D", "Championship", "26/27", 19, 120, None, None, None, 97.0, 90, 104, 2027.0, None, None]]}
    row = parse_page(page(rows)).rows(9)[0]
    assert row["ch"] is None and row["fc"] == 97.0 and row["rel"] is None and row["relN"] is None


def test_bands_match_the_scout_app_including_half_points():
    # Math.round rounds halves up; Python's round() would put 97.5 and 115.5 a band lower or 91.5 into band 0.
    assert [band(v) for v in (116, 115.5, 115.4, 108, 103, 97.5, 97.4, 92, 91.5, 91.4)] == [5, 5, 4, 4, 3, 2, 1, 1, 1, 0]
    assert band(None) is None and band_name(None) is None
    assert band_name(5) == "Elite" and band_name(0) == "Below Championship level"


def test_headline_is_the_latest_season_with_the_most_minutes(tmp_path):
    source = tmp_path / "cafc_scout.html"
    source.write_text(page(ROWS))
    scores = DataScores(env={"DATA_SCORES_FILE": str(source)})
    result = scores.for_player(7)
    assert result["available"] and result["headline"]["position"] == "DM"
    assert result["headline"]["band"] == 5 and result["headline"]["fc_band_name"] == "Strong starter"
    assert result["headline"]["rel"] == 112.5 and result["headline"]["rel_band_name"] == "Strong starter"
    assert [(r["position"], r["season"]) for r in result["rows"]] == [("DM", "25/26"), ("CB", "25/26"), ("CB", "24/25")]
    assert scores.for_player(999)["available"] is False


def test_list_score_is_career_then_ch_index_then_none(tmp_path):
    source = tmp_path / "cafc_scout.html"
    rows = dict(ROWS, am=[[9, "C", "Club D", "Championship", "26/27", 19, 120, 96.4, 90, 102, 97.0, 90, 104, 2027.0, None, None],
                          [10, "D", "Club E", "Championship", "26/27", 18, 30, None, None, None, None, None, None, 2027.0, None, None]])
    source.write_text(page(rows))
    scores = DataScores(env={"DATA_SCORES_FILE": str(source)})
    assert scores.list_score(7) == {"kind": "career", "value": 112.5, "band": 4, "band_name": "Strong starter",
                                    "position": "DM", "season": "25/26", "seasons": 1, "min": 1800, "cafc": None,
                                    "physical": None}
    assert scores.list_score(9) == {"kind": "ch_index", "value": 96.4, "band": 1, "band_name": "Squad level",
                                    "position": "AM", "season": "26/27", "seasons": None, "min": 120, "cafc": None,
                                    "physical": None}
    assert scores.list_score(10) is None
    assert scores.list_score(999) is None
    assert scores.list_score(None) is None


def test_list_score_is_none_when_the_bucket_is_unavailable():
    assert DataScores(env={}).list_score(7) is None


def _recommendation_row(player_id, source):
    row = [None] * 54
    row[46], row[48] = player_id, source
    return row


@pytest.mark.parametrize("role", [main.ROLE_ADMIN, main.ROLE_SENIOR_MANAGER])
def test_recommendation_score_uses_the_linked_external_player(role):
    with patch.object(main.data_scores, "list_score", return_value={"value": 120}) as lookup:
        assert main.recommendation_data_score(_recommendation_row(7, "external"), role) == {"value": 120}
    lookup.assert_called_once_with(7)


@pytest.mark.parametrize("role", [main.ROLE_MANAGER, main.ROLE_LOAN_MANAGER, main.ROLE_SCOUT, main.ROLE_INTEL_REVIEWER, main.ROLE_AGENT])
def test_recommendation_score_is_withheld_below_senior_manager(role):
    with patch.object(main.data_scores, "list_score") as lookup:
        assert main.recommendation_data_score(_recommendation_row(7, "external"), role) is None
    lookup.assert_not_called()


def test_recommendation_score_skips_internal_and_unlinked_rows():
    with patch.object(main.data_scores, "list_score") as lookup:
        assert main.recommendation_data_score(_recommendation_row(None, "internal"), main.ROLE_ADMIN) is None
        assert main.recommendation_data_score(_recommendation_row(None, None), main.ROLE_ADMIN) is None
    lookup.assert_not_called()


def test_agent_response_model_cannot_carry_data_scores():
    assert "data_score" not in main.RecommendationResponse.model_fields
    assert "data_score" in main.InternalRecommendationResponse.model_fields


def test_bucket_failure_keeps_the_last_good_copy(tmp_path):
    source = tmp_path / "cafc_scout.html"
    source.write_text(page(ROWS))
    scores = DataScores(env={"DATA_SCORES_FILE": str(source)})
    assert scores.for_player(8)["available"]
    source.unlink()
    scores.next_check = 0  # force a re-check
    assert scores.for_player(8)["headline"]["ch"] == 91.5


def test_failed_reads_back_off_instead_of_retrying_every_request():
    scores = DataScores(env={})
    with patch.object(scores, "_latest", side_effect=RuntimeError("bucket down")) as latest:
        scores.for_player(7)
        scores.for_player(7)
    assert latest.call_count == 1


def test_a_failed_read_is_logged_as_an_error_so_it_shows_in_production(caplog):
    # Production logs at ERROR, so anything quieter disappears.
    with caplog.at_level("ERROR"):
        DataScores(env={}).for_player(7)
    assert "data scores: refresh failed" in caplog.text


def test_unconfigured_bucket_is_unavailable_not_an_error():
    result = DataScores(env={}).for_player(7)
    assert result == {"available": False, "message": "Data scores are unavailable right now.", "run": None, "headline": None, "rows": []}


@pytest.mark.parametrize("role", [main.ROLE_MANAGER, main.ROLE_SCOUT, main.ROLE_LOAN_MANAGER, main.ROLE_INTEL_REVIEWER, main.ROLE_AGENT])
def test_roles_below_senior_manager_are_refused(role):
    with patch.object(main, "get_snowflake_connection") as connect, pytest.raises(HTTPException) as refused:
        asyncio.run(main.get_player_data_scores("external_7", current_user=MagicMock(role=role)))
    assert refused.value.status_code == 403
    connect.assert_not_called()


@pytest.mark.parametrize("role", [main.ROLE_ADMIN, main.ROLE_SENIOR_MANAGER])
def test_senior_managers_get_scores_by_impect_id(role):
    connection = MagicMock()
    with patch.object(main, "get_snowflake_connection", return_value=connection), \
         patch.object(main, "find_player_by_universal_or_legacy_id", return_value=((7, "c1", "A"), "external")), \
         patch.object(main.data_scores, "for_player", return_value={"available": True}) as lookup:
        assert asyncio.run(main.get_player_data_scores("external_7", current_user=MagicMock(role=role))) == {"available": True}
    lookup.assert_called_once_with(7)
    connection.close.assert_called_once()


# --- Technical data tab: category and metric Championship scores ---------------------------------------------------

TECH_COLUMNS = COLUMNS + ["catCh"]
# d-metrics_<position> as data-scoring python/build_metric_breakdown.py writes it.
BREAKDOWN_CATS = [{"key": "shot_threat", "metrics": [{"key": "non_pen_shot_xg_per90", "label": "Non-penalty xG per 90", "percent": False, "lower_better": False},
                                                     {"key": "kpi_SHOT_AT_GOAL_NUMBER_p90", "label": "Shots per 90", "percent": False, "lower_better": False}]},
                  {"key": "box_presence", "metrics": [{"key": "lab_ft_shot_share", "label": "First-time shot share", "percent": True, "lower_better": False}]}]


def tech_page(rows, breakdown=None, columns=TECH_COLUMNS):
    """rows: position rows; breakdown: one [value, reading, ...] cell per row, or None for a page without the blob."""
    meta = {"columns": columns, "positions": {"striker": {"label": "Striker", "categories": ["shot_threat", "box_presence"]}}}
    body = [blob("meta", meta), blob("striker", [[r[i] for r in rows] for i in range(len(columns))])]
    if breakdown is not None:
        body.append(blob("metrics_striker", {"categories": BREAKDOWN_CATS, "rows": breakdown}))
    return "<html>" + "".join(body) + "</html>"


BASE = [7, "A", "Club A", "League Two", "23/24", 25, 4626, 104.0, 98, 110, 103, 96, 110, 2024.0, 104.0, 1]
NEW_ROW = BASE + [[113.2, 94.6]]
NEW_CELL = [0.52, 122.0, 3.1, 104.4, 0.38, 94.6]


def scores_for(tmp_path, html):
    source = tmp_path / "cafc_scout.html"
    source.write_text(html)
    return DataScores(env={"DATA_SCORES_FILE": str(source)})


def test_technical_data_reads_the_metric_breakdown_blob(tmp_path):
    result = scores_for(tmp_path, tech_page([NEW_ROW], [NEW_CELL])).technical_for_player(7)
    assert result["available"]
    row = result["rows"][0]
    assert (row["position"], row["position_key"], row["season"], row["min"], row["has_metrics"]) == ("Striker", "striker", "23/24", 4626, True)
    shot, box = row["categories"]
    assert (shot["key"], shot["label"], shot["ch"], shot["band_name"]) == ("shot_threat", "Shot threat", 113.2, "Strong starter")
    assert [(m["label"], m["ch"], m["value"], m["percent"]) for m in shot["metrics"]] == [("Non-penalty xG per 90", 122.0, 0.52, False), ("Shots per 90", 104.4, 3.1, False)]
    assert [(m["key"], m["ch"], m["value"], m["percent"], m["lower_better"]) for m in box["metrics"]] == [("lab_ft_shot_share", 94.6, 0.38, True, False)]


def test_technical_data_from_a_page_without_the_breakdown_gives_categories_only(tmp_path):
    # Pages published before 22 Nov 2026 have no d-metrics blobs: categories show, metrics are None.
    result = scores_for(tmp_path, tech_page([NEW_ROW])).technical_for_player(7)
    row = result["rows"][0]
    assert [c["ch"] for c in row["categories"]] == [113.2, 94.6]
    assert all(c["metrics"] is None for c in row["categories"]) and row["has_metrics"] is False


def test_a_breakdown_that_does_not_line_up_is_ignored_not_fatal(tmp_path, caplog):
    with caplog.at_level("ERROR"):
        row = scores_for(tmp_path, tech_page([NEW_ROW], [NEW_CELL, NEW_CELL])).technical_for_player(7)["rows"][0]
    assert row["has_metrics"] is False and [c["ch"] for c in row["categories"]] == [113.2, 94.6]
    assert "ignoring metrics_striker" in caplog.text


def test_technical_data_tolerates_a_page_without_category_scores(tmp_path):
    result = scores_for(tmp_path, tech_page([BASE], columns=COLUMNS)).technical_for_player(7)
    assert [c["ch"] for c in result["rows"][0]["categories"]] == [None, None]


def test_technical_data_missing_metric_values_are_none(tmp_path):
    row = BASE + [[113.2, None]]
    cats = scores_for(tmp_path, tech_page([row], [[None, None, 3.1, 104.4, None, None]])).technical_for_player(7)["rows"][0]["categories"]
    assert cats[1]["ch"] is None and cats[1]["band_name"] is None
    assert [(m["ch"], m["value"]) for m in cats[0]["metrics"]] == [(None, None), (104.4, 3.1)]
    assert [(m["ch"], m["value"]) for m in cats[1]["metrics"]] == [(None, None)]


def test_technical_data_puts_the_headline_row_first(tmp_path):
    later = [7, "A", "Club B", "Championship", "25/26", 27, 1471, 95.0, 90, 100, 96, 90, 102, 2026.0, 104.0, 2, [93.0, 87.9]]
    rows = scores_for(tmp_path, tech_page([NEW_ROW, later], [NEW_CELL, NEW_CELL])).technical_for_player(7)["rows"]
    assert [r["season"] for r in rows] == ["25/26", "23/24"]


def test_technical_data_unknown_player_and_no_bucket(tmp_path):
    assert scores_for(tmp_path, tech_page([NEW_ROW])).technical_for_player(999)["available"] is False
    assert DataScores(env={}).technical_for_player(7) == {"available": False, "message": "Data scores are unavailable right now.", "run": None, "rows": []}


@pytest.mark.parametrize("role", [main.ROLE_MANAGER, main.ROLE_SCOUT, main.ROLE_LOAN_MANAGER, main.ROLE_INTEL_REVIEWER, main.ROLE_AGENT])
def test_technical_data_is_refused_below_senior_manager(role):
    with patch.object(main, "get_snowflake_connection") as connect, pytest.raises(HTTPException) as refused:
        asyncio.run(main.get_player_technical_data("external_7", current_user=MagicMock(role=role)))
    assert refused.value.status_code == 403
    connect.assert_not_called()


@pytest.mark.parametrize("role", [main.ROLE_ADMIN, main.ROLE_SENIOR_MANAGER])
def test_technical_data_reads_by_impect_id(role):
    connection = MagicMock()
    with patch.object(main, "get_snowflake_connection", return_value=connection), \
         patch.object(main, "find_player_by_universal_or_legacy_id", return_value=((7, "c1", "A"), "external")), \
         patch.object(main.data_scores, "technical_for_player", return_value={"available": True}) as lookup:
        assert asyncio.run(main.get_player_technical_data("external_7", current_user=MagicMock(role=role))) == {"available": True}
    lookup.assert_called_once_with(7)
    connection.close.assert_called_once()


def test_technical_data_is_not_offered_for_internal_players():
    with patch.object(main, "get_snowflake_connection", return_value=MagicMock()), \
         patch.object(main, "find_player_by_universal_or_legacy_id", return_value=((None, "c1", "A"), "internal")), \
         patch.object(main.data_scores, "technical_for_player") as lookup:
        result = asyncio.run(main.get_player_technical_data("internal_3", current_user=MagicMock(role=main.ROLE_ADMIN)))
    assert result["available"] is False and "external" in result["message"]
    lookup.assert_not_called()


# --- Reference boxes: own league and Championship regulars ----------------------------------------------------------

def regular(pid, league, season, t, minutes, cats, cell):
    return [pid, f"P{pid}", "Club", league, season, 24, minutes, 100.0, 95, 105, 100, 95, 105, t, 100.0, 1, cats], cell


def reference_page(extra=()):
    """21 League Two and 21 Championship regulars in 23/24 with readings 90..110, plus player 7 and any extras."""
    rows, cells = [], []
    for k in range(21):
        for league, shift in (("League Two", 0.0), ("Championship", 10.0)):
            v = 90.0 + k + shift
            row, cell = regular(100 + k * 2 + (league == "Championship"), league, "23/24", 2024.0, 1200, [v, v - 5],
                                [0.1 * k, v, 1.0 + k, v + 1, 0.3, v - 5])
            rows.append(row); cells.append(cell)
    for row, cell in [(NEW_ROW, NEW_CELL), *extra]:
        rows.append(row); cells.append(cell)
    return tech_page(rows, cells)


def test_reference_boxes_are_own_league_and_championship_quantiles(tmp_path):
    row = scores_for(tmp_path, reference_page()).technical_for_player(7)["rows"][0]
    # 21 regulars + player 7 (4,626 minutes, 113.2) in League Two; 21 in the Championship.
    own, champ = row["reference"]["own"], row["reference"]["champ"]
    assert {k: own[k] for k in ("league", "season", "n", "pooled", "same_season", "in_progress", "missing")} == \
        {"league": "League Two", "season": "23/24", "n": 22, "pooled": False, "same_season": True, "in_progress": None, "missing": False}
    assert (champ["league"], champ["season"], champ["n"]) == ("Championship", "23/24", 21)
    assert (row["reference"]["min_regulars"], row["reference"]["pool_seasons"]) == (20, 3)
    shot = row["categories"][0]
    # Championship 100..120: he (113.2) beats 100..113, 14 of 21.
    assert shot["champ"] == {"q": [102.0, 105.0, 110.0, 115.0, 118.0], "mean": 110.0, "beats": 67}
    assert shot["own"]["q"][2] == 100.5  # median of 90..110 and 113.2
    assert shot["own"]["beats"] == 95  # 21 of 22, himself excluded by "<"
    first = shot["metrics"][0]
    assert first["champ"]["q"] == [102.0, 105.0, 110.0, 115.0, 118.0] and first["champ"]["mean"] == 110.0
    assert first["champ_value"] == 1.0


def test_championship_players_get_no_own_league_box(tmp_path):
    champ_row = [7, "A", "Club B", "Championship", "23/24", 27, 2000, 95.0, 90, 100, 96, 90, 102, 2024.0, 104.0, 2, [93.0, 87.9]]
    page_html = reference_page(extra=[(champ_row, NEW_CELL)])
    rows = scores_for(tmp_path, page_html).technical_for_player(7)["rows"]
    champ = next(r for r in rows if r["league"] == "Championship")
    assert champ["reference"]["own"] is None and champ["categories"][0]["own"] is None
    assert champ["categories"][0]["champ"] is not None


def test_small_groups_get_no_box_and_seasons_fall_back_to_the_latest_full_one(tmp_path):
    # 26/27: only player 7 is a regular in League Two, a season in progress, so his boxes come from 23/24; the
    # Scottish Championship never has enough regulars, so there is no box and the tab is told why.
    current = [7, "A", "Club A", "League Two", "26/27", 26, 950, 101.0, 95, 107, 100, 95, 105, 2027.0, 104.0, 2, [101.0, 99.0]]
    scot = [7, "A", "Club C", "Scottish Championship", "22/23", 24, 2500, 99.0, 95, 103, 100, 95, 105, 2023.0, 104.0, 1, [99.0, 98.0]]
    rows = scores_for(tmp_path, reference_page(extra=[(current, NEW_CELL), (scot, NEW_CELL)])).technical_for_player(7)["rows"]
    by_season = {r["season"]: r for r in rows}
    current_own = by_season["26/27"]["reference"]["own"]
    assert (current_own["season"], current_own["in_progress"], current_own["same_season"]) == ("23/24", "26/27", False)
    scottish = by_season["22/23"]["reference"]["own"]
    assert (scottish["league"], scottish["n"], scottish["missing"]) == ("Scottish Championship", 1, True)
    assert by_season["22/23"]["categories"][0]["own"] is None
    # The Championship has no group before 23/24 either, so its latest one is used.
    assert by_season["22/23"]["reference"]["champ"]["season"] == "23/24"


def test_reference_boxes_skip_missing_readings_and_short_minutes(tmp_path):
    short = [regular(300 + k, "League Two", "23/24", 2024.0, 400, [50.0, 50.0], [None] * 6) for k in range(30)]
    row = scores_for(tmp_path, reference_page(extra=short)).technical_for_player(7)["rows"][0]
    assert row["reference"]["own"]["n"] == 22  # the 400-minute players are not regulars
    assert row["categories"][0]["own"]["q"][0] > 50


def test_quantiles_need_enough_readings():
    from services.data_scores import _quantiles
    assert _quantiles([1.0] * 19) is None
    assert _quantiles([float("nan")] * 5 + [float(v) for v in range(21)]) == [2.0, 5.0, 10.0, 15.0, 18.0]


def test_a_thin_season_in_progress_falls_back_to_the_last_complete_one(tmp_path):
    cell = [0.0, 130.0, 0.0, 130.0, 0.0, 130.0]
    season_2425 = [regular(500 + k, "Championship", "24/25", 2025.0, 950, [130.0, 130.0], cell) for k in range(20)]
    player = ([7, "A", "Club A", "League Two", "24/25", 26, 3000, 101.0, 95, 107, 100, 95, 105, 2025.0, 104.0, 2, [101.0, 99.0]], NEW_CELL)

    def champ_season(extra):
        rows = scores_for(tmp_path, reference_page(extra=extra + season_2425 + [player])).technical_for_player(7)["rows"]
        return next(r for r in rows if r["season"] == "24/25")["reference"]["champ"]

    # 20 regulars after 21 the season before: a real season, kept.
    assert {k: champ_season([])[k] for k in ("season", "n", "in_progress")} == {"season": "24/25", "n": 20, "in_progress": None}
    # 20 after 66: a season in progress, so the last complete one is used.
    more_2324 = [regular(700 + k, "Championship", "23/24", 2024.0, 2000, [100.0, 100.0], cell) for k in range(45)]
    assert {k: champ_season(more_2324)[k] for k in ("season", "n", "in_progress")} == {"season": "23/24", "n": 66, "in_progress": "24/25"}


def test_no_share_is_given_when_the_player_has_no_reading(tmp_path):
    no_reading = BASE + [[None, 94.6]]
    row = scores_for(tmp_path, reference_page(extra=[(no_reading, NEW_CELL)])).technical_for_player(7)["rows"]
    unscored = next(r for r in row if r["categories"][0]["ch"] is None)
    assert unscored["categories"][0]["own"]["beats"] is None and unscored["categories"][0]["own"]["mean"] is not None


# --- Outlook, role fit and similar players --------------------------------------------------------------------------

FULL_COLUMNS = TECH_COLUMNS + ["name", "team", "teamRel", "pCh", "pPl", "pSucc", "avail", "availN", "fit", "best"]
PROFILES = {"striker": [{"name": "Poacher", "desc": "Lives in the box."}, {"name": "Runner", "desc": "Carries the ball."}]}


def full_page(rows):
    meta = {"columns": FULL_COLUMNS, "profiles": PROFILES,
            "positions": {"striker": {"label": "Striker", "categories": ["shot_threat", "box_presence"]}}}
    body = [blob("meta", meta), blob("striker", [[r[i] for r in rows] for i in range(len(FULL_COLUMNS))])]
    return "<html>" + "".join(body) + "</html>"


def striker_row(pid, name, cats, season="23/24", t=2024.0, minutes=2000, extra=None, league="League One"):
    row = [pid, "x", f"Club {pid}", league, season, 25, minutes, 100.0, 95, 105, 101, 94, 108, t, 99.0, 2, cats,
           name, 104.0, 6.0, 0.41, 0.12, None, 0.8, 2, [55.0, 70.0], 1]
    return row if extra is None else row[:-len(extra)] + extra


def test_outlook_scores_and_role_fit_come_with_each_row(tmp_path):
    row = scores_for(tmp_path, full_page([striker_row(7, "Player Seven", [110.0, 95.0])])).technical_for_player(7)["rows"][0]
    assert row["scores"] == {"ch": 100.0, "ch_lo": 95.0, "ch_hi": 105.0, "team": 104.0, "team_rel": 6.0, "career": 99.0,
                             "career_seasons": 2, "forecast": 101.0, "forecast_lo": 94.0, "forecast_hi": 108.0}
    assert row["outlook"] == {"starter_championship": 0.41, "starter_premier_league": 0.12, "step_up_success": None,
                              "availability": 0.8, "availability_seasons": 2}
    assert row["role_fit"] == {"best": 1, "profiles": [{"name": "Poacher", "desc": "Lives in the box.", "fit": 55.0},
                                                        {"name": "Runner", "desc": "Carries the ball.", "fit": 70.0}]}


def test_an_older_page_has_no_outlook_or_role_fit(tmp_path):
    row = scores_for(tmp_path, tech_page([NEW_ROW])).technical_for_player(7)["rows"][0]
    assert row["scores"]["team"] is None and row["outlook"]["starter_championship"] is None
    assert row["role_fit"] is None and row["similar"] == []


def test_similar_players_are_the_nearest_regulars_by_category_scores(tmp_path):
    rows = [striker_row(7, "Seven", [110.0, 95.0]),
            striker_row(8, "Close", [109.0, 96.0]),
            striker_row(9, "Far", [80.0, 120.0]),
            striker_row(10, "Closer old", [120.0, 90.0], season="22/23", t=2023.0),
            striker_row(10, "Closer new", [110.0, 95.0]),  # his latest season is the one compared
            striker_row(11, "Few minutes", [110.0, 95.0], minutes=400),
            striker_row(7, "Seven", [100.0, 100.0], season="22/23", t=2023.0)]  # never himself
    similar = scores_for(tmp_path, full_page(rows)).technical_for_player(7)["rows"][0]["similar"]
    assert [(p["impect_id"], p["name"], p["distance"]) for p in similar] == [(10, "Closer new", 0.0), (8, "Close", 1.0), (9, "Far", 27.6)]
    assert similar[1]["categories"] == [109.0, 96.0] and similar[1]["club"] == "Club 8"


def test_similar_players_link_to_profiles_the_platform_has():
    result = {"rows": [{"similar": [{"impect_id": 8, "name": None}, {"impect_id": 9, "name": "Far"}]}]}
    cursor = MagicMock()
    cursor.fetchall.return_value = [(8, "Platform Eight")]
    main._link_similar_players(result, cursor)
    assert result["rows"][0]["similar"] == [{"impect_id": 8, "name": "Platform Eight", "profile_id": "external_8"},
                                            {"impect_id": 9, "name": "Far", "profile_id": None}]
    cursor.execute.side_effect = RuntimeError("down")
    main._link_similar_players(result, cursor)  # a failed lookup leaves the list without links, not an error
    assert all(p["profile_id"] is None for p in result["rows"][0]["similar"])


def test_similar_over_recent_seasons_weights_each_players_last_three_seasons_by_minutes(tmp_path):
    rows = [striker_row(7, "Seven", [110.0, 95.0], season="25/26", t=2026.0, minutes=900),
            striker_row(7, "Seven", [100.0, 100.0], season="24/25", t=2025.0, minutes=2700),
            striker_row(7, "Seven", [50.0, 50.0], season="21/22", t=2022.0, minutes=3000),  # a fourth season back: left out
            striker_row(8, "Steady", [102.5, 98.75], season="25/26", t=2026.0, minutes=2000),
            striker_row(9, "One-season match", [110.0, 95.0], season="25/26", t=2026.0, minutes=2000),
            striker_row(9, "One-season match", [80.0, 120.0], season="24/25", t=2025.0, minutes=2000)]
    head = scores_for(tmp_path, full_page(rows)).technical_for_player(7)["rows"][0]
    # His last three seasons: (110, 95) x 900 + (100, 100) x 2700 -> (102.5, 98.75), over 3,600 minutes.
    assert head["similar_recent_basis"] == {"seasons": "24/25–25/26", "minutes": 3600, "ch": 100.0, "categories": [102.5, 98.8]}
    assert [p["name"] for p in head["similar_recent"]] == ["Steady", "One-season match"]
    assert head["similar_recent"][0]["distance"] == 0.0 and head["similar_recent"][1]["season"] == "24/25–25/26"
    assert head["similar"][0]["name"] == "One-season match"  # this season alone, the one-season match is the nearest


def test_similar_players_leave_out_players_with_no_recent_season(tmp_path):
    rows = [striker_row(7, "Seven", [110.0, 95.0], season="25/26", t=2026.0),
            striker_row(8, "Retired twin", [110.0, 95.0], season="22/23", t=2023.0),
            striker_row(9, "Last season", [100.0, 100.0], season="24/25", t=2025.0)]
    head = scores_for(tmp_path, full_page(rows)).technical_for_player(7)["rows"][0]
    assert [p["name"] for p in head["similar"]] == ["Last season"]
    assert [p["name"] for p in head["similar_recent"]] == ["Last season"]


def test_similar_players_come_only_from_leagues_with_skillcorner_game_intelligence(tmp_path):
    rows = [striker_row(7, "Seven", [110.0, 95.0], league="League Two"),  # the player viewed can be from any league
            striker_row(8, "Twin outside", [110.0, 95.0], league="League Two"),
            striker_row(9, "Covered", [105.0, 97.0], league="Allsvenskan"),
            striker_row(10, "Moved in", [110.0, 95.0], season="22/23", t=2023.0, league="League Two"),
            striker_row(10, "Moved in", [108.0, 96.0], league="Fortuna Liga"),  # his latest league is what counts
            striker_row(11, "Moved out", [110.0, 95.0], season="22/23", t=2023.0, league="Championship"),
            striker_row(11, "Moved out", [110.0, 95.0], league="Serie B")]
    head = scores_for(tmp_path, full_page(rows)).technical_for_player(7)["rows"][0]
    assert [p["name"] for p in head["similar"]] == ["Moved in", "Covered"]
    assert [p["name"] for p in head["similar_recent"]] == ["Moved in", "Covered"]
    assert {p["league"] for p in head["similar"] + head["similar_recent"]} <= SIMILAR_LEAGUES


def test_a_small_league_pools_its_recent_seasons_and_says_so(tmp_path):
    # League One centre: 12 regulars in 22/23 and 12 in 23/24, so neither season alone reaches 20.
    league_one = [regular(900 + k, "League One", season, t, 1500, [95.0 + k, 90.0], NEW_CELL)
                  for season, t in (("22/23", 2023.0), ("23/24", 2024.0)) for k in range(12)]
    player = ([7, "A", "Club A", "League One", "23/24", 25, 3000, 104.0, 98, 110, 103, 96, 110, 2024.0, 104.0, 1, [113.2, 94.6]], NEW_CELL)
    rows = scores_for(tmp_path, reference_page(extra=league_one + [player])).technical_for_player(7)["rows"]
    row = next(r for r in rows if r["league"] == "League One")
    own = row["reference"]["own"]
    assert (own["season"], own["seasons"], own["n"], own["pooled"], own["missing"]) == ("22/23–23/24", ["22/23", "23/24"], 25, True, False)
    assert row["categories"][0]["own"]["q"] is not None


def test_a_league_too_small_even_over_three_seasons_has_no_box_but_says_how_many(tmp_path):
    tiny = [regular(950 + k, "League One", season, t, 1500, [95.0, 90.0], NEW_CELL)
            for season, t in (("21/22", 2022.0), ("22/23", 2023.0), ("23/24", 2024.0)) for k in range(5)]
    player = ([7, "A", "Club A", "League One", "23/24", 25, 3000, 104.0, 98, 110, 103, 96, 110, 2024.0, 104.0, 1, [113.2, 94.6]], NEW_CELL)
    rows = scores_for(tmp_path, reference_page(extra=tiny + [player])).technical_for_player(7)["rows"]
    row = next(r for r in rows if r["league"] == "League One")
    own = row["reference"]["own"]
    assert (own["missing"], own["n"], own["season"]) == (True, 16, "21/22–23/24")
    assert all(c["own"] is None for c in row["categories"])


# CAFC Style: the page's optional cafcCore / cafcFull / cafcFullStatus columns, roles named in d-meta cafc.
CAFC_COLUMNS = COLUMNS + ["cafcCore", "cafcFull", "cafcFullStatus"]


def cafc_page(positions, roles):
    meta = {"columns": CAFC_COLUMNS, "positions": {p: {"label": p.upper()} for p in positions},
            "cafc": {p: [{"role": label.lower(), "label": label} for label in labels] for p, labels in roles.items()}}
    body = [blob("meta", meta)]
    for p, rows in positions.items():
        body.append(blob(p, [[r[i] for r in rows] for i in range(len(CAFC_COLUMNS))]))
    return "<html>" + "".join(body) + "</html>"


def base(pid, season, minutes, t):
    return [pid, "A", "Club A", "Championship", season, 25, minutes, 105.0, 100, 110, 104, 98, 110, t, 104.0, 2]


CAFC_ROWS = {
    "striker": [base(7, "25/26", 2500, 2026.0) + [[61.24, 74.5], [70.0, 69.0], "ok"],    # best role CF In Behind, GI down
                base(7, "24/25", 3000, 2025.0) + [[90.0, 95.0], [99.0, 99.0], "ok"],     # older season: ignored
                base(8, "25/26", 2000, 2026.0) + [[55.0, 40.0], [62.3, 41.0], "ok"],     # GI up
                base(9, "25/26", 2000, 2026.0) + [[50.0, None], [50.0, None], "ok"],     # GI equal
                base(10, "25/26", 2000, 2026.0) + [[48.0, 47.0], [80.0, 80.0], "partial"],  # under 450 GI minutes: no GI
                base(11, "25/26", 2000, 2026.0) + [None, None, None],                    # no CAFC Style row
                base(12, "25/26", 2000, 2026.0) + [None, None, None]],
    "cb": [base(12, "24/25", 1500, 2025.0) + [[66.0], [None], "no_skillcorner"],        # only an older season has one
           base(7, "25/26", 400, 2026.0) + [[71.0], [90.0], "no_skillcorner"]],        # another position, same season
}
CAFC_ROLES = {"striker": ["CF Target", "CF In Behind"], "cb": ["CB"]}


def cafc_scores(tmp_path, html):
    source = tmp_path / "cafc_scout.html"
    source.write_text(html)
    return DataScores(env={"DATA_SCORES_FILE": str(source)})


def test_cafc_style_is_the_best_role_of_the_headline_season_across_positions(tmp_path):
    cafc = cafc_scores(tmp_path, cafc_page(CAFC_ROWS, CAFC_ROLES)).for_player(7)["cafc"]
    # CF In Behind 74.5 beats CF Target 61.2 and his 400 minutes at CB (71); 24/25's 95 is an older season
    assert cafc == {"value": 74.5, "role": "CF In Behind", "roles": 2, "position": "STRIKER", "season": "25/26", "min": 2500,
                    "gi_status": "ok", "gi": {"value": 69.0, "delta": -5.5}}


def test_cafc_style_gi_goes_up_stays_level_or_is_left_out():
    index = parse_page(cafc_page(CAFC_ROWS, CAFC_ROLES))
    assert index.cafc_style(8, "25/26")["gi"] == {"value": 62.3, "delta": 7.3}  # GI for the role shown, CF Target
    assert index.cafc_style(9, "25/26")["gi"] == {"value": 50.0, "delta": 0.0}
    partial = index.cafc_style(10, "25/26")
    assert partial["value"] == 48.0 and partial["gi_status"] == "partial" and partial["gi"] is None
    assert index.cafc_style(11, "25/26") is None


def test_cafc_style_falls_back_to_the_latest_season_that_has_one():
    no_gi = parse_page(cafc_page(CAFC_ROWS, CAFC_ROLES)).cafc_style(12, "25/26")
    assert no_gi == {"value": 66.0, "role": "CB", "roles": 1, "position": "CB", "season": "24/25", "min": 1500,
                     "gi_status": "no_skillcorner", "gi": None}


def test_a_page_without_cafc_style_still_loads(tmp_path):
    result = cafc_scores(tmp_path, page(ROWS)).for_player(7)
    assert result["available"] and result["cafc"] is None


def test_list_score_carries_the_cafc_style_score_the_profile_shows(tmp_path):
    scores = cafc_scores(tmp_path, cafc_page(CAFC_ROWS, CAFC_ROLES))
    assert scores.list_score(7)["cafc"] == scores.for_player(7)["cafc"]
    assert scores.list_score(7)["cafc"]["role"] == "CF In Behind"
    assert scores.list_score(11)["cafc"] is None


SEC_COLUMNS = CAFC_COLUMNS + ["sec"]


def secondary_page(own, secondary, roles):
    """A page with d-<pos> rows (sec null) and d-secondary_<pos> rows (sec = [share %, minutes there])."""
    meta = {"columns": SEC_COLUMNS, "positions": {p: {"label": p.upper()} for p in set(own) | set(secondary)},
            "cafc": {p: [{"role": label.lower(), "label": label} for label in labels] for p, labels in roles.items()}}
    body = [blob("meta", meta)]
    for prefix, tables in (("", own), ("secondary_", secondary)):
        for p, rows in tables.items():
            body.append(blob(prefix + p, [[r[i] for r in rows] for i in range(len(SEC_COLUMNS))]))
    return "<html>" + "".join(body) + "</html>"


def sec_row(pid, season, minutes, t, ch, core, full, status, sec=None):
    row = base(pid, season, minutes, t)
    row[7] = ch
    return row + [core, full, status, sec]


SEC_OWN = {
    "cb": [sec_row(5, "2026", 2600, 2026.5, 101.0, [40.0], [None], "no_skillcorner"),
           sec_row(5, "2025", 2400, 2025.5, 99.0, [35.0], [None], "no_skillcorner")],
    "dm": [sec_row(6, "26/27", 1386, 2027.0, 103.7, [16.5], [20.5], "ok"),
           sec_row(6, "25/26", 2953, 2026.0, 109.1, [12.0], [None], "no_skillcorner")],
}
SEC_SECONDARY = {
    # a huge CH index and many minutes: the headline must still be his own position
    "fbwb": [sec_row(5, "2026", 2600, 2026.5, 117.3, [79.5], [81.0], "ok", [26.4, 698])],
    "winger": [sec_row(6, "25/26", 2953, 2026.0, 106.6, [25.0], [None], "no_skillcorner", [15.5, 572])],
}
SEC_ROLES = {"cb": ["CB"], "dm": ["DM"], "fbwb": ["FB"], "winger": ["Winger"]}


def test_secondary_rows_never_reach_the_headline_list_score_or_style(tmp_path):
    scores = cafc_scores(tmp_path, secondary_page(SEC_OWN, SEC_SECONDARY, SEC_ROLES))
    out = scores.for_player(5)
    assert (out["headline"]["position"], out["headline"]["ch"]) == ("CB", 101.0)
    assert [r["position"] for r in out["rows"]] == ["CB", "CB"]
    assert out["cafc"]["value"] == 40.0 and out["cafc"]["position"] == "CB"
    listed = scores.list_score(5)
    assert listed["position"] == "CB" and listed["cafc"]["value"] == 40.0
    assert scores.technical_for_player(5)["rows"][0]["position"] == "CB"


def test_other_positions_are_the_headline_seasons_secondary_rows(tmp_path):
    out = cafc_scores(tmp_path, secondary_page(SEC_OWN, SEC_SECONDARY, SEC_ROLES)).for_player(5)
    assert out["other_positions"] == [{
        "season": "2026", "t": 2026.5, "league": "Championship", "club": "Club A", "position": "FBWB",
        "kind": "secondary", "min": 2600, "share": 26.4, "position_min": 698, "ch": 117.3, "band": 5, "band_name": "Elite",
        "cafc": {"value": 79.5, "role": "FB", "roles": 1, "gi": {"value": 81.0, "delta": 1.5}},
    }]
    # secondary rows from an older season are history, not other positions
    assert cafc_scores(tmp_path, secondary_page(SEC_OWN, SEC_SECONDARY, SEC_ROLES)).for_player(6)["other_positions"] == []


def test_history_lists_every_season_and_position_newest_first(tmp_path):
    history = cafc_scores(tmp_path, secondary_page(SEC_OWN, SEC_SECONDARY, SEC_ROLES)).for_player(6)["history"]
    assert [(r["season"], r["position"], r["kind"]) for r in history] == [
        ("26/27", "DM", "primary"), ("25/26", "DM", "primary"), ("25/26", "WINGER", "secondary")]
    assert history[0]["cafc"] == {"value": 16.5, "role": "DM", "roles": 1, "gi": {"value": 20.5, "delta": 4.0}}
    assert (history[2]["share"], history[2]["position_min"], history[2]["cafc"]["gi"]) == (15.5, 572, None)


def test_a_page_without_secondary_blobs_has_an_own_position_history(tmp_path):
    out = cafc_scores(tmp_path, cafc_page(CAFC_ROWS, CAFC_ROLES)).for_player(7)
    assert out["other_positions"] == []
    assert [(r["season"], r["position"], r["kind"]) for r in out["history"]] == [
        ("25/26", "STRIKER", "primary"), ("25/26", "CB", "primary"), ("24/25", "STRIKER", "primary")]


SPORT_SCIENCE = {"version": "sport-science-v3", "min_full_games": 3,
                 "part_labels": {"volume": "Volume", "high_intensity": "High-intensity running", "explosive": "Explosive actions"}}


def physical_row(player, league, season, pos, physical=104.6, status="sport_science", full_games=12.0, caution=None):
    """A d-physical row as data-scoring PR #11 writes it, with some of the fields the platform does not read."""
    parts = {} if physical is None else {
        "ss_part_volume": 98.2, "ss_part_volume_low": 95.4, "ss_part_volume_high": 100.9,
        "ss_part_high_intensity": 108.4, "ss_part_high_intensity_low": 104.7, "ss_part_high_intensity_high": 112.2,
        "ss_part_explosive": 107.1, "ss_part_explosive_low": 103.3, "ss_part_explosive_high": 110.8}
    return {"player_id": float(player), "league": league, "season": season, "pos": pos, "status": "provisional",
            "physical": physical, "physical_low": None if physical is None else round(physical - 3.1, 1),
            "physical_high": None if physical is None else round(physical + 3.1, 1), "physical_status": status,
            "ss_full_games": full_games, "ss_group": "CB", "physical_caution": caution,
            "ss_distance": 10713.5, "ss_distance_avg": 10818.2, "ss_distance_bar": 11452.6, "ss_distance_z": -0.15,
            "ss_distance_rag": "amber", "ss_distance_score": 98.2, "psv99": 28.0, "speed": 77.4,
            "peak": 30.2, "t_hsr": 0.83, **parts}


def physical_page(rows, spec=SPORT_SCIENCE, reference=None):
    physical = {"version": "physical-research-v2", "metric_reference": reference, "rows": {f"{int(r['player_id'])}|{r['league']}|{r['season']}|{r['pos']}": r for r in rows}}
    if spec is not None:
        physical["sport_science"] = spec
    return page(ROWS).replace("</html>", blob("physical", physical) + "</html>")


def physical_scores(tmp_path, html):
    source = tmp_path / "cafc_scout.html"
    source.write_text(html)
    return DataScores(env={"DATA_SCORES_FILE": str(source)})


def test_physical_score_is_the_headline_season_league_and_position(tmp_path):
    # Player 7's headline is DM 25/26 in the Championship: the CB row and the older season are not picked.
    scores = physical_scores(tmp_path, physical_page([
        physical_row(7, "Championship", "25/26", "dm"),
        physical_row(7, "Championship", "25/26", "cb", physical=120.0),
        physical_row(7, "Championship", "24/25", "cb", physical=90.0),
        physical_row(8, "League One", "25/26", "cb", physical=91.4, caution="One-off competition."),
    ]))
    physical = scores.for_player(7)["physical"]
    distance = physical["parts"][0].pop("metrics")
    assert distance == [{"key": "distance", "label": "Total distance (m)", "value": 10713.5, "average": 10818.2,
                         "bar": 11452.6, "z": -0.15, "rag": "amber", "score": 98.2}]
    assert [len(p.pop("metrics")) for p in physical["parts"][1:]] == [3, 2]  # absent fields come back as None
    assert [e["average"] for e in physical.pop("extras")] == [None, None]  # a page with no reference has no averages
    assert physical == {
        "value": 104.6, "low": 101.5, "high": 107.7, "band": 3, "band_name": "Above average", "status": "sport_science",
        "full_games": 12.0, "short_games": 0, "provisional": False, "previous": None,
        "min_full_games": 3, "group": "CB", "caution": None,
        "season": "25/26", "league": "Championship", "position": "DM",
        "parts": [{"key": "volume", "label": "Volume", "value": 98.2, "low": 95.4, "high": 100.9},
                  {"key": "high_intensity", "label": "High-intensity running", "value": 108.4, "low": 104.7, "high": 112.2},
                  {"key": "explosive", "label": "Explosive actions", "value": 107.1, "low": 103.3, "high": 110.8}]}
    assert scores.list_score(7)["physical"] == physical  # the list rows carry what the profile shows, without metrics
    eight = scores.list_score(8)["physical"]
    assert eight["value"] == 91.4 and eight["band"] == 0 and eight["band_name"] == "Well below average"
    assert eight["caution"] == "One-off competition."


def test_too_few_full_games_comes_back_with_its_status_and_no_score(tmp_path):
    scores = physical_scores(tmp_path, physical_page([
        physical_row(7, "Championship", "25/26", "dm", physical=None, status="sport_science_too_few_full_games", full_games=2.0)]))
    physical = scores.list_score(7)["physical"]
    assert physical["value"] is None and physical["band"] is None and physical["band_name"] is None
    assert physical["status"] == "sport_science_too_few_full_games"
    assert (physical["full_games"], physical["min_full_games"]) == (2.0, 3)
    assert [p["value"] for p in physical["parts"]] == [None, None, None]


def test_unscored_extras_are_read_against_the_championship_average_at_the_position(tmp_path):
    reference = {"dm": {"peak": [31.0, 0.9, 1], "t_hsr": [-0.81, 0.05, -1]}, "cb": {"peak": [32.0, 0.9, 1]}}
    scores = physical_scores(tmp_path, physical_page([physical_row(7, "Championship", "25/26", "dm")], reference=reference))
    peak = {"key": "peak", "part": "high_intensity", "label": "Peak speed", "unit": "km/h", "lower_better": False, "value": 30.2, "average": 31.0, "sd": 0.9}
    quick = {"key": "t_hsr", "part": "explosive", "label": "Time to HSR", "unit": "s", "lower_better": True, "value": 0.83, "average": 0.81, "sd": 0.05}
    # The page does not carry the time after a change of direction yet, so it is left out rather than shown empty.
    assert scores.for_player(7)["physical"]["extras"] == [peak, quick]
    assert "extras" not in scores.list_score(7)["physical"]
    row = dict(physical_row(7, "Championship", "25/26", "dm"), t_hsr_cod=0.95)
    (tmp_path / "later").mkdir()
    later = physical_scores(tmp_path / "later", physical_page([row], reference="broken"))
    assert [(e["key"], e["value"], e["average"]) for e in later.for_player(7)["physical"]["extras"]] == [
        ("peak", 30.2, None), ("t_hsr", 0.83, None), ("t_hsr_cod", 0.95, None)]


def test_no_physical_row_for_the_headline_means_no_physical_score(tmp_path):
    # A score at another position or league that season is a different reference: the scout app shows none either.
    scores = physical_scores(tmp_path, physical_page([physical_row(7, "Championship", "25/26", "cb"),
                                                      physical_row(7, "League One", "25/26", "dm")]))
    assert scores.for_player(7)["physical"] is None
    assert scores.list_score(7)["physical"] is None
    assert scores.for_player(999)["physical"] is None


def test_the_older_composite_physical_score_is_not_shown(tmp_path):
    # The bundle before data-scoring PR #11 has a physical score of its own (no sport_science key, no physical_status).
    old = dict(physical_row(7, "Championship", "25/26", "dm"), physical_status=None)
    assert physical_scores(tmp_path, physical_page([old], spec=None)).list_score(7)["physical"] is None
    # Rows whose status is not one of sport science's are left out even in the new format.
    assert physical_scores(tmp_path, physical_page([old])).list_score(7)["physical"] is None
    # Rows with no physical_status key at all, as the older bundle writes them.
    bare = {k: v for k, v in old.items() if k != "physical_status"}
    assert physical_scores(tmp_path, physical_page([bare])).list_score(7)["physical"] is None
    # A page with no physical blob at all still loads.
    assert physical_scores(tmp_path, page(ROWS)).list_score(7)["physical"] is None


def test_a_broken_physical_blob_leaves_the_data_scores_working(tmp_path):
    html = page(ROWS).replace("</html>", blob("physical", {"sport_science": SPORT_SCIENCE, "rows": [1, 2]}) + "</html>")
    scores = physical_scores(tmp_path, html)
    assert scores.list_score(7)["value"] == 112.5 and scores.list_score(7)["physical"] is None


def test_a_provisional_score_from_shorter_games_is_shown_and_labelled(tmp_path):
    row = dict(physical_row(7, "Championship", "25/26", "dm", physical=108.6, status="sport_science_provisional", full_games=0.0),
               ss_short_games=5)
    physical = physical_scores(tmp_path, physical_page([row])).list_score(7)["physical"]
    assert physical["value"] == 108.6 and physical["provisional"] is True
    assert (physical["full_games"], physical["short_games"]) == (0.0, 5)


def test_with_no_score_this_season_the_earlier_score_comes_beside_it_not_as_it(tmp_path):
    now = dict(physical_row(7, "Championship", "25/26", "dm", physical=None, status="sport_science_too_few_full_games", full_games=0.0),
               physical_prev=98.97, physical_prev_season="24/25", physical_prev_league="Championship", physical_prev_pos="dm",
               physical_prev_status="sport_science")
    old = physical_row(7, "Championship", "24/25", "dm", physical=98.97)
    physical = physical_scores(tmp_path, physical_page([now, old])).list_score(7)["physical"]
    assert physical["value"] is None  # lists, sorting and filters still read this season only
    prev = physical["previous"]
    assert (prev["value"], prev["season"], prev["league"], prev["provisional"]) == (98.97, "24/25", "Championship", False)
    assert prev["band_name"] == "Around average" and prev["low"] == 95.9 and len(prev["parts"]) == 3


def test_career_scores_at_other_positions_are_the_newest_inside_the_career_window(tmp_path):
    def at(season, minutes, t, rel):
        row = sec_row(9, season, minutes, t, 100.0, [40.0], [None], "no_skillcorner")
        row[14] = rel
        return row
    own = {"fbwb": [at("26/27", 900, 2027.0, 101.0)],
           "winger": [at("25/26", 2500, 2026.0, 108.4), at("24/25", 2500, 2025.0, 99.0)],  # the newest one only
           "am": [at("23/24", 2500, 2024.0, 95.0)],  # older than the 2.5-year window
           "cm": [at("26/27", 500, 2027.0, None)]}  # no career score there
    out = cafc_scores(tmp_path, secondary_page(own, {}, {p: [p] for p in own})).for_player(9)
    assert out["headline"]["position"] == "FBWB"
    # He has played most on the wing inside the window, so that career score leads and full-back is the other one.
    assert out["main"] == {"position": "WINGER", "season": "25/26", "rel": 108.4, "relN": 2,
                           "rel_band": 4, "rel_band_name": "Strong starter"}
    assert [(r["position"], r["season"], r["rel"]) for r in out["career_positions"]] == [("FBWB", "26/27", 101.0)]
    assert cafc_scores(tmp_path, secondary_page(SEC_OWN, SEC_SECONDARY, SEC_ROLES)).for_player(5)["career_positions"] == []


def test_the_main_position_splits_a_season_scored_at_two_positions(tmp_path):
    def at(season, minutes, t, rel=100.0):
        row = sec_row(9, season, minutes, t, 100.0, [40.0], [None], "no_skillcorner")
        row[14] = rel
        return row

    def lead(own):
        out = cafc_scores(tmp_path, secondary_page(own, {}, {p: [p] for p in own})).for_player(9)
        return out["headline"]["position"], out["main"]["position"]
    # 3,000 minutes at two positions is 1,500 each: 2,000 on the wing the year before beats either.
    both = {"am": [at("26/27", 3000, 2027.0)], "cm": [at("26/27", 3000, 2027.0)], "winger": [at("25/26", 2000, 2026.0)]}
    assert lead(both)[1] == "WINGER"
    # A tie keeps this season's position, and so does a main position with no career score.
    assert lead({"striker": [at("26/27", 1000, 2027.0)], "winger": [at("25/26", 1000, 2026.0)]}) == ("STRIKER", "STRIKER")
    assert lead({"striker": [at("26/27", 500, 2027.0)], "winger": [at("25/26", 2500, 2026.0, None)]}) == ("STRIKER", "STRIKER")
    # Older than the career window: not counted.
    assert lead({"striker": [at("26/27", 500, 2027.0)], "winger": [at("23/24", 3000, 2024.0)]}) == ("STRIKER", "STRIKER")
