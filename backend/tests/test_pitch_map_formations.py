"""How the profile pitch map turns IMPECT formations and positions into the slots it shows."""
import pytest

import main


@pytest.mark.parametrize("formation, defenders", [
    ("4-2-3-1", 4), ("3-4-3", 3), ("5-4-1 (flat)", 5), ("UNKNOWN", None), ("", None), (None, None),
])
def test_back_line_is_the_first_number(formation, defenders):
    assert main._formation_back_line(formation) == defenders


def _spell(at, formation):
    return {"gameTimeInSec": at, "formation": formation}


def test_timeline_fills_unknown_spells_with_the_last_known_shape():
    spells = [_spell(1800, "UNKNOWN"), _spell(0, "4-4-2"), _spell(3600, "3-5-2")]  # out of order on purpose
    assert main._formation_timeline(spells) == [(0, 4), (1800, 4), (3600, 3)]


def test_timeline_starts_with_the_first_known_shape():
    assert main._formation_timeline([_spell(0, "UNKNOWN"), _spell(600, "3-4-3")]) == [(0, 3), (600, 3)]


def test_timeline_is_empty_without_any_known_shape():
    assert main._formation_timeline([_spell(0, "UNKNOWN")]) == []
    assert main._formation_timeline(None) == []


def test_segments_split_a_players_time_where_the_shape_changes():
    timeline = [(0, 4), (3000, 3)]
    assert main._formation_segments(timeline, 600, 5400) == [(600, 3000, 4), (3000, 5400, 3)]
    assert main._formation_segments(timeline, 3600, 5400) == [(3600, 5400, 3)]
    assert main._formation_segments([], 0, 5400) == [(0, 5400, None)]


def test_match_shape_is_the_one_held_longest():
    assert main._match_back_line([(0, 4), (600, 3), (4000, 4)]) == 3
    assert main._match_back_line([]) is None


@pytest.mark.parametrize("position, side, back_line, slot", [
    ("LEFT_WINGBACK_DEFENDER", None, 4, ("LEFT_BACK", None)),
    ("LEFT_WINGBACK_DEFENDER", None, 3, ("LEFT_WINGBACK_DEFENDER", None)),
    ("RIGHT_WINGBACK_DEFENDER", None, None, ("RIGHT_WINGBACK_DEFENDER", None)),
    ("DEFENSE_MIDFIELD", "CENTRE", 4, ("DEFENSE_MIDFIELD", "CENTRE")),
    ("DEFENSE_MIDFIELD", "CENTRE_LEFT", 4, ("CENTRAL_MIDFIELD", "CENTRE")),
    ("CENTER_FORWARD", "CENTRE_RIGHT", 4, ("CENTER_FORWARD", "CENTRE")),
    ("CENTRAL_DEFENDER", "CENTRE_LEFT", 3, ("CENTRAL_DEFENDER", "CENTRE_LEFT")),
])
def test_wide_defenders_are_full_backs_only_in_a_back_four(position, side, back_line, slot):
    assert main._display_slot(position, side, back_line) == slot


def test_only_central_positions_keep_a_side():
    assert main._normalise_position_side("CENTRAL_DEFENDER", "LEFT") == "CENTRE_LEFT"
    assert main._normalise_position_side("CENTRAL_DEFENDER", None) == "CENTRE"
    assert main._normalise_position_side("LEFT_WINGER", "LEFT") is None


@pytest.mark.parametrize("season, end", [("2026", (2026, 11)), ("26/27", (2027, 6)), ("2026/2027", (2027, 6)), (None, (0, 0)), ("?", (0, 0))])
def test_season_end(season, end):
    assert main._season_end(season) == end


@pytest.mark.parametrize("universal_id, where, value", [
    ("internal_901", "CAFC_MATCH_ID", 901), ("external_264604", "ID", 264604), ("external_264604.00000", "ID", 264604),
])
def test_match_lookup_uses_the_right_id_column(universal_id, where, value):
    clause, params = main.resolve_match_lookup(universal_id)
    assert clause.startswith(f"{where} = ") and params == [value]
    assert universal_id.split("_")[0] in clause
