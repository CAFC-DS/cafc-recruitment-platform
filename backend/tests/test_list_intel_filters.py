"""Intel/date/deal/salary/fee filters use one report and stable player IDs."""
import asyncio
import sqlite3
from datetime import date, datetime
from decimal import Decimal
from types import SimpleNamespace
from unittest.mock import MagicMock

from fastapi import HTTPException
from fastapi.testclient import TestClient
import pytest

import main
from list_intel_filters import agent_rec_matches, gbp_fee_range, intel_matches


@pytest.mark.parametrize("text,expected", [
    ("Free", (0, 0)), ("~£1.7M - £2.2M", (1700000, 2200000)),
    ("£850K - £1.3M", (850000, 1300000)), ("£300-350K", (300000, 350000)),
    ("100,000", (100000, 100000)), ("GBP 1m+", (1000000, None)),
    ("€2M", None), ("unknown", None), ("£2M-€3M", None), ("£3m-£2m", None),
])
def test_fee_ranges(text, expected):
    assert gbp_fee_range(text) == expected


def test_intel_ranges_overlap_inclusively():
    now = date(2026, 12, 1)
    report = [now, 'free,permanent', '£800k-£1.3m', 6000, 8000, None, None, None, 4000]
    assert intel_matches(*report, date_from=now, date_to=now, deal_types={'permanent'},
                         salary_min=8000, salary_max=8500, fee_max=800000)
    assert intel_matches(*report, salary_min=4000, salary_max=4000)
    assert not intel_matches(*report, deal_types={'loan'})
    assert not intel_matches(*report, salary_min=4500, salary_max=5500)
    assert not intel_matches(*report, fee_max=799999)
    assert not intel_matches(*report, date_from=date(2026, 12, 2))


@pytest.mark.parametrize("filters", [
    {"intel_deal_types": "made_up"},
    {"intel_reference_ratings": "made_up"},
    {"intel_player_recommendations": "Mixed"},
    {"intel_date_from": date(2026, 12, 17), "intel_date_to": date(2026, 12, 16)},
    {"intel_salary_min": 9000, "intel_salary_max": 8000},
    {"intel_fee_min": -1},
    {"intel_fee_min": Decimal("NaN")},
    {"intel_fee_min": Decimal("12.345")},
    {"intel_fee_min": Decimal("1000000000000")},
])
def test_bad_ranges_are_client_errors(filters):
    with pytest.raises(HTTPException) as exc:
        asyncio.run(main.get_all_lists_with_details(current_user=SimpleNamespace(role=main.ROLE_ADMIN), **filters))
    assert exc.value.status_code == 422


def test_only_matching_single_report_keeps_list_membership(monkeypatch):
    cursor = MagicMock()
    conn = MagicMock()
    conn.cursor.return_value = cursor
    now = datetime(2026, 12, 1)
    lists = [(1, "List", None, 1, now, now, "admin", None, None)]
    players = [(1, row_id, external_id, internal_id, 0, None, 1, now, "Stage 1",
                "Player", None, None, "RB", "Club", 24, "admin",
                "external" if external_id else "internal", external_id, resolved_id)
               for row_id, external_id, internal_id, resolved_id in [
                   (101, 101, None, 1101), (102, 102, None, 1102), (103, None, 103, 103),
                   (104, 104, None, 1104), (105, 105, None, 1105),
                   (106, 106, None, 1106), (107, None, 1107, 1107),
               ]]

    # 101 and 103 have a single report matching all fields (103 via canonical identity).
    # 102 has loan only with the wrong fee and a separate non-loan with the correct fee.
    # 104 has a similarly priced foreign fee, not a GBP figure.
    reports = [
        (101, "external", None, now.date(), "loan", "£100k", 7000, 8000, None, 6000, 7000, None),
        (102, "external", None, now.date(), "loan", "£2m", 7000, 8000, None, None, None, None),
        (102, "external", None, now.date(), "permanent", "£100k", 7000, 8000, None, None, None, None),
        (202, "external", 103, now.date(), "loan", "£100k", None, None, None, 6000, 7000, None),
        (104, "external", None, now.date(), "loan", "€100k", 7000, 8000, None, None, None, None),
        (1105, "internal", None, now.date(), "loan", "£100k", 7000, 8000, None, None, None, None),
    ]

    def rec(player_id, source, canonical_id, deal, currency, fee):
        return (player_id, source, canonical_id, now.date(), deal, None, currency, fee, fee, fee,
                "GBP", 7000, 8000, None, None, None, None, None)

    recs = [
        rec(106, "external", None, "Permanent Transfer,Loan", "GBP", 100000),
        rec(207, "external", 1107, "Loan", "GBP", 100000),
        # Player 102's cheap agent rec is not a loan either.
        rec(102, "external", None, "Permanent Transfer", "GBP", 100000),
        rec(104, "external", None, "Loan", "EUR", 100000),
    ]

    def fetch():
        query = cursor.execute.call_args.args[0]
        if "pl.LIST_CATEGORY" in query:
            return lists
        if "ORDER BY pli.LIST_ID, pli.DISPLAY_ORDER" in query:
            return players
        if "CAST(pi.DATE_OF_INFORMATION AS DATE)" in query:
            return reports
        if "pr.LINKED_UNIVERSAL_ID" in query:
            return recs
        return []

    cursor.fetchall.side_effect = fetch
    monkeypatch.setattr(main, "get_snowflake_connection", lambda: conn)
    monkeypatch.setattr(main, "ensure_player_lists_category_column", lambda cursor: None)
    response = asyncio.run(main.get_all_lists_with_details(
        current_user=SimpleNamespace(role=main.ROLE_ADMIN),
        intel_date_from=now.date(), intel_date_to=now.date(), intel_deal_types="loan",
        intel_salary_min=7000, intel_fee_max=100000,
    ))
    assert [player["item_id"] for player in response["lists"][0]["players"]] == [101, 103, 105, 106, 107]


@pytest.mark.parametrize("deal,currency,low,high,expected", [
    ("Permanent Transfer", "GBP", 100000, 200000, True),
    ("Loan, Permanent Transfer", "GBP", 100000, 200000, True),
    ("Loan", "GBP", 100000, 200000, False),
    ("Permanent Transfer", "EUR", 100000, 200000, False),
    ("Permanent Transfer", None, 100000, 200000, False),
])
def test_agent_rec_inclusive_ranges_and_deal_labels(deal, currency, low, high, expected):
    day = date(2026, 12, 17)
    assert agent_rec_matches(
        day, deal, None, currency, low, high, None,
        "GBP", 6000, 8000, None, "EUR", 8000, 10000, None,
        date_from=day, date_to=day, deal_types={"permanent"}, salary_max=6500,
        fee_min=200000,
    ) is expected


def test_agent_rec_presence_and_clear_free_transfer():
    blank = [None] * 13
    assert agent_rec_matches(None, None, *blank)
    assert agent_rec_matches(None, "Free", *blank, fee_max=0)
    assert not agent_rec_matches(None, "Free,Permanent Transfer", *blank, fee_max=0)
    assert not agent_rec_matches(None, None, *blank, date_from=date(2026, 12, 17))


def test_agents_not_used_to_expand_list_permissions():
    with pytest.raises(HTTPException) as exc:
        asyncio.run(main.get_all_lists_with_details(
            current_user=SimpleNamespace(role=main.ROLE_SCOUT), intel_only=True
        ))
    assert exc.value.status_code == 403


def test_form_filters_http_keep_form_types_dates_and_linked_intel_separate(monkeypatch):
    cursor = MagicMock()
    conn = MagicMock()
    conn.cursor.return_value = cursor
    now = datetime(2026, 12, 1)
    lists = [(1, "List", None, 1, now, now, "admin", None, None)]
    players = [(1, item, ext, internal, 0, None, 1, now, "Stage 1", "Player",
                None, None, "RB", "Club", 24, "admin", "external", ext, canonical)
               for item, ext, internal, canonical in [
                   (1, 101, None, 1101), (2, None, 1102, 1102),
                   (3, 103, None, 1103), (4, 104, None, 1104),
                   (5, 105, None, 1105), (6, 106, None, 1106),
               ]]
    forms = [
        (101, "external", "reference_form", " Positive ", "2026-12-01"),
        (202, "external", "reference_form", "Extremely Positive", "2026-12-01"),
        (103, "external", "reference_form", "Negative", "2026-12-01"),
        (104, "external", "player_information", "Positive", "2026-12-01"),
        (105, "external", "reference_form", "Positive", "2026-01-01"),
        (1105, "internal", "reference_form", "Negative", "2026-12-01"),
    ]
    forms = [(*form, "monitor" if form[0] == 103 else None) for form in forms] + [
        (101, "external", "player_information", None, "2026-12-01", " Discuss Urgently "),
        (1102, "internal", None, None, "2026-12-01", "monitor"),
        (104, "external", "player_information", None, "2026-12-01", "no action"),
        (105, "external", "player_information", None, "2026-01-01", "monitor"),
        (106, "external", "general_note", None, "2026-12-01", "monitor"),
    ]
    queried_agent_filters = []

    def fetch():
        query, *args = cursor.execute.call_args.args
        if "pl.LIST_CATEGORY" in query:
            return lists
        if "ORDER BY pli.LIST_ID, pli.DISPLAY_ORDER" in query:
            return players
        if "pi.REFERENCE_RATING" in query or "pi.ACTION_REQUIRED" in query:
            # Execute the actual predicates with SQLite's equivalent casts/bind markers.
            with sqlite3.connect(":memory:") as sqlite:
                sqlite.execute("CREATE TABLE player_information (PLAYER_ID INTEGER, DATA_SOURCE TEXT, "
                               "INTEL_TYPE TEXT, REFERENCE_RATING TEXT, DATE_OF_INFORMATION TEXT, ACTION_REQUIRED TEXT)")
                sqlite.executemany("INSERT INTO player_information VALUES (?, ?, ?, ?, ?, ?)", forms)
                sqlite.execute("CREATE TABLE core_player_id_resolutions "
                               "(SOURCE_SYSTEM TEXT, SOURCE_PLAYER_ID TEXT, CAFC_PLAYER_ID INTEGER)")
                sqlite.execute("INSERT INTO core_player_id_resolutions VALUES ('IMPECT', '202', 1102)")
                return sqlite.execute(
                    query.replace("pi.PLAYER_ID::varchar", "CAST(pi.PLAYER_ID AS TEXT)")
                    .replace("CAST(pi.DATE_OF_INFORMATION AS DATE)", "date(pi.DATE_OF_INFORMATION)")
                    .replace("%s", "?"),
                    [param.isoformat() if isinstance(param, date) else param for param in args[0]],
                ).fetchall()
        if "FROM player_recommendations pr" in query and "COALESCE(TRY_TO_DATE(pr.DATE" in query:
            queried_agent_filters.append(True)
            return [
                (101, "external", None, now.date(), "Loan", None, "GBP", 0, 0, 0,
                 "GBP", 7000, 8000, None, None, None, None, None),
                (106, "external", None, now.date(), "Loan", None, "GBP", 0, 0, 0,
                 "GBP", 7000, 8000, None, None, None, None, None),
            ]
        return []

    cursor.fetchall.side_effect = fetch
    monkeypatch.setattr(main, "core_table", lambda table: table)
    monkeypatch.setattr(main, "get_snowflake_connection", lambda: conn)
    monkeypatch.setattr(main, "ensure_player_lists_category_column", lambda cursor: None)
    monkeypatch.setitem(main.app.dependency_overrides, main.get_current_user,
                        lambda: SimpleNamespace(role=main.ROLE_ADMIN))
    client = TestClient(main.app)
    criteria = {"intel_reference_ratings": "Positive,Extremely Positive", "intel_date_from": "2026-12-01",
                "intel_date_to": "2026-12-01"}

    def get_items(params):
        response = client.get("/player-lists/all-with-details", params=params)
        assert response.status_code == 200, response.text
        return [player["item_id"] for player in response.json()["lists"][0]["players"]]

    assert get_items(criteria) == [1, 2]
    assert not queried_agent_filters
    assert get_items({**criteria, "intel_deal_types": "loan", "intel_salary_min": 7000}) == [1]
    assert queried_agent_filters == [True]
    dates = {key: val for key, val in criteria.items() if key != "intel_reference_ratings"}
    assert get_items({**dates, "intel_player_recommendations": "monitor,No Action"}) == [2, 4]
    assert get_items({**criteria, "intel_player_recommendations": "monitor"}) == [2]
    assert get_items({
        **criteria, "intel_player_recommendations": "discuss urgently",
        "intel_deal_types": "loan", "intel_salary_min": 7000,
    }) == [1]
    assert queried_agent_filters == [True, True]

    assert client.get("/player-lists/all-with-details", params={"intel_reference_ratings": "Monitor"}).status_code == 422
