"""Finding a fixture and adding one by hand (GET /matches/search, POST /matches)."""
import asyncio
from datetime import datetime
from unittest.mock import MagicMock

import pytest
from fastapi import HTTPException

import main


@pytest.fixture
def db(monkeypatch):
    cursor = MagicMock()
    conn = MagicMock()
    conn.cursor.return_value = cursor
    monkeypatch.setattr(main, "get_snowflake_connection", lambda: conn)
    monkeypatch.setattr(main, "WRITES_TO_CORE", True)
    return conn, cursor


def _add(**ids):
    match = main.Match(homeTeam="Panama", awayTeam="Curaçao", date="2026-11-15", **ids)
    return asyncio.run(main.add_match(match, current_user=MagicMock()))


def _inserts(cursor):
    return [call.args for call in cursor.execute.call_args_list if "INSERT INTO" in call.args[0]]


# ---- reading the search box ----

@pytest.mark.parametrize("team, expected", [
    ("Aston Villa", "aston villa"),
    ("Real Valladolid", "real valladolid"),
    ("FC Volendam", "fc volendam"),
    ("Rot-Weiss Essen", "rot-weiss essen"),
    ("Curaçao", "curacao"),
    ("  Celtic  ", "celtic"),
])
def test_one_team_is_searched_whole(team, expected):
    assert main.parse_fixture_search_query(team) == {"mode": "single_team", "query": expected}


@pytest.mark.parametrize("query", ["Panama vs Curaçao", "Panama v Curacao", "Panama - Curacao", "PANAMA VS CURACAO"])
def test_two_teams_are_split_at_the_separator(query):
    assert main.parse_fixture_search_query(query) == {"mode": "both_teams", "team1": "panama", "team2": "curacao"}


def test_a_team_starting_with_v_is_kept_whole_on_either_side():
    assert main.parse_fixture_search_query("Aston Villa v Real Valladolid") == {
        "mode": "both_teams", "team1": "aston villa", "team2": "real valladolid"}


@pytest.mark.parametrize("query", ["Celtic vs", "Celtic v", "Celtic vs ", "Celtic -"])
def test_a_half_typed_search_uses_the_first_team(query):
    assert main.parse_fixture_search_query(query) == {"mode": "single_team", "query": "celtic"}


# ---- searching ----

def _search(query):
    search = getattr(main.search_matches, "__wrapped__", main.search_matches)
    result = search(query, current_user=MagicMock())
    return asyncio.run(result) if asyncio.iscoroutine(result) else result


def test_search_labels_fixtures_and_keeps_manual_and_impect_ids_apart(db):
    _, cursor = db
    cursor.fetchall.return_value = [
        (901, "Panama", "Curaçao", datetime(2026, 11, 15), "internal", "manual"),
        (264604, "Panama", "England", datetime(2026, 6, 27, 21), "external", "external"),
    ]
    manual, impect = _search("Panama")
    assert (manual["universal_id"], impect["universal_id"]) == ("internal_901", "external_264604")
    assert manual["display_label"] == "Panama vs Curaçao - 15/11/2026"


def test_search_for_two_teams_looks_both_ways_round(db):
    _, cursor = db
    cursor.fetchall.return_value = []
    assert _search("Panama vs Curacao") == []
    assert cursor.execute.call_args.args[1] == ("%panama%", "%curacao%", "%curacao%", "%panama%") * 2


# ---- adding ----

def test_add_saves_the_fixture_and_its_identity(db):
    conn, cursor = db
    cursor.fetchone.side_effect = [None, (901,)]  # no duplicate, then the new id
    result = _add(homeTeamId=78, awayTeamId=687)
    fixture, identity = _inserts(cursor)
    assert "CORE.FIXTURES" in fixture[0] and fixture[1] == (901, 78, 687, "2026-11-15")
    assert "CORE.FIXTURE_IDENTITIES" in identity[0]
    assert identity[1] == (901, "app_901", "78", "687", "2026-11-15")
    assert result["universal_id"] == "internal_901"
    conn.commit.assert_called_once()
    conn.close.assert_called_once()


def test_add_returns_the_existing_fixture_instead_of_a_copy(db):
    conn, cursor = db
    cursor.fetchone.return_value = (2851769, 264604, "Panama", "Curaçao", datetime(2026, 11, 15), "external")
    result = _add(homeTeamId=78, awayTeamId=687)
    assert result["message"] == "Match already exists"
    assert result["existing_match"]["universal_id"] == "external_264604"
    assert _inserts(cursor) == []
    conn.commit.assert_not_called()


@pytest.mark.parametrize("ids", [{}, {"homeTeamId": 78}, {"awayTeamId": 687}])
def test_add_needs_both_teams_from_the_list(db, ids):
    conn, cursor = db
    cursor.fetchone.return_value = None
    with pytest.raises(HTTPException) as error:
        _add(**ids)
    assert error.value.status_code == 400
    assert _inserts(cursor) == []
    conn.commit.assert_not_called()


def test_add_saves_nothing_if_the_second_insert_fails(db):
    conn, cursor = db
    cursor.fetchone.side_effect = [None, (901,)]

    def execute(sql, *args):
        if "FIXTURE_IDENTITIES" in sql:
            raise RuntimeError("lost connection")

    cursor.execute.side_effect = execute
    with pytest.raises(HTTPException) as error:
        _add(homeTeamId=78, awayTeamId=687)
    assert error.value.status_code == 500
    conn.rollback.assert_called_once()
    conn.commit.assert_not_called()
    conn.close.assert_called_once()


def test_add_looks_for_the_same_game_either_way_round_and_a_day_either_side(db):
    _, cursor = db
    cursor.fetchone.return_value = (2851769, 264604, "Curaçao", "Panama", datetime(2026, 11, 14, 22), "external")
    result = _add(homeTeamId=78, awayTeamId=687)
    sql, params = cursor.execute.call_args_list[0].args
    assert "HOMESQUADID = %s" in sql and "DATEDIFF('day', SCHEDULEDDATE, %s::DATE)) <= 1" in sql
    assert params == (78, 687, 687, 78, "2026-11-15", "2026-11-15")
    assert result["message"] == "Match already exists"
