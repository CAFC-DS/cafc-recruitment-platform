"""Intel/date/deal/salary/fee filters use one report and stable player IDs."""
import asyncio
from datetime import date, datetime
from decimal import Decimal
from types import SimpleNamespace
from unittest.mock import MagicMock

from fastapi import HTTPException
import pytest

import main
from list_intel_filters import gbp_fee_range, intel_matches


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

    def fetch():
        query = cursor.execute.call_args.args[0]
        if "pl.LIST_CATEGORY" in query:
            return lists
        if "ORDER BY pli.LIST_ID, pli.DISPLAY_ORDER" in query:
            return players
        if "CAST(pi.DATE_OF_INFORMATION AS DATE)" in query:
            return reports
        return []

    cursor.fetchall.side_effect = fetch
    monkeypatch.setattr(main, "get_snowflake_connection", lambda: conn)
    monkeypatch.setattr(main, "ensure_player_lists_category_column", lambda cursor: None)
    response = asyncio.run(main.get_all_lists_with_details(
        current_user=SimpleNamespace(role=main.ROLE_ADMIN),
        intel_date_from=now.date(), intel_date_to=now.date(), intel_deal_types="loan",
        intel_salary_min=7000, intel_fee_max=100000,
    ))
    assert [player["item_id"] for player in response["lists"][0]["players"]] == [101, 103, 105]
