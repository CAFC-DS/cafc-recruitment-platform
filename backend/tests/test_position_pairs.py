from datetime import datetime

import main


CUPS = {"EFL Cup", "Cup", "WM-Qualifikation Europa", "UEFA Europa League", "Svenska Cupen"}
FRIENDLIES = {"Freundschaftsspiele"}


def _type(comp):
    return "Cup" if comp in CUPS else "Friendly" if comp in FRIENDLIES else "League"


def _rows(*items):
    return [
        (comp, season, _type(comp), minutes * 60, datetime.fromisoformat(day) if day else None)
        for comp, season, minutes, day in items
    ]


def _first(rows):
    return main.order_position_pairs(rows)[0]


def test_calendar_season_beats_an_older_split_season_label():
    # Player 3016's real shape: text sort put the 1-match EFL Cup 25/26 first.
    rows = _rows(
        ("EFL Cup", "25/26", 94, "2025-08-12"),
        ("Championship", "24/25", 101, "2024-12-21"),
        ("Allsvenskan", "2026", 1425, "2026-11-29"),
        ("Allsvenskan", "2025", 308, "2025-11-09"),
    )
    assert _first(rows) == {"competition": "Allsvenskan", "season": "2026"}


def test_international_matches_in_an_older_split_season_do_not_win():
    # Player 3330: friendlies and qualifiers in 25/26 against a full 2026 league season.
    rows = _rows(
        ("Freundschaftsspiele", "25/26", 90, "2025-10-10"),
        ("WM-Qualifikation Europa", "25/26", 300, "2025-11-17"),
        ("Veikkausliiga", "2026", 2400, "2026-10-25"),
    )
    assert _first(rows) == {"competition": "Veikkausliiga", "season": "2026"}


def test_most_minutes_wins_within_the_latest_season():
    rows = _rows(
        ("Cup", "26/27", 180, "2026-12-10"),
        ("League", "26/27", 1300, "2026-12-06"),
        ("League", "25/26", 3000, "2026-05-01"),
    )
    pairs = main.order_position_pairs(rows)
    assert pairs[0] == {"competition": "League", "season": "26/27"}
    assert pairs[1] == {"competition": "Cup", "season": "26/27"}
    assert pairs[2] == {"competition": "League", "season": "25/26"}


def test_changing_competition_still_lands_on_its_latest_season():
    pairs = main.order_position_pairs(_rows(
        ("Allsvenskan", "2026", 1425, "2026-11-29"),
        ("Allsvenskan", "2023", 1999, "2023-11-12"),
        ("Allsvenskan", "2025", 308, "2025-11-09"),
        ("EFL Cup", "24/25", 191, "2024-10-30"),
        ("EFL Cup", "25/26", 94, "2025-08-12"),
    ))
    assert [p["season"] for p in pairs if p["competition"] == "Allsvenskan"] == ["2026", "2025", "2023"]
    assert main.select_metric_season(pairs, "EFL Cup", None) == {"competition": "EFL Cup", "season": "25/26"}
    assert main.select_metric_season(pairs, "Allsvenskan", "2023") == {"competition": "Allsvenskan", "season": "2023"}


def test_seasons_without_match_dates_fall_back_to_the_label():
    pairs = main.order_position_pairs(_rows(
        ("A", "2025", 900, None),
        ("B", "25/26", 100, None),
        ("C", "2024", 2000, None),
    ))
    assert [p["season"] for p in pairs] == ["25/26", "2025", "2024"]
    dated = main.order_position_pairs(_rows(("A", "2025", 900, None), ("B", "2024", 100, "2024-05-01")))
    assert dated[0]["season"] == "2024"


def test_a_league_beats_a_cup_with_more_minutes_in_the_latest_season():
    pairs = main.order_position_pairs(_rows(
        ("Svenska Cupen", "2026", 900, "2026-11-30"),
        ("Allsvenskan", "2026", 400, "2026-11-29"),
    ))
    assert pairs[0] == {"competition": "Allsvenskan", "season": "2026"}


def test_cups_and_friendlies_only_when_the_latest_season_has_no_league():
    pairs = main.order_position_pairs(_rows(
        ("Freundschaftsspiele", "26/27", 90, "2026-12-01"),
        ("EFL Cup", "26/27", 180, "2026-11-20"),
        ("Allsvenskan", "2026", 2400, "2026-11-08"),
    ))
    assert pairs[0] == {"competition": "EFL Cup", "season": "26/27"}
    assert pairs[1] == {"competition": "Freundschaftsspiele", "season": "26/27"}


def test_the_label_reason_says_whether_the_season_was_picked():
    assert main.position_selection_reason(None, None, "Allsvenskan", "2026") == "default"
    assert main.position_selection_reason("EFL Cup", None, "EFL Cup", "25/26") == "competition_latest"
    assert main.position_selection_reason("Allsvenskan", "2025", "Allsvenskan", "2025") == "chosen"
