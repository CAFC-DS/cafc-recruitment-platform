"""GBE / ESC pills reach list rows and the profile endpoint, and never break either when FMDB is missing."""
import asyncio
import os
import sys
from datetime import datetime
from types import SimpleNamespace
from unittest.mock import MagicMock, patch

import pytest
from fastapi import HTTPException

sys.path.insert(0, os.path.dirname(os.path.dirname(os.path.abspath(__file__))))
import main
from services.fmdb_eligibility import FmdbEligibility

PILLS = {"fmdb_id": "1", "gbe": {"key": "pass", "label": "GBE Pass"}, "esc": None}
ADMIN = SimpleNamespace(id=1, role=main.ROLE_ADMIN)


def _lists(lookup):
    """The lists endpoint with two players (CAFC ids 7 and 8); the database layer is faked by query text."""
    players = [
        (1, 11, 70, 7, 0, None, 1, datetime(2026, 1, 1), "Stage 1", "Linked", "L", "Player", "CB", "Club", 25, "u", "external", 70),
        (1, 12, 80, 8, 1, None, 1, datetime(2026, 1, 1), "Stage 1", "Unlinked", "U", "Player", "CB", "Club", 25, "u", "external", 80),
        # External rows on the live lists often carry only the IMPECT id.
        (1, 13, 90, None, 2, None, 1, datetime(2026, 1, 1), "Stage 1", "ImpectOnly", "I", "Player", "CB", "Club", 25, "u", "external", 90),
    ]
    cursor = MagicMock()
    cursor.description = []

    def execute(sql, *_args, **_kwargs):
        text = " ".join(str(sql).split())
        if "player_list_items pli" in text.lower() or "pli.ID" in text or "CLUB_MOVE_PLAYER_ID" in text:
            cursor.fetchall.return_value = players
        elif "player_lists pl" in text.lower() or "pl.LIST_NAME" in text:
            cursor.fetchall.return_value = [(1, "RCB", None, 1, None, None, None, None, None)]
        else:
            cursor.fetchall.return_value = []

    cursor.execute.side_effect = execute
    connection = MagicMock()
    connection.cursor.return_value = cursor
    args = dict(
        player_name=None, position=None, club=None, competition=None, min_age=None, max_age=None,
        min_score=None, max_score=None, performance_scores=None, min_data_score=None, max_data_score=None,
        min_reports=None, max_reports=None, stages=None, archived_reasons=None, initial_reasons=None,
        recency_months=None, include_archived=False, include_flags=False, category="first_team",
    )
    reader = MagicMock(enabled=True, row_key=FmdbEligibility.row_key)
    reader.for_players.side_effect = lookup
    with patch.object(main, "get_snowflake_connection", return_value=connection), \
         patch.object(main, "ensure_player_lists_category_column"), \
         patch.object(main, "fmdb_eligibility", reader), \
         patch.object(main.data_scores, "list_score", return_value=None):
        result = asyncio.run(main.get_all_lists_with_details(current_user=ADMIN, **args))
    return reader, {p["player_name"]: p["eligibility"] for lst in result["lists"] for p in lst["players"]}


def test_list_rows_carry_pills_from_one_batched_lookup():
    other = {**PILLS, "fmdb_id": "2"}
    reader, rows = _lists(lambda _cursor, keys: {k: v for k, v in {("cafc", 7): PILLS, ("impect", 90): other}.items() if k in keys})
    assert rows == {"Linked": PILLS, "Unlinked": None, "ImpectOnly": other}
    reader.for_players.assert_called_once()
    assert set(reader.for_players.call_args[0][1]) == {("cafc", 7), ("cafc", 8), ("impect", 90)}


def test_list_still_loads_when_fmdb_fails():
    def boom(*_):
        raise RuntimeError("FMDB tables missing")
    _, rows = _lists(boom)
    assert rows == {"Linked": None, "Unlinked": None, "ImpectOnly": None}


def _profile(reader, player=(70, 7, "Name")):
    cursor = MagicMock()
    connection = MagicMock()
    connection.cursor.return_value = cursor
    with patch.object(main, "get_snowflake_connection", return_value=connection), \
         patch.object(main, "find_player_by_universal_or_legacy_id", return_value=(player, "external")), \
         patch.object(main, "fmdb_eligibility", reader):
        return asyncio.run(main.get_player_eligibility("external_70", current_user=ADMIN))


def test_profile_endpoint_reads_by_cafc_id():
    reader = MagicMock(enabled=True)
    reader.for_player.return_value = PILLS
    assert _profile(reader) == {"available": True, "connected": True, "message": None, "fmdb": PILLS}
    assert reader.for_player.call_args[0][1] == 7


def test_profile_endpoint_says_when_nothing_is_linked_or_connected():
    unlinked = MagicMock(enabled=True)
    unlinked.for_player.return_value = None
    assert _profile(unlinked)["available"] is False and _profile(unlinked)["connected"] is True
    off = MagicMock(enabled=False)
    out = _profile(off)
    assert out["available"] is False and out["connected"] is False
    off.for_player.assert_not_called()


def test_profile_endpoint_404_for_unknown_player():
    reader = MagicMock(enabled=True)
    with pytest.raises(HTTPException) as err:
        _profile(reader, player=None)
    assert err.value.status_code == 404
