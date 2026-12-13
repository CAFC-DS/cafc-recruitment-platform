"""The submitted date on an agent recommendation is stamped by the server.

Agents used to type it into the portal form, which let a 2029 date and two
birth dates through. The server now ignores any date the client sends, and an
edit keeps the original submitted date.
"""
import asyncio
import os
import sys
from datetime import datetime
from unittest.mock import MagicMock, patch

sys.path.insert(0, os.path.dirname(os.path.dirname(os.path.abspath(__file__))))

import main
from tests.test_agent_recommendation_edit_link import _call_update_endpoint


class _FakeUser:
    id = 1
    email = "agent@example.com"


def _prepare(submission_date):
    with patch.object(main, "get_agent_profile_row", return_value=None):
        return main.prepare_agent_recommendation_payload(
            cursor=MagicMock(),
            current_user=_FakeUser(),
            agent_name="Agent Smith",
            agency=None,
            agent_email="agent@example.com",
            agent_number="+447700900000",
            submission_date=submission_date,
            player_name="Jon Smith",
            player_date_of_birth=None,
            recommended_position="LB",
            transfermarkt_link="https://www.transfermarkt.co.uk/jon-smith/profil/spieler/1",
            agreement_type="Mandate (Player)",
            confirmed_contract_expiry="2028-06-30",
            contract_options="None",
            potential_deal_type="Loan",
            transfer_fee=None,
            transfer_fee_currency=None,
            current_wages_per_week=None,
            current_wages_currency=None,
            wage_basis=None,
            current_wages_basis=None,
            expected_wages_per_week="1000",
            expected_wages_currency="GBP",
            expected_wages_basis="Gross",
            additional_information=None,
        )


def test_future_client_date_is_ignored():
    assert _prepare("2029-06-30")["DATE"] == datetime.utcnow().date()


def test_birth_date_in_date_field_is_ignored():
    assert _prepare("2001-05-28")["DATE"] == datetime.utcnow().date()


def test_missing_client_date_is_allowed():
    assert _prepare(None)["DATE"] == datetime.utcnow().date()


def test_edit_does_not_overwrite_submitted_date():
    _, _, _, fake_cursor = asyncio.run(
        _call_update_endpoint(
            player_name="Jon Smith",
            player_dob_str="2000-01-01",
            player_manual_entry=False,
            linked_universal_id="external_42",
        )
    )
    update_sql = [
        call.args[0] for call in fake_cursor.execute.call_args_list
        if call.args[0].lstrip().startswith("UPDATE") and "player_recommendations" in call.args[0]
    ]
    assert len(update_sql) == 1
    assert "DATE =" not in update_sql[0].replace("UPDATED_AT", "").replace("DATE_OF_BIRTH", "")
