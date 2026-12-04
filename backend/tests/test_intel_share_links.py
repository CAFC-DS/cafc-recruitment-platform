"""Intel report share links: role gates, public link checks, and table isolation."""
import os
import sys
from datetime import datetime, timedelta
from types import SimpleNamespace
from unittest.mock import MagicMock, patch

import pytest
from fastapi.testclient import TestClient

sys.path.insert(0, os.path.dirname(os.path.dirname(os.path.abspath(__file__))))
import main

INTEL = {"intel_id": 7, "player_name": "Jon Smith", "player_id": 99, "contact_name": "Agent A"}


@pytest.fixture
def db():
    cursor = MagicMock()
    connection = MagicMock()
    connection.cursor.return_value = cursor
    with patch.object(main, "get_snowflake_connection", return_value=connection):
        yield cursor
    main.app.dependency_overrides.clear()


def _as(role):
    main.app.dependency_overrides[main.get_current_user] = lambda: SimpleNamespace(
        id=1, role=role, username="u", email="e", firstname="", lastname=""
    )
    return TestClient(main.app)


@pytest.mark.parametrize("role", [main.ROLE_INTEL_REVIEWER, main.ROLE_MANAGER, main.ROLE_SCOUT])
@pytest.mark.parametrize(
    "method,path",
    [("post", "/intel_reports/7/share"), ("get", "/intel_reports/7/shares"), ("delete", "/shared-intel/tok")],
)
def test_only_intel_managers_manage_links(db, role, method, path):
    response = getattr(_as(role), method)(path)
    assert response.status_code == 403
    db.execute.assert_not_called()


@pytest.mark.parametrize("role", [main.ROLE_ADMIN, main.ROLE_SENIOR_MANAGER])
def test_intel_managers_create_links_in_the_intel_table(db, role):
    db.fetchone.return_value = (7,)
    response = _as(role).post("/intel_reports/7/share")
    assert response.status_code == 200, response.text
    assert "/shared-intel/" in response.json()["share_url"]
    insert_sql = db.execute.call_args_list[-1].args[0]
    assert "shared_intel_links" in insert_sql
    assert "shared_report_links" not in insert_sql


def test_create_link_for_missing_report_is_404(db):
    db.fetchone.return_value = None
    assert _as(main.ROLE_ADMIN).post("/intel_reports/7/share").status_code == 404


def test_signed_in_view_of_missing_report_is_404_not_500(db):
    db.fetchone.return_value = None
    assert _as(main.ROLE_ADMIN).get("/intel_reports/7").status_code == 404


def test_public_link_returns_report_and_counts_the_view(db):
    db.fetchone.return_value = (7, None, True)
    with patch.object(main, "_fetch_intel_report", return_value=dict(INTEL)) as fetch:
        response = TestClient(main.app).get("/public/intel/tok")
    assert response.status_code == 200, response.text
    body = response.json()
    fetch.assert_called_once_with(db, 7)
    assert body["is_shared_view"] is True
    assert body["contact_name"] == "Agent A"
    assert "player_id" not in body
    assert any("ACCESS_COUNT" in c.args[0] for c in db.execute.call_args_list)


@pytest.mark.parametrize(
    "link,status",
    [(None, 404), ((7, None, False), 403), ((7, datetime.now() - timedelta(days=1), True), 403)],
)
def test_public_link_refuses_missing_revoked_and_expired(db, link, status):
    db.fetchone.return_value = link
    with patch.object(main, "_fetch_intel_report") as fetch:
        response = TestClient(main.app).get("/public/intel/tok")
    assert response.status_code == status
    fetch.assert_not_called()


def test_public_intel_lookup_only_reads_the_intel_table(db):
    db.fetchone.return_value = None
    TestClient(main.app).get("/public/intel/tok")
    assert "shared_intel_links" in db.execute.call_args_list[0].args[0]
