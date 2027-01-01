import logging
import canonical_players
import agent_contacts
from list_intel_filters import DEAL_TYPES as INTEL_DEAL_TYPES, agent_rec_matches, intel_matches
from decimal import Decimal

# Configure logging
logging.basicConfig(
    handlers=[logging.FileHandler("backend_errors.log"), logging.StreamHandler()],
    level=logging.ERROR,
    format="%(asctime)s - %(levelname)s - %(message)s",
)

from fastapi import FastAPI, HTTPException, Request, Depends, status, UploadFile, File, Form, Query, Response
from fastapi.middleware.cors import CORSMiddleware
from fastapi.security import OAuth2PasswordBearer, OAuth2PasswordRequestForm
from dotenv import load_dotenv
import os
import snowflake.connector
from snowflake.connector.connection import SnowflakeConnection
from cryptography.hazmat.backends import default_backend
from cryptography.hazmat.primitives import serialization
from pydantic import BaseModel
from typing import List, Optional, Dict, Any, Tuple, Union
import time
import calendar
import datetime
from passlib.context import CryptContext
from jose import JWTError, jwt
from datetime import datetime, timedelta, date
import asyncio
from functools import lru_cache
from blocking_io import offload_read, invalidate_read_caches, read_cache_is_current
import unicodedata
import re
import threading
from queue import Queue, Empty
import smtplib
from email.mime.text import MIMEText
from email.mime.multipart import MIMEMultipart
import requests
import uuid
import math
import statistics
import secrets
import hashlib
import tempfile
import os.path
import csv
import io
import json
import boto3
from botocore.config import Config as BotoConfig
from botocore.exceptions import BotoCoreError, ClientError

# Import chatbot services
from services.sql_generator import SQLGeneratorService
from services.schema_service import SchemaService
from services.club_moves import get_club_move
from services.data_scores import data_scores
from services.fmdb_eligibility import fmdb_eligibility
from services.physical_data import SCALE as PHYSICAL_SCALE, target_for_player
from services.ollama_service import ollama_service

# Import iteration mapping
from iteration_mapping import ITERATION_MAPPING

# Import shared duplicate-player scoring (pure, DB-free)
from duplicate_detection import score_player_match, score_intake_match, normalize_text as dd_normalize_text
from lifecycle_db import acquire_mutex, update_recommendation_status

# Load environment variables from .env file
load_dotenv()


# Text normalization utility for accent-insensitive search
def normalize_text(text: str) -> str:
    """Remove diacritical marks (accents) from text for accent-insensitive search

    DEPRECATED: This function is no longer used for database queries.
    All player search endpoints now use Snowflake's NORMALIZE_TEXT_UDF() for
    native accent-insensitive matching, which is more efficient and requires
    no maintenance.

    This function is kept for potential future client-side text processing needs.
    """
    if not text:
        return ""
    # Decompose combined characters and remove diacritical marks
    normalized = unicodedata.normalize("NFD", text)
    return "".join(
        char for char in normalized if unicodedata.category(char) != "Mn"
    ).lower()


# Letters that are distinct base letters in Unicode (not accents), so the
# NORMALIZE_TEXT_UDF accent-strip leaves them alone: "Mikołajewski" would never
# match a typed "Mikolajewski". Search SQL wraps the UDF in the same TRANSLATE.
# Search only - exact name linking keeps the stricter normalize_text.
SEARCH_FOLD_FROM = "łđøħı"
SEARCH_FOLD_TO = "ldohi"
_SEARCH_FOLD = str.maketrans(SEARCH_FOLD_FROM, SEARCH_FOLD_TO)


def search_text(text: str) -> str:
    """normalize_text plus the letter folding used by player/club search SQL."""
    return normalize_text(text or "").translate(_SEARCH_FOLD)


# Universal ID helper functions for mixed data sources
def _universal_id_num(value):
    """Normalize an id for a universal-id string. Canonical APP_COMPAT views
    can surface ids as Decimal with scale (e.g. 2849300.00000), which would
    break the int() parsing in resolve_*_lookup."""
    try:
        return int(value)
    except (TypeError, ValueError):
        return value


def get_player_universal_id(player_row):
    """Get the appropriate ID based on data source"""
    if player_row.get("DATA_SOURCE") == "internal":
        return f"internal_{_universal_id_num(player_row['CAFC_PLAYER_ID'])}"
    else:
        return f"external_{_universal_id_num(player_row['PLAYERID'])}"


def get_match_universal_id(match_row):
    """Get the appropriate ID based on data source"""
    if match_row.get("DATA_SOURCE") == "internal":
        return f"internal_{_universal_id_num(match_row['CAFC_MATCH_ID'])}"
    else:
        return f"external_{_universal_id_num(match_row['ID'])}"


def resolve_player_lookup(universal_id):
    """Convert universal ID to database query"""
    if universal_id.startswith("internal_"):
        cafc_id = int(float(universal_id[9:]))
        return "CAFC_PLAYER_ID = %s AND DATA_SOURCE = 'internal'", [cafc_id]
    else:
        player_id = int(float(universal_id[9:]))
        return "PLAYERID = %s AND DATA_SOURCE = 'external'", [player_id]


def derive_universal_id(cafc_id: Any, external_id: Any, data_source: Any) -> Optional[str]:
    """Derive a universal_id ('internal_<id>' / 'external_<id>') from raw
    PLAYERS identity columns (CAFC_PLAYER_ID, PLAYERID, DATA_SOURCE). Shared
    by GET /agents/player-search and _find_agent_intake_duplicate_candidates
    so both use the same ID scheme."""
    source = (data_source or "").strip().lower() if isinstance(data_source, str) else None
    if source == "internal" and cafc_id is not None:
        return f"internal_{int(cafc_id)}"
    if external_id is not None:
        return f"external_{int(external_id)}"
    if cafc_id is not None:
        return f"internal_{int(cafc_id)}"
    return None


def resolve_match_lookup(universal_id):
    """Convert universal ID to database query"""
    if universal_id.startswith("internal_"):
        cafc_id = int(float(universal_id[9:]))
        return "CAFC_MATCH_ID = %s AND DATA_SOURCE = 'internal'", [cafc_id]
    else:
        match_id = int(float(universal_id[9:]))
        return "ID = %s AND DATA_SOURCE = 'external'", [match_id]


# Universal lookup functions for dual ID system
def find_player_by_any_id(player_id: int, cursor):
    """
    Find player by trying CAFC_PLAYER_ID first (internal), then external ID
    This prevents ID collision between internal and external players
    Returns: (player_data, source) or (None, None) if not found
    """
    # Try CAFC_PLAYER_ID first (internal/manual records) - these take priority
    cursor.execute(
        f"""
        SELECT PLAYERID, CAFC_PLAYER_ID, PLAYERNAME, FIRSTNAME, LASTNAME,
               BIRTHDATE, SQUADNAME, POSITION, DATA_SOURCE
        FROM {read_table('players')}
        WHERE CAFC_PLAYER_ID = %s AND DATA_SOURCE = 'internal'
    """,
        (player_id,),
    )
    result = cursor.fetchone()

    if result:
        return result, "internal"

    # Then try external ID (backwards compatibility)
    cursor.execute(
        f"""
        SELECT PLAYERID, CAFC_PLAYER_ID, PLAYERNAME, FIRSTNAME, LASTNAME,
               BIRTHDATE, SQUADNAME, POSITION, DATA_SOURCE
        FROM {read_table('players')}
        WHERE PLAYERID = %s AND DATA_SOURCE = 'external'
    """,
        (player_id,),
    )
    result = cursor.fetchone()

    if result:
        return result, "external"

    return None, None


def find_player_by_universal_or_legacy_id(player_id, cursor):
    """
    Universal player lookup that handles both universal IDs and legacy integer IDs
    Returns: (player_data, source) or (None, None) if not found
    """
    if isinstance(player_id, str) and (
        "internal_" in player_id or "external_" in player_id
    ):
        # Handle universal ID format
        where_clause, params = resolve_player_lookup(player_id)
        cursor.execute(
            f"""
            SELECT PLAYERID, CAFC_PLAYER_ID, PLAYERNAME, FIRSTNAME, LASTNAME,
                   BIRTHDATE, SQUADNAME, POSITION, DATA_SOURCE
            FROM {read_table('players')}
            WHERE {where_clause}
        """,
            params,
        )
        player_data = cursor.fetchone()
        data_source = "internal" if "internal_" in player_id else "external"
        return player_data, data_source
    else:
        # Fallback to legacy dual ID lookup for backwards compatibility
        try:
            player_id_int = int(player_id)
            return find_player_by_any_id(player_id_int, cursor)
        except ValueError:
            return None, None


def find_match_by_any_id(match_id: int, cursor):
    """
    Find match by trying external ID first, then CAFC_MATCH_ID
    Returns: (match_data, source) or (None, None) if not found
    """
    # Try external ID first (most common case)
    cursor.execute(
        f"""
        SELECT ID, CAFC_MATCH_ID, HOMESQUADNAME, AWAYSQUADNAME,
               SCHEDULEDDATE, DATA_SOURCE
        FROM {read_table('matches')}
        WHERE ID = %s AND DATA_SOURCE = 'external'
    """,
        (match_id,),
    )
    result = cursor.fetchone()

    if result:
        return result, "external"

    # Try CAFC_MATCH_ID (internal/manual records)
    cursor.execute(
        f"""
        SELECT ID, CAFC_MATCH_ID, HOMESQUADNAME, AWAYSQUADNAME,
               SCHEDULEDDATE, DATA_SOURCE
        FROM {read_table('matches')}
        WHERE CAFC_MATCH_ID = %s AND DATA_SOURCE = 'internal'
    """,
        (match_id,),
    )
    result = cursor.fetchone()

    if result:
        return result, "internal"

    return None, None


# --- Canonical report/list keys -------------------------------------------
# CORE.SCOUT_REPORTS / PLAYER_LIST_ITEMS keep their legacy PLAYER_ID +
# CAFC_PLAYER_ID pair (CAFC_PLAYER_ID there means "internal player"). The
# CANONICAL_* columns hold the universal player/fixture keys for every row.
# They are written only once the columns exist in CORE, so this code can ship
# before the DDL; a missing column is re-checked every few minutes.
_CORE_COLUMN_CACHE: Dict[str, Tuple[set, float]] = {}
_CORE_COLUMN_RECHECK_SECONDS = 300


def core_table_has_columns(cursor, table_name: str, *column_names: str) -> bool:
    cached = _CORE_COLUMN_CACHE.get(table_name)
    now = time.time()
    if cached and (set(column_names) <= cached[0] or now - cached[1] < _CORE_COLUMN_RECHECK_SECONDS):
        return set(column_names) <= cached[0]
    try:
        cursor.execute(f"DESCRIBE TABLE {core_table(table_name)}")
        columns = {str(row[0]).upper() for row in cursor.fetchall()}
    except Exception:
        logging.exception(f"Could not describe {table_name} for canonical keys")
        columns = set()
    _CORE_COLUMN_CACHE[table_name] = (columns, now)
    return set(column_names) <= columns


def canonical_player_key(player_data) -> Optional[int]:
    """CAFC_PLAYER_ID from a players-read row (PLAYERID, CAFC_PLAYER_ID, ...)."""
    if not player_data or player_data[1] is None:
        return None
    return int(player_data[1])


def record_report_canonical_keys(cursor, report_id, player_data, match_id) -> None:
    """Store canonical player/fixture keys on a report in the caller's transaction."""
    if report_id is None or not core_table_has_columns(
        cursor, "scout_reports", "CANONICAL_PLAYER_ID", "CANONICAL_FIXTURE_ID"
    ):
        return
    canonical_fixture_id = None
    if match_id:
        match_data, _ = find_match_by_any_id(match_id, cursor)
        if match_data and match_data[1] is not None:
            canonical_fixture_id = int(match_data[1])
        else:
            logging.warning(f"Report {report_id}: match {match_id} has no canonical fixture")
    canonical_player_id = canonical_player_key(player_data)
    if player_data and canonical_player_id is None:
        logging.warning(f"Report {report_id}: player has no canonical id")
    try:
        cursor.execute(
            f"UPDATE {core_table('scout_reports')} SET CANONICAL_PLAYER_ID = %s, CANONICAL_FIXTURE_ID = %s WHERE ID = %s",
            (canonical_player_id, canonical_fixture_id, report_id),
        )
    except Exception:
        # Keys are derivable later by the backfill; never fail the user's save.
        logging.exception(f"Report {report_id}: could not store canonical keys")


def record_list_item_canonical_key(cursor, list_id, player_id, cafc_player_id) -> None:
    """Store the canonical player key on a list membership just written."""
    if not core_table_has_columns(cursor, "player_list_items", "CANONICAL_PLAYER_ID"):
        return
    try:
        if player_id is not None:
            cursor.execute(
                f"SELECT CAFC_PLAYER_ID FROM {read_table('players')} WHERE PLAYERID = %s AND DATA_SOURCE = 'external'",
                (player_id,),
            )
        else:
            cursor.execute(
                f"SELECT CAFC_PLAYER_ID FROM {read_table('players')} WHERE CAFC_PLAYER_ID = %s AND DATA_SOURCE = 'internal'",
                (cafc_player_id,),
            )
        rows = cursor.fetchall()
        canonical_player_id = int(rows[0][0]) if len(rows) == 1 and rows[0][0] is not None else None
        if canonical_player_id is None:
            logging.warning(f"List {list_id}: player {player_id or cafc_player_id} has no single canonical id")
            return
        if player_id is not None:
            match_sql, match_params = "PLAYER_ID = %s", (player_id,)
        else:
            match_sql, match_params = "PLAYER_ID IS NULL AND CAFC_PLAYER_ID = %s", (cafc_player_id,)
        cursor.execute(
            f"UPDATE {core_table('player_list_items')} SET CANONICAL_PLAYER_ID = %s "
            f"WHERE LIST_ID = %s AND {match_sql} AND CANONICAL_PLAYER_ID IS NULL",
            (canonical_player_id, list_id, *match_params),
        )
    except Exception:
        logging.exception(f"List {list_id}: could not store canonical player key")


def repoint_canonical_player(cursor, remove_cafc_id, keep_cafc_id) -> None:
    """After a player merge, move stored canonical keys to the kept player."""
    if remove_cafc_id is None or keep_cafc_id is None or remove_cafc_id == keep_cafc_id:
        return
    for table in ("scout_reports", "player_list_items"):
        if core_table_has_columns(cursor, table, "CANONICAL_PLAYER_ID"):
            cursor.execute(
                f"UPDATE {core_table(table)} SET CANONICAL_PLAYER_ID = %s WHERE CANONICAL_PLAYER_ID = %s",
                (keep_cafc_id, remove_cafc_id),
            )


# Global schema cache - loaded on startup to avoid repeated DESCRIBE TABLE queries
TABLE_SCHEMA_CACHE = {}

# Global user cache - loaded on startup and refreshed periodically
USER_CACHE = {}
USER_CACHE_TIMESTAMP = None
USER_CACHE_TTL = 1800  # 30 minutes in seconds

def load_table_schemas():
    """Load table schemas into memory on startup to avoid repeated DESCRIBE TABLE calls"""
    global TABLE_SCHEMA_CACHE
    try:
        conn = get_snowflake_connection()
        cursor = conn.cursor()
        ensure_player_stage_history_table(cursor)
        ensure_player_stage_history_table(cursor)

        # Load schemas for frequently-checked tables
        tables_to_cache = [
            "users",
            "players",
            "scout_reports",
            "player_information",
            "player_notes",
            "matches",
            "player_lists",
            "player_list_items",
            "player_stage_history",
            "player_recommendations",
            "agent_profiles",
            "status_history",
            "lifecycle_mutex",
        ]

        for table_name in tables_to_cache:
            try:
                # Describe the object the app actually READS (read_table -> the
                # APP_COMPAT view in the canonical world), not the bare name,
                # which resolves to CAFC_DB.CORE where players/matches have the
                # canonical column shape, not the legacy one the app expects.
                TABLE_SCHEMA_CACHE[table_name] = describe_read_columns(cursor, table_name)
                print(f"✅ Cached schema for {table_name}: {len(TABLE_SCHEMA_CACHE[table_name])} columns")
            except Exception as e:
                print(f"⚠️ Could not cache schema for {table_name}: {e}")
                TABLE_SCHEMA_CACHE[table_name] = []

        conn.close()
        print(f"🎯 Schema cache loaded: {len(TABLE_SCHEMA_CACHE)} tables")
    except Exception as e:
        print(f"❌ Failed to load table schemas: {type(e).__name__}: {e!r}")
        # Initialize with empty cache if connection fails
        TABLE_SCHEMA_CACHE = {}

def get_table_columns(table_name: str) -> list:
    """Get column names for a table from cache"""
    return TABLE_SCHEMA_CACHE.get(table_name, [])

def has_column(table_name: str, column_name: str) -> bool:
    """Check if a table has a specific column using cached schema"""
    columns = get_table_columns(table_name)
    return column_name in columns


def get_next_table_id(cursor, table_name: str) -> int:
    """Generate the next integer ID for legacy tables that do not auto-increment."""
    cursor.execute(f"SELECT COALESCE(MAX(ID), 0) + 1 FROM {table_name}")
    next_id = cursor.fetchone()
    return int(next_id[0]) if next_id and next_id[0] is not None else 1


def refresh_table_schema(table_name: str):
    """Refresh a single table schema in the local cache."""
    conn = None
    try:
        conn = get_snowflake_connection()
        cursor = conn.cursor()
        TABLE_SCHEMA_CACHE[table_name] = describe_read_columns(cursor, table_name)
        print(f"✅ Refreshed schema cache for {table_name}: {len(TABLE_SCHEMA_CACHE[table_name])} columns")
        print(f"DEBUG: Columns for {table_name}: {TABLE_SCHEMA_CACHE[table_name]}")
    except Exception as e:
        logging.warning(f"Could not refresh schema cache for {table_name}: {e}")
    finally:
        try:
            conn.close()
        except Exception:
            pass

_schema_refresh_lock = threading.Lock()
_schema_refresh_attempts = {}


def ensure_table_schema(table_name: str):
    if get_table_columns(table_name):
        return
    with _schema_refresh_lock:
        if get_table_columns(table_name):
            return
        now = datetime.utcnow()
        last_attempt = _schema_refresh_attempts.get(table_name)
        if last_attempt is None or (now - last_attempt).total_seconds() >= 60:
            _schema_refresh_attempts[table_name] = now
            refresh_table_schema(table_name)


def load_user_cache():
    """Load users into memory cache"""
    global USER_CACHE, USER_CACHE_TIMESTAMP
    try:
        conn = get_snowflake_connection()
        cursor = conn.cursor()

        cursor.execute(f"SELECT ID, USERNAME FROM {core_table('users')}")
        users = cursor.fetchall()

        USER_CACHE = {user[0]: user[1] for user in users}
        USER_CACHE_TIMESTAMP = datetime.now()

        conn.close()
        print(f"✅ User cache loaded: {len(USER_CACHE)} users")
    except Exception as e:
        print(f"❌ Failed to load user cache: {type(e).__name__}: {e!r}")
        USER_CACHE = {}

def get_cached_username(user_id: int) -> Optional[str]:
    """Get username from cache, refresh if stale"""
    global USER_CACHE_TIMESTAMP

    # Check if cache is stale
    if USER_CACHE_TIMESTAMP is None or (datetime.now() - USER_CACHE_TIMESTAMP).seconds > USER_CACHE_TTL:
        print("🔄 User cache stale, refreshing...")
        load_user_cache()

    return USER_CACHE.get(user_id)


def api_docs_settings(environment):
    """Serve the API schema and docs pages only in local development."""
    if environment == "development":
        return {}
    return {"docs_url": None, "redoc_url": None, "openapi_url": None}


app = FastAPI(
    title="CAFC Recruitment Platform API",
    description="Football recruitment platform with role-based access control",
    version="1.0.0",
    **api_docs_settings(os.getenv("ENVIRONMENT", "development")),
)

# Load table schemas and user cache on startup
@app.on_event("startup")
async def startup_event():
    """Load caches in a background thread so a slow/failed Snowflake connection
    never blocks the HTTP server from accepting requests (including CORS preflight)."""
    def _load_caches():
        try:
            print("🚀 Loading table schemas into cache...")
            load_table_schemas()
            print("🚀 Loading user cache...")
            load_user_cache()
            print("✅ Startup cache loading complete")
        except Exception as e:
            print(f"⚠️  Startup cache loading failed (non-fatal): {e}")
            print("ℹ️  App is still reachable; caches will load on first request.")

    loop = asyncio.get_event_loop()
    loop.run_in_executor(None, _load_caches)
    print("✅ Application startup complete (cache loading running in background)")


# Environment-based CORS configuration
ENVIRONMENT = os.getenv("ENVIRONMENT", "development")
CORS_ORIGINS = os.getenv(
    "CORS_ORIGINS",
    "http://localhost:3000,http://localhost:3001,https://cafc-recruitment-platform.vercel.app",
).split(",")

# Debug logging for CORS configuration and version
print(f"=== CAFC Recruitment Platform Debug ===")
print(f"Version: BCRYPT_FIX_v2 - 2025-09-26")
print(f"Environment: {ENVIRONMENT}")
print(
    f"Raw CORS_ORIGINS env var: {os.getenv('CORS_ORIGINS', 'NOT SET - using defaults')}"
)
print(f"Parsed CORS Origins: {[origin.strip() for origin in CORS_ORIGINS]}")
print(f"========================================")

if ENVIRONMENT == "production":
    # Production CORS - more restrictive
    cors_origins = [origin.strip() for origin in CORS_ORIGINS]
    print(f"Production CORS enabled with origins: {cors_origins}")
    app.add_middleware(
        CORSMiddleware,
        allow_origins=cors_origins,
        allow_credentials=True,
        allow_methods=["*"],
        allow_headers=["*"],
    )
else:
    # Development CORS - more permissive
    print("Development CORS enabled with localhost origins")
    app.add_middleware(
        CORSMiddleware,
        allow_origins=[
            "http://localhost:3000",
            "http://localhost:3001",
            "http://localhost:3002",
            "http://localhost:3003",
            "http://localhost:3055",
            "http://127.0.0.1:3000",
            "http://127.0.0.1:3001",
            "http://127.0.0.1:3002",
            "http://127.0.0.1:3003",
            "http://127.0.0.1:3055",
        ],
        allow_credentials=True,
        allow_methods=["*"],
        allow_headers=["*"],
    )

# Snowflake Connection Configuration - Environment-Based
# Load configuration based on ENVIRONMENT variable (development or production)
if ENVIRONMENT == "production":
    # Accept both SNOWFLAKE_PROD_* and plain SNOWFLAKE_* naming conventions
    SNOWFLAKE_ACCOUNT   = os.getenv("SNOWFLAKE_PROD_ACCOUNT")   or os.getenv("SNOWFLAKE_ACCOUNT")
    SNOWFLAKE_USERNAME  = os.getenv("SNOWFLAKE_PROD_USERNAME")  or os.getenv("SNOWFLAKE_USERNAME")
    SNOWFLAKE_ROLE      = os.getenv("SNOWFLAKE_PROD_ROLE")      or os.getenv("SNOWFLAKE_ROLE")
    SNOWFLAKE_WAREHOUSE = os.getenv("SNOWFLAKE_PROD_WAREHOUSE") or os.getenv("SNOWFLAKE_WAREHOUSE")
    SNOWFLAKE_DATABASE  = os.getenv("SNOWFLAKE_PROD_DATABASE")  or os.getenv("SNOWFLAKE_DATABASE")
    SNOWFLAKE_SCHEMA    = os.getenv("SNOWFLAKE_PROD_SCHEMA")    or os.getenv("SNOWFLAKE_SCHEMA")
    SNOWFLAKE_PRIVATE_KEY_PATH = None  # production uses SNOWFLAKE_PRIVATE_KEY env var, not a file
    print(f"🚀 PRODUCTION MODE: Connecting to Snowflake as {SNOWFLAKE_USERNAME} with role {SNOWFLAKE_ROLE} using warehouse {SNOWFLAKE_WAREHOUSE}")
    missing = [k for k, v in {
        "SNOWFLAKE_ACCOUNT": SNOWFLAKE_ACCOUNT,
        "SNOWFLAKE_USERNAME": SNOWFLAKE_USERNAME,
        "SNOWFLAKE_ROLE": SNOWFLAKE_ROLE,
        "SNOWFLAKE_WAREHOUSE": SNOWFLAKE_WAREHOUSE,
        "SNOWFLAKE_DATABASE": SNOWFLAKE_DATABASE,
        "SNOWFLAKE_SCHEMA": SNOWFLAKE_SCHEMA,
    }.items() if not v]
    if missing:
        print(f"🔴 MISSING REQUIRED ENV VARS: {missing} — all Snowflake calls will fail until these are set in Railway")
else:
    # Development: Use personal account with DEVELOPMENT_WH
    SNOWFLAKE_ACCOUNT = os.getenv("SNOWFLAKE_DEV_ACCOUNT", os.getenv("SNOWFLAKE_ACCOUNT"))
    SNOWFLAKE_USERNAME = os.getenv("SNOWFLAKE_DEV_USERNAME", os.getenv("SNOWFLAKE_USERNAME"))
    SNOWFLAKE_ROLE = os.getenv("SNOWFLAKE_DEV_ROLE", "DEV_ROLE")
    SNOWFLAKE_WAREHOUSE = os.getenv("SNOWFLAKE_DEV_WAREHOUSE", os.getenv("SNOWFLAKE_WAREHOUSE"))
    SNOWFLAKE_DATABASE = os.getenv("SNOWFLAKE_DEV_DATABASE", os.getenv("SNOWFLAKE_DATABASE"))
    SNOWFLAKE_SCHEMA = os.getenv("SNOWFLAKE_DEV_SCHEMA", os.getenv("SNOWFLAKE_SCHEMA"))
    SNOWFLAKE_PRIVATE_KEY_PATH = os.getenv("SNOWFLAKE_DEV_PRIVATE_KEY_PATH", os.getenv("SNOWFLAKE_PRIVATE_KEY_PATH"))
    print(f"🔧 DEVELOPMENT MODE: Connecting to Snowflake as {SNOWFLAKE_USERNAME} with role {SNOWFLAKE_ROLE} using warehouse {SNOWFLAKE_WAREHOUSE}")

# Legacy password support (kept for backward compatibility, not used with key-pair auth)
SNOWFLAKE_PASSWORD = os.getenv("SNOWFLAKE_PASSWORD")

# --- Canonical-platform cutover seam (Part 3 / Phase 0) ----------------------
# Three env vars drive explicit table-ref templating in subsequent per-feature
# PRs. Defaults match the legacy RECRUITMENT_TEST.PUBLIC home so this PR is a
# pure no-op. Production env will flip these as each feature cuts over to the
# CAFC_DB canonical layer (reads → APP_COMPAT, writes → CORE).
#
# Untemplated SQL is unaffected — it keeps resolving via the Snowflake
# connection's default database/schema (set from SNOWFLAKE_DATABASE/
# SNOWFLAKE_SCHEMA above). Per-feature PRs template only the SQL they own.
CANONICAL_DB = os.getenv("CANONICAL_DB", "RECRUITMENT_TEST")
PLATFORM_DB_SCHEMA = os.getenv("PLATFORM_DB_SCHEMA", "PUBLIC")
CORE_DB_SCHEMA = os.getenv("CORE_DB_SCHEMA", "PUBLIC")
# WRITE_DB lets writes stay on the legacy database while reads are flipped to
# CAFC_DB — the required state for any table whose home hasn't moved to CORE
# yet (Phase 3+ soak: CANONICAL_DB=CAFC_DB PLATFORM_DB_SCHEMA=APP_COMPAT
# WRITE_DB=RECRUITMENT_TEST). Defaults to CANONICAL_DB so existing configs are
# unchanged; once a table physically moves, drop WRITE_DB and set
# CORE_DB_SCHEMA=CORE.
WRITE_DB = os.getenv("WRITE_DB", CANONICAL_DB)
NATIVE_PLAYER_READS = os.getenv('NATIVE_PLAYER_READS', 'false').lower() == 'true'
if NATIVE_PLAYER_READS:
    canonical_players.validate_schema(f'{CANONICAL_DB}.{CORE_DB_SCHEMA}')
    if WRITE_DB.upper() != CANONICAL_DB.upper():
        raise ValueError('Native player reads require canonical player writes in the same database')

# READ_PREFIX  – use in `FROM {READ_PREFIX}.x` for reads we want to flip.
# WRITE_PREFIX – use in `INSERT INTO {WRITE_PREFIX}.x` / `UPDATE {WRITE_PREFIX}.x`
#                for writes that land in CORE once their table moves.
READ_PREFIX = f"{CANONICAL_DB}.{PLATFORM_DB_SCHEMA}"
WRITE_PREFIX = f"{WRITE_DB}.{CORE_DB_SCHEMA}"

print(
    f"📍 Canonical seam: READ_PREFIX={READ_PREFIX}  WRITE_PREFIX={WRITE_PREFIX}"
)


def read_table(table_name: str) -> str:
    """Fully-qualified read-path for `table_name`. Use in per-feature cutover
    PRs as we template specific reads. With Phase 0 defaults this resolves to
    `RECRUITMENT_TEST.PUBLIC.<name>` – identical to today's bare `FROM <name>`."""
    if NATIVE_PLAYER_READS and table_name.lower() in {'players', 'players_base'}:
        return canonical_players.projection(f'{CANONICAL_DB}.{CORE_DB_SCHEMA}')
    return f"{READ_PREFIX}.{table_name}"


def describe_read_columns(cursor, table_name):
    """Describe the actual result shape, including derived native projections."""
    if NATIVE_PLAYER_READS and table_name.lower() in {'players', 'players_base'}:
        cursor.execute(f'SELECT * FROM {read_table(table_name)} LIMIT 0')
        return [column[0] for column in cursor.description]
    cursor.execute(f"DESCRIBE TABLE {core_table(table_name) if table_name in {'player_recommendations', 'lifecycle_mutex'} else read_table(table_name)}")
    return [column[0] for column in cursor.fetchall()]


def write_table(table_name: str) -> str:
    """Fully-qualified write-path for `table_name`. Defaults to
    RECRUITMENT_TEST.PUBLIC.<table> until CORE_DB_SCHEMA flips to CORE."""
    return f"{WRITE_PREFIX}.{table_name}"


def core_table(table_name: str) -> str:
    """Fully-qualified CAFC_DB.CORE address for `table_name`. Use once a
    table's READS (not just its writes) have been cut over off the
    APP_COMPAT bridge — Phase 6. Resolves the same as write_table() in
    today's production config (WRITE_DB unset; writes have been native
    since the Phase 3-5 cutover) — but diverges if WRITE_DB is ever set
    again for the soak state described above. This helper exists so a
    grep for literal read_table('<table>')/write_table('<table>') calls
    returning zero hits is a signal that a table's static call sites are
    migrated — but check for dynamic (variable-argument) call sites too,
    e.g. the schema-cache and player-merge loops, which won't show up in
    that grep."""
    return f"{CANONICAL_DB}.{CORE_DB_SCHEMA}.{table_name}"


def squad_current_competition_sql() -> str:
    """Derived table of (SQUAD_NAME, COMPETITION_NAME): each squad's current competition.

    players.COMPETITIONNAME comes from an arbitrary iteration (cups, loan spells,
    friendlies), so it can't be trusted as "the league a player is in". Resolve it
    from the squad instead. Preference order per squad: a League iteration within
    a season of the squad's latest data, otherwise the best other non-friendly
    iteration (covers state leagues typed "Cup", clubs only seen in cups); then
    latest season, then most matches played.

    Squad KPIs only appear once a season's data is calculated, so they lag a
    new season (e.g. 26/27 had no league KPIs, leaving promoted clubs in their
    old league). Fixtures exist from the start, so they count as evidence too."""
    season_key = (
        "IFF(it.SEASON LIKE '%%/%%', 2000 + TRY_TO_NUMBER(LEFT(it.SEASON, 2)), TRY_TO_NUMBER(it.SEASON))"
    )
    return f"""(
        SELECT SQUAD_NAME, COMPETITION_NAME FROM (
            SELECT SQUAD_NAME, COMPETITION_NAME,
                   ROW_NUMBER() OVER (
                       PARTITION BY SQUAD_NAME
                       ORDER BY
                           IFF(COMPETITION_TYPE = 'League' AND SEASON_KEY >= MAX_SEASON_KEY - 1, 0, 1),
                           SEASON_KEY DESC NULLS LAST,
                           MATCHES DESC NULLS LAST
                   ) AS rn
            FROM (
                SELECT src.SQUAD_NAME, it.COMPETITIONNAME AS COMPETITION_NAME,
                       it.COMPETITIONTYPE AS COMPETITION_TYPE,
                       {season_key} AS SEASON_KEY,
                       MAX({season_key}) OVER (PARTITION BY src.SQUAD_NAME) AS MAX_SEASON_KEY,
                       MAX(src.MATCHES) AS MATCHES
                FROM (
                    SELECT s.SQUAD_NAME, i.SOURCE_ITERATION_ID AS ITERATIONID,
                           i.MATCHES_PLAYED AS MATCHES
                    FROM {core_table('core_squad_iteration_kpis')} i
                    JOIN {core_table('core_squads')} s ON s.CAFC_SQUAD_ID = i.CAFC_SQUAD_ID
                    UNION ALL
                    SELECT SQUAD_NAME, ITERATIONID, COUNT(*) AS MATCHES FROM (
                        SELECT HOMESQUADNAME AS SQUAD_NAME, ITERATIONID FROM {read_table('matches')}
                        UNION ALL
                        SELECT AWAYSQUADNAME, ITERATIONID FROM {read_table('matches')}
                    )
                    WHERE SQUAD_NAME IS NOT NULL AND ITERATIONID IS NOT NULL
                    GROUP BY SQUAD_NAME, ITERATIONID
                ) src
                JOIN (
                    SELECT DISTINCT ITERATIONID, COMPETITIONNAME, COMPETITIONTYPE, SEASON
                    FROM {read_table('players_base')}
                    WHERE ITERATIONID IS NOT NULL
                      AND COALESCE(COMPETITIONTYPE, '') <> 'Friendly'
                ) it ON it.ITERATIONID = src.ITERATIONID
                GROUP BY src.SQUAD_NAME, it.COMPETITIONNAME, it.COMPETITIONTYPE, it.SEASON
            )
        )
        WHERE rn = 1
    )"""


# True only in the full-cutover state (WRITE_DB=CAFC_DB, CORE_DB_SCHEMA=CORE).
# Player/match creation can't use write_table(): canonical PLAYERS/FIXTURES
# have a different shape from the legacy tables (identity model: mint a CAFC
# id from the CORE sequence + record a PLAYER_/FIXTURE_IDENTITIES row), so
# those endpoints branch on this flag instead of templating the legacy SQL.
WRITES_TO_CORE = WRITE_PREFIX.upper() == "CAFC_DB.CORE"
# --- End canonical-platform cutover seam --------------------------------------

# Enhanced connection pool and caching
_connection_cache = {}
_data_cache = {}
_cache_expiry = {}
_cache_lock = threading.RLock()

# Connection pool - initialized on first use
_connection_pool = None
_pool_lock = threading.Lock()


@lru_cache(maxsize=1)
def get_private_key():
    """Load private key from environment variable (production) or file (development)"""
    try:
        # In production, use environment variable
        if ENVIRONMENT == "production":
            private_key_content = os.getenv("SNOWFLAKE_PRIVATE_KEY")
            if not private_key_content:
                raise Exception("SNOWFLAKE_PRIVATE_KEY environment variable not set")

            p_key = serialization.load_pem_private_key(
                private_key_content.encode("utf-8"),
                password=None,
                backend=default_backend(),
            )
        else:
            # In development, use file
            with open(SNOWFLAKE_PRIVATE_KEY_PATH, "rb") as key:
                p_key = serialization.load_pem_private_key(
                    key.read(), password=None, backend=default_backend()
                )

        return p_key.private_bytes(
            encoding=serialization.Encoding.DER,
            format=serialization.PrivateFormat.PKCS8,
            encryption_algorithm=serialization.NoEncryption(),
        )
    except Exception as e:
        logging.exception(e)
        raise HTTPException(status_code=500, detail=f"Private key error: {e}")


def is_cache_valid(cache_key: str, expiry_minutes: int = 30) -> bool:
    with _cache_lock:
        expiry = _cache_expiry.get(cache_key)
        return expiry is not None and datetime.utcnow() < expiry


def set_cache(cache_key: str, data: Any, expiry_minutes: int = 30):
    with _cache_lock:
        # An in-flight read must not repopulate a cache invalidated by a write.
        if not read_cache_is_current():
            return
        _data_cache[cache_key] = data
        _cache_expiry[cache_key] = datetime.utcnow() + timedelta(minutes=expiry_minutes)


def get_cache(cache_key: str) -> Any:
    with _cache_lock:
        if is_cache_valid(cache_key):
            return _data_cache.get(cache_key)
        _data_cache.pop(cache_key, None)
        _cache_expiry.pop(cache_key, None)
        return None


def invalidate_cache(cache_key: str):
    with _cache_lock:
        invalidate_read_caches()
        _data_cache.pop(cache_key, None)
        _cache_expiry.pop(cache_key, None)


def invalidate_cache_by_prefix(prefixes: list[str]):
    with _cache_lock:
        invalidate_read_caches()
        for key in list(_data_cache):
            if any(key.startswith(prefix) for prefix in prefixes):
                invalidate_cache(key)


def invalidate_scout_report_caches():
    """Clear derived scout report caches after scout report mutations."""
    invalidate_cache_by_prefix(
        [
            "recent_reports_",
            "top_attributes_",
            "player_scout_reports_",
            "player_position_counts_",
        ]
    )


def _create_new_connection():
    """Create a new Snowflake connection"""
    pkb = get_private_key()

    # SSL configuration for Railway deployment
    connect_params = {
        "user": SNOWFLAKE_USERNAME,
        "account": SNOWFLAKE_ACCOUNT,
        "warehouse": SNOWFLAKE_WAREHOUSE,
        "database": SNOWFLAKE_DATABASE,
        "schema": SNOWFLAKE_SCHEMA,
        "role": SNOWFLAKE_ROLE,  # Explicitly set role for proper access control
        "private_key": pkb,
        # Performance optimizations
        "client_session_keep_alive": True,
        "client_session_keep_alive_heartbeat_frequency": 3600,  # 1 hour
        "login_timeout": 15,   # Fail fast on auth/network issues (was hanging indefinitely)
        "network_timeout": 30,  # Reduced from 60s so failures surface quickly
        "query_timeout": 300,  # 5 minutes
        # Report saves hold row locks until commit; fail a blocked statement
        # after a minute instead of Snowflake's 12-hour default.
        "session_parameters": {"LOCK_TIMEOUT": 60},
    }

    # Disable SSL verification in Railway for certificate issues
    if ENVIRONMENT == "production":
        connect_params["insecure_mode"] = True

    connection = snowflake.connector.connect(**connect_params)
    if NATIVE_PLAYER_READS:
        try:
            with connection.cursor() as cursor:
                canonical_players.validate(cursor, f'{CANONICAL_DB}.{CORE_DB_SCHEMA}')
        except Exception:
            connection.close()
            raise
    return connection


def _initialize_connection_pool():
    """Initialize the Snowflake connection pool (lazy loading - connections created on demand)"""
    global _connection_pool

    if _connection_pool is not None:
        return _connection_pool

    with _pool_lock:
        # Double-check after acquiring lock
        if _connection_pool is not None:
            return _connection_pool

        try:
            # Create empty queue-based connection pool
            # Connections will be created on demand when needed
            _connection_pool = Queue(maxsize=5)

            logging.info(f"Snowflake connection pool initialized (lazy loading, max: 5 connections)")
            return _connection_pool

        except Exception as e:
            logging.exception(e)
            raise HTTPException(status_code=500, detail=f"Connection pool initialization error: {e}")


class PooledSnowflakeConnection:
    """
    Wrapper for Snowflake connections that returns connection to pool on close.
    This allows existing code with conn.close() to work with pooling.

    `conn.autocommit = False` starts a real transaction (BEGIN) on the session,
    and `conn.autocommit = True` ends it. The connector's own `autocommit` is a
    method, so plain assignment used to shadow it without issuing any SQL and
    multi-statement writes were never atomic. A transaction still open at
    close() is rolled back, and a session whose commit or rollback failed is
    discarded, so neither can leak into the next borrower.
    """

    def __init__(self, real_conn, pool):
        object.__setattr__(self, "_real_conn", real_conn)
        object.__setattr__(self, "_pool", pool)
        object.__setattr__(self, "_closed", False)
        object.__setattr__(self, "_in_transaction", False)
        object.__setattr__(self, "_poisoned", False)

    def __getattr__(self, name):
        """Delegate all other methods to the real connection"""
        return getattr(self._real_conn, name)

    def __setattr__(self, name, value):
        if name == "autocommit":
            if value:
                self._end_transaction()
            else:
                self.begin()
            return
        object.__setattr__(self, name, value)

    def begin(self):
        if self._in_transaction:
            return
        with self._real_conn.cursor() as cursor:
            cursor.execute("BEGIN")
        object.__setattr__(self, "_in_transaction", True)

    def commit(self):
        try:
            self._real_conn.commit()
        except Exception:
            # Unknown outcome: never hand this session to another request.
            object.__setattr__(self, "_poisoned", True)
            raise
        object.__setattr__(self, "_in_transaction", False)

    def rollback(self):
        try:
            self._real_conn.rollback()
        except Exception:
            object.__setattr__(self, "_poisoned", True)
            raise
        object.__setattr__(self, "_in_transaction", False)

    def _end_transaction(self):
        # Reached after commit()/rollback() on normal paths. An open transaction
        # here means the caller never committed, so discard rather than persist.
        # Runs from callers' `finally` blocks, so it must never raise.
        if self._in_transaction and not self._poisoned:
            try:
                self.rollback()
            except Exception:
                logging.exception("Snowflake session transaction could not be rolled back")

    def close(self):
        """Return connection to pool instead of closing"""
        if self._closed:
            return

        object.__setattr__(self, "_closed", True)

        if self._in_transaction and not self._poisoned:
            try:
                self.rollback()
            except Exception:
                logging.exception("Snowflake session transaction could not be rolled back")
        if self._poisoned:
            logging.warning("Discarding a Snowflake session after a failed commit/rollback")
            try:
                self._real_conn.close()
            except Exception:
                pass
            return

        # Try to return to pool if not full
        try:
            self._pool.put_nowait(self._real_conn)
        except:
            # Pool is full, actually close this connection
            try:
                self._real_conn.close()
            except:
                pass


def get_snowflake_connection():
    """
    Get connection from pool - reduces connection overhead by 50-80%

    Connection pooling reuses existing database connections instead of creating
    new ones for each request, significantly reducing Snowflake compute costs.

    The returned connection automatically returns to the pool when close() is called.
    """
    try:
        # Initialize pool on first use
        if _connection_pool is None:
            _initialize_connection_pool()

        # Try to get connection from pool (non-blocking)
        try:
            conn = _connection_pool.get_nowait()
            # Return pooled connection directly - avoid SELECT 1 health check on
            # every retrieval as it adds round-trip latency and blocks the event
            # loop when Snowflake is degraded. Stale connections are caught by
            # the first real query and handled via PooledSnowflakeConnection.close().
            return PooledSnowflakeConnection(conn, _connection_pool)

        except Empty:
            # Pool is empty, create new connection
            conn = _create_new_connection()
            return PooledSnowflakeConnection(conn, _connection_pool)

    except Exception as e:
        logging.exception(e)
        raise HTTPException(status_code=500, detail=f"Snowflake connection error: {e}")


# --- Security Configuration ---
SECRET_KEY = os.getenv("SECRET_KEY")
ALGORITHM = "HS256"
ACCESS_TOKEN_EXPIRE_MINUTES = 120

# --- Role Constants ---
ROLE_ADMIN = "admin"
ROLE_SENIOR_MANAGER = "senior_manager"
ROLE_MANAGER = "manager"
ROLE_LOAN_MANAGER = "loan_manager"
ROLE_SCOUT = "scout"
ROLE_AGENT = "agent"
# View-only role: can read all intel + external/internal recommendations, nothing else.
# Deliberately NOT in INTERNAL_ROLES (that would grant broad internal access).
ROLE_INTEL_REVIEWER = "intel_reviewer"

VALID_ROLES = [ROLE_ADMIN, ROLE_SENIOR_MANAGER, ROLE_MANAGER, ROLE_LOAN_MANAGER, ROLE_SCOUT, ROLE_AGENT, ROLE_INTEL_REVIEWER]
INTERNAL_ROLES = [ROLE_ADMIN, ROLE_SENIOR_MANAGER, ROLE_MANAGER, ROLE_LOAN_MANAGER, ROLE_SCOUT]
# Who can VIEW intel reports / recommendations (read-only intel_reviewer included).
INTEL_VIEW_ROLES = [ROLE_ADMIN, ROLE_SENIOR_MANAGER, ROLE_INTEL_REVIEWER]
RECS_VIEW_ROLES = INTERNAL_ROLES + [ROLE_INTEL_REVIEWER]

RECOMMENDATION_STATUSES = [
    "Submitted",
    "Under Review",
    "Added / Already in First Team Scouting Process",
    "Added / Already in Emerging Talent Process",
    "Not Currently under Consideration",
    "Archived Submission",
]

NEEDS_DECISION_STATUSES = ["Submitted", "Under Review"]

AGENT_STATUSES = [
    "Active",
    "No Longer Available",
    "Player Not Interested",
    "Withdrawn",
]

ALLOWED_AGREEMENT_TYPES = [
    "Exclusive/Registered Player Agreement",
    "Mandate (Player)",
    "Mandate (Selling Club)",
    "None",
]

ALLOWED_CONTRACT_OPTIONS = [
    "None",
    "+1 Club",
    "+1 Player",
    "+1 Mutual",
    "+2 Club",
    "+2 Player",
    "+2 Mutual",
    "Other",
]

ALLOWED_POTENTIAL_DEAL_TYPES = [
    "Free",
    "Permanent Transfer",
    "Loan",
    "Loan with Option",
]

ALLOWED_RECOMMENDED_POSITIONS = [
    "GK",
    "RB",
    "RWB",
    "RCB(3)",
    "RCB(2)",
    "CCB(3)",
    "LCB(2)",
    "LCB(3)",
    "LWB",
    "LB",
    "DM",
    "CM",
    "RAM",
    "AM",
    "LAM",
    "RW",
    "LW",
    "Target Man CF",
    "In Behind CF",
]

# Recruitment lists are named by position. Map each fine-grained scouting
# position (a dropdown value) to the LIST_NAME it corresponds to, so a position
# filter can be matched against the list a player sits in. The list names are the
# actual values in player_lists.LIST_NAME:
#   GK, RB/RWB, LB/LWB, RCB, LCB, CCB, DM/CM, AM, RW, LW, CF
POSITION_TO_LIST_NAME = {
    "GK": "GK",
    "RB": "RB/RWB", "RWB": "RB/RWB",
    "LB": "LB/LWB", "LWB": "LB/LWB",
    "RCB(3)": "RCB", "RCB(2)": "RCB",
    "CCB(3)": "CCB",
    "LCB(2)": "LCB", "LCB(3)": "LCB",
    "DM": "DM/CM", "CM": "DM/CM",
    "RAM": "AM", "AM": "AM", "LAM": "AM",
    "RW": "RW", "LW": "LW",
    "Target Man CF": "CF", "In Behind CF": "CF",
}


def list_names_for_positions(position_list):
    """Map selected dropdown positions to the distinct LIST_NAMEs they correspond to."""
    names = []
    for pos in position_list:
        name = POSITION_TO_LIST_NAME.get(pos)
        if name and name not in names:
            names.append(name)
    return names

# Distinct internal list names players sit on, derived from POSITION_TO_LIST_NAME
# so there's a single source of truth. Used to validate the Stage Analytics
# list-name filter (GET /analytics/stage-movements).
STAGE_LIST_NAMES = list(dict.fromkeys(POSITION_TO_LIST_NAME.values()))

ALLOWED_CURRENCY_CODES = [
    "GBP",
    "EUR",
    "USD",
]

ALLOWED_WAGE_BASIS = [
    "Gross",
    "Net",
]

ALLOWED_RELATIONSHIP_TO_PLAYER = [
    "Managed/Coached",
    "Worked With",
    "Played With",
    "Friend/Family",
    "Mutual Circles",
    "Other",
]

ALLOWED_LENGTH_OF_RELATIONSHIP = [
    "Less Than 1 Year",
    "1-2 Years",
    "2-3 Years",
    "3+ Years",
]

ALLOWED_RELEVANCE_OF_RELATIONSHIP = [
    "Current",
    "Recent (Within 2 Years)",
    "Historic (2+ Years)",
]

PLAYER_INFORMATION_RECOMMENDATIONS = {"beyond us", "unavailable", "discuss urgently", "monitor", "no action"}

ALLOWED_REFERENCE_RATING = [
    "Extremely Positive",
    "Positive",
    "Mixed",
    "Negative",
    "Extremely Negative",
]

RECOMMENDATION_MAX_FILE_SIZE = 15 * 1024 * 1024
RECOMMENDATION_ALLOWED_EXTENSIONS = {".pdf", ".doc", ".docx", ".png", ".jpg", ".jpeg"}
RECOMMENDATION_ALLOWED_CONTENT_TYPES = {
    "application/pdf",
    "application/msword",
    "application/vnd.openxmlformats-officedocument.wordprocessingml.document",
    "image/png",
    "image/jpeg",
}
RECOMMENDATION_EMAILS_ENABLED = False
RECOMMENDATION_UPLOADS_ENABLED = False

# --- Stage Change Reason Constants ---
ACTIVE_RECRUITMENT_STAGES = tuple(f"Stage {number}" for number in range(1, 6))
VALID_RECRUITMENT_STAGES = (*ACTIVE_RECRUITMENT_STAGES, "Archived")

STAGE_1_REASONS = [
    "Flagged by Data",
    "Flagged by Live Scouting",
    "Flagged by Video Scouting",
    "Flagged by Internal Recommendation",
    "Flagged by External Recommendation",
    "Flagged by Potential Availability",
    "Flagged by Age"
]

# Reasons that auto-advance the player to Stage 2 instead of Stage 1
STAGE_2_AUTO_ADVANCE_REASONS = [
    "Flagged by Live Scouting",
    "Flagged by Video Scouting"
]

ARCHIVED_REASONS = [
    "Cost; Salary",
    "Cost; Transfer Fee",
    "Availability",
    "Extended Contract",
    "Moved Club",
    "Scouting",
    "Data",
    "Signed",
    "Character",
    "Suitability",
    "Medical",
    "Eligibility"
]


def ensure_player_stage_history_table(cursor):
    """Create player_stage_history table and indexes if needed."""
    try:
        cursor.execute(
            """
            CREATE TABLE IF NOT EXISTS player_stage_history (
                ID INTEGER AUTOINCREMENT,
                LIST_ITEM_ID INTEGER NOT NULL,
                LIST_ID INTEGER NOT NULL,
                PLAYER_ID INTEGER,
                OLD_STAGE VARCHAR(100),
                NEW_STAGE VARCHAR(100) NOT NULL,
                REASON VARCHAR(255) NOT NULL,
                DESCRIPTION VARCHAR(2000),
                CHANGED_BY INTEGER NOT NULL,
                CHANGED_AT TIMESTAMP DEFAULT CURRENT_TIMESTAMP,
                PRIMARY KEY (ID),
                FOREIGN KEY (LIST_ITEM_ID) REFERENCES player_list_items(ID),
                FOREIGN KEY (LIST_ID) REFERENCES player_lists(ID),
                FOREIGN KEY (CHANGED_BY) REFERENCES users(ID)
            )
        """
        )
        cursor.execute(
            "CREATE INDEX IF NOT EXISTS idx_psh_list_item_id ON player_stage_history(LIST_ITEM_ID)"
        )
        cursor.execute(
            "CREATE INDEX IF NOT EXISTS idx_psh_list_id ON player_stage_history(LIST_ID)"
        )
        cursor.execute(
            "CREATE INDEX IF NOT EXISTS idx_psh_player_id ON player_stage_history(PLAYER_ID)"
        )
    except Exception as e:
        logging.debug(f"player_stage_history table/indexes may already exist: {e}")


def ensure_recommendation_notes_history_table(cursor):
    """Create recommendation_notes_history table if needed, then backfill any
    recommendation whose current note has no history row at all.

    The backfill is gap-filling, not one-time: it targets any recommendation
    with a non-empty INTERNAL_NOTES that has zero rows in this table (via
    NOT EXISTS), so it's safe to call on every read/write - it never
    duplicates a note that's already tracked, and it also catches stragglers
    whose note was set before this table existed or before the logging code
    path that writes to it was live for that particular request (e.g. notes
    set via an older deployment, or recommendations created before the table
    existed whose note was written after the original one-time backfill ran).
    Uses STATUS_UPDATED_BY (falling back to SUBMITTED_BY_USER_ID) as the
    best-effort author and UPDATED_AT as the timestamp, since there's no real
    record of when an untracked note was actually written.

    No secondary index: this Snowflake account doesn't support CREATE INDEX
    on standard (non-hybrid) tables, and it isn't needed for this table's
    access pattern (always filtered by RECOMMENDATION_ID via the FK column,
    small per-recommendation row counts). Table creation and the backfill are
    in separate try/except blocks so a failure in one can't silently swallow
    the other (a bug caught during manual testing: an unrelated failure
    aborted the whole function before the backfill ran, and the broad except
    hid it at debug level).
    """
    try:
        cursor.execute(
            """
            CREATE TABLE IF NOT EXISTS recommendation_notes_history (
                ID INTEGER AUTOINCREMENT,
                RECOMMENDATION_ID INTEGER NOT NULL,
                NOTE_CONTENT VARCHAR(5000) NOT NULL,
                CREATED_BY INTEGER,
                CREATED_AT TIMESTAMP DEFAULT CURRENT_TIMESTAMP,
                PRIMARY KEY (ID),
                FOREIGN KEY (RECOMMENDATION_ID) REFERENCES player_recommendations(ID),
                FOREIGN KEY (CREATED_BY) REFERENCES users(ID)
            )
        """
        )
    except Exception as e:
        logging.warning(f"Failed to create recommendation_notes_history table: {e}")
        return

    try:
        # Bare names: this backfill runs alongside the CREATE TABLE above and
        # relies on the CAFC_DB.CORE connection default post-cutover (both
        # tables are real, APP_ROLE-owned, in CORE after the phase-4 move).
        cursor.execute(
            """
            INSERT INTO recommendation_notes_history
                (RECOMMENDATION_ID, NOTE_CONTENT, CREATED_BY, CREATED_AT)
            SELECT
                pr.ID,
                pr.INTERNAL_NOTES,
                COALESCE(pr.STATUS_UPDATED_BY, pr.SUBMITTED_BY_USER_ID),
                pr.UPDATED_AT
            FROM player_recommendations pr
            WHERE pr.INTERNAL_NOTES IS NOT NULL AND TRIM(pr.INTERNAL_NOTES) != ''
              AND NOT EXISTS (
                  SELECT 1 FROM recommendation_notes_history rnh
                  WHERE rnh.RECOMMENDATION_ID = pr.ID
              )
        """
        )
    except Exception as e:
        logging.warning(f"Failed to backfill recommendation_notes_history: {e}")


def fetch_recommendation_notes_history(cursor, recommendation_id: int, include_actor_names: bool = False):
    cursor.execute(
        f"""
        SELECT
            rnh.ID,
            rnh.NOTE_CONTENT,
            rnh.CREATED_BY,
            rnh.CREATED_AT,
            u.FIRSTNAME,
            u.LASTNAME,
            u.USERNAME
        FROM {core_table('recommendation_notes_history')} rnh
        LEFT JOIN {core_table('users')} u ON rnh.CREATED_BY = u.ID
        WHERE rnh.RECOMMENDATION_ID = %s
        ORDER BY rnh.CREATED_AT DESC
    """,
        (recommendation_id,),
    )
    history = []
    for row in cursor.fetchall():
        actor_name = None
        if include_actor_names and row[2]:
            actor_name = " ".join(part for part in [row[4], row[5]] if part) or row[6]
        history.append(
            RecommendationNoteHistoryResponse(
                id=row[0],
                note_content=row[1],
                created_by=row[2],
                created_by_name=actor_name,
                created_at=serialize_datetime(row[3]) or "",
            )
        )
    return history


def insert_recommendation_note_history_if_changed(
    cursor,
    recommendation_id: int,
    new_notes,
    current_notes,
    changed_by: int,
    changed_at: Optional[datetime] = None,
    schema_ready: bool = False,
):
    """Insert a recommendation_notes_history row only if the note text actually
    changed (trimmed comparison) and isn't just being cleared, so no-op resaves
    and blank clears don't pollute the history. The history is append-only, so
    clearing a note loses nothing - every prior note written is still there.

    When a note is written alongside a status change, callers pass the same
    `changed_at` used for the status_history row so the two can be correlated
    later (Flow History shows a note alongside its status change when they
    happened together, and as a standalone event only when nothing else did).
    """
    new_text = (new_notes or "").strip()
    current_text = (current_notes or "").strip()
    if new_text == current_text or not new_text:
        return
    if not schema_ready:
        ensure_recommendation_notes_history_table(cursor)
    cursor.execute(
        f"""
        INSERT INTO {core_table('recommendation_notes_history')} (RECOMMENDATION_ID, NOTE_CONTENT, CREATED_BY, CREATED_AT)
        VALUES (%s, %s, %s, %s)
    """,
        (recommendation_id, new_notes, changed_by, changed_at or datetime.utcnow()),
    )


def insert_player_stage_history_record(
    cursor,
    list_item_id: int,
    list_id: int,
    player_id: Optional[int],
    old_stage: Optional[str],
    new_stage: str,
    changed_by: int,
    reason: Optional[str] = None,
    description: Optional[str] = None,
    changed_at: Optional[datetime] = None,
):
    cursor.execute(
        f"""
        INSERT INTO {core_table('player_stage_history')}
        (LIST_ITEM_ID, LIST_ID, PLAYER_ID, OLD_STAGE, NEW_STAGE, REASON, DESCRIPTION, CHANGED_BY, CHANGED_AT)
        VALUES (%s, %s, %s, %s, %s, %s, %s, %s, COALESCE(%s, CURRENT_TIMESTAMP))
    """,
        (
            list_item_id,
            list_id,
            player_id,
            old_stage,
            new_stage,
            reason or "",
            description,
            changed_by,
            changed_at,
        ),
    )

pwd_context = CryptContext(schemes=["bcrypt"], deprecated="auto")
oauth2_scheme = OAuth2PasswordBearer(tokenUrl="token")

# Global SQL Generator Service (initialized on first use)
sql_generator_service = None


def verify_password(plain_password: str, hashed_password: str) -> bool:
    try:
        # Truncate if >72 bytes in utf-8
        password_bytes = plain_password.encode("utf-8")
        if len(password_bytes) > 72:
            plain_password = password_bytes[:72].decode(
                "utf-8", "ignore"
            )  # truncate to 72 bytes
        return pwd_context.verify(plain_password, hashed_password)  # pass string
    except Exception as e:
        print(f"Password verification error: {e}")
        raise e


def get_password_hash(password: str) -> str:
    password_bytes = password.encode("utf-8")
    if len(password_bytes) > 72:
        password = password_bytes[:72].decode("utf-8", "ignore")
    return pwd_context.hash(password)  # pass string


def hash_reset_token(raw_token: str) -> str:
    """Hash a password-reset token for storage/lookup (never store the raw token)."""
    return hashlib.sha256(raw_token.encode("utf-8")).hexdigest()


def _resolve_frontend_url() -> str:
    """Resolve the public frontend base URL (matches the share-link handling)."""
    environment = os.getenv("ENVIRONMENT", "development")
    if environment == "production":
        frontend_url = os.getenv("FRONTEND_URL")
        if not frontend_url:
            raise HTTPException(
                status_code=500,
                detail="FRONTEND_URL environment variable must be set in production. Please add it in your Railway dashboard.",
            )
        return frontend_url
    return os.getenv("FRONTEND_URL", "http://localhost:3001")


def create_access_token(data: dict, expires_delta: Optional[timedelta] = None):
    to_encode = data.copy()
    if expires_delta:
        expire = datetime.utcnow() + expires_delta
    else:
        expire = datetime.utcnow() + timedelta(minutes=15)
    to_encode.update({"exp": expire})
    encoded_jwt = jwt.encode(to_encode, SECRET_KEY, algorithm=ALGORITHM)
    return encoded_jwt


# --- Pydantic Models ---
class User(BaseModel):
    id: int
    username: str
    role: str
    email: Optional[str] = None
    firstname: Optional[str] = None
    lastname: Optional[str] = None


class UserInDB(User):
    hashed_password: str


class UserCreate(BaseModel):
    username: str
    email: str
    password: str
    role: Optional[str] = "scout"  # admin, senior_manager, manager, loan_manager, scout
    firstname: str
    lastname: str


class AgentRegisterRequest(BaseModel):
    firstname: Optional[str] = None
    lastname: Optional[str] = None
    email: str
    password: str
    agent_name: str
    agency: Optional[str] = None
    agent_number: Optional[str] = None


class AgentProfileResponse(BaseModel):
    user_id: int
    firstname: Optional[str] = None
    lastname: Optional[str] = None
    email: Optional[str] = None
    agent_name: Optional[str] = None
    agency: Optional[str] = None
    agent_number: Optional[str] = None


class AgentPlayerSearchResult(BaseModel):
    label: str
    name: str
    date_of_birth: Optional[str] = None
    universal_id: Optional[str] = None
    similarity: Optional[int] = None
    squad_name: Optional[str] = None
    position: Optional[str] = None


class AgentPlayerSearchResponse(BaseModel):
    results: List[AgentPlayerSearchResult]
    suggestions: List[AgentPlayerSearchResult] = []


class RecommendationResponse(BaseModel):
    id: int
    player_name: str
    linked_player_id: Optional[int] = None
    linked_cafc_player_id: Optional[int] = None
    linked_player_data_source: Optional[str] = None
    player_date_of_birth: Optional[str] = None
    recommended_position: Optional[str] = None
    transfermarkt_link: Optional[str] = None
    agreement_type: Optional[str] = None
    confirmed_contract_expiry: Optional[str] = None
    contract_options: Optional[str] = None
    potential_deal_type: Optional[str] = None
    transfer_fee: Optional[str] = None
    transfer_fee_amount: Optional[float] = None
    transfer_fee_currency: Optional[str] = None
    transfer_fee_min: Optional[float] = None
    transfer_fee_max: Optional[float] = None
    current_wages_per_week: Optional[Union[float, str]] = None
    current_wages_per_week_min: Optional[float] = None
    current_wages_per_week_max: Optional[float] = None
    current_wages_currency: Optional[str] = None
    wage_basis: Optional[str] = None
    current_wages_basis: Optional[str] = None
    expected_wages_per_week: Optional[Union[float, str]] = None
    expected_wages_per_week_min: Optional[float] = None
    expected_wages_per_week_max: Optional[float] = None
    expected_wages_currency: Optional[str] = None
    expected_wages_basis: Optional[str] = None
    additional_information: Optional[str] = None
    supporting_file_name: Optional[str] = None
    created_at: Optional[str] = None
    updated_at: Optional[str] = None
    submission_date: Optional[str] = None
    status: str
    status_updated_at: Optional[str] = None
    agent_name: Optional[str] = None
    agency: Optional[str] = None
    agent_email: Optional[str] = None
    agent_number: Optional[str] = None
    agent_status: str = "Active"
    agent_status_updated_at: Optional[str] = None
    shared_notes: Optional[str] = None
    linked_universal_id: Optional[str] = None
    # Task 8: best-effort derived signal (no schema change) - True when this
    # recommendation's linked player looks like it was manually created via
    # agent-portal manual entry rather than matched from an existing search.
    # See build_recommendation_select()/serialize_recommendation_row() for
    # the derivation.
    player_manual_entry: bool = False
    previous_recommendation_id: Optional[int] = None
    resubmitted_as_id: Optional[int] = None
    resubmission_changes: Optional[str] = None


class RecommendationStatusHistoryResponse(BaseModel):
    id: int
    old_status: Optional[str] = None
    new_status: str
    changed_at: str
    changed_by: Optional[int] = None
    changed_by_name: Optional[str] = None


class AgentContactResponse(BaseModel):
    agent_user_id: int
    name: str
    agency: Optional[str] = None
    email: Optional[str] = None
    phone: Optional[str] = None
    rec_count: int
    last_rec_at: Optional[datetime] = None
    details_from_latest_rec: bool
    avg_performance_score: Optional[float] = None
    performance_scored_count: int = 0
    avg_data_score: Optional[float] = None
    data_scored_count: int = 0


class AgentContactRecResponse(BaseModel):
    id: int
    player_name: str
    recommended_position: Optional[str] = None
    player_date_of_birth: Optional[date] = None
    submitted_at: datetime
    status: str
    avg_performance_score: Optional[float] = None
    data_score: Optional[Dict[str, Any]] = None


class AgentContactRecsResponse(BaseModel):
    total: int
    items: List[AgentContactRecResponse]


class RecommendationNoteHistoryResponse(BaseModel):
    id: int
    note_content: str
    created_at: str
    created_by: Optional[int] = None
    created_by_name: Optional[str] = None


class InternalRecommendationResponse(RecommendationResponse):
    avg_performance_score: Optional[float] = None
    data_score: Optional[Dict[str, Any]] = None
    # The linked player's furthest first-team shortlist stage, for roles that can view lists.
    list_stage: Optional[str] = None
    list_stage_lists: Optional[List[str]] = None
    submitted_by_user_id: Optional[int] = None
    submitted_by_username: Optional[str] = None
    status_updated_by: Optional[int] = None
    status_updated_by_name: Optional[str] = None
    supporting_file_content_type: Optional[str] = None
    supporting_file_size_bytes: Optional[int] = None
    status_history: Optional[List[RecommendationStatusHistoryResponse]] = None


class RecommendationStatusUpdateRequest(BaseModel):
    new_status: str
    shared_notes: Optional[str] = None


class BulkRecommendationStatusUpdateItem(BaseModel):
    recommendation_id: int
    new_status: str


class BulkRecommendationStatusUpdateRequest(BaseModel):
    updates: List[BulkRecommendationStatusUpdateItem]


class RecommendationNotesUpdateRequest(BaseModel):
    shared_notes: str


class RecommendationReviewUpdateRequest(BaseModel):
    new_status: str
    shared_notes: str


class AgentStatusUpdateRequest(BaseModel):
    new_agent_status: str


class PasswordResetRequest(BaseModel):
    username: str
    email: str
    new_password: str


class AgentPasswordResetConfirm(BaseModel):
    token: str
    new_password: str


class PasswordChange(BaseModel):
    current_password: str
    new_password: str


class UserLogin(BaseModel):
    username: str
    password: str


class Token(BaseModel):
    access_token: str
    token_type: str


class TokenData(BaseModel):
    username: Optional[str] = None


class ScoutReport(BaseModel):
    player_id: Union[int, str]
    selectedMatch: Optional[int] = None
    playerPosition: str
    formation: Optional[str] = None
    playerBuild: str
    playerHeight: str
    scoutingType: Optional[str] = None
    purposeOfAssessment: Optional[str] = None
    performanceScore: Optional[int] = None
    isPotential: Optional[bool] = False
    assessmentSummary: str
    justificationRationale: Optional[str] = None
    strengths: Optional[List[str]] = None
    weaknesses: Optional[List[str]] = None
    attributeScores: Optional[dict] = None
    reportType: str
    flagCategory: Optional[str] = None
    clipCategory: Optional[str] = None  # Clip sentiment: Positive / Neutral / Negative
    oppositionDetails: Optional[str] = None


class Player(BaseModel):
    firstName: str
    lastName: str
    birthDate: Optional[str]
    squadName: str
    position: str


class Match(BaseModel):
    homeTeam: str
    awayTeam: str
    date: str
    homeTeamId: Optional[int] = None
    awayTeamId: Optional[int] = None
    homeTeamType: Optional[str] = None
    awayTeamType: Optional[str] = None
    homeTeamCountryId: Optional[int] = None
    awayTeamCountryId: Optional[int] = None
    homeTeamCountryName: Optional[str] = None
    awayTeamCountryName: Optional[str] = None
    homeTeamSkillCornerId: Optional[int] = None
    awayTeamSkillCornerId: Optional[int] = None
    homeTeamHeimspielId: Optional[int] = None
    awayTeamHeimspielId: Optional[int] = None
    homeTeamWyscoutId: Optional[int] = None
    awayTeamWyscoutId: Optional[int] = None


class IntelReport(BaseModel):
    player_id: Union[int, str]
    intel_type: Optional[str] = "player_information"
    contact_name: Optional[str] = None
    contact_organisation: Optional[str] = None
    date_of_information: Optional[str] = None
    confirmed_contract_expiry: Optional[str] = None
    contract_options: Optional[str] = None
    potential_deal_types: Optional[List[str]] = None
    transfer_fee: Optional[str] = None
    current_wages: Optional[str] = None
    expected_wages: Optional[str] = None
    conversation_notes: Optional[str] = None
    recommendation: Optional[str] = None
    notes: Optional[str] = None
    relationship_to_player: Optional[List[str]] = None
    length_of_relationship: Optional[str] = None
    relevance_of_relationship: Optional[str] = None
    reference_rating: Optional[str] = None


# --- Chatbot Models ---
class ChatbotQuery(BaseModel):
    query: str
    conversation_history: Optional[List[Dict[str, str]]] = None


class ChatbotResponse(BaseModel):
    success: bool
    response: Optional[str] = None
    sql_query: Optional[str] = None
    results: Optional[List[Dict[str, Any]]] = None
    row_count: Optional[int] = None
    execution_time: Optional[float] = None
    columns: Optional[List[str]] = None
    error: Optional[str] = None
    suggestion: Optional[str] = None
    timestamp: str


class ChatbotHealthCheck(BaseModel):
    ollama_available: bool
    ai_model_loaded: bool
    database_accessible: bool
    status: str


class FeedbackSubmission(BaseModel):
    type: str  # "bug", "feature", "feedback"
    title: str
    description: str
    priority: str  # "low", "medium", "high"


# --- User Database Operations ---
@offload_read
def get_user(username: str):
    conn = None
    try:
        conn = get_snowflake_connection()
        cursor = conn.cursor()

        # Check which columns exist (using cached schema)
        try:
            has_email = has_column("users", "EMAIL")
            has_firstname = has_column("users", "FIRSTNAME")
            has_lastname = has_column("users", "LASTNAME")
        except:
            has_email = has_firstname = has_lastname = False

        # Build query based on available columns
        base_columns = "ID, USERNAME, HASHED_PASSWORD, ROLE"
        if has_email:
            base_columns += ", EMAIL"
        if has_firstname:
            base_columns += ", FIRSTNAME"
        if has_lastname:
            base_columns += ", LASTNAME"

        cursor.execute(
            f"SELECT {base_columns} FROM {core_table('users')} WHERE USERNAME = %s", (username,)
        )
        user_data = cursor.fetchone()
        if user_data:
            result = {
                "id": user_data[0],
                "username": user_data[1],
                "hashed_password": user_data[2],
                "role": user_data[3],
                "email": user_data[4] if has_email else None,
                "firstname": (
                    user_data[5]
                    if has_firstname and has_email
                    else (user_data[4] if has_firstname and not has_email else None)
                ),
                "lastname": (
                    user_data[6]
                    if has_firstname and has_lastname and has_email
                    else (
                        user_data[5]
                        if has_firstname and has_lastname and not has_email
                        else None
                    )
                ),
            }
            return UserInDB(**result)
    except Exception as e:
        logging.exception(e)
        raise HTTPException(status_code=500, detail=f"Error fetching user: {e}")
    finally:
        if conn:
            conn.close()
    return None


@offload_read
def get_user_by_email(email: str):
    conn = None
    try:
        conn = get_snowflake_connection()
        cursor = conn.cursor()

        # Check if EMAIL column exists (using cached schema)
        try:
            has_email = has_column("users", "EMAIL")
        except:
            has_email = False

        if not has_email:
            return None  # Can't find by email if column doesn't exist

        cursor.execute(
            f"SELECT ID, USERNAME, HASHED_PASSWORD, ROLE, EMAIL FROM {core_table('users')} WHERE EMAIL = %s",
            (email,),
        )
        user_data = cursor.fetchone()
        if user_data:
            return UserInDB(
                id=user_data[0],
                username=user_data[1],
                hashed_password=user_data[2],
                role=user_data[3],
                email=user_data[4],
            )
    except Exception as e:
        logging.exception(e)
        raise HTTPException(
            status_code=500, detail=f"Error fetching user by email: {e}"
        )
    finally:
        if conn:
            conn.close()
    return None


@offload_read
def get_user_by_id(user_id: int):
    conn = None
    try:
        conn = get_snowflake_connection()
        cursor = conn.cursor()

        # Check which columns exist (using cached schema)
        try:
            has_email = has_column("users", "EMAIL")
            has_firstname = has_column("users", "FIRSTNAME")
            has_lastname = has_column("users", "LASTNAME")
        except:
            has_email = has_firstname = has_lastname = False

        # Build query based on available columns
        base_columns = "ID, USERNAME, HASHED_PASSWORD, ROLE"
        if has_email:
            base_columns += ", EMAIL"
        if has_firstname:
            base_columns += ", FIRSTNAME"
        if has_lastname:
            base_columns += ", LASTNAME"

        cursor.execute(f"SELECT {base_columns} FROM {core_table('users')} WHERE ID = %s", (user_id,))
        user_data = cursor.fetchone()
        if user_data:
            result = {
                "id": user_data[0],
                "username": user_data[1],
                "hashed_password": user_data[2],
                "role": user_data[3],
                "email": user_data[4] if has_email else None,
                "firstname": (
                    user_data[5]
                    if has_firstname and has_email
                    else (user_data[4] if has_firstname and not has_email else None)
                ),
                "lastname": (
                    user_data[6]
                    if has_firstname and has_lastname and has_email
                    else (
                        user_data[5]
                        if has_firstname and has_lastname and not has_email
                        else None
                    )
                ),
            }
            return UserInDB(**result)
    except Exception as e:
        logging.exception(e)
        raise HTTPException(status_code=500, detail=f"Error fetching user by ID: {e}")
    finally:
        if conn:
            conn.close()
    return None


RECOMMENDATION_REQUIRED_COLUMNS = {
    "player_recommendations": [
        "ID",
        "AGENT_NAME",
        "AGENCY",
        "AGENT_EMAIL",
        "AGENT_NUMBER",
        "DATE",
        "PLAYER_NAME",
        "TRANSFERMARKT_LINK",
        "AGREEMENT_TYPE",
        "CONTRACT_EXPIRY",
        "CONTRACT_OPTIONS",
        "POTENTIAL_DEAL_TYPE",
        "TRANSFER_FEE",
        "CURRENT_WAGES",
        "EXPECTED_WAGES",
        "ADDITIONAL_INFO",
        "SUBMITTED_BY_USER_ID",
        "STATUS",
        "STATUS_UPDATED_AT",
        "STATUS_UPDATED_BY",
        "INTERNAL_NOTES",
        "CREATED_AT",
        "UPDATED_AT",
    ],
    "agent_profiles": [
        "USER_ID",
        "AGENT_NAME",
        "AGENCY",
        "AGENT_EMAIL",
        "AGENT_NUMBER",
        "CREATED_AT",
        "UPDATED_AT",
    ],
    "status_history": [
        "ID",
        "RECOMMENDATION_ID",
        "OLD_STATUS",
        "NEW_STATUS",
        "CHANGED_BY",
        "CHANGED_AT",
    ],
}

RECOMMENDATION_OPTIONAL_COLUMNS = {
    "player_recommendations": [
        "TRANSFER_FEE_AMOUNT",
        "TRANSFER_FEE_CURRENCY",
        "TRANSFER_FEE_MIN",
        "TRANSFER_FEE_MAX",
        "CURRENT_WAGES_AMOUNT",
        "CURRENT_WAGES_MIN",
        "CURRENT_WAGES_MAX",
        "CURRENT_WAGES_CURRENCY",
        "EXPECTED_WAGES_AMOUNT",
        "EXPECTED_WAGES_MIN",
        "EXPECTED_WAGES_MAX",
        "EXPECTED_WAGES_CURRENCY",
        "WAGE_BASIS",
        "RECOMMENDED_POSITION",
        "PLAYER_DATE_OF_BIRTH",
        "AGENT_STATUS",
        "AGENT_STATUS_UPDATED_AT",
    ]
}


def validate_recommendation_schema_ready():
    """Fail recommendation-specific requests cleanly when migration has not been applied."""
    if not TABLE_SCHEMA_CACHE:
        load_table_schemas()

    for table_name, required_columns in RECOMMENDATION_REQUIRED_COLUMNS.items():
        if table_name not in TABLE_SCHEMA_CACHE or not TABLE_SCHEMA_CACHE.get(table_name):
            refresh_table_schema(table_name)
        columns = get_table_columns(table_name)
        if not columns:
            raise HTTPException(
                status_code=500,
                detail=f"Recommendation schema not ready: missing table {table_name.upper()}",
            )

        missing_columns = [column for column in required_columns if column not in columns]
        if missing_columns:
            raise HTTPException(
                status_code=500,
                detail=(
                    f"Recommendation schema not ready: missing "
                    f"{table_name.upper()}.{missing_columns[0]}"
                ),
            )


def recommendation_column_exists(table_name: str, column_name: str) -> bool:
    columns = get_table_columns(table_name)
    exists = column_name in columns
    return exists


def serialize_datetime(value) -> Optional[str]:
    if value is None:
        return None
    if isinstance(value, (datetime, date)):
        return value.isoformat()
    return str(value)


def format_decimal(value) -> Optional[float]:
    if value is None:
        return None
    try:
        return float(value)
    except Exception:
        return None


def sanitize_filename(filename: str) -> str:
    if not filename:
        return "supporting-file"
    filename = re.sub(r"[^A-Za-z0-9._-]+", "-", filename).strip(".-")
    return filename or "supporting-file"


def validate_recommendation_status(status_value: str):
    if status_value not in RECOMMENDATION_STATUSES:
        raise HTTPException(
            status_code=400,
            detail=f"Invalid status. Must be one of: {', '.join(RECOMMENDATION_STATUSES)}",
        )


def validate_agent_status(status_value: str):
    if status_value not in AGENT_STATUSES:
        raise HTTPException(
            status_code=400,
            detail=f"Invalid agent status. Must be one of: {', '.join(AGENT_STATUSES)}",
        )


def validate_agent_number(agent_number: Optional[str]) -> Optional[str]:
    if agent_number is None:
        return None
    normalized = agent_number.strip()
    if not normalized:
        return None
    if not re.fullmatch(r"\+[1-9]\d{6,14}", normalized):
        raise HTTPException(
            status_code=400,
            detail="Agent number must be in international format (e.g. +447700900123)",
        )
    return normalized


def validate_recommendation_option(
    value: Optional[str], allowed_values: List[str], field_label: str
) -> Optional[str]:
    if value is None:
        return None
    normalized = value.strip()
    if not normalized:
        return None
    if normalized not in allowed_values:
        raise HTTPException(
            status_code=400,
            detail=f"Invalid {field_label}. Must be one of: {', '.join(allowed_values)}",
        )
    return normalized


def validate_recommendation_multi_option(
    value: Optional[str], allowed_values: List[str], field_label: str
) -> Optional[str]:
    if value is None:
        return None
    raw_values = [part.strip() for part in value.split(",") if part.strip()]
    if not raw_values:
        return None
    invalid_values = [part for part in raw_values if part not in allowed_values]
    if invalid_values:
        raise HTTPException(
            status_code=400,
            detail=f"Invalid {field_label}. Must be one of: {', '.join(allowed_values)}",
        )
    # Keep a predictable persisted order based on allowed values.
    ordered_unique = [candidate for candidate in allowed_values if candidate in raw_values]
    return ",".join(ordered_unique)


def parse_whole_number_field(value: Optional[str], field_label: str) -> Optional[int]:
    if value is None:
        return None
    normalized = value.replace(",", "").strip()
    if not normalized:
        return None
    if not re.fullmatch(r"\d+", normalized):
        raise HTTPException(status_code=400, detail=f"Invalid {field_label}. Whole numbers only")
    return int(normalized)


def parse_numeric_range_field(value: Optional[str], field_label: str) -> tuple[Optional[int], Optional[int]]:
    if value is None:
        return None, None

    normalized = value.replace(",", "").replace(" ", "").strip()
    if not normalized:
        return None, None

    single_value_match = re.fullmatch(r"\d+", normalized)
    if single_value_match:
        parsed_value = int(normalized)
        return parsed_value, parsed_value

    range_match = re.fullmatch(r"(\d+)-(\d+)", normalized)
    if not range_match:
        raise HTTPException(
            status_code=400,
            detail=f"Invalid {field_label}. Use a whole number or range like 6500-7500",
        )

    min_value = int(range_match.group(1))
    max_value = int(range_match.group(2))
    if min_value > max_value:
        raise HTTPException(
            status_code=400,
            detail=f"Invalid {field_label}. Range start must be less than or equal to range end",
        )

    return min_value, max_value


def format_numeric_range_for_response(
    min_value: Optional[int],
    max_value: Optional[int],
    fallback_value: Optional[Any] = None,
) -> Optional[str]:
    if min_value is not None and max_value is not None:
        if min_value == max_value:
            return str(min_value)
        return f"{min_value}-{max_value}"

    if fallback_value is None:
        return None

    return str(fallback_value)


def parse_wage_field(value: Optional[str], field_label: str) -> tuple[Optional[int], Optional[int]]:
    """Parse wage field that can be a single value or a range (e.g., '12000' or '12000-20000').
    Returns a tuple of (min_value, max_value)."""
    if value is None:
        return None, None

    normalized = value.replace(",", "").replace(" ", "").strip()
    if not normalized:
        return None, None

    # Check if it's a single value
    single_value_match = re.fullmatch(r"\d+", normalized)
    if single_value_match:
        parsed_value = int(normalized)
        return parsed_value, parsed_value

    # Check if it's a range
    range_match = re.fullmatch(r"(\d+)-(\d+)", normalized)
    if not range_match:
        raise HTTPException(
            status_code=400,
            detail=f"Invalid {field_label}. Use a whole number or range like 6500-7500",
        )

    min_value = int(range_match.group(1))
    max_value = int(range_match.group(2))
    if min_value > max_value:
        raise HTTPException(
            status_code=400,
            detail=f"Invalid {field_label}. Range start must be less than or equal to range end",
        )

    return min_value, max_value


def derive_range_amount(min_value: Optional[int], max_value: Optional[int]) -> Optional[int]:
    if min_value is None or max_value is None:
        return None
    if min_value != max_value:
        return None
    return min_value


VALID_INTEL_TYPES = {"player_information", "general_note", "reference_form"}


def normalize_intel_type(value: Optional[str]) -> str:
    normalized = (value or "player_information").strip().lower()
    if normalized not in VALID_INTEL_TYPES:
        raise HTTPException(
            status_code=400,
            detail="Invalid intel_type. Must be 'player_information', 'general_note', or 'reference_form'",
        )
    return normalized


def normalize_intel_payload(report: IntelReport) -> Dict[str, Any]:
    intel_type = normalize_intel_type(report.intel_type)
    notes_value = (report.notes or report.conversation_notes or "").strip()
    normalized_payload: Dict[str, Any] = {
        "intel_type": intel_type,
        "conversation_notes": notes_value or None,
    }

    if intel_type == "general_note":
        if not notes_value:
            raise HTTPException(status_code=400, detail="Notes are required for a general note")
        if not (report.contact_name or "").strip():
            raise HTTPException(status_code=400, detail="Contact Name is required")
        if not (report.contact_organisation or "").strip():
            raise HTTPException(status_code=400, detail="Contact Organisation is required")
        if not report.date_of_information:
            raise HTTPException(status_code=400, detail="Date of Information is required")

        normalized_payload.update(
            {
                "contact_name": report.contact_name.strip(),
                "contact_organisation": report.contact_organisation.strip(),
                "date_of_information": report.date_of_information,
                "confirmed_contract_expiry": None,
                "contract_options": None,
                "potential_deal_types": [],
                "transfer_fee": None,
                "current_wages": None,
                "expected_wages": None,
                "recommendation": None,
                "relationship_to_player": [],
                "length_of_relationship": None,
                "relevance_of_relationship": None,
                "reference_rating": None,
            }
        )
        return normalized_payload

    if intel_type == "reference_form":
        if not (report.contact_name or "").strip():
            raise HTTPException(status_code=400, detail="Contact Name is required")
        if not (report.contact_organisation or "").strip():
            raise HTTPException(status_code=400, detail="Contact Organisation is required")
        if not report.date_of_information:
            raise HTTPException(status_code=400, detail="Date of Information is required")
        if not report.relationship_to_player:
            raise HTTPException(
                status_code=400, detail="At least one Relationship To Player must be selected"
            )
        if not (report.length_of_relationship or "").strip():
            raise HTTPException(status_code=400, detail="Length of Relationship is required")
        if not (report.relevance_of_relationship or "").strip():
            raise HTTPException(status_code=400, detail="Relevance of Relationship is required")
        if not notes_value:
            raise HTTPException(status_code=400, detail="Reference is required")
        if not (report.reference_rating or "").strip():
            raise HTTPException(status_code=400, detail="Reference Rating is required")

        invalid_relationships = [
            value for value in report.relationship_to_player
            if value not in ALLOWED_RELATIONSHIP_TO_PLAYER
        ]
        if invalid_relationships:
            raise HTTPException(
                status_code=400,
                detail=f"Invalid Relationship To Player. Must be one of: {', '.join(ALLOWED_RELATIONSHIP_TO_PLAYER)}",
            )

        length_value = report.length_of_relationship.strip()
        if length_value not in ALLOWED_LENGTH_OF_RELATIONSHIP:
            raise HTTPException(
                status_code=400,
                detail=f"Invalid Length of Relationship. Must be one of: {', '.join(ALLOWED_LENGTH_OF_RELATIONSHIP)}",
            )

        relevance_value = report.relevance_of_relationship.strip()
        if relevance_value not in ALLOWED_RELEVANCE_OF_RELATIONSHIP:
            raise HTTPException(
                status_code=400,
                detail=f"Invalid Relevance of Relationship. Must be one of: {', '.join(ALLOWED_RELEVANCE_OF_RELATIONSHIP)}",
            )

        rating_value = report.reference_rating.strip()
        if rating_value not in ALLOWED_REFERENCE_RATING:
            raise HTTPException(
                status_code=400,
                detail=f"Invalid Reference Rating. Must be one of: {', '.join(ALLOWED_REFERENCE_RATING)}",
            )

        ordered_relationships = [
            candidate for candidate in ALLOWED_RELATIONSHIP_TO_PLAYER
            if candidate in report.relationship_to_player
        ]

        normalized_payload.update(
            {
                "contact_name": report.contact_name.strip(),
                "contact_organisation": report.contact_organisation.strip(),
                "date_of_information": report.date_of_information,
                "confirmed_contract_expiry": None,
                "contract_options": None,
                "potential_deal_types": [],
                "transfer_fee": None,
                "current_wages": None,
                "expected_wages": None,
                "recommendation": None,
                "relationship_to_player": ordered_relationships,
                "length_of_relationship": length_value,
                "relevance_of_relationship": relevance_value,
                "reference_rating": rating_value,
            }
        )
        return normalized_payload

    if not (report.contact_name or "").strip():
        raise HTTPException(status_code=400, detail="Contact Name is required")
    if not (report.contact_organisation or "").strip():
        raise HTTPException(status_code=400, detail="Contact Organisation is required")
    if not report.date_of_information:
        raise HTTPException(status_code=400, detail="Date of Information is required")
    if not report.potential_deal_types:
        raise HTTPException(status_code=400, detail="At least one Potential Deal Type must be selected")
    if not notes_value:
        raise HTTPException(status_code=400, detail="Conversation Notes are required")
    if not (report.recommendation or "").strip():
        raise HTTPException(status_code=400, detail="Recommendation is required")

    normalized_payload.update(
        {
            "contact_name": report.contact_name.strip(),
            "contact_organisation": report.contact_organisation.strip(),
            "date_of_information": report.date_of_information,
            "confirmed_contract_expiry": report.confirmed_contract_expiry,
            "contract_options": (report.contract_options or "").strip() or None,
            "potential_deal_types": report.potential_deal_types,
            "transfer_fee": (report.transfer_fee or "").strip() or None,
            "current_wages": report.current_wages,
            "expected_wages": report.expected_wages,
            "recommendation": report.recommendation.strip(),
            "relationship_to_player": [],
            "length_of_relationship": None,
            "relevance_of_relationship": None,
            "reference_rating": None,
        }
    )
    return normalized_payload


def normalize_currency_code(value: Optional[str], field_label: str) -> Optional[str]:
    if value is None:
        return None
    normalized = value.strip().upper()
    if not normalized:
        return None
    if not re.fullmatch(r"[A-Z]{3}", normalized):
        raise HTTPException(status_code=400, detail=f"Invalid {field_label}. Use a 3-letter code")
    return normalized


def normalize_currency_selection(selected_currency: Optional[str], field_label: str) -> Optional[str]:
    selected = normalize_currency_code(selected_currency, field_label)
    if selected and selected not in ALLOWED_CURRENCY_CODES:
        raise HTTPException(
            status_code=400,
            detail=f"Invalid {field_label}. Must be one of: {', '.join(ALLOWED_CURRENCY_CODES)}",
        )
    return selected


def normalize_wage_basis_selection(selected_basis: Optional[str], field_label: str) -> Optional[str]:
    if not selected_basis:
        return None
    selected = selected_basis.strip().title()
    if selected and selected not in ALLOWED_WAGE_BASIS:
        raise HTTPException(
            status_code=400,
            detail=f"Invalid {field_label}. Must be one of: {', '.join(ALLOWED_WAGE_BASIS)}",
        )
    return selected


def get_private_stage_name() -> str:
    if not RECOMMENDATION_UPLOADS_ENABLED:
        raise HTTPException(status_code=404, detail="Supporting file uploads are disabled")
    stage_name = os.getenv("SNOWFLAKE_PRIVATE_STAGE")
    if not stage_name:
        raise HTTPException(
            status_code=500,
            detail="SNOWFLAKE_PRIVATE_STAGE is not configured",
        )
    return stage_name.lstrip("@")


async def upload_recommendation_supporting_file(file: UploadFile) -> Dict[str, Any]:
    if not RECOMMENDATION_UPLOADS_ENABLED:
        raise HTTPException(status_code=400, detail="Supporting file uploads are disabled for testing")
    content = await file.read()
    file_extension = os.path.splitext(file.filename or "")[1].lower()
    content_type = file.content_type or ""

    if len(content) > RECOMMENDATION_MAX_FILE_SIZE:
        raise HTTPException(status_code=400, detail="Supporting material exceeds 15MB limit")

    if file_extension not in RECOMMENDATION_ALLOWED_EXTENSIONS:
        raise HTTPException(status_code=400, detail="Unsupported file type")

    if content_type and content_type not in RECOMMENDATION_ALLOWED_CONTENT_TYPES:
        raise HTTPException(status_code=400, detail="Unsupported file content type")

    conn = None
    temp_file_path = None
    try:
        stage_name = get_private_stage_name()
        storage_key = f"recommendations/{uuid.uuid4().hex}{file_extension}"
        safe_name = sanitize_filename(file.filename or "supporting-file")

        fd, temp_file_path = tempfile.mkstemp(suffix=file_extension)
        os.close(fd)
        with open(temp_file_path, "wb") as temp_file:
            temp_file.write(content)

        conn = get_snowflake_connection()
        cursor = conn.cursor()
        normalized_local_path = temp_file_path.replace("\\", "/")
        cursor.execute(
            f"PUT 'file://{normalized_local_path}' @{stage_name}/{storage_key} AUTO_COMPRESS=FALSE OVERWRITE=TRUE"
        )

        return {
            "supporting_file_key": storage_key,
            "supporting_file_name": safe_name,
            "supporting_file_content_type": content_type or None,
            "supporting_file_size_bytes": len(content),
        }
    except HTTPException:
        raise
    except Exception as e:
        logging.exception(f"Supporting file upload failed: {e}")
        raise HTTPException(status_code=500, detail="Failed to upload supporting material")
    finally:
        if conn:
            conn.close()
        if temp_file_path and os.path.exists(temp_file_path):
            os.remove(temp_file_path)


def download_recommendation_supporting_file(storage_key: str) -> bytes:
    if not RECOMMENDATION_UPLOADS_ENABLED:
        raise HTTPException(status_code=404, detail="Supporting file downloads are disabled")
    conn = None
    temp_dir = None
    try:
        stage_name = get_private_stage_name()
        temp_dir = tempfile.mkdtemp(prefix="rec-download-")
        normalized_dir = temp_dir.replace("\\", "/")
        conn = get_snowflake_connection()
        cursor = conn.cursor()
        cursor.execute(f"GET @{stage_name}/{storage_key} 'file://{normalized_dir}'")
        downloaded_files = [name for name in os.listdir(temp_dir) if not name.endswith(".gz")]
        if not downloaded_files:
            downloaded_files = os.listdir(temp_dir)
        if not downloaded_files:
            raise HTTPException(status_code=404, detail="Supporting file not found")
        with open(os.path.join(temp_dir, downloaded_files[0]), "rb") as downloaded_file:
            return downloaded_file.read()
    except HTTPException:
        raise
    except Exception as e:
        logging.exception(f"Supporting file download failed: {e}")
        raise HTTPException(status_code=500, detail="Failed to download supporting material")
    finally:
        if conn:
            conn.close()
        if temp_dir and os.path.isdir(temp_dir):
            for file_name in os.listdir(temp_dir):
                try:
                    os.remove(os.path.join(temp_dir, file_name))
                except Exception:
                    pass
            os.rmdir(temp_dir)


def send_recommendation_status_email(agent_email: str, agent_name: str, player_name: str, new_status: str, changed_at: datetime):
    if not RECOMMENDATION_EMAILS_ENABLED:
        logging.info("Recommendation status email skipped because emails are disabled")
        return
    if not agent_email:
        return

    smtp_host = os.getenv("SMTP_HOST")
    smtp_port = os.getenv("SMTP_PORT")
    smtp_username = os.getenv("SMTP_USERNAME")
    smtp_password = os.getenv("SMTP_PASSWORD")
    smtp_from_email = os.getenv("SMTP_FROM_EMAIL")
    smtp_from_name = os.getenv("SMTP_FROM_NAME", "Charlton Athletic Recruitment")
    smtp_use_tls = os.getenv("SMTP_USE_TLS", "true").lower() == "true"

    if not smtp_host or not smtp_port or not smtp_from_email:
        logging.warning("SMTP configuration incomplete; recommendation status email skipped")
        return

    msg = MIMEMultipart()
    msg["From"] = f"{smtp_from_name} <{smtp_from_email}>"
    msg["To"] = agent_email
    msg["Subject"] = f"CAFC Player Recommendation Update: {player_name}"

    body = (
        f"Hello {agent_name or 'Agent'},\n\n"
        f"Your player recommendation for {player_name} has been updated.\n\n"
        f"New status: {new_status}\n"
        f"Updated at: {changed_at.isoformat()}\n\n"
        "You can log in to the portal to view the latest status.\n"
    )
    msg.attach(MIMEText(body, "plain"))

    server = None
    try:
        server = smtplib.SMTP(smtp_host, int(smtp_port))
        server.ehlo()
        if smtp_use_tls:
            server.starttls()
            server.ehlo()
        if smtp_username and smtp_password:
            server.login(smtp_username, smtp_password)
        server.sendmail(smtp_from_email, [agent_email], msg.as_string())
    finally:
        if server:
            try:
                server.quit()
            except Exception:
                pass


def send_password_reset_email(to_email: str, display_name: str, reset_link: str, expires_at: datetime) -> bool:
    """Email a password reset link if SMTP is configured. Returns True if sent.

    Independent of RECOMMENDATION_EMAILS_ENABLED (that flag gates recommendation
    status emails). If SMTP is not configured, this is a no-op returning False,
    so the caller falls back to giving the admin the link to deliver manually.
    """
    if not to_email:
        return False

    smtp_host = os.getenv("SMTP_HOST")
    smtp_port = os.getenv("SMTP_PORT")
    smtp_username = os.getenv("SMTP_USERNAME")
    smtp_password = os.getenv("SMTP_PASSWORD")
    smtp_from_email = os.getenv("SMTP_FROM_EMAIL")
    smtp_from_name = os.getenv("SMTP_FROM_NAME", "Charlton Athletic Recruitment")
    smtp_use_tls = os.getenv("SMTP_USE_TLS", "true").lower() == "true"

    if not smtp_host or not smtp_port or not smtp_from_email:
        return False

    msg = MIMEMultipart()
    msg["From"] = f"{smtp_from_name} <{smtp_from_email}>"
    msg["To"] = to_email
    msg["Subject"] = "Reset your Charlton Athletic portal password"
    body = (
        f"Hello {display_name or 'there'},\n\n"
        "A password reset has been requested for your Charlton Athletic portal account.\n\n"
        f"Use the link below to set a new password (valid until {expires_at.isoformat()}):\n\n"
        f"{reset_link}\n\n"
        "If you did not expect this, you can ignore this email and your password will stay the same.\n"
    )
    msg.attach(MIMEText(body, "plain"))

    server = None
    try:
        server = smtplib.SMTP(smtp_host, int(smtp_port))
        server.ehlo()
        if smtp_use_tls:
            server.starttls()
            server.ehlo()
        if smtp_username and smtp_password:
            server.login(smtp_username, smtp_password)
        server.sendmail(smtp_from_email, [to_email], msg.as_string())
        return True
    except Exception as e:
        logging.exception(f"Failed to send password reset email: {e}")
        return False
    finally:
        if server:
            try:
                server.quit()
            except Exception:
                pass


def get_agent_profile_row(cursor, user_id: int):
    cursor.execute(
        f"""
        SELECT USER_ID, AGENT_NAME, AGENCY, AGENT_EMAIL, AGENT_NUMBER, CREATED_AT, UPDATED_AT
        FROM {core_table('agent_profiles')}
        WHERE USER_ID = %s
    """,
        (user_id,),
    )
    return cursor.fetchone()


def serialize_agent_profile(user: User, profile_row) -> AgentProfileResponse:
    return AgentProfileResponse(
        user_id=user.id,
        firstname=user.firstname,
        lastname=user.lastname,
        email=profile_row[3] if profile_row and profile_row[3] else user.email,
        agent_name=profile_row[1] if profile_row else None,
        agency=profile_row[2] if profile_row else None,
        agent_number=profile_row[4] if profile_row else None,
    )


def fetch_recommendation_status_history(cursor, recommendation_id: int, include_actor_names: bool = False):
    cursor.execute(
        f"""
        SELECT
            sh.ID,
            sh.OLD_STATUS,
            sh.NEW_STATUS,
            sh.CHANGED_BY,
            sh.CHANGED_AT,
            u.FIRSTNAME,
            u.LASTNAME,
            u.USERNAME
        FROM {core_table('status_history')} sh
        LEFT JOIN {core_table('users')} u ON sh.CHANGED_BY = u.ID
        WHERE sh.RECOMMENDATION_ID = %s
        ORDER BY sh.CHANGED_AT DESC
    """,
        (recommendation_id,),
    )
    history = []
    for row in cursor.fetchall():
        actor_name = None
        if include_actor_names and row[3]:
            actor_name = " ".join(part for part in [row[5], row[6]] if part) or row[7]
        history.append(
            RecommendationStatusHistoryResponse(
                id=row[0],
                old_status=row[1],
                new_status=row[2],
                changed_by=row[3],
                changed_by_name=actor_name,
                changed_at=serialize_datetime(row[4]) or "",
            )
        )
    return history


def resolve_agent_intake_player_link(
    cursor,
    *,
    linked_universal_id: Optional[str],
    player_manual_entry: bool,
    existing_universal_id: Optional[str] = None,
) -> str:
    """Decide which universal_id to store on an agent intake row.

    Path A — agent picked a real player in the typeahead and we got a
    linked_universal_id. Verify it resolves to a real PLAYERS row and return it.

    Path B — edit of an existing recommendation with no (or an unresolvable)
    new link: keep the link already stored on the row.

    Otherwise reject. Agents cannot create PLAYERS rows — recommendations must
    reference a player that already exists in the system.
    """
    if linked_universal_id and not player_manual_entry:
        normalized_link = linked_universal_id.strip()
        if normalized_link.startswith("internal_") or normalized_link.startswith("external_"):
            try:
                player_data, _ = find_player_by_universal_or_legacy_id(normalized_link, cursor)
            except (ValueError, Exception):
                player_data = None
            if player_data:
                return normalized_link

    if existing_universal_id:
        return existing_universal_id

    raise HTTPException(
        status_code=400,
        detail=(
            "Player not found in the system. Please search for and select an "
            "existing player. If the player is missing, contact the recruitment "
            "team to have them added."
        ),
    )


def _agent_intake_name_matches(name_a: Optional[str], name_b: Optional[str]) -> bool:
    """Trimmed, accent/case-insensitive comparison of two player names."""
    return normalize_text((name_a or "").strip()) == normalize_text((name_b or "").strip())


def _agent_intake_dob_key(value) -> str:
    """Normalize a DOB value (date, datetime, or string) down to its
    YYYY-MM-DD date portion so comparisons don't false-negative on
    datetime-vs-date or trailing-midnight-timestamp differences."""
    if hasattr(value, "date") and hasattr(value, "hour"):  # datetime-like
        value = value.date()
    if hasattr(value, "isoformat"):  # date-like
        return value.isoformat()
    return str(value).strip()[:10]


def _agent_intake_dob_matches(dob_a, dob_b) -> bool:
    """Compare two DOB values that may arrive as date/datetime objects or strings."""
    if dob_a is None or dob_b is None:
        return dob_a is None and dob_b is None
    return _agent_intake_dob_key(dob_a) == _agent_intake_dob_key(dob_b)


def should_reuse_existing_agent_intake_link(
    *,
    player_manual_entry: bool,
    existing_linked_universal_id: Optional[str],
    existing_player_data,
    new_player_name: str,
    new_player_dob,
) -> bool:
    """Decide whether an edit to a manual-entry recommendation should keep
    pointing at the PLAYERS row it already links to, instead of running
    resolve_agent_intake_player_link (which can mint a brand-new duplicate
    PLAYERS row).

    Only reuses the existing link when:
    - the incoming request is manual entry,
    - there is an existing link to compare against, and
    - the resolved player behind that link still exists, and
    - the typed name and DOB are unchanged from that player's record.

    Any other case (no existing link, the linked player vanished, or the
    typed name/DOB actually changed) returns False so the caller falls back
    to the normal resolve_agent_intake_player_link path.
    """
    if not player_manual_entry:
        return False
    if not existing_linked_universal_id or not existing_player_data:
        return False
    existing_name = existing_player_data[2]  # PLAYERNAME
    existing_dob = existing_player_data[5]  # BIRTHDATE
    if not _agent_intake_name_matches(new_player_name, existing_name):
        return False
    if not _agent_intake_dob_matches(new_player_dob, existing_dob):
        return False
    return True


def prepare_agent_recommendation_payload(
    cursor,
    current_user: User,
    agent_name: str,
    agency: Optional[str],
    agent_email: str,
    agent_number: Optional[str],
    submission_date: Optional[str],
    player_name: str,
    player_date_of_birth: Optional[str],
    recommended_position: Optional[str],
    transfermarkt_link: Optional[str],
    agreement_type: Optional[str],
    confirmed_contract_expiry: Optional[str],
    contract_options: Optional[str],
    potential_deal_type: Optional[str],
    transfer_fee: Optional[str],
    transfer_fee_currency: Optional[str],
    current_wages_per_week: Optional[str],
    current_wages_currency: Optional[str],
    wage_basis: Optional[str],
    current_wages_basis: Optional[str],
    expected_wages_per_week: Optional[str],
    expected_wages_currency: Optional[str],
    expected_wages_basis: Optional[str],
    additional_information: Optional[str],
    player_manual_squad: Optional[str] = None,
) -> Dict[str, Any]:
    profile = get_agent_profile_row(cursor, current_user.id)
    fallback_agent_number = (
        validate_agent_number(agent_number)
        if not profile or not profile[4]
        else None
    )
    normalized_agreement_type = validate_recommendation_multi_option(
        agreement_type, ALLOWED_AGREEMENT_TYPES, "agreement type"
    )
    normalized_contract_option = validate_recommendation_multi_option(
        contract_options, ALLOWED_CONTRACT_OPTIONS, "contract option"
    )
    normalized_potential_deal_type = validate_recommendation_multi_option(
        potential_deal_type, ALLOWED_POTENTIAL_DEAL_TYPES, "potential deal type"
    )
    normalized_transfer_fee_min, normalized_transfer_fee_max = parse_numeric_range_field(
        transfer_fee, "transfer fee"
    )
    normalized_transfer_fee_amount = derive_range_amount(
        normalized_transfer_fee_min, normalized_transfer_fee_max
    )
    normalized_current_wages_min, normalized_current_wages_max = parse_wage_field(
        current_wages_per_week, "current wages"
    )
    normalized_expected_wages_min, normalized_expected_wages_max = parse_wage_field(
        expected_wages_per_week, "expected wages"
    )
    normalized_transfer_fee_currency = normalize_currency_selection(
        transfer_fee_currency, "transfer fee currency"
    )
    normalized_current_wages_currency = normalize_currency_selection(
        current_wages_currency, "current wages currency"
    )
    normalized_expected_wages_currency = normalize_currency_selection(
        expected_wages_currency, "expected wages currency"
    )
    normalized_wage_basis = normalize_wage_basis_selection(
        wage_basis or expected_wages_basis or current_wages_basis, "wage basis"
    )
    normalized_recommended_position = validate_recommendation_multi_option(
        recommended_position, ALLOWED_RECOMMENDED_POSITIONS, "recommended position"
    )
    if normalized_transfer_fee_min is not None and not normalized_transfer_fee_currency:
        normalized_transfer_fee_currency = "GBP"
    if normalized_current_wages_min is not None and not normalized_current_wages_currency:
        normalized_current_wages_currency = "GBP"
    if normalized_expected_wages_min is not None and not normalized_expected_wages_currency:
        normalized_expected_wages_currency = "GBP"
    if (normalized_current_wages_min is not None or normalized_expected_wages_min is not None) and not normalized_wage_basis:
        normalized_wage_basis = "Gross"
    if normalized_transfer_fee_min is None:
        normalized_transfer_fee_currency = None
    if normalized_current_wages_min is None:
        normalized_current_wages_currency = None
    if normalized_expected_wages_min is None:
        normalized_expected_wages_currency = None
    if normalized_current_wages_min is None and normalized_expected_wages_min is None:
        normalized_wage_basis = None
    if not player_name or not player_name.strip():
        raise HTTPException(status_code=400, detail="Player name is required")
    if not normalized_recommended_position:
        raise HTTPException(status_code=400, detail="Recommended position is required")
    if not transfermarkt_link or not transfermarkt_link.strip():
        raise HTTPException(status_code=400, detail="Transfermarkt link is required")
    if not normalized_agreement_type:
        raise HTTPException(status_code=400, detail="Agreement type is required")
    if not confirmed_contract_expiry:
        raise HTTPException(status_code=400, detail="Confirmed contract expiry is required")
    if not normalized_contract_option:
        raise HTTPException(status_code=400, detail="Contract options are required")
    if not normalized_potential_deal_type:
        raise HTTPException(status_code=400, detail="Potential deal type is required")
    if normalized_expected_wages_min is None:
        raise HTTPException(status_code=400, detail="Expected wages are required")
    selected_deal_types = [part.strip() for part in normalized_potential_deal_type.split(",")] if normalized_potential_deal_type else []
    if "Permanent Transfer" in selected_deal_types and normalized_transfer_fee_min is None:
        raise HTTPException(status_code=400, detail="Transfer fee is required for permanent transfer")

    resolved_agent_name = profile[1] if profile and profile[1] else agent_name.strip()
    resolved_agency = profile[2] if profile and profile[2] else (agency.strip() if agency else None)
    resolved_agent_email = profile[3] if profile and profile[3] else (current_user.email or agent_email.strip().lower())
    resolved_agent_number = profile[4] if profile and profile[4] else fallback_agent_number
    confirmed_expiry = datetime.strptime(confirmed_contract_expiry, "%Y-%m-%d").date() if confirmed_contract_expiry else None
    # The server stamps the submitted date. Any date the client sends is ignored,
    # so an agent can't back- or forward-date a submission.
    submitted_date = datetime.utcnow().date()
    player_dob = datetime.strptime(player_date_of_birth, "%Y-%m-%d").date() if player_date_of_birth else None

    return {
        "AGENT_NAME": resolved_agent_name,
        "AGENCY": resolved_agency,
        "AGENT_EMAIL": resolved_agent_email,
        "AGENT_NUMBER": resolved_agent_number,
        "DATE": submitted_date,
        "PLAYER_NAME": player_name.strip(),
        "TRANSFERMARKT_LINK": transfermarkt_link.strip() if transfermarkt_link else None,
        "AGREEMENT_TYPE": normalized_agreement_type,
        "CONTRACT_EXPIRY": confirmed_expiry,
        "CONTRACT_OPTIONS": normalized_contract_option,
        "POTENTIAL_DEAL_TYPE": normalized_potential_deal_type,
        "TRANSFER_FEE": format_numeric_range_for_response(normalized_transfer_fee_min, normalized_transfer_fee_max),
        "CURRENT_WAGES": normalized_current_wages_min,
        "EXPECTED_WAGES": normalized_expected_wages_min,
        "ADDITIONAL_INFO": additional_information,
        "TRANSFER_FEE_AMOUNT": normalized_transfer_fee_amount,
        "TRANSFER_FEE_CURRENCY": normalized_transfer_fee_currency,
        "TRANSFER_FEE_MIN": normalized_transfer_fee_min,
        "TRANSFER_FEE_MAX": normalized_transfer_fee_max,
        "CURRENT_WAGES_AMOUNT": normalized_current_wages_min,
        "CURRENT_WAGES_MIN": normalized_current_wages_min,
        "CURRENT_WAGES_MAX": normalized_current_wages_max,
        "CURRENT_WAGES_CURRENCY": normalized_current_wages_currency,
        "EXPECTED_WAGES_AMOUNT": normalized_expected_wages_min,
        "EXPECTED_WAGES_MIN": normalized_expected_wages_min,
        "EXPECTED_WAGES_MAX": normalized_expected_wages_max,
        "EXPECTED_WAGES_CURRENCY": normalized_expected_wages_currency,
        "WAGE_BASIS": normalized_wage_basis,
        "RECOMMENDED_POSITION": normalized_recommended_position,
        "PLAYER_DATE_OF_BIRTH": player_dob,
        "PLAYER_MANUAL_SQUAD": player_manual_squad.strip() if player_manual_squad else None,
    }


def build_recommendation_select():
    ensure_table_schema("player_recommendations")

    transfer_fee_amount_exists = recommendation_column_exists("player_recommendations", "TRANSFER_FEE_AMOUNT")
    transfer_fee_amount_base_expr = "pr.TRANSFER_FEE_AMOUNT" if transfer_fee_amount_exists else "NULL"
    transfer_fee_legacy_expr = (
        f"COALESCE({transfer_fee_amount_base_expr}, TRY_TO_NUMBER(pr.TRANSFER_FEE))"
        if transfer_fee_amount_exists
        else "TRY_TO_NUMBER(pr.TRANSFER_FEE)"
    )
    transfer_fee_amount_expr = (
        transfer_fee_legacy_expr
    )
    transfer_fee_currency_expr = (
        "pr.TRANSFER_FEE_CURRENCY"
        if recommendation_column_exists("player_recommendations", "TRANSFER_FEE_CURRENCY")
        else "NULL"
    )
    transfer_fee_min_expr = (
        f"COALESCE(pr.TRANSFER_FEE_MIN, {transfer_fee_legacy_expr})"
        if recommendation_column_exists("player_recommendations", "TRANSFER_FEE_MIN")
        else transfer_fee_legacy_expr
    )
    transfer_fee_max_expr = (
        f"COALESCE(pr.TRANSFER_FEE_MAX, {transfer_fee_legacy_expr})"
        if recommendation_column_exists("player_recommendations", "TRANSFER_FEE_MAX")
        else transfer_fee_legacy_expr
    )
    current_wages_amount_exists = recommendation_column_exists("player_recommendations", "CURRENT_WAGES_AMOUNT")
    expected_wages_amount_exists = recommendation_column_exists("player_recommendations", "EXPECTED_WAGES_AMOUNT")
    current_wages_legacy_expr = (
        "COALESCE(pr.CURRENT_WAGES_AMOUNT, TRY_TO_NUMBER(pr.CURRENT_WAGES))"
        if current_wages_amount_exists
        else "TRY_TO_NUMBER(pr.CURRENT_WAGES)"
    )
    expected_wages_legacy_expr = (
        "COALESCE(pr.EXPECTED_WAGES_AMOUNT, TRY_TO_NUMBER(pr.EXPECTED_WAGES))"
        if expected_wages_amount_exists
        else "TRY_TO_NUMBER(pr.EXPECTED_WAGES)"
    )
    current_wages_min_expr = (
        f"COALESCE(pr.CURRENT_WAGES_MIN, {current_wages_legacy_expr})"
        if recommendation_column_exists("player_recommendations", "CURRENT_WAGES_MIN")
        else current_wages_legacy_expr
    )
    current_wages_max_expr = (
        f"COALESCE(pr.CURRENT_WAGES_MAX, {current_wages_legacy_expr})"
        if recommendation_column_exists("player_recommendations", "CURRENT_WAGES_MAX")
        else current_wages_legacy_expr
    )
    current_wages_currency_expr = (
        "pr.CURRENT_WAGES_CURRENCY"
        if recommendation_column_exists("player_recommendations", "CURRENT_WAGES_CURRENCY")
        else "NULL"
    )
    expected_wages_min_expr = (
        f"COALESCE(pr.EXPECTED_WAGES_MIN, {expected_wages_legacy_expr})"
        if recommendation_column_exists("player_recommendations", "EXPECTED_WAGES_MIN")
        else expected_wages_legacy_expr
    )
    expected_wages_max_expr = (
        f"COALESCE(pr.EXPECTED_WAGES_MAX, {expected_wages_legacy_expr})"
        if recommendation_column_exists("player_recommendations", "EXPECTED_WAGES_MAX")
        else expected_wages_legacy_expr
    )
    expected_wages_currency_expr = (
        "pr.EXPECTED_WAGES_CURRENCY"
        if recommendation_column_exists("player_recommendations", "EXPECTED_WAGES_CURRENCY")
        else "NULL"
    )
    wage_basis_sources = []
    if recommendation_column_exists("player_recommendations", "WAGE_BASIS"):
        wage_basis_sources.append("pr.WAGE_BASIS")
    if recommendation_column_exists("player_recommendations", "EXPECTED_WAGES_BASIS"):
        wage_basis_sources.append("pr.EXPECTED_WAGES_BASIS")
    if recommendation_column_exists("player_recommendations", "CURRENT_WAGES_BASIS"):
        wage_basis_sources.append("pr.CURRENT_WAGES_BASIS")
    if len(wage_basis_sources) == 1:
        wage_basis_expr = wage_basis_sources[0]
    elif wage_basis_sources:
        wage_basis_expr = f"COALESCE({', '.join(wage_basis_sources)})"
    else:
        wage_basis_expr = "NULL"
    has_sr_perf = recommendation_column_exists("scout_reports", "PERFORMANCE_SCORE")
    has_sr_player_id = recommendation_column_exists("scout_reports", "PLAYER_ID")
    has_sr_cafc_player_id = recommendation_column_exists("scout_reports", "CAFC_PLAYER_ID")
    has_sr_playername = recommendation_column_exists("scout_reports", "PLAYERNAME")
    has_players_playername = recommendation_column_exists("players", "PLAYERNAME")
    has_players_playerid = recommendation_column_exists("players", "PLAYERID")
    has_players_cafc_id = recommendation_column_exists("players", "CAFC_PLAYER_ID")
    has_players_birthdate = recommendation_column_exists("players", "BIRTHDATE")
    has_players_data_source = recommendation_column_exists("players", "DATA_SOURCE")

    native_summary_join = ""
    if NATIVE_PLAYER_READS and has_players_playername:
        # A single grouped join preserves the legacy name-match aggregates.
        # Correlated scalar lookups over the native player projection caused
        # Snowflake internal errors that profile/flow handlers silently caught.
        score_joins = []
        if has_sr_player_id:
            score_joins.append("(p.PLAYERID IS NOT NULL AND sr.PLAYER_ID = p.PLAYERID)")
        if has_sr_cafc_player_id:
            score_joins.append("(p.CAFC_PLAYER_ID IS NOT NULL AND sr.CAFC_PLAYER_ID = p.CAFC_PLAYER_ID)")
        score_join = f"LEFT JOIN {core_table('scout_reports')} sr ON ({' OR '.join(score_joins)})" if has_sr_perf and score_joins else ""
        score_expr = "AVG(CASE WHEN sr.PERFORMANCE_SCORE > 0 THEN sr.PERFORMANCE_SCORE END)" if score_join else "NULL"
        native_summary_join = f"""LEFT JOIN (
            SELECT NORMALIZE_TEXT_UDF(p.PLAYERNAME) AS MATCH_NAME,
                   MIN(p.PLAYERID) AS MATCH_PLAYER_ID,
                   MIN(p.CAFC_PLAYER_ID) AS MATCH_CAFC_PLAYER_ID,
                   CASE WHEN MIN(p.CAFC_PLAYER_ID) IS NOT NULL THEN 'internal'
                        ELSE MIN(p.DATA_SOURCE) END AS MATCH_DATA_SOURCE,
                   MIN(p.BIRTHDATE) AS MATCH_BIRTHDATE,
                   {score_expr} AS MATCH_AVG_SCORE
            FROM {read_table('players')} p
            {score_join}
            GROUP BY NORMALIZE_TEXT_UDF(p.PLAYERNAME)
        ) npm ON npm.MATCH_NAME = NORMALIZE_TEXT_UDF(pr.PLAYER_NAME)"""

    if native_summary_join:
        avg_performance_expr = "npm.MATCH_AVG_SCORE"
    elif has_sr_perf and has_players_playername and (
        (has_sr_player_id and has_players_playerid)
        or (has_sr_cafc_player_id and has_players_cafc_id)
    ):
        join_parts = []
        if has_sr_player_id and has_players_playerid:
            join_parts.append("(p.PLAYERID IS NOT NULL AND sr.PLAYER_ID = p.PLAYERID)")
        if has_sr_cafc_player_id and has_players_cafc_id:
            join_parts.append("(p.CAFC_PLAYER_ID IS NOT NULL AND sr.CAFC_PLAYER_ID = p.CAFC_PLAYER_ID)")
        join_condition = " OR ".join(join_parts)
        avg_performance_expr = f"""
            (
                SELECT AVG(CASE WHEN sr.PERFORMANCE_SCORE > 0 THEN sr.PERFORMANCE_SCORE END)
                FROM {read_table('players')} p
                LEFT JOIN {core_table('scout_reports')} sr ON ({join_condition})
                WHERE NORMALIZE_TEXT_UDF(p.PLAYERNAME) = NORMALIZE_TEXT_UDF(pr.PLAYER_NAME)
            )
        """
    elif has_sr_perf and has_sr_playername:
        avg_performance_expr = f"""
            (
                SELECT AVG(CASE WHEN sr.PERFORMANCE_SCORE > 0 THEN sr.PERFORMANCE_SCORE END)
                FROM {core_table('scout_reports')} sr
                WHERE NORMALIZE_TEXT_UDF(sr.PLAYERNAME) = NORMALIZE_TEXT_UDF(pr.PLAYER_NAME)
            )
        """
    else:
        avg_performance_expr = "NULL"

    has_recommended_position = recommendation_column_exists("player_recommendations", "RECOMMENDED_POSITION")
    has_player_dob = recommendation_column_exists("player_recommendations", "PLAYER_DATE_OF_BIRTH")
    has_agent_status = recommendation_column_exists("player_recommendations", "AGENT_STATUS")
    has_agent_status_updated_at = recommendation_column_exists("player_recommendations", "AGENT_STATUS_UPDATED_AT")
    has_linked_universal_id = recommendation_column_exists("player_recommendations", "LINKED_UNIVERSAL_ID")

    recommended_position_expr = "pr.RECOMMENDED_POSITION" if has_recommended_position else "NULL"
    matched_player_id_expr = "NULL"
    matched_cafc_player_id_expr = "NULL"
    matched_data_source_expr = "NULL"
    matched_player_dob_expr = "NULL"
    if native_summary_join:
        matched_player_id_expr = "npm.MATCH_PLAYER_ID"
        matched_cafc_player_id_expr = "npm.MATCH_CAFC_PLAYER_ID"
        matched_data_source_expr = "npm.MATCH_DATA_SOURCE"
        matched_player_dob_expr = "npm.MATCH_BIRTHDATE"
    elif has_players_playername:
        if has_players_playerid:
            matched_player_id_expr = f"""
                (
                    SELECT MIN(p.PLAYERID)
                    FROM {read_table('players')} p
                    WHERE NORMALIZE_TEXT_UDF(p.PLAYERNAME) = NORMALIZE_TEXT_UDF(pr.PLAYER_NAME)
                )
            """
        if has_players_cafc_id:
            matched_cafc_player_id_expr = f"""
                (
                    SELECT MIN(p.CAFC_PLAYER_ID)
                    FROM {read_table('players')} p
                    WHERE NORMALIZE_TEXT_UDF(p.PLAYERNAME) = NORMALIZE_TEXT_UDF(pr.PLAYER_NAME)
                )
            """
        if has_players_data_source and has_players_cafc_id:
            matched_data_source_expr = f"""
                (
                    SELECT CASE
                        WHEN MIN(p.CAFC_PLAYER_ID) IS NOT NULL THEN 'internal'
                        ELSE MIN(p.DATA_SOURCE)
                    END
                    FROM {read_table('players')} p
                    WHERE NORMALIZE_TEXT_UDF(p.PLAYERNAME) = NORMALIZE_TEXT_UDF(pr.PLAYER_NAME)
                )
            """
        elif has_players_data_source:
            matched_data_source_expr = f"""
                (
                    SELECT MIN(p.DATA_SOURCE)
                    FROM {read_table('players')} p
                    WHERE NORMALIZE_TEXT_UDF(p.PLAYERNAME) = NORMALIZE_TEXT_UDF(pr.PLAYER_NAME)
                )
            """
        if has_players_birthdate:
            matched_player_dob_expr = f"""
                (
                    SELECT MIN(p.BIRTHDATE)
                    FROM {read_table('players')} p
                    WHERE NORMALIZE_TEXT_UDF(p.PLAYERNAME) = NORMALIZE_TEXT_UDF(pr.PLAYER_NAME)
                )
            """

    if has_player_dob and has_players_birthdate and has_players_playername:
        player_dob_expr = f"COALESCE(pr.PLAYER_DATE_OF_BIRTH, {matched_player_dob_expr})"
    elif has_player_dob:
        player_dob_expr = "pr.PLAYER_DATE_OF_BIRTH"
    else:
        player_dob_expr = matched_player_dob_expr
    agent_status_expr = "pr.AGENT_STATUS" if has_agent_status else "'Active'"
    agent_status_updated_at_expr = "pr.AGENT_STATUS_UPDATED_AT" if has_agent_status_updated_at else "NULL"

    # Prefer the stored LINKED_UNIVERSAL_ID (set at submission/edit time) over
    # the fuzzy name match, falling back to the legacy match when the link is
    # NULL (older rows submitted before this column existed).
    if has_linked_universal_id:
        # Note: literal '%' must be doubled to '%%' because the Snowflake
        # connector applies Python %-formatting on the SQL string at
        # cursor.execute time to substitute %s placeholders. A bare '%'
        # would be interpreted as a malformed format spec and 500 the request.
        matched_player_id_expr = (
            "CASE "
            "WHEN pr.LINKED_UNIVERSAL_ID LIKE 'external_%%' "
            "THEN TRY_TO_NUMBER(SUBSTR(pr.LINKED_UNIVERSAL_ID, 10)) "
            "WHEN pr.LINKED_UNIVERSAL_ID LIKE 'internal_%%' THEN NULL "
            f"ELSE {matched_player_id_expr} END"
        )
        matched_cafc_player_id_expr = (
            "CASE "
            "WHEN pr.LINKED_UNIVERSAL_ID LIKE 'internal_%%' "
            "THEN TRY_TO_NUMBER(SUBSTR(pr.LINKED_UNIVERSAL_ID, 10)) "
            "WHEN pr.LINKED_UNIVERSAL_ID LIKE 'external_%%' THEN NULL "
            f"ELSE {matched_cafc_player_id_expr} END"
        )
        matched_data_source_expr = (
            "CASE "
            "WHEN pr.LINKED_UNIVERSAL_ID LIKE 'internal_%%' THEN 'internal' "
            "WHEN pr.LINKED_UNIVERSAL_ID LIKE 'external_%%' THEN 'external' "
            f"ELSE {matched_data_source_expr} END"
        )
    linked_universal_id_expr = "pr.LINKED_UNIVERSAL_ID" if has_linked_universal_id else "NULL"

    # Task 8: no column persists "was this recommendation's player link
    # created via manual entry" long-term, and we're not adding one (per the
    # plan's global constraints). Instead we derive a best-effort signal from
    # data already available: the linked player is 'external'
    # (matched_data_source_expr above) AND that player's own
    # TRANSFERMARKT_LINK exactly equals this recommendation's own
    # pr.TRANSFERMARKT_LINK (selected separately, see SELECT list above) -
    # agent intake (_create_external_player_from_agent_intake) copies the
    # recommendation's typed TM link verbatim onto the newly-created player,
    # so an intake-created player's link matches the recommendation's link by
    # construction. Note this is NOT "the linked player's TM link is blank" -
    # every agent submission requires a non-blank TM link
    # (frontend/src/utils/agentRecommendationForm.ts), so a blank-link check
    # would never fire; comparing against pr.TRANSFERMARKT_LINK is the signal
    # that actually distinguishes intake-created players. The equality
    # comparison itself (including the blank-vs-blank guard) happens in
    # serialize_recommendation_row(), which has both values; this expression
    # just makes sure the raw linked-player TM link is fetched.
    #
    # Fail-closed: when this signal genuinely cannot be computed (the guard
    # columns below don't exist in this environment's schema), we must NOT
    # let serialize_recommendation_row() read that as "blank link" and flag
    # every external-linked recommendation as manually created. So in that
    # case we emit a non-blank sentinel string instead of NULL - it reads to
    # serialize_recommendation_row() as "this player has a link", i.e. never
    # flagged, which is the safe default when we can't actually tell.
    #
    # Deliberately kept as its own independent, flat correlated subquery
    # (mirroring the shape of matched_player_dob_expr / matched_cafc_player_id_expr
    # below) rather than nesting inside matched_player_id_expr's CASE - two
    # correlated subqueries nested inside one another is an unverified shape
    # this codebase doesn't otherwise use, and an unnecessary risk for what
    # only needs to be a sibling lookup keyed the same way.
    has_players_transfermarkt = recommendation_column_exists("players", "TRANSFERMARKT_LINK")
    linked_player_transfermarkt_link_expr = "'__signal_unavailable__'"
    if has_players_playerid and has_players_transfermarkt:
        if has_players_playername:
            linked_player_transfermarkt_link_expr = f"""
                (
                    SELECT MIN(p.TRANSFERMARKT_LINK)
                    FROM {read_table('players')} p
                    WHERE NORMALIZE_TEXT_UDF(p.PLAYERNAME) = NORMALIZE_TEXT_UDF(pr.PLAYER_NAME)
                )
            """
        if has_linked_universal_id:
            # Prefer the stored LINKED_UNIVERSAL_ID over the name-match
            # fallback above, same precedence matched_player_id_expr/
            # matched_cafc_player_id_expr/matched_data_source_expr already
            # use - but as a flat, standalone CASE, not a reuse/nesting of
            # those other expressions.
            linked_player_transfermarkt_link_expr = (
                "CASE "
                "WHEN pr.LINKED_UNIVERSAL_ID LIKE 'external_%%' THEN "
                "(SELECT MIN(p.TRANSFERMARKT_LINK) "
                f"FROM {read_table('players')} p "
                "WHERE p.PLAYERID = TRY_TO_NUMBER(SUBSTR(pr.LINKED_UNIVERSAL_ID, 10))) "
                "WHEN pr.LINKED_UNIVERSAL_ID LIKE 'internal_%%' THEN NULL "
                f"ELSE {linked_player_transfermarkt_link_expr} END"
            )

    return """
        SELECT
            pr.ID,
            pr.AGENT_NAME,
            pr.AGENCY,
            pr.AGENT_EMAIL,
            pr.AGENT_NUMBER,
            pr.DATE,
            pr.PLAYER_NAME,
            pr.TRANSFERMARKT_LINK,
            pr.AGREEMENT_TYPE,
            pr.CONTRACT_EXPIRY,
            pr.CONTRACT_OPTIONS,
            pr.POTENTIAL_DEAL_TYPE,
            pr.TRANSFER_FEE,
            {transfer_fee_amount_expr} AS TRANSFER_FEE_AMOUNT,
            {transfer_fee_currency_expr} AS TRANSFER_FEE_CURRENCY,
            {transfer_fee_min_expr} AS TRANSFER_FEE_MIN,
            {transfer_fee_max_expr} AS TRANSFER_FEE_MAX,
            {current_wages_min_expr} AS CURRENT_WAGES_MIN,
            {current_wages_max_expr} AS CURRENT_WAGES_MAX,
            {current_wages_currency_expr} AS CURRENT_WAGES_CURRENCY,
            {expected_wages_min_expr} AS EXPECTED_WAGES_MIN,
            {expected_wages_max_expr} AS EXPECTED_WAGES_MAX,
            {expected_wages_currency_expr} AS EXPECTED_WAGES_CURRENCY,
            pr.ADDITIONAL_INFO,
            pr.SUBMITTED_BY_USER_ID,
            pr.STATUS,
            pr.STATUS_UPDATED_AT,
            pr.STATUS_UPDATED_BY,
            pr.INTERNAL_NOTES,
            pr.CREATED_AT,
            pr.UPDATED_AT,
            NULL AS SUPPORTING_FILE_KEY,
            NULL AS SUPPORTING_FILE_NAME,
            NULL AS SUPPORTING_FILE_CONTENT_TYPE,
            NULL AS SUPPORTING_FILE_SIZE_BYTES,
            {avg_performance_expr} AS AVG_PERFORMANCE_SCORE,
            u.USERNAME,
            u.FIRSTNAME,
            u.LASTNAME,
            su.USERNAME,
            su.FIRSTNAME,
            su.LASTNAME,
            {recommended_position_expr} AS RECOMMENDED_POSITION,
            {player_dob_expr} AS PLAYER_DATE_OF_BIRTH,
            {agent_status_expr} AS AGENT_STATUS,
            {agent_status_updated_at_expr} AS AGENT_STATUS_UPDATED_AT,
            {matched_player_id_expr} AS LINKED_PLAYER_ID,
            {matched_cafc_player_id_expr} AS LINKED_CAFC_PLAYER_ID,
            {matched_data_source_expr} AS LINKED_PLAYER_DATA_SOURCE,
            {wage_basis_expr} AS WAGE_BASIS,
            {linked_universal_id_expr} AS LINKED_UNIVERSAL_ID,
            {linked_player_transfermarkt_link_expr} AS LINKED_PLAYER_TRANSFERMARKT_LINK,
            {previous_expr} AS PREVIOUS_RECOMMENDATION_ID,
            {changes_expr} AS RESUBMISSION_CHANGES,
            {child_expr} AS RESUBMITTED_AS_ID
        FROM {player_recommendations_table} pr
        LEFT JOIN {users_table} u ON pr.SUBMITTED_BY_USER_ID = u.ID
        LEFT JOIN {users_table} su ON pr.STATUS_UPDATED_BY = su.ID
        {native_summary_join}
    """.format(
        previous_expr="pr.PREVIOUS_RECOMMENDATION_ID"
        if recommendation_column_exists(
            "player_recommendations", "PREVIOUS_RECOMMENDATION_ID"
        )
        else "NULL",
        changes_expr="pr.RESUBMISSION_CHANGES"
        if recommendation_column_exists(
            "player_recommendations", "RESUBMISSION_CHANGES"
        )
        else "NULL",
        child_expr=f"(SELECT MAX(child.ID) FROM {core_table('player_recommendations')} child WHERE child.PREVIOUS_RECOMMENDATION_ID=pr.ID)"
        if recommendation_column_exists(
            "player_recommendations", "PREVIOUS_RECOMMENDATION_ID"
        )
        else "NULL",
        player_recommendations_table=core_table("player_recommendations"),
        users_table=core_table("users"),
        transfer_fee_amount_expr=transfer_fee_amount_expr,
        transfer_fee_currency_expr=transfer_fee_currency_expr,
        transfer_fee_min_expr=transfer_fee_min_expr,
        transfer_fee_max_expr=transfer_fee_max_expr,
        current_wages_min_expr=current_wages_min_expr,
        current_wages_max_expr=current_wages_max_expr,
        current_wages_currency_expr=current_wages_currency_expr,
        expected_wages_min_expr=expected_wages_min_expr,
        expected_wages_max_expr=expected_wages_max_expr,
        expected_wages_currency_expr=expected_wages_currency_expr,
        wage_basis_expr=wage_basis_expr,
        avg_performance_expr=avg_performance_expr,
        recommended_position_expr=recommended_position_expr,
        player_dob_expr=player_dob_expr,
        agent_status_expr=agent_status_expr,
        agent_status_updated_at_expr=agent_status_updated_at_expr,
        matched_player_id_expr=matched_player_id_expr,
        matched_cafc_player_id_expr=matched_cafc_player_id_expr,
        matched_data_source_expr=matched_data_source_expr,
        linked_universal_id_expr=linked_universal_id_expr,
        linked_player_transfermarkt_link_expr=linked_player_transfermarkt_link_expr,
        native_summary_join=native_summary_join,
    )


def recommendation_data_score(row, role):
    """The linked external player's data score, for the roles allowed to see data scores."""
    if role not in [ROLE_ADMIN, ROLE_SENIOR_MANAGER] or row[48] != "external":
        return None
    return data_scores.list_score(row[46])


LIST_STAGE_VIEW_ROLES = [ROLE_ADMIN, ROLE_SENIOR_MANAGER, ROLE_MANAGER]


def attach_recommendation_list_stages(cursor, items, role):
    """Set each linked player's furthest first-team list stage and the lists it holds that stage on.

    Archived counts only when the player has no active stage on any list.
    """
    if role not in LIST_STAGE_VIEW_ROLES:
        return

    def player_key(item):
        if item.linked_player_data_source == "internal" and item.linked_cafc_player_id:
            return ("cafc", int(item.linked_cafc_player_id))
        if item.linked_cafc_player_id and not item.linked_player_id:
            return ("cafc", int(item.linked_cafc_player_id))
        if item.linked_player_id:
            return ("external", int(item.linked_player_id))
        return None

    keys = {item.id: player_key(item) for item in items}
    external_ids = sorted({key[1] for key in keys.values() if key and key[0] == "external"})
    cafc_ids = sorted({key[1] for key in keys.values() if key and key[0] == "cafc"})
    if not external_ids and not cafc_ids:
        return

    conditions, params = [], []
    if external_ids:
        conditions.append(f"pli.PLAYER_ID IN ({', '.join(['%s'] * len(external_ids))})")
        params.extend(external_ids)
    if cafc_ids:
        conditions.append(f"pli.CAFC_PLAYER_ID IN ({', '.join(['%s'] * len(cafc_ids))})")
        params.extend(cafc_ids)

    ensure_player_lists_category_column(cursor)
    cursor.execute(
        f"""SELECT pli.PLAYER_ID, pli.CAFC_PLAYER_ID, pli.STAGE, pl.LIST_NAME
        FROM {core_table('player_list_items')} pli
        JOIN {core_table('player_lists')} pl ON pli.LIST_ID = pl.ID
        WHERE ({' OR '.join(conditions)}) AND pl.LIST_CATEGORY = 'first_team'""",
        params,
    )

    stage_rank = {stage: index for index, stage in enumerate(VALID_RECRUITMENT_STAGES)}
    stage_rank["Archived"] = -1
    memberships: Dict[tuple, List[tuple]] = {}
    for player_id, cafc_player_id, stage, list_name in cursor.fetchall():
        if stage not in stage_rank:
            continue
        if player_id is not None and int(player_id) in external_ids:
            memberships.setdefault(("external", int(player_id)), []).append((stage, list_name))
        if cafc_player_id is not None and int(cafc_player_id) in cafc_ids:
            memberships.setdefault(("cafc", int(cafc_player_id)), []).append((stage, list_name))

    for item in items:
        entries = memberships.get(keys[item.id])
        if not entries:
            continue
        best = max(entries, key=lambda entry: stage_rank[entry[0]])[0]
        item.list_stage = best
        item.list_stage_lists = sorted({name for stage, name in entries if stage == best and name})


def serialize_recommendation_row(row, include_internal: bool = False, status_history=None):
    submitted_by_name = " ".join(part for part in [row[37], row[38]] if part) or row[36]
    status_updated_by_name = " ".join(part for part in [row[40], row[41]] if part) or row[39]
    transfer_fee_amount = format_decimal(row[13])
    transfer_fee_currency = row[14]
    transfer_fee_min = row[15]
    transfer_fee_max = row[16]
    current_wages_min = row[17]
    current_wages_max = row[18]
    current_wages_currency = row[19]
    expected_wages_min = row[20]
    expected_wages_max = row[21]
    expected_wages_currency = row[22]

    transfer_fee_value = format_numeric_range_for_response(transfer_fee_min, transfer_fee_max)
    current_wages_value = format_numeric_range_for_response(current_wages_min, current_wages_max)
    expected_wages_value = format_numeric_range_for_response(expected_wages_min, expected_wages_max)
    current_wages_currency_value = (current_wages_currency or "GBP") if current_wages_value is not None else None
    expected_wages_currency_value = (expected_wages_currency or "GBP") if expected_wages_value is not None else None
    wage_basis = row[49] if len(row) > 49 else None
    linked_universal_id = row[50] if len(row) > 50 else None
    # "__signal_unavailable__" mirrors the sentinel build_recommendation_select
    # emits when the derivation signal genuinely can't be computed (guard
    # columns missing from the schema). Used here too for a row shorter than
    # expected (e.g. an older/hand-built row shape), so both cases fail
    # CLOSED the same way: treated as "has a link" -> never flagged, rather
    # than misread as "blank link" -> flagged for every external player.
    SIGNAL_UNAVAILABLE = "__signal_unavailable__"
    linked_player_transfermarkt_link = row[51] if len(row) > 51 else SIGNAL_UNAVAILABLE
    # pr.TRANSFERMARKT_LINK - the recommendation's own typed-in TM link
    # (SELECT position 7, see build_recommendation_select). Agent intake
    # (_create_external_player_from_agent_intake) copies this value verbatim
    # onto the newly-created external player, so for an intake-created player
    # the linked player's own TRANSFERMARKT_LINK equals this value by
    # construction.
    recommendation_transfermarkt_link = row[7] if len(row) > 7 else None
    linked_tm_normalized = (linked_player_transfermarkt_link or "").strip()
    recommendation_tm_normalized = (recommendation_transfermarkt_link or "").strip()
    # Task 8 derived signal: flag a recommendation as "manually added player"
    # when it's linked to an *external* player (row[48]) that actually has a
    # LINKED_PLAYER_ID (row[46] - i.e. this row really is linked to something,
    # not just an unmatched name) and that linked player's own
    # TRANSFERMARKT_LINK exactly equals this recommendation's own
    # TRANSFERMARKT_LINK (not merely "we couldn't tell"). Every agent
    # submission requires a non-blank TM link
    # (frontend/src/utils/agentRecommendationForm.ts), so "blank link = manual"
    # would never fire in production - this equality check is the signal that
    # actually distinguishes intake-created players. Blank-on-both-sides is
    # deliberately NOT treated as a match (normalize_text/transfermarkt_match
    # convention in duplicate_detection.py's score_player_match). Best-effort
    # only: no schema change, so a normally-synced provider player whose TM
    # link happens to equal what the agent typed would also trip this -
    # reviewers get a nudge to double check, not a guarantee. When the signal
    # is unavailable, we default to False (fail closed) rather than flagging
    # every external-linked recommendation.
    player_manual_entry = bool(
        row[48] == "external"
        and row[46] is not None
        and linked_player_transfermarkt_link != SIGNAL_UNAVAILABLE
        and linked_tm_normalized != ""
        and linked_tm_normalized == recommendation_tm_normalized
    )
    legacy_transfer_fee = str(row[12]) if row[12] is not None else None
    display_transfer_fee_value = transfer_fee_value or legacy_transfer_fee
    display_transfer_fee = (
        f"{transfer_fee_currency or 'GBP'} {'-'.join(f'{int(part):,}' for part in display_transfer_fee_value.split('-'))}"
        if display_transfer_fee_value and re.fullmatch(r"\d+(?:-\d+)?", display_transfer_fee_value)
        else display_transfer_fee_value
    )

    base_data = {
        "id": row[0],
        "player_name": row[6],
        "player_date_of_birth": serialize_datetime(row[43]),
        "linked_player_id": row[46],
        "linked_cafc_player_id": row[47],
        "linked_player_data_source": row[48],
        "recommended_position": row[42],
        "transfermarkt_link": row[7],
        "agreement_type": row[8],
        "confirmed_contract_expiry": serialize_datetime(row[9]),
        "contract_options": row[10],
        "potential_deal_type": row[11],
        "transfer_fee": display_transfer_fee,
        "transfer_fee_amount": transfer_fee_amount,
        "transfer_fee_currency": transfer_fee_currency,
        "transfer_fee_min": format_decimal(transfer_fee_min),
        "transfer_fee_max": format_decimal(transfer_fee_max),
        "current_wages_per_week": current_wages_value,
        "current_wages_per_week_min": format_decimal(current_wages_min),
        "current_wages_per_week_max": format_decimal(current_wages_max),
        "current_wages_currency": current_wages_currency_value,
        "wage_basis": wage_basis,
        "current_wages_basis": wage_basis,
        "expected_wages_per_week": expected_wages_value,
        "expected_wages_per_week_min": format_decimal(expected_wages_min),
        "expected_wages_per_week_max": format_decimal(expected_wages_max),
        "expected_wages_currency": expected_wages_currency_value,
        "expected_wages_basis": wage_basis,
        "additional_information": row[23],
        "supporting_file_name": row[32],
        "created_at": serialize_datetime(row[29]),
        "updated_at": serialize_datetime(row[30]),
        "submission_date": serialize_datetime(row[5]),
        "status": row[25],
        "status_updated_at": serialize_datetime(row[26]),
        "agent_name": row[1],
        "agency": row[2],
        "agent_email": row[3],
        "agent_number": row[4],
        "agent_status": row[44] or "Active",
        "agent_status_updated_at": serialize_datetime(row[45]),
        "shared_notes": row[28],
        "linked_universal_id": linked_universal_id,
        "player_manual_entry": player_manual_entry,
        "previous_recommendation_id": row[52] if len(row) > 52 else None,
        "resubmission_changes": row[53] if len(row) > 53 else None,
        "resubmitted_as_id": row[54] if len(row) > 54 else None,
    }

    if not include_internal:
        return RecommendationResponse(**base_data)

    return InternalRecommendationResponse(
        **base_data,
        avg_performance_score=format_decimal(row[35]),
        submitted_by_user_id=row[24],
        submitted_by_username=submitted_by_name,
        status_updated_by=row[27],
        status_updated_by_name=status_updated_by_name,
        supporting_file_content_type=row[33],
        supporting_file_size_bytes=row[34],
        status_history=status_history or [],
    )


def serialize_recommendation_for_viewer(row, role, status_history=None):
    """An internal recommendation as this role may read it: Intel Reviewers never get the scout average."""
    item = serialize_recommendation_row(row, include_internal=True, status_history=status_history)
    if role == ROLE_INTEL_REVIEWER:
        item.avg_performance_score = None
    return item


def fetch_recommendation_detail(cursor, recommendation_id: int):
    cursor.execute(
        build_recommendation_select() + " WHERE pr.ID = %s",
        (recommendation_id,),
    )
    return cursor.fetchone()


# --- Authentication Endpoints ---
# Note: Public registration removed - only admins can create users


@app.post("/token", response_model=Token)
async def login_for_access_token(form_data: OAuth2PasswordRequestForm = Depends()):
    print(f"DEBUG: Login attempt for username: {form_data.username}")
    try:
        user = await get_user(form_data.username)
    except HTTPException as e:
        if e.status_code == 500:
            # Snowflake connection failure - surface as 503 with actionable message
            print(f"ERROR: Database unavailable during login for {form_data.username}: {e.detail}")
            raise HTTPException(
                status_code=status.HTTP_503_SERVICE_UNAVAILABLE,
                detail="Authentication service temporarily unavailable. Database connection failed.",
            )
        raise
    if not user or not verify_password(form_data.password, user.hashed_password):
        raise HTTPException(
            status_code=status.HTTP_401_UNAUTHORIZED,
            detail="Incorrect username or password",
            headers={"WWW-Authenticate": "Bearer"},
        )
    access_token_expires = timedelta(minutes=ACCESS_TOKEN_EXPIRE_MINUTES)
    access_token = create_access_token(
        data={"sub": user.username, "role": user.role, "user_id": user.id},
        expires_delta=access_token_expires,
    )
    return {"access_token": access_token, "token_type": "bearer"}


# Agents are denied everything by default: only these paths accept an agent login,
# so a new endpoint can never expose internal data to them by accident.
AGENT_ALLOWED_PATHS = {"/users/me", "/auth/refresh"}
AGENT_ALLOWED_PREFIX = "/agents/"


def agent_may_access(path: str) -> bool:
    return path in AGENT_ALLOWED_PATHS or path.startswith(AGENT_ALLOWED_PREFIX)


async def get_current_user(request: Request, token: str = Depends(oauth2_scheme)):
    credentials_exception = HTTPException(
        status_code=status.HTTP_401_UNAUTHORIZED,
        detail="Could not validate credentials",
        headers={"WWW-Authenticate": "Bearer"},
    )
    try:
        payload = jwt.decode(token, SECRET_KEY, algorithms=[ALGORITHM])
        username: str = payload.get("sub")
        user_id: int = payload.get("user_id")
        user_role: str = payload.get("role")
        if username is None or user_id is None or user_role is None:
            raise credentials_exception
        token_data = TokenData(username=username)
    except JWTError:
        raise credentials_exception
    user = await get_user(username)
    if user is None:
        raise credentials_exception
    if user.role == ROLE_AGENT and not agent_may_access(request.scope["path"]):
        raise HTTPException(status_code=403, detail="Not available to agent accounts")
    return User(
        id=user.id,
        username=user.username,
        role=user.role,
        email=user.email,
        firstname=user.firstname,
        lastname=user.lastname,
    )


@app.post("/auth/refresh", response_model=Token)
async def refresh_access_token(current_user: User = Depends(get_current_user)):
    """Refresh access token for authenticated users"""
    access_token_expires = timedelta(minutes=ACCESS_TOKEN_EXPIRE_MINUTES)
    access_token = create_access_token(
        data={
            "sub": current_user.username,
            "role": current_user.role,
            "user_id": current_user.id,
        },
        expires_delta=access_token_expires,
    )
    return {"access_token": access_token, "token_type": "bearer"}


@app.get("/users/me", response_model=User)
async def read_users_me(current_user: User = Depends(get_current_user)):
    return current_user


def require_internal_user(current_user: User = Depends(get_current_user)) -> User:
    if current_user.role not in INTERNAL_ROLES:
        raise HTTPException(status_code=403, detail="Internal access required")
    return current_user


def require_scout_report_reader(current_user: User = Depends(get_current_user)) -> User:
    """For routes that return scout report content: Intel Reviewers may not read it."""
    if current_user.role == ROLE_INTEL_REVIEWER:
        raise HTTPException(status_code=403, detail="Scout reports are not available to Intel Reviewers")
    return current_user


def require_recs_viewer(current_user: User = Depends(get_current_user)) -> User:
    """Read access to recommendations: internal roles + the view-only intel_reviewer."""
    if current_user.role not in RECS_VIEW_ROLES:
        raise HTTPException(status_code=403, detail="Recommendation view access required")
    return current_user


def require_agent_contacts_viewer(current_user: User = Depends(get_current_user)) -> User:
    """Agent contact details: the same people who can open External Recommendations."""
    if current_user.role not in INTEL_VIEW_ROLES:
        raise HTTPException(status_code=403, detail="Agent contacts access required")
    return current_user


AGENT_CONTACT_DATA_SCORE_ROLES = [ROLE_ADMIN, ROLE_SENIOR_MANAGER]


def agent_contact_player_key(universal_id, cafc_player_id, player_id, player_name, data_source) -> str:
    """One key per recommended player, so an agent's averages count each player once.

    Linked and name-matched recommendations of the same player resolve to the same id, so key on the
    resolved id first (as attach_recommendation_list_stages does) and only then on the stored link.
    """
    if data_source == "internal" and cafc_player_id is not None:
        return f"cafc:{cafc_player_id}"
    if player_id is not None:
        return f"ext:{player_id}"
    if cafc_player_id is not None:
        return f"cafc:{cafc_player_id}"
    link = str(universal_id or "")
    if link.startswith("external_"):
        return "ext:" + link[len("external_"):]
    if link.startswith("internal_"):
        return "cafc:" + link[len("internal_"):]
    if link:
        return link
    return "name:" + " ".join(str(player_name or "").lower().split())


def agent_contact_data_value(player_id) -> Optional[float]:
    score = data_scores.list_score(player_id)
    return score["value"] if score else None


def require_agent_user(current_user: User = Depends(get_current_user)) -> User:
    if current_user.role != ROLE_AGENT:
        raise HTTPException(status_code=403, detail="Agent access required")
    return current_user


# --- Scout app (weekly-published HTML from the data-scoring scout-refresh job) ---
# The job writes published/<run_id>/cafc_scout.html to the Railway bucket and
# updates published/latest.json last. Staff get a short-lived presigned link.
SCOUT_APP_LATEST_KEY = "published/latest.json"
SCOUT_APP_LINK_EXPIRES_SECONDS = 600
SCOUT_APP_BUCKET_ENV = ("BUCKET", "ENDPOINT", "REGION", "ACCESS_KEY_ID", "SECRET_ACCESS_KEY")
SCOUT_APP_ROLES = [ROLE_ADMIN, ROLE_SENIOR_MANAGER]


def require_scout_app_user(current_user: User = Depends(require_internal_user)) -> User:
    if current_user.role not in SCOUT_APP_ROLES:
        raise HTTPException(status_code=403, detail="Player I.D access required")
    return current_user


def scout_app_bucket_client():
    return boto3.client(
        "s3",
        endpoint_url=os.getenv("ENDPOINT"),
        region_name=os.getenv("REGION"),
        aws_access_key_id=os.getenv("ACCESS_KEY_ID"),
        aws_secret_access_key=os.getenv("SECRET_ACCESS_KEY"),
        config=BotoConfig(s3={"addressing_style": "auto"}),
    )


@app.get("/scout-app/link")
def get_scout_app_link(current_user: User = Depends(require_scout_app_user)):
    """Presigned link to the latest published scout app. Never log the URL or keys."""
    if not all(os.getenv(name) for name in SCOUT_APP_BUCKET_ENV):
        raise HTTPException(status_code=503, detail="Player I.D storage is not configured.")
    bucket = os.getenv("BUCKET")
    client = scout_app_bucket_client()
    try:
        latest = json.loads(client.get_object(Bucket=bucket, Key=SCOUT_APP_LATEST_KEY)["Body"].read())
    except ClientError as e:
        code = e.response.get("Error", {}).get("Code")
        if code in ("NoSuchKey", "404"):
            raise HTTPException(
                status_code=503,
                detail="Player I.D has not been published yet. It refreshes weekly on Sundays.",
            )
        logging.error("Scout app: reading latest.json failed (%s)", code)
        raise HTTPException(status_code=502, detail="Could not reach Player I.D storage.")
    except (BotoCoreError, ValueError) as e:
        logging.error("Scout app: reading latest.json failed (%s)", type(e).__name__)
        raise HTTPException(status_code=502, detail="Could not reach Player I.D storage.")

    run_id = latest.get("run_id") if isinstance(latest, dict) else None
    if not run_id:
        raise HTTPException(status_code=503, detail="Player I.D has not been published yet.")
    url = client.generate_presigned_url(
        "get_object",
        Params={"Bucket": bucket, "Key": f"published/{run_id}/cafc_scout.html"},
        ExpiresIn=SCOUT_APP_LINK_EXPIRES_SECONDS,
    )
    return {"url": url, "built_at": latest.get("built_at")}


@app.post("/agents/register", response_model=AgentProfileResponse)
async def register_agent(payload: AgentRegisterRequest):
    validate_recommendation_schema_ready()

    normalized_email = payload.email.strip().lower()
    normalized_agent_number = validate_agent_number(payload.agent_number)
    normalized_agent_name = payload.agent_name.strip()
    if not normalized_agent_name:
        raise HTTPException(status_code=400, detail="Agent name is required")

    first_name = payload.firstname.strip() if payload.firstname and payload.firstname.strip() else None
    last_name = payload.lastname.strip() if payload.lastname and payload.lastname.strip() else None
    if not first_name:
        name_parts = normalized_agent_name.split()
        first_name = name_parts[0] if name_parts else "Agent"
        last_name = " ".join(name_parts[1:]) if len(name_parts) > 1 else "Account"
    elif not last_name:
        last_name = "Account"

    if await get_user(normalized_email):
        raise HTTPException(status_code=400, detail="An account with this email already exists")

    existing_email = await get_user_by_email(normalized_email)
    if existing_email:
        raise HTTPException(status_code=400, detail="An account with this email already exists")

    conn = None
    try:
        conn = get_snowflake_connection()
        cursor = conn.cursor()
        hashed_password = get_password_hash(payload.password)

        cursor.execute(
            f"""
            INSERT INTO {core_table('users')} (USERNAME, EMAIL, HASHED_PASSWORD, ROLE, FIRSTNAME, LASTNAME)
            VALUES (%s, %s, %s, %s, %s, %s)
        """,
            (
                normalized_email,
                normalized_email,
                hashed_password,
                ROLE_AGENT,
                first_name,
                last_name,
            ),
        )

        cursor.execute(
            f"SELECT ID FROM {core_table('users')} WHERE USERNAME = %s ORDER BY ID DESC LIMIT 1",
            (normalized_email,),
        )
        user_id = cursor.fetchone()[0]

        cursor.execute(
            f"""
            MERGE INTO {core_table('agent_profiles')} target
            USING (
                SELECT %s AS USER_ID, %s AS AGENT_NAME, %s AS AGENCY, %s AS AGENT_EMAIL, %s AS AGENT_NUMBER
            ) source
            ON target.USER_ID = source.USER_ID
            WHEN MATCHED THEN UPDATE SET
                AGENT_NAME = source.AGENT_NAME,
                AGENCY = source.AGENCY,
                AGENT_EMAIL = source.AGENT_EMAIL,
                AGENT_NUMBER = source.AGENT_NUMBER,
                UPDATED_AT = CURRENT_TIMESTAMP
            WHEN NOT MATCHED THEN INSERT (USER_ID, AGENT_NAME, AGENCY, AGENT_EMAIL, AGENT_NUMBER)
            VALUES (source.USER_ID, source.AGENT_NAME, source.AGENCY, source.AGENT_EMAIL, source.AGENT_NUMBER)
        """,
            (
                user_id,
                normalized_agent_name,
                payload.agency.strip() if payload.agency else None,
                normalized_email,
                normalized_agent_number,
            ),
        )

        conn.commit()
        load_user_cache()

        user = await get_user_by_id(user_id)
        profile = get_agent_profile_row(cursor, user_id)
        return serialize_agent_profile(
            User(
                id=user.id,
                username=user.username,
                role=user.role,
                email=user.email,
                firstname=user.firstname,
                lastname=user.lastname,
            ),
            profile,
        )
    except HTTPException:
        raise
    except Exception as e:
        if conn:
            conn.rollback()
        logging.exception(f"Agent registration failed: {e}")
        raise HTTPException(status_code=500, detail="Failed to register agent")
    finally:
        if conn:
            conn.close()


@app.post("/agents/reset-password")
async def reset_agent_password(request: AgentPasswordResetConfirm):
    """Set a new password using a single-use reset token from an admin link.

    The token itself is the authorisation: an admin generated it and delivered it
    to the account holder out-of-band. There is no self-service email flow, so
    knowing an account's email address alone cannot reset its password.
    """
    if len(request.new_password) < 8:
        raise HTTPException(
            status_code=400, detail="Password must be at least 8 characters long"
        )

    token_hash = hash_reset_token(request.token.strip())
    conn = None
    try:
        conn = get_snowflake_connection()
        cursor = conn.cursor()

        cursor.execute(
            f"""
            SELECT ID, USER_ID, EXPIRES_AT, USED_AT, IS_ACTIVE
            FROM {core_table('password_reset_tokens')}
            WHERE TOKEN_HASH = %s
            """,
            (token_hash,),
        )
        token_row = cursor.fetchone()
        if not token_row:
            raise HTTPException(
                status_code=400, detail="This reset link is invalid or has expired"
            )

        token_id, token_user_id, expires_at, used_at, is_active = token_row
        if used_at is not None or not is_active:
            raise HTTPException(
                status_code=400, detail="This reset link has already been used"
            )
        if expires_at is not None and datetime.now() > expires_at:
            raise HTTPException(
                status_code=400, detail="This reset link is invalid or has expired"
            )

        new_hashed_password = get_password_hash(request.new_password)
        cursor.execute(
            f"UPDATE {core_table('users')} SET HASHED_PASSWORD = %s WHERE ID = %s",
            (new_hashed_password, token_user_id),
        )
        cursor.execute(
            f"UPDATE {core_table('password_reset_tokens')} SET USED_AT = CURRENT_TIMESTAMP, IS_ACTIVE = FALSE WHERE ID = %s",
            (token_id,),
        )
        conn.commit()
        return {"message": "Password reset successfully"}
    except HTTPException:
        raise
    except Exception as e:
        if conn:
            conn.rollback()
        logging.exception(e)
        raise HTTPException(status_code=500, detail=f"Error resetting password: {e}")
    finally:
        if conn:
            conn.close()


@app.get("/agents/me", response_model=AgentProfileResponse)
@offload_read
def get_agent_me(current_user: User = Depends(require_agent_user)):
    validate_recommendation_schema_ready()
    conn = None
    try:
        conn = get_snowflake_connection()
        cursor = conn.cursor()
        profile = get_agent_profile_row(cursor, current_user.id)
        return serialize_agent_profile(current_user, profile)
    finally:
        if conn:
            conn.close()


@app.get("/agents/player-search", response_model=AgentPlayerSearchResponse)
@offload_read
def search_agent_players(
    query: str,
    limit: int = 10,
    current_user: User = Depends(require_agent_user),
):
    validate_recommendation_schema_ready()
    normalized_query = query.strip()
    if len(normalized_query) < 2:
        return AgentPlayerSearchResponse(results=[], suggestions=[])

    conn = None
    try:
        conn = get_snowflake_connection()
        cursor = conn.cursor()
        safe_limit = min(max(limit, 1), 20)
        normalized_search = search_text(normalized_query)
        search_pattern = f"%{normalized_search}%"
        player_columns = get_table_columns("players")
        player_name_column = "PLAYERNAME" if "PLAYERNAME" in player_columns else None
        if not player_name_column:
            raise HTTPException(status_code=500, detail="Player search unavailable: missing players name column")
        player_birthdate_column = (
            "BIRTHDATE"
            if "BIRTHDATE" in player_columns
            else ("DATE_OF_BIRTH" if "DATE_OF_BIRTH" in player_columns else None)
        )
        player_cafc_id_column = "CAFC_PLAYER_ID" if "CAFC_PLAYER_ID" in player_columns else None
        player_external_id_column = "PLAYERID" if "PLAYERID" in player_columns else None

        select_birthdate_expr = (
            f"p.{player_birthdate_column}" if player_birthdate_column else "NULL"
        )
        search_name_expr = f"TRANSLATE(NORMALIZE_TEXT_UDF(p.{player_name_column}), 'łđøħı', 'ldohi')"

        select_cafc_id_expr = (
            f"MIN(p.{player_cafc_id_column})" if player_cafc_id_column else "NULL"
        )
        select_external_id_expr = (
            f"MIN(p.{player_external_id_column})" if player_external_id_column else "NULL"
        )
        select_data_source_expr = (
            "MIN(COALESCE(p.DATA_SOURCE, 'external'))"
            if "DATA_SOURCE" in player_columns
            else "'external'"
        )
        select_squadname_expr = (
            "MIN(p.SQUADNAME)" if "SQUADNAME" in player_columns else "NULL"
        )
        select_position_expr = (
            "MIN(p.POSITION)" if "POSITION" in player_columns else "NULL"
        )

        # Agent search uses player identity only; internal scouting scores must
        # never be queried or included in the agent-facing response.
        cursor.execute(
            f"""
            SELECT
                p.{player_name_column},
                {select_birthdate_expr},
                NULL AS RESERVED,
                {select_cafc_id_expr} AS CAFC_PLAYER_ID,
                {select_external_id_expr} AS PLAYERID,
                {select_data_source_expr} AS DATA_SOURCE,
                {select_squadname_expr} AS SQUADNAME,
                {select_position_expr} AS POSITION
            FROM {read_table('players')} p
            WHERE {search_name_expr} ILIKE %s
            GROUP BY p.{player_name_column}, {select_birthdate_expr}
            ORDER BY
                CASE
                    WHEN {search_name_expr} = %s THEN 1
                    WHEN {search_name_expr} ILIKE %s THEN 2
                    ELSE 3
                END,
                p.{player_name_column},
                {select_birthdate_expr}
            LIMIT %s
            """,
            (search_pattern, normalized_search, normalized_search + "%", safe_limit),
        )

        def build_result(row: List[Any], similarity: Optional[int] = None) -> Optional[AgentPlayerSearchResult]:
            row_name = row[0]
            if not row_name:
                return None
            dob_iso = serialize_datetime(row[1])
            if dob_iso and "T" in dob_iso:
                dob_iso = dob_iso.split("T")[0]
            dob_label = (
                datetime.strptime(dob_iso, "%Y-%m-%d").strftime("%d/%m/%Y")
                if dob_iso
                else "Unknown DOB"
            )
            cafc_id = row[3] if len(row) > 3 else None
            external_id = row[4] if len(row) > 4 else None
            data_source = row[5] if len(row) > 5 else None
            squad_name = row[6] if len(row) > 6 else None
            position = row[7] if len(row) > 7 else None
            return AgentPlayerSearchResult(
                label=f"{row_name} - {dob_label}",
                name=row_name,
                date_of_birth=dob_iso,
                universal_id=derive_universal_id(cafc_id, external_id, data_source),
                similarity=similarity,
                squad_name=squad_name,
                position=position,
            )

        items: List[AgentPlayerSearchResult] = []
        seen = set()
        for row in cursor.fetchall():
            result = build_result(row)
            if result is None:
                continue
            unique_key = (result.name.strip().lower(), result.date_of_birth or "")
            if unique_key in seen:
                continue
            seen.add(unique_key)
            items.append(result)

        suggestions: List[AgentPlayerSearchResult] = []
        # Only run the heavier JAROWINKLER_SIMILARITY query when the primary
        # ILIKE search returned little, otherwise we'd burn a full-table
        # similarity scan on every keystroke.
        if len(items) < 3 and len(normalized_search) >= 3:
            try:
                # Token-level Jaro-Winkler: compare the query against the full
                # name AND the first/last whitespace-separated token. This
                # catches surname-only typos like "Modrik" → "Luka Modric"
                # which a full-string JW would score too low on, because the
                # strings differ wildly in length and prefix.
                first_token_expr = f"SPLIT_PART({search_name_expr}, ' ', 1)"
                last_token_expr = f"REGEXP_SUBSTR({search_name_expr}, '\\\\S+$')"
                similarity_expr = (
                    "GREATEST("
                    f"MAX(JAROWINKLER_SIMILARITY({search_name_expr}, %s)), "
                    f"MAX(JAROWINKLER_SIMILARITY({first_token_expr}, %s)), "
                    f"MAX(JAROWINKLER_SIMILARITY({last_token_expr}, %s))"
                    ")"
                )
                cursor.execute(
                    f"""
                    SELECT
                        p.{player_name_column},
                        {select_birthdate_expr},
                        NULL AS RESERVED,
                        {select_cafc_id_expr} AS CAFC_PLAYER_ID,
                        {select_external_id_expr} AS PLAYERID,
                        {select_data_source_expr} AS DATA_SOURCE,
                        {select_squadname_expr} AS SQUADNAME,
                        {select_position_expr} AS POSITION,
                        {similarity_expr} AS SIMILARITY
                    FROM {read_table('players')} p
                    WHERE (
                            JAROWINKLER_SIMILARITY({search_name_expr}, %s) >= 80
                         OR JAROWINKLER_SIMILARITY({first_token_expr}, %s) >= 80
                         OR JAROWINKLER_SIMILARITY({last_token_expr}, %s) >= 80
                        )
                      AND {search_name_expr} NOT ILIKE %s
                    GROUP BY p.{player_name_column}, {select_birthdate_expr}
                    ORDER BY SIMILARITY DESC, p.{player_name_column}
                    LIMIT 5
                """,
                    (
                        # SELECT GREATEST(...)
                        normalized_search, normalized_search, normalized_search,
                        # WHERE three OR'd similarity checks
                        normalized_search, normalized_search, normalized_search,
                        # NOT ILIKE
                        search_pattern,
                    ),
                )
                for row in cursor.fetchall():
                    similarity_score = int(row[8]) if len(row) > 8 and row[8] is not None else None
                    suggestion = build_result(row, similarity=similarity_score)
                    if suggestion is None:
                        continue
                    unique_key = (suggestion.name.strip().lower(), suggestion.date_of_birth or "")
                    if unique_key in seen:
                        continue
                    seen.add(unique_key)
                    suggestions.append(suggestion)
            except Exception as fuzzy_error:
                # JAROWINKLER_SIMILARITY is built into Snowflake but if the
                # environment somehow lacks it we still want the primary results
                # to come back — just skip suggestions in that case.
                logging.warning(f"JAROWINKLER suggestion fallback failed: {fuzzy_error}")

        return AgentPlayerSearchResponse(results=items, suggestions=suggestions)
    except Exception as e:
        logging.exception(f"Agent player search failed: {e}")
        raise HTTPException(status_code=500, detail="Failed to search players")
    finally:
        if conn:
            conn.close()


@app.get("/agents/recommendations", response_model=List[RecommendationResponse])
@offload_read
def list_agent_recommendations(current_user: User = Depends(require_agent_user)):
    validate_recommendation_schema_ready()
    conn = None
    try:
        conn = get_snowflake_connection()
        cursor = conn.cursor()
        cursor.execute(
            build_recommendation_select()
            + """
            WHERE pr.SUBMITTED_BY_USER_ID = %s
            ORDER BY pr.CREATED_AT DESC
        """,
            (current_user.id,),
        )
        return [serialize_recommendation_row(row) for row in cursor.fetchall()]
    except Exception as e:
        logging.exception(f"Failed to fetch agent recommendations: {e}")
        raise HTTPException(status_code=500, detail="Failed to load recommendations")
    finally:
        if conn:
            conn.close()


@app.post("/agents/recommendations", response_model=RecommendationResponse)
async def create_agent_recommendation(
    agent_name: str = Form(...),
    agency: Optional[str] = Form(None),
    agent_email: str = Form(...),
    agent_number: Optional[str] = Form(None),
    submission_date: Optional[str] = Form(None),
    player_name: str = Form(...),
    player_date_of_birth: Optional[str] = Form(None),
    recommended_position: Optional[str] = Form(None),
    transfermarkt_link: Optional[str] = Form(None),
    player_manual_squad: Optional[str] = Form(None),
    agreement_type: Optional[str] = Form(None),
    confirmed_contract_expiry: Optional[str] = Form(None),
    contract_options: Optional[str] = Form(None),
    potential_deal_type: Optional[str] = Form(None),
    transfer_fee: Optional[str] = Form(None),
    transfer_fee_currency: Optional[str] = Form(None),
    current_wages_per_week: Optional[str] = Form(None),
    current_wages_currency: Optional[str] = Form(None),
    wage_basis: Optional[str] = Form(None),
    current_wages_basis: Optional[str] = Form(None),
    expected_wages_per_week: Optional[str] = Form(None),
    expected_wages_currency: Optional[str] = Form(None),
    expected_wages_basis: Optional[str] = Form(None),
    additional_information: Optional[str] = Form(None),
    linked_universal_id: Optional[str] = Form(None),
    player_manual_entry: Optional[bool] = Form(False),
    confirm_new_player: Optional[bool] = Form(False),
    supporting_file: Optional[UploadFile] = File(None),
    previous_recommendation_id: Optional[int] = Form(None),
    resubmission_changes: Optional[str] = Form(None),
    current_user: User = Depends(require_agent_user),
):
    validate_recommendation_schema_ready()
    if supporting_file:
        raise HTTPException(status_code=400, detail="Supporting file uploads are disabled for testing")

    # Direct Python callers also use this function; unwrap FastAPI defaults.
    previous_recommendation_id = (
        previous_recommendation_id
        if isinstance(previous_recommendation_id, int)
        else None
    )
    resubmission_changes = (
        resubmission_changes if isinstance(resubmission_changes, str) else None
    )
    conn = None
    try:
        conn = get_snowflake_connection()
        cursor = conn.cursor()
        original = None
        if previous_recommendation_id is not None:
            if not all(
                recommendation_column_exists("player_recommendations", col)
                for col in ("PREVIOUS_RECOMMENDATION_ID", "RESUBMISSION_CHANGES")
            ):
                raise HTTPException(503, "Resubmission migration is required")
            acquire_mutex(cursor, core_table)
            original = fetch_recommendation_detail(cursor, previous_recommendation_id)
            if not original or original[24] != current_user.id:
                raise HTTPException(404, "Recommendation not found")
            if original[25] not in {"Not Currently under Consideration", "Archived Submission"}:
                raise HTTPException(409, "Only NCUC or archived submissions can be resubmitted")
            if (
                not resubmission_changes
                or not resubmission_changes.strip()
                or len(resubmission_changes) > 10000
            ):
                raise HTTPException(
                    400, "Explain what's changed (maximum 10,000 characters)"
                )
            cursor.execute(
                f'SELECT ID FROM {core_table("player_recommendations")} WHERE PREVIOUS_RECOMMENDATION_ID=%s',
                (previous_recommendation_id,),
            )
            if cursor.fetchone():
                raise HTTPException(
                    409,
                    "This submission already has a newer version; open the latest submission",
                )
            original_dob = serialize_datetime(original[43])
            if (
                player_name.strip() != (original[6] or "").strip()
                or (player_date_of_birth or "")[:10] != (original_dob or "")[:10]
            ):
                raise HTTPException(
                    400, "Player identity cannot change during resubmission"
                )
            linked_universal_id = original[50] if len(original) > 50 else None
            if not linked_universal_id:
                raise HTTPException(
                    409,
                    "The original player must be linked by staff before resubmission",
                )
            if not find_player_by_universal_or_legacy_id(linked_universal_id, cursor)[
                0
            ]:
                raise HTTPException(409, "The original player link needs staff review")
        recommendation_payload = prepare_agent_recommendation_payload(
            cursor=cursor,
            current_user=current_user,
            agent_name=agent_name,
            agency=agency,
            agent_email=agent_email,
            agent_number=agent_number,
            submission_date=submission_date,
            player_name=player_name,
            player_date_of_birth=player_date_of_birth,
            recommended_position=recommended_position,
            transfermarkt_link=transfermarkt_link,
            player_manual_squad=player_manual_squad,
            agreement_type=agreement_type,
            confirmed_contract_expiry=confirmed_contract_expiry,
            contract_options=contract_options,
            potential_deal_type=potential_deal_type,
            transfer_fee=transfer_fee,
            transfer_fee_currency=transfer_fee_currency,
            current_wages_per_week=current_wages_per_week,
            current_wages_currency=current_wages_currency,
            wage_basis=wage_basis,
            current_wages_basis=current_wages_basis,
            expected_wages_per_week=expected_wages_per_week,
            expected_wages_currency=expected_wages_currency,
            expected_wages_basis=expected_wages_basis,
            additional_information=additional_information,
        )

        resolved_universal_id = (
            linked_universal_id
            if original
            else resolve_agent_intake_player_link(
                cursor,
                linked_universal_id=linked_universal_id,
                player_manual_entry=bool(player_manual_entry),
            )
        )

        recommendation_columns = get_table_columns("player_recommendations")
        insert_columns = [
            "AGENT_NAME",
            "AGENCY",
            "AGENT_EMAIL",
            "AGENT_NUMBER",
            "DATE",
            "PLAYER_NAME",
            "TRANSFERMARKT_LINK",
            "AGREEMENT_TYPE",
            "CONTRACT_EXPIRY",
            "CONTRACT_OPTIONS",
            "POTENTIAL_DEAL_TYPE",
            "TRANSFER_FEE",
            "CURRENT_WAGES",
            "EXPECTED_WAGES",
            "ADDITIONAL_INFO",
            "SUBMITTED_BY_USER_ID",
            "STATUS",
            "STATUS_UPDATED_AT",
            "STATUS_UPDATED_BY",
            "INTERNAL_NOTES",
            "CREATED_AT",
            "UPDATED_AT",
        ]
        insert_values = [
            recommendation_payload["AGENT_NAME"],
            recommendation_payload["AGENCY"],
            recommendation_payload["AGENT_EMAIL"],
            recommendation_payload["AGENT_NUMBER"],
            recommendation_payload["DATE"],
            recommendation_payload["PLAYER_NAME"],
            recommendation_payload["TRANSFERMARKT_LINK"],
            recommendation_payload["AGREEMENT_TYPE"],
            recommendation_payload["CONTRACT_EXPIRY"],
            recommendation_payload["CONTRACT_OPTIONS"],
            recommendation_payload["POTENTIAL_DEAL_TYPE"],
            recommendation_payload["TRANSFER_FEE"],
            recommendation_payload["CURRENT_WAGES"],
            recommendation_payload["EXPECTED_WAGES"],
            recommendation_payload["ADDITIONAL_INFO"],
            current_user.id,
            "Submitted",
            datetime.utcnow(),
            None,
            None,
            datetime.utcnow(),
            datetime.utcnow(),
        ]

        optional_amount_currency_pairs = [
            ("TRANSFER_FEE_AMOUNT", recommendation_payload["TRANSFER_FEE_AMOUNT"]),
            ("TRANSFER_FEE_CURRENCY", recommendation_payload["TRANSFER_FEE_CURRENCY"]),
            ("TRANSFER_FEE_MIN", recommendation_payload["TRANSFER_FEE_MIN"]),
            ("TRANSFER_FEE_MAX", recommendation_payload["TRANSFER_FEE_MAX"]),
            ("CURRENT_WAGES_AMOUNT", recommendation_payload["CURRENT_WAGES_AMOUNT"]),
            ("CURRENT_WAGES_MIN", recommendation_payload["CURRENT_WAGES_MIN"]),
            ("CURRENT_WAGES_MAX", recommendation_payload["CURRENT_WAGES_MAX"]),
            ("CURRENT_WAGES_CURRENCY", recommendation_payload["CURRENT_WAGES_CURRENCY"]),
            ("EXPECTED_WAGES_AMOUNT", recommendation_payload["EXPECTED_WAGES_AMOUNT"]),
            ("EXPECTED_WAGES_MIN", recommendation_payload["EXPECTED_WAGES_MIN"]),
            ("EXPECTED_WAGES_MAX", recommendation_payload["EXPECTED_WAGES_MAX"]),
            ("EXPECTED_WAGES_CURRENCY", recommendation_payload["EXPECTED_WAGES_CURRENCY"]),
            ("WAGE_BASIS", recommendation_payload["WAGE_BASIS"]),
        ]
        for optional_column, optional_value in optional_amount_currency_pairs:
            if optional_column in recommendation_columns:
                insert_columns.append(optional_column)
                insert_values.append(optional_value)

        if "RECOMMENDED_POSITION" in recommendation_columns:
            insert_columns.append("RECOMMENDED_POSITION")
            insert_values.append(recommendation_payload["RECOMMENDED_POSITION"])

        if "PLAYER_DATE_OF_BIRTH" in recommendation_columns and recommendation_payload["PLAYER_DATE_OF_BIRTH"]:
            insert_columns.append("PLAYER_DATE_OF_BIRTH")
            insert_values.append(recommendation_payload["PLAYER_DATE_OF_BIRTH"])

        if "LINKED_UNIVERSAL_ID" in recommendation_columns:
            insert_columns.append("LINKED_UNIVERSAL_ID")
            insert_values.append(resolved_universal_id)

        if original:
            insert_columns.extend(
                ["PREVIOUS_RECOMMENDATION_ID", "RESUBMISSION_CHANGES"]
            )
            insert_values.extend(
                [previous_recommendation_id, resubmission_changes.strip()]
            )

        placeholders = ", ".join(["%s"] * len(insert_columns))
        cursor.execute(
            f"""
            INSERT INTO {core_table('player_recommendations')} (
                {", ".join(insert_columns)}
            ) VALUES ({placeholders})
        """,
            tuple(insert_values),
        )

        if original:
            cursor.execute(
                f'SELECT ID FROM {core_table("player_recommendations")} WHERE PREVIOUS_RECOMMENDATION_ID=%s',
                (previous_recommendation_id,),
            )
        else:
            cursor.execute(
                f'SELECT ID FROM {core_table("player_recommendations")} WHERE SUBMITTED_BY_USER_ID=%s ORDER BY CREATED_AT DESC, ID DESC LIMIT 1',
                (current_user.id,),
            )
        recommendation_id = cursor.fetchone()[0]
        if original:
            cursor.execute(
                f'INSERT INTO {core_table("status_history")} (RECOMMENDATION_ID,OLD_STATUS,NEW_STATUS,CHANGED_BY,CHANGED_AT) VALUES (%s,%s,%s,%s,%s)',
                (
                    recommendation_id,
                    None,
                    "Submitted",
                    current_user.id,
                    datetime.utcnow(),
                ),
            )
        conn.commit()

        detail_row = fetch_recommendation_detail(cursor, recommendation_id)
        return serialize_recommendation_row(detail_row)
    except HTTPException:
        if conn:
            conn.rollback()
        raise
    except ValueError as e:
        if conn:
            conn.rollback()
        logging.warning(f"Invalid recommendation field: {e}")
        raise HTTPException(status_code=400, detail="Invalid numeric or date field")
    except Exception as e:
        if conn:
            conn.rollback()
        logging.exception(f"Failed to create recommendation: {e}")
        raise HTTPException(status_code=500, detail="Failed to submit recommendation")
    finally:
        if conn:
            conn.close()


@app.post(
    "/agents/recommendations/{recommendation_id}/resubmit",
    response_model=RecommendationResponse,
)
async def resubmit_agent_recommendation(
    recommendation_id: int,
    agent_name: str = Form(...),
    agency: Optional[str] = Form(None),
    agent_email: str = Form(...),
    agent_number: Optional[str] = Form(None),
    submission_date: Optional[str] = Form(None),
    player_name: str = Form(...),
    player_date_of_birth: Optional[str] = Form(None),
    recommended_position: Optional[str] = Form(None),
    transfermarkt_link: Optional[str] = Form(None),
    player_manual_squad: Optional[str] = Form(None),
    agreement_type: Optional[str] = Form(None),
    confirmed_contract_expiry: Optional[str] = Form(None),
    contract_options: Optional[str] = Form(None),
    potential_deal_type: Optional[str] = Form(None),
    transfer_fee: Optional[str] = Form(None),
    transfer_fee_currency: Optional[str] = Form(None),
    current_wages_per_week: Optional[str] = Form(None),
    current_wages_currency: Optional[str] = Form(None),
    wage_basis: Optional[str] = Form(None),
    current_wages_basis: Optional[str] = Form(None),
    expected_wages_per_week: Optional[str] = Form(None),
    expected_wages_currency: Optional[str] = Form(None),
    expected_wages_basis: Optional[str] = Form(None),
    additional_information: Optional[str] = Form(None),
    linked_universal_id: Optional[str] = Form(None),
    player_manual_entry: Optional[bool] = Form(False),
    confirm_new_player: Optional[bool] = Form(False),
    supporting_file: Optional[UploadFile] = File(None),
    resubmission_changes: Optional[str] = Form(None),
    current_user: User = Depends(require_agent_user),
):
    return await create_agent_recommendation(
        previous_recommendation_id=recommendation_id,
        agent_name=agent_name,
        agency=agency,
        agent_email=agent_email,
        agent_number=agent_number,
        submission_date=submission_date,
        player_name=player_name,
        player_date_of_birth=player_date_of_birth,
        recommended_position=recommended_position,
        transfermarkt_link=transfermarkt_link,
        player_manual_squad=player_manual_squad,
        agreement_type=agreement_type,
        confirmed_contract_expiry=confirmed_contract_expiry,
        contract_options=contract_options,
        potential_deal_type=potential_deal_type,
        transfer_fee=transfer_fee,
        transfer_fee_currency=transfer_fee_currency,
        current_wages_per_week=current_wages_per_week,
        current_wages_currency=current_wages_currency,
        wage_basis=wage_basis,
        current_wages_basis=current_wages_basis,
        expected_wages_per_week=expected_wages_per_week,
        expected_wages_currency=expected_wages_currency,
        expected_wages_basis=expected_wages_basis,
        additional_information=additional_information,
        linked_universal_id=linked_universal_id,
        player_manual_entry=player_manual_entry,
        confirm_new_player=confirm_new_player,
        supporting_file=supporting_file,
        resubmission_changes=resubmission_changes,
        current_user=current_user,
    )


@app.patch("/agents/recommendations/{recommendation_id}", response_model=RecommendationResponse)
async def update_agent_recommendation(
    recommendation_id: int,
    agent_name: str = Form(...),
    agency: Optional[str] = Form(None),
    agent_email: str = Form(...),
    agent_number: Optional[str] = Form(None),
    submission_date: Optional[str] = Form(None),
    player_name: str = Form(...),
    player_date_of_birth: Optional[str] = Form(None),
    recommended_position: Optional[str] = Form(None),
    transfermarkt_link: Optional[str] = Form(None),
    player_manual_squad: Optional[str] = Form(None),
    agreement_type: Optional[str] = Form(None),
    confirmed_contract_expiry: Optional[str] = Form(None),
    contract_options: Optional[str] = Form(None),
    potential_deal_type: Optional[str] = Form(None),
    transfer_fee: Optional[str] = Form(None),
    transfer_fee_currency: Optional[str] = Form(None),
    current_wages_per_week: Optional[str] = Form(None),
    current_wages_currency: Optional[str] = Form(None),
    wage_basis: Optional[str] = Form(None),
    current_wages_basis: Optional[str] = Form(None),
    expected_wages_per_week: Optional[str] = Form(None),
    expected_wages_currency: Optional[str] = Form(None),
    expected_wages_basis: Optional[str] = Form(None),
    additional_information: Optional[str] = Form(None),
    linked_universal_id: Optional[str] = Form(None),
    player_manual_entry: Optional[bool] = Form(False),
    confirm_new_player: Optional[bool] = Form(False),
    supporting_file: Optional[UploadFile] = File(None),
    current_user: User = Depends(require_agent_user),
):
    validate_recommendation_schema_ready()
    if supporting_file:
        raise HTTPException(status_code=400, detail="Supporting file uploads are disabled for testing")

    conn = None
    try:
        conn = get_snowflake_connection()
        cursor = conn.cursor()

        row = fetch_recommendation_detail(cursor, recommendation_id)
        if not row or row[24] != current_user.id:
            raise HTTPException(status_code=404, detail="Recommendation not found")
        if row[25] != "Submitted":
            raise HTTPException(status_code=400, detail="Only submitted recommendations can be edited")

        recommendation_payload = prepare_agent_recommendation_payload(
            cursor=cursor,
            current_user=current_user,
            agent_name=agent_name,
            agency=agency,
            agent_email=agent_email,
            agent_number=agent_number,
            submission_date=submission_date,
            player_name=player_name,
            player_date_of_birth=player_date_of_birth,
            recommended_position=recommended_position,
            transfermarkt_link=transfermarkt_link,
            player_manual_squad=player_manual_squad,
            agreement_type=agreement_type,
            confirmed_contract_expiry=confirmed_contract_expiry,
            contract_options=contract_options,
            potential_deal_type=potential_deal_type,
            transfer_fee=transfer_fee,
            transfer_fee_currency=transfer_fee_currency,
            current_wages_per_week=current_wages_per_week,
            current_wages_currency=current_wages_currency,
            wage_basis=wage_basis,
            current_wages_basis=current_wages_basis,
            expected_wages_per_week=expected_wages_per_week,
            expected_wages_currency=expected_wages_currency,
            expected_wages_basis=expected_wages_basis,
            additional_information=additional_information,
        )

        # Avoid re-running player creation/resolution on every edit: the
        # frontend clears linked_universal_id whenever manual entry is
        # checked, so without this check every PATCH to a manual-entry
        # recommendation would mint a brand-new PLAYERS row (see task brief).
        # If the typed name/DOB match the player already linked to this
        # recommendation, reuse that link untouched instead of calling
        # resolve_agent_intake_player_link.
        existing_linked_universal_id = row[50] if len(row) > 50 else None
        existing_player_data = None
        if player_manual_entry and existing_linked_universal_id:
            existing_player_data, _ = find_player_by_universal_or_legacy_id(
                existing_linked_universal_id, cursor
            )

        if should_reuse_existing_agent_intake_link(
            player_manual_entry=bool(player_manual_entry),
            existing_linked_universal_id=existing_linked_universal_id,
            existing_player_data=existing_player_data,
            new_player_name=recommendation_payload["PLAYER_NAME"],
            new_player_dob=recommendation_payload["PLAYER_DATE_OF_BIRTH"],
        ):
            resolved_universal_id = existing_linked_universal_id
        else:
            # Phase 5: agents cannot create players. Resolve to the picked
            # player, else keep the recommendation's stored link on an edit.
            resolved_universal_id = resolve_agent_intake_player_link(
                cursor,
                linked_universal_id=linked_universal_id,
                player_manual_entry=bool(player_manual_entry),
                existing_universal_id=existing_linked_universal_id,
            )

        recommendation_columns = get_table_columns("player_recommendations")
        update_values = {
            "AGENT_NAME": recommendation_payload["AGENT_NAME"],
            "AGENCY": recommendation_payload["AGENCY"],
            "AGENT_EMAIL": recommendation_payload["AGENT_EMAIL"],
            "AGENT_NUMBER": recommendation_payload["AGENT_NUMBER"],
            "PLAYER_NAME": recommendation_payload["PLAYER_NAME"],
            "TRANSFERMARKT_LINK": recommendation_payload["TRANSFERMARKT_LINK"],
            "AGREEMENT_TYPE": recommendation_payload["AGREEMENT_TYPE"],
            "CONTRACT_EXPIRY": recommendation_payload["CONTRACT_EXPIRY"],
            "CONTRACT_OPTIONS": recommendation_payload["CONTRACT_OPTIONS"],
            "POTENTIAL_DEAL_TYPE": recommendation_payload["POTENTIAL_DEAL_TYPE"],
            "TRANSFER_FEE": recommendation_payload["TRANSFER_FEE"],
            "CURRENT_WAGES": recommendation_payload["CURRENT_WAGES"],
            "EXPECTED_WAGES": recommendation_payload["EXPECTED_WAGES"],
            "ADDITIONAL_INFO": recommendation_payload["ADDITIONAL_INFO"],
            "UPDATED_AT": datetime.utcnow(),
        }
        optional_update_columns = [
            "TRANSFER_FEE_AMOUNT",
            "TRANSFER_FEE_CURRENCY",
            "TRANSFER_FEE_MIN",
            "TRANSFER_FEE_MAX",
            "CURRENT_WAGES_AMOUNT",
            "CURRENT_WAGES_MIN",
            "CURRENT_WAGES_MAX",
            "CURRENT_WAGES_CURRENCY",
            "EXPECTED_WAGES_AMOUNT",
            "EXPECTED_WAGES_MIN",
            "EXPECTED_WAGES_MAX",
            "EXPECTED_WAGES_CURRENCY",
            "WAGE_BASIS",
            "RECOMMENDED_POSITION",
            "PLAYER_DATE_OF_BIRTH",
        ]
        for column_name in optional_update_columns:
            if column_name in recommendation_columns:
                update_values[column_name] = recommendation_payload[column_name]

        if "LINKED_UNIVERSAL_ID" in recommendation_columns:
            update_values["LINKED_UNIVERSAL_ID"] = resolved_universal_id

        assignments = ", ".join(f"{column_name} = %s" for column_name in update_values.keys())
        params = list(update_values.values()) + [recommendation_id]
        cursor.execute(
            f"""
            UPDATE {core_table('player_recommendations')}
            SET {assignments}
            WHERE ID = %s
        """,
            tuple(params),
        )
        conn.commit()

        detail_row = fetch_recommendation_detail(cursor, recommendation_id)
        return serialize_recommendation_row(detail_row)
    except HTTPException:
        if conn:
            conn.rollback()
        raise
    except ValueError as e:
        if conn:
            conn.rollback()
        logging.warning(f"Invalid recommendation field: {e}")
        raise HTTPException(status_code=400, detail="Invalid numeric or date field")
    except Exception as e:
        if conn:
            conn.rollback()
        logging.exception(f"Failed to update recommendation: {e}")
        raise HTTPException(status_code=500, detail="Failed to update recommendation")
    finally:
        if conn:
            conn.close()


@app.get("/agents/recommendations/{recommendation_id}", response_model=RecommendationResponse)
@offload_read
def get_agent_recommendation_detail(
    recommendation_id: int, current_user: User = Depends(require_agent_user)
):
    validate_recommendation_schema_ready()
    conn = None
    try:
        conn = get_snowflake_connection()
        cursor = conn.cursor()
        row = fetch_recommendation_detail(cursor, recommendation_id)
        if not row or row[24] != current_user.id:
            raise HTTPException(status_code=404, detail="Recommendation not found")
        return serialize_recommendation_row(row)
    finally:
        if conn:
            conn.close()


@app.get("/agents/recommendations/{recommendation_id}/status-history", response_model=List[RecommendationStatusHistoryResponse])
@offload_read
def get_agent_recommendation_history(
    recommendation_id: int, current_user: User = Depends(require_agent_user)
):
    validate_recommendation_schema_ready()
    conn = None
    try:
        conn = get_snowflake_connection()
        cursor = conn.cursor()
        row = fetch_recommendation_detail(cursor, recommendation_id)
        if not row or row[24] != current_user.id:
            raise HTTPException(status_code=404, detail="Recommendation not found")
        history = fetch_recommendation_status_history(cursor, recommendation_id, include_actor_names=False)
        return history
    finally:
        if conn:
            conn.close()


@app.get("/agents/recommendations/{recommendation_id}/notes-history", response_model=List[RecommendationNoteHistoryResponse])
@offload_read
def get_agent_recommendation_notes_history(
    recommendation_id: int, current_user: User = Depends(require_agent_user)
):
    validate_recommendation_schema_ready()
    conn = None
    try:
        conn = get_snowflake_connection()
        cursor = conn.cursor()
        row = fetch_recommendation_detail(cursor, recommendation_id)
        if not row or row[24] != current_user.id:
            raise HTTPException(status_code=404, detail="Recommendation not found")
        ensure_recommendation_notes_history_table(cursor)
        history = fetch_recommendation_notes_history(cursor, recommendation_id, include_actor_names=False)
        return history
    finally:
        if conn:
            conn.close()


@app.patch("/agents/recommendations/{recommendation_id}/agent-status", response_model=RecommendationResponse)
async def update_agent_recommendation_status(
    recommendation_id: int,
    payload: AgentStatusUpdateRequest,
    current_user: User = Depends(require_agent_user),
):
    validate_recommendation_schema_ready()
    validate_agent_status(payload.new_agent_status)
    conn = None
    try:
        conn = get_snowflake_connection()
        cursor = conn.cursor()
        row = fetch_recommendation_detail(cursor, recommendation_id)
        if not row or row[24] != current_user.id:
            raise HTTPException(status_code=404, detail="Recommendation not found")

        changed_at = datetime.utcnow()
        cursor.execute(
            f"""
            UPDATE {core_table('player_recommendations')}
            SET AGENT_STATUS = %s, AGENT_STATUS_UPDATED_AT = %s, UPDATED_AT = %s
            WHERE ID = %s
        """,
            (payload.new_agent_status, changed_at, changed_at, recommendation_id),
        )

        conn.commit()
        updated_row = fetch_recommendation_detail(cursor, recommendation_id)
        return serialize_recommendation_row(updated_row)
    except HTTPException:
        raise
    except Exception as e:
        if conn:
            conn.rollback()
        logging.exception(f"Failed to update agent status: {e}")
        raise HTTPException(status_code=500, detail="Failed to update agent status")
    finally:
        if conn:
            conn.close()


@app.get("/agents/recommendations/{recommendation_id}/supporting-file")
@offload_read
def download_agent_recommendation_supporting_file(
    recommendation_id: int, current_user: User = Depends(require_agent_user)
):
    validate_recommendation_schema_ready()
    raise HTTPException(status_code=400, detail="Supporting file downloads are disabled for testing")


@app.get("/internal/recommendations")
@offload_read
def list_internal_recommendations(
    status_filter: Optional[str] = Query(None, alias="status"),
    agent_user_id: Optional[int] = None,
    created_from: Optional[str] = None,
    created_to: Optional[str] = None,
    player_name: Optional[str] = None,
    position: Optional[str] = None,
    age_min: Optional[int] = Query(None, ge=0, le=100),
    age_max: Optional[int] = Query(None, ge=0, le=100),
    deal_type: Optional[str] = None,
    transfer_fee_min: Optional[float] = None,
    transfer_fee_max: Optional[float] = None,
    expected_salary_min: Optional[float] = None,
    expected_salary_max: Optional[float] = None,
    sort_by: Optional[str] = Query(None, description="Column to sort by"),
    sort_order: Optional[str] = Query("desc", description="asc or desc"),
    page: int = 1,
    page_size: int = 25,
    current_user: User = Depends(require_recs_viewer),
):
    validate_recommendation_schema_ready()
    page = max(page, 1)
    page_size = min(max(page_size, 1), 100)
    statuses = [value.strip() for value in (status_filter or "").split(",") if value.strip()]
    for value in statuses:
        validate_recommendation_status(value)
    if age_min is not None and age_max is not None and age_min > age_max:
        raise HTTPException(status_code=400, detail="Minimum age cannot exceed maximum age")

    # Validate sort parameters
    allowed_sort_columns = {
        "player_name": "rec.PLAYER_NAME",
        "date": "rec.DATE",
        "status": "rec.STATUS",
        "agent_name": "rec.AGENT_NAME",
        "agency": "rec.AGENCY",
        "created_at": "rec.CREATED_AT",
        "position": "rec.RECOMMENDED_POSITION",
    }

    sort_order = sort_order.lower() if sort_order else "desc"
    if sort_order not in ["asc", "desc"]:
        sort_order = "desc"

    conn = None
    try:
        conn = get_snowflake_connection()
        cursor = conn.cursor()
        where_clauses = []
        params: List[Any] = []

        if statuses:
            where_clauses.append(f"rec.STATUS IN ({', '.join(['%s'] * len(statuses))})")
            params.extend(statuses)
        if agent_user_id:
            where_clauses.append("rec.SUBMITTED_BY_USER_ID = %s")
            params.append(agent_user_id)
        if created_from:
            where_clauses.append("rec.CREATED_AT >= %s")
            params.append(created_from)
        if created_to:
            where_clauses.append("rec.CREATED_AT <= %s")
            params.append(created_to)
        if player_name:
            where_clauses.append("rec.PLAYER_NAME ILIKE %s")
            params.append(f"%{player_name}%")
        if position:
            where_clauses.append("rec.RECOMMENDED_POSITION ILIKE %s")
            params.append(f"%{position}%")
        if age_min is not None:
            where_clauses.append(
                "rec.PLAYER_DATE_OF_BIRTH <= DATEADD(year, -1 * %s, CURRENT_DATE())"
            )
            params.append(age_min)
        if age_max is not None:
            where_clauses.append(
                "rec.PLAYER_DATE_OF_BIRTH > DATEADD(year, -1 * (%s + 1), CURRENT_DATE())"
            )
            params.append(age_max)
        if deal_type:
            where_clauses.append("rec.POTENTIAL_DEAL_TYPE ILIKE %s")
            params.append(f"%{deal_type}%")
        if transfer_fee_min is not None:
            where_clauses.append("rec.TRANSFER_FEE_MIN >= %s")
            params.append(transfer_fee_min)
        if transfer_fee_max is not None:
            where_clauses.append("rec.TRANSFER_FEE_MAX <= %s")
            params.append(transfer_fee_max)
        if expected_salary_min is not None:
            where_clauses.append("rec.EXPECTED_WAGES_MIN >= %s")
            params.append(expected_salary_min)
        if expected_salary_max is not None:
            where_clauses.append("rec.EXPECTED_WAGES_MAX <= %s")
            params.append(expected_salary_max)

        where_sql = f" WHERE {' AND '.join(where_clauses)}" if where_clauses else ""
        recommendations_subquery = f"({build_recommendation_select()}) rec"

        cursor.execute(
            "SELECT COUNT(*) FROM " + recommendations_subquery + where_sql,
            params,
        )
        total = cursor.fetchone()[0]

        # Build ORDER BY clause
        order_by_sql = " ORDER BY rec.CREATED_AT DESC, rec.ID DESC"
        if sort_by and sort_by in allowed_sort_columns:
            order_by_sql = f" ORDER BY {allowed_sort_columns[sort_by]} {sort_order.upper()}, rec.ID {sort_order.upper()}"

        query_params = list(params)
        query_params.extend([page_size, (page - 1) * page_size])
        cursor.execute(
            "SELECT * FROM " + recommendations_subquery
            + where_sql
            + order_by_sql
            + " LIMIT %s OFFSET %s",
            query_params,
        )

        data = []
        for row in cursor.fetchall():
            item = serialize_recommendation_for_viewer(row, current_user.role)
            item.data_score = recommendation_data_score(row, current_user.role)
            data.append(item)
        try:
            attach_recommendation_list_stages(cursor, data, current_user.role)
        except Exception:
            # Stage is supplementary; the queue must still load without it.
            logging.exception("Failed to attach list stages to recommendations")
        needs_decision_placeholders = ", ".join(["%s"] * len(NEEDS_DECISION_STATUSES))
        cursor.execute(
            f"""SELECT COUNT(*), COUNT_IF(STATUS IN ({needs_decision_placeholders}))
            FROM {core_table('player_recommendations')}""",
            NEEDS_DECISION_STATUSES,
        )
        all_count, needs_decision_count = cursor.fetchone()
        return {
            "items": data,
            "page": page,
            "page_size": page_size,
            "total": total,
            "queue_counts": {"needs_decision": needs_decision_count, "all": all_count},
        }
    except Exception as e:
        logging.exception(f"Failed to fetch internal recommendations: {e}")
        raise HTTPException(status_code=500, detail="Failed to load recommendations")
    finally:
        if conn:
            conn.close()


@app.get("/internal/agent-contacts", response_model=List[AgentContactResponse])
@offload_read
def list_agent_contacts(current_user: User = Depends(require_agent_contacts_viewer)):
    validate_recommendation_schema_ready()
    conn = None
    try:
        conn = get_snowflake_connection()
        cursor = conn.cursor()
        cursor.execute(
            f"""
            WITH recs AS (
                SELECT SUBMITTED_BY_USER_ID AS UID, AGENT_NAME, AGENCY, AGENT_EMAIL, AGENT_NUMBER,
                       ROW_NUMBER() OVER (PARTITION BY SUBMITTED_BY_USER_ID ORDER BY CREATED_AT DESC, ID DESC) AS RN,
                       COUNT(*) OVER (PARTITION BY SUBMITTED_BY_USER_ID) AS REC_COUNT,
                       MAX(CREATED_AT) OVER (PARTITION BY SUBMITTED_BY_USER_ID) AS LAST_REC_AT
                FROM {core_table('player_recommendations')}
                WHERE SUBMITTED_BY_USER_ID IS NOT NULL
            )
            SELECT r.UID, ap.USER_ID, ap.AGENT_NAME, ap.AGENCY, ap.AGENT_EMAIL, ap.AGENT_NUMBER,
                   r.AGENT_NAME, r.AGENCY, r.AGENT_EMAIL, r.AGENT_NUMBER,
                   u.FIRSTNAME, u.LASTNAME, u.USERNAME, r.REC_COUNT, r.LAST_REC_AT
            FROM recs r
            LEFT JOIN {core_table('agent_profiles')} ap ON ap.USER_ID = r.UID
            LEFT JOIN {core_table('users')} u ON u.ID = r.UID
            WHERE r.RN = 1
        """
        )
        contacts = []
        for row in cursor.fetchall():
            profile = None
            if row[1] is not None:
                profile = {"name": row[2], "agency": row[3], "email": row[4], "phone": row[5]}
            latest = {"name": row[6], "agency": row[7], "email": row[8], "phone": row[9]}
            user = {"firstname": row[10], "lastname": row[11], "username": row[12]}
            merged, from_latest_rec = agent_contacts.merge_contact(profile, latest, user)
            contacts.append(AgentContactResponse(
                agent_user_id=row[0],
                rec_count=row[13] or 0,
                last_rec_at=row[14],
                details_from_latest_rec=from_latest_rec,
                **merged,
            ))

        # Scores per recommendation come from the same query External Recommendations uses.
        # A failure here leaves the averages empty rather than taking the contact book down.
        try:
            attach_agent_contact_scores(cursor, contacts, current_user.role)
        except Exception:
            logging.exception("Agent contacts: failed to load agent score averages")
        return contacts
    finally:
        if conn:
            conn.close()


def attach_agent_contact_scores(cursor, contacts, role):
    """Fill each contact's average performance and data score from their recommendations."""
    cursor.execute(
        f"""
        SELECT rec.SUBMITTED_BY_USER_ID, rec.LINKED_UNIVERSAL_ID, rec.LINKED_CAFC_PLAYER_ID,
               rec.LINKED_PLAYER_ID, rec.PLAYER_NAME, rec.AVG_PERFORMANCE_SCORE, rec.LINKED_PLAYER_DATA_SOURCE
        FROM ({build_recommendation_select()}) rec
        WHERE rec.SUBMITTED_BY_USER_ID IS NOT NULL
    """
    )
    score_rows = [
        (
            row[0],
            agent_contact_player_key(row[1], row[2], row[3], row[4], row[6]),
            row[5],
            row[3] if row[6] == "external" else None,
        )
        for row in cursor.fetchall()
    ]
    summaries = agent_contacts.summarise_scores(
        score_rows,
        agent_contact_data_value if role in AGENT_CONTACT_DATA_SCORE_ROLES else None,
        include_perf=role != ROLE_INTEL_REVIEWER,
    )
    for contact in contacts:
        summary = summaries.get(contact.agent_user_id)
        if summary:
            for field, value in summary.items():
                setattr(contact, field, value)


@app.get("/internal/agent-contacts/{user_id}/recommendations", response_model=AgentContactRecsResponse)
@offload_read
def list_agent_contact_recommendations(
    user_id: int,
    limit: int = 5,
    current_user: User = Depends(require_agent_contacts_viewer),
):
    validate_recommendation_schema_ready()
    limit = min(max(limit, 1), 20)
    conn = None
    try:
        conn = get_snowflake_connection()
        cursor = conn.cursor()
        table = core_table('player_recommendations')
        cursor.execute(f"SELECT COUNT(*) FROM {table} WHERE SUBMITTED_BY_USER_ID = %s", (user_id,))
        total = cursor.fetchone()[0] or 0
        # The same query External Recommendations uses, so the scores match that page.
        cursor.execute(
            f"""
            SELECT rec.ID, rec.PLAYER_NAME, rec.RECOMMENDED_POSITION, rec.PLAYER_DATE_OF_BIRTH, rec.CREATED_AT,
                   rec.STATUS, rec.AVG_PERFORMANCE_SCORE, rec.LINKED_PLAYER_ID, rec.LINKED_PLAYER_DATA_SOURCE
            FROM ({build_recommendation_select()}) rec
            WHERE rec.SUBMITTED_BY_USER_ID = %s
            ORDER BY rec.CREATED_AT DESC, rec.ID DESC
            LIMIT %s
        """,
            (user_id, limit),
        )
        show_perf = current_user.role != ROLE_INTEL_REVIEWER
        show_data = current_user.role in AGENT_CONTACT_DATA_SCORE_ROLES
        items = [
            AgentContactRecResponse(
                id=row[0], player_name=row[1] or "", recommended_position=row[2],
                player_date_of_birth=row[3], submitted_at=row[4], status=row[5] or "",
                avg_performance_score=format_decimal(row[6]) if show_perf else None,
                data_score=data_scores.list_score(row[7]) if show_data and row[8] == "external" else None,
            )
            for row in cursor.fetchall()
        ]
        return AgentContactRecsResponse(total=total, items=items)
    finally:
        if conn:
            conn.close()


@app.get("/internal/recommendations/filters/meta")
@offload_read
def get_internal_recommendation_filters_meta(current_user: User = Depends(require_recs_viewer)):
    validate_recommendation_schema_ready()
    conn = None
    try:
        conn = get_snowflake_connection()
        cursor = conn.cursor()
        cursor.execute(
            f"""
            SELECT DISTINCT pr.SUBMITTED_BY_USER_ID, COALESCE(ap.AGENT_NAME, u.FIRSTNAME || ' ' || u.LASTNAME, u.USERNAME)
            FROM {core_table('player_recommendations')} pr
            LEFT JOIN {core_table('users')} u ON pr.SUBMITTED_BY_USER_ID = u.ID
            LEFT JOIN {core_table('agent_profiles')} ap ON pr.SUBMITTED_BY_USER_ID = ap.USER_ID
            WHERE pr.SUBMITTED_BY_USER_ID IS NOT NULL
            ORDER BY 2
        """
        )
        agents = [{"user_id": row[0], "label": row[1]} for row in cursor.fetchall() if row[0]]
        return {"statuses": RECOMMENDATION_STATUSES, "agents": agents}
    finally:
        if conn:
            conn.close()


@app.get("/internal/recommendations/export.csv")
@offload_read
def export_internal_recommendations_csv(current_user: User = Depends(require_recs_viewer)):
    validate_recommendation_schema_ready()
    conn = None
    try:
        conn = get_snowflake_connection()
        cursor = conn.cursor()
        cursor.execute(
            f"""
            SELECT PLAYER_NAME, AGENT_NAME, AGENCY, AGENT_EMAIL, STATUS, CREATED_AT, STATUS_UPDATED_AT
            FROM {core_table('player_recommendations')}
            ORDER BY CREATED_AT DESC, ID DESC
        """
        )

        output = io.StringIO()
        writer = csv.writer(output)
        writer.writerow(["player_name", "agent_name", "agency", "agent_email", "status", "created_at", "status_updated_at"])
        for row in cursor.fetchall():
            writer.writerow(
                [
                    row[0],
                    row[1],
                    row[2],
                    row[3],
                    row[4],
                    serialize_datetime(row[5]),
                    serialize_datetime(row[6]),
                ]
            )

        return Response(
            content=output.getvalue(),
            media_type="text/csv",
            headers={"Content-Disposition": 'attachment; filename="recommendations.csv"'},
        )
    finally:
        if conn:
            conn.close()


@app.get("/internal/recommendations/{recommendation_id}", response_model=InternalRecommendationResponse)
@offload_read
def get_internal_recommendation_detail(
    recommendation_id: int, current_user: User = Depends(require_recs_viewer)
):
    validate_recommendation_schema_ready()
    conn = None
    try:
        conn = get_snowflake_connection()
        cursor = conn.cursor()
        row = fetch_recommendation_detail(cursor, recommendation_id)
        if not row:
            raise HTTPException(status_code=404, detail="Recommendation not found")
        history = fetch_recommendation_status_history(cursor, recommendation_id, include_actor_names=True)
        return serialize_recommendation_for_viewer(row, current_user.role, status_history=history)
    finally:
        if conn:
            conn.close()


@app.patch("/internal/recommendations/{recommendation_id}/status")
async def update_internal_recommendation_status(
    recommendation_id: int,
    payload: RecommendationStatusUpdateRequest,
    current_user: User = Depends(require_internal_user),
):
    validate_recommendation_schema_ready()
    validate_recommendation_status(payload.new_status)
    conn = None
    try:
        conn = get_snowflake_connection()
        cursor = conn.cursor()
        lifecycle_locked = has_column("lifecycle_mutex", "ID")
        if lifecycle_locked:
            # Existing note-table DDL must happen BEFORE BEGIN: Snowflake DDL commits transactions.
            if payload.shared_notes and payload.shared_notes.strip():
                ensure_recommendation_notes_history_table(cursor)
            acquire_mutex(cursor, core_table)
        row = fetch_recommendation_detail(cursor, recommendation_id)
        if not row:
            raise HTTPException(status_code=404, detail="Recommendation not found")

        previous_status = row[25]
        previous_notes = row[28]
        changed_at = datetime.utcnow()
        update_recommendation_status(
            cursor,
            core_table,
            recommendation_id,
            previous_status,
            payload.new_status,
            current_user.id,
            changed_at,
        )
        if payload.shared_notes is not None:
            insert_recommendation_note_history_if_changed(
                cursor,
                recommendation_id,
                payload.shared_notes,
                previous_notes,
                current_user.id,
                changed_at=changed_at,
                schema_ready=lifecycle_locked,
            )
            cursor.execute(
                f'UPDATE {core_table("player_recommendations")} SET INTERNAL_NOTES=%s, UPDATED_AT=%s WHERE ID=%s',
                (payload.shared_notes, changed_at, recommendation_id),
            )
        conn.commit()
        updated_row = fetch_recommendation_detail(cursor, recommendation_id)
        history = fetch_recommendation_status_history(cursor, recommendation_id, include_actor_names=True)
        return {
            "item": serialize_recommendation_row(updated_row, include_internal=True, status_history=history),
            "warning": None,
        }
    except HTTPException:
        if conn:
            conn.rollback()
        raise
    except Exception as e:
        if conn:
            conn.rollback()
        logging.exception(f"Failed to update recommendation status: {e}")
        raise HTTPException(status_code=500, detail="Failed to update recommendation status")
    finally:
        if conn:
            conn.close()


@app.patch("/internal/recommendations/status/bulk")
async def bulk_update_internal_recommendation_status(
    payload: BulkRecommendationStatusUpdateRequest,
    current_user: User = Depends(require_internal_user),
):
    validate_recommendation_schema_ready()
    if not payload.updates:
        raise HTTPException(status_code=400, detail="No status updates provided")

    conn = None
    failures = []
    updated_count = 0
    try:
        conn = get_snowflake_connection()
        cursor = conn.cursor()
        if has_column("lifecycle_mutex", "ID"):
            acquire_mutex(cursor, core_table)
        changed_at = datetime.utcnow()
        deduped_updates = list(
            {
                update.recommendation_id: update
                for update in payload.updates
            }.values()
        )

        for update in deduped_updates:
            recommendation_id = update.recommendation_id
            validate_recommendation_status(update.new_status)
            row = fetch_recommendation_detail(cursor, recommendation_id)
            if not row:
                failures.append(
                    {
                        "recommendation_id": recommendation_id,
                        "reason": "Recommendation not found",
                    }
                )
                continue

            previous_status = row[25]
            update_recommendation_status(
                cursor,
                core_table,
                recommendation_id,
                previous_status,
                update.new_status,
                current_user.id,
                changed_at,
            )

            updated_count += 1

        conn.commit()
        return {
            "requested": len(deduped_updates),
            "updated": updated_count,
            "failed": len(failures),
            "failures": failures,
        }
    except HTTPException:
        if conn:
            conn.rollback()
        raise
    except Exception as e:
        if conn:
            conn.rollback()
        logging.exception(f"Failed to bulk update recommendation status: {e}")
        raise HTTPException(status_code=500, detail="Failed to bulk update recommendation status")
    finally:
        if conn:
            conn.close()


@app.patch("/internal/recommendations/{recommendation_id}/notes", response_model=InternalRecommendationResponse)
async def update_internal_recommendation_notes(
    recommendation_id: int,
    payload: RecommendationNotesUpdateRequest,
    current_user: User = Depends(require_internal_user),
):
    validate_recommendation_schema_ready()
    conn = None
    try:
        conn = get_snowflake_connection()
        cursor = conn.cursor()
        existing_row = fetch_recommendation_detail(cursor, recommendation_id)
        if not existing_row:
            raise HTTPException(status_code=404, detail="Recommendation not found")

        insert_recommendation_note_history_if_changed(
            cursor, recommendation_id, payload.shared_notes, existing_row[28], current_user.id
        )
        cursor.execute(
            f"""
            UPDATE {core_table('player_recommendations')}
            SET INTERNAL_NOTES = %s, UPDATED_AT = %s
            WHERE ID = %s
        """,
            (payload.shared_notes, datetime.utcnow(), recommendation_id),
        )
        conn.commit()
        row = fetch_recommendation_detail(cursor, recommendation_id)
        if not row:
            raise HTTPException(status_code=404, detail="Recommendation not found")
        history = fetch_recommendation_status_history(cursor, recommendation_id, include_actor_names=True)
        return serialize_recommendation_row(row, include_internal=True, status_history=history)
    except HTTPException:
        raise
    except Exception as e:
        if conn:
            conn.rollback()
        logging.exception(f"Failed to update recommendation notes: {e}")
        raise HTTPException(status_code=500, detail="Failed to update recommendation notes")
    finally:
        if conn:
            conn.close()


@app.patch("/internal/recommendations/{recommendation_id}/review")
async def update_internal_recommendation_review(
    recommendation_id: int,
    payload: RecommendationReviewUpdateRequest,
    current_user: User = Depends(require_internal_user),
):
    return await update_internal_recommendation_status(
        recommendation_id,
        RecommendationStatusUpdateRequest(new_status=payload.new_status, shared_notes=payload.shared_notes),
        current_user,
    )


@app.get("/internal/recommendations/{recommendation_id}/status-history", response_model=List[RecommendationStatusHistoryResponse])
@offload_read
def get_internal_recommendation_history(
    recommendation_id: int, current_user: User = Depends(require_recs_viewer)
):
    validate_recommendation_schema_ready()
    conn = None
    try:
        conn = get_snowflake_connection()
        cursor = conn.cursor()
        row = fetch_recommendation_detail(cursor, recommendation_id)
        if not row:
            raise HTTPException(status_code=404, detail="Recommendation not found")
        return fetch_recommendation_status_history(cursor, recommendation_id, include_actor_names=True)
    finally:
        if conn:
            conn.close()


@app.get("/internal/recommendations/{recommendation_id}/notes-history", response_model=List[RecommendationNoteHistoryResponse])
@offload_read
def get_internal_recommendation_notes_history(
    recommendation_id: int, current_user: User = Depends(require_recs_viewer)
):
    validate_recommendation_schema_ready()
    conn = None
    try:
        conn = get_snowflake_connection()
        cursor = conn.cursor()
        row = fetch_recommendation_detail(cursor, recommendation_id)
        if not row:
            raise HTTPException(status_code=404, detail="Recommendation not found")
        ensure_recommendation_notes_history_table(cursor)
        return fetch_recommendation_notes_history(cursor, recommendation_id, include_actor_names=True)
    finally:
        if conn:
            conn.close()


@app.post("/internal/recommendations/{recommendation_id}/flag-duplicate", response_model=List[RecommendationNoteHistoryResponse])
async def flag_internal_recommendation_duplicate(
    recommendation_id: int, current_user: User = Depends(require_recs_viewer)
):
    """Task 8 minimal safety-net action for non-admin recs-viewer roles
    (Scout, Loan Manager, Manager, Senior Manager, Intel Reviewer): records
    that this recommendation's (likely manually-linked) player was flagged as
    a possible duplicate for an admin to review, without granting the
    flagging user access to admin-only merge tooling.

    Deliberately reuses the existing append-only recommendation_notes_history
    table/endpoints (already surfaced to admins via the "View Note History"
    modal on this same page) rather than adding new schema or a new
    workflow - per the plan's instruction to keep this minimal.
    """
    validate_recommendation_schema_ready()
    conn = None
    try:
        conn = get_snowflake_connection()
        cursor = conn.cursor()
        row = fetch_recommendation_detail(cursor, recommendation_id)
        if not row:
            raise HTTPException(status_code=404, detail="Recommendation not found")

        ensure_recommendation_notes_history_table(cursor)
        actor_label = current_user.username or f"user #{current_user.id}"
        note_text = (
            f"[Duplicate review flag] Flagged by {actor_label} ({current_user.role}) - "
            "this recommendation's linked player may have been manually added and "
            "should be checked against existing players before it's actioned."
        )
        flagged_at = datetime.utcnow()
        cursor.execute(
            f"""
            INSERT INTO {core_table('recommendation_notes_history')} (RECOMMENDATION_ID, NOTE_CONTENT, CREATED_BY, CREATED_AT)
            VALUES (%s, %s, %s, %s)
        """,
            (recommendation_id, note_text, current_user.id, flagged_at),
        )
        conn.commit()
        return fetch_recommendation_notes_history(cursor, recommendation_id, include_actor_names=True)
    except HTTPException:
        raise
    except Exception as e:
        if conn:
            conn.rollback()
        logging.exception(f"Failed to flag recommendation {recommendation_id} for duplicate review: {e}")
        raise HTTPException(status_code=500, detail="Failed to flag recommendation for duplicate review")
    finally:
        if conn:
            conn.close()


@app.get("/internal/recommendations/{recommendation_id}/supporting-file")
@offload_read
def download_internal_recommendation_supporting_file(
    recommendation_id: int, current_user: User = Depends(require_recs_viewer)
):
    validate_recommendation_schema_ready()
    raise HTTPException(status_code=400, detail="Supporting file downloads are disabled for testing")


@app.get("/analytics/timeline")
@offload_read
def get_analytics_timeline(
    min_months: Optional[int] = None,
    current_user: User = Depends(get_current_user)
):
    """Get timeline analytics data for scout reports by month and user"""
    # Analytics access restricted to Admin, Senior Manager, and Manager
    if current_user.role not in [ROLE_ADMIN, ROLE_SENIOR_MANAGER, ROLE_MANAGER]:
        raise HTTPException(
            status_code=403, detail="Access denied. Admin, Senior Manager, or Manager role required."
        )

    # Generate cache key based on parameters
    cache_key = f"analytics_timeline_{min_months or 12}"

    # Check cache first
    cached_data = get_cache(cache_key)
    if cached_data is not None:
        return cached_data

    conn = None
    try:
        conn = get_snowflake_connection()
        cursor = conn.cursor()

        # Build date filter - default to 12 months if not specified
        months_back = min_months if min_months and min_months > 0 else 12
        date_filter = f"WHERE sr.CREATED_AT >= DATEADD(month, -{months_back}, CURRENT_DATE())"

        # If min_months is 0, get all time
        if min_months == 0:
            date_filter = ""

        # Query to get timeline data grouped by month and user
        cursor.execute(
            f"""
            SELECT
                TO_CHAR(sr.CREATED_AT, 'YYYY-MM') as month,
                sr.SCOUTING_TYPE,
                COALESCE(u.USERNAME, 'Unknown Scout') as scout_name,
                COUNT(sr.ID) as report_count
            FROM {core_table('scout_reports')} sr
            LEFT JOIN {core_table('users')} u ON sr.USER_ID = u.ID
            {date_filter}
            GROUP BY TO_CHAR(sr.CREATED_AT, 'YYYY-MM'), sr.SCOUTING_TYPE, u.USERNAME
            ORDER BY month ASC, scout_name ASC
        """
        )

        timeline_raw = cursor.fetchall()

        # Process the data into the expected format
        timeline_data = {}
        scout_totals = {}

        for row in timeline_raw:
            month, scouting_type, scout_name, report_count = row

            # Initialize month data if not exists
            if month not in timeline_data:
                timeline_data[month] = {
                    "month": month,
                    "totalReports": 0,
                    "liveReports": 0,
                    "videoReports": 0,
                    "scouts": {},
                }

            # Add to month totals
            timeline_data[month]["totalReports"] += report_count

            # Add to scouting type totals
            if scouting_type and scouting_type.upper() == "LIVE":
                timeline_data[month]["liveReports"] += report_count
            else:
                timeline_data[month]["videoReports"] += report_count

            # Add to scout breakdown
            if scout_name not in timeline_data[month]["scouts"]:
                timeline_data[month]["scouts"][scout_name] = 0
            timeline_data[month]["scouts"][scout_name] += report_count

            # Track scout totals
            if scout_name not in scout_totals:
                scout_totals[scout_name] = 0
            scout_totals[scout_name] += report_count

        # Sort timeline by month
        timeline_list = sorted(timeline_data.values(), key=lambda x: x["month"])

        # Get top scouts
        top_scouts = sorted(
            [{"name": name, "reports": total} for name, total in scout_totals.items()],
            key=lambda x: x["reports"],
            reverse=True,
        )[:10]

        result = {
            "timeline": timeline_list,
            "totalScouts": len(scout_totals),
            "topScouts": top_scouts,
        }

        # Cache for 5 minutes (analytics data changes slowly)
        set_cache(cache_key, result, expiry_minutes=5)

        return result

    except Exception as e:
        logging.exception(e)
        raise HTTPException(
            status_code=500, detail=f"Error fetching timeline analytics: {e}"
        )
    finally:
        if conn:
            conn.close()


@app.get("/analytics/timeline-daily")
@offload_read
def get_analytics_timeline_daily(
    days: int = 30, current_user: User = Depends(get_current_user)
):
    """Get daily timeline analytics data for scout reports"""
    if current_user.role not in [ROLE_ADMIN, ROLE_SENIOR_MANAGER, ROLE_MANAGER]:
        raise HTTPException(
            status_code=403, detail="Access denied. Admin, Senior Manager, or Manager role required."
        )

    conn = None
    try:
        conn = get_snowflake_connection()
        cursor = conn.cursor()

        # Query to get timeline data grouped by day and user
        cursor.execute(
            f"""
            SELECT
                TO_CHAR(sr.CREATED_AT, 'YYYY-MM-DD') as day,
                sr.SCOUTING_TYPE,
                COALESCE(u.USERNAME, 'Unknown Scout') as scout_name,
                COUNT(sr.ID) as report_count
            FROM {core_table('scout_reports')} sr
            LEFT JOIN {core_table('users')} u ON sr.USER_ID = u.ID
            WHERE sr.CREATED_AT >= DATEADD(day, -%s, CURRENT_DATE())
            GROUP BY TO_CHAR(sr.CREATED_AT, 'YYYY-MM-DD'), sr.SCOUTING_TYPE, u.USERNAME
            ORDER BY day ASC, scout_name ASC
        """,
            (days,),
        )

        timeline_raw = cursor.fetchall()

        # Process the data into the expected format
        timeline_data = {}
        scout_totals = {}

        for row in timeline_raw:
            day, scouting_type, scout_name, report_count = row

            # Initialize day data if not exists
            if day not in timeline_data:
                timeline_data[day] = {
                    "day": day,
                    "totalReports": 0,
                    "liveReports": 0,
                    "videoReports": 0,
                    "scouts": {},
                }

            # Add to day totals
            timeline_data[day]["totalReports"] += report_count

            # Add to scouting type totals
            if scouting_type and scouting_type.upper() == "LIVE":
                timeline_data[day]["liveReports"] += report_count
            else:
                timeline_data[day]["videoReports"] += report_count

            # Add to scout breakdown
            if scout_name not in timeline_data[day]["scouts"]:
                timeline_data[day]["scouts"][scout_name] = 0
            timeline_data[day]["scouts"][scout_name] += report_count

            # Track scout totals
            if scout_name not in scout_totals:
                scout_totals[scout_name] = 0
            scout_totals[scout_name] += report_count

        # Sort timeline by day
        timeline_list = sorted(timeline_data.values(), key=lambda x: x["day"])

        # Get top scouts
        top_scouts = sorted(
            [{"name": name, "reports": total} for name, total in scout_totals.items()],
            key=lambda x: x["reports"],
            reverse=True,
        )[:10]

        return {
            "timeline": timeline_list,
            "totalScouts": len(scout_totals),
            "topScouts": top_scouts,
        }

    except Exception as e:
        logging.exception(e)
        raise HTTPException(
            status_code=500, detail=f"Error fetching daily timeline analytics: {e}"
        )
    finally:
        if conn:
            conn.close()


@app.get("/health/debug")
@offload_read
def debug_health(current_user: User = Depends(get_current_user)):
    """
    Diagnostic endpoint (admin only) - exposes env var presence (NOT values) and CORS config.
    Use this first when diagnosing Railway deployment issues.
    """
    if current_user.role != ROLE_ADMIN:
        raise HTTPException(status_code=403, detail="Admin access required")

    def _present(val):
        """Return 'SET' / 'MISSING' without leaking the value."""
        return "SET" if val else "MISSING"

    snowflake_key_raw = os.getenv("SNOWFLAKE_PRIVATE_KEY", "")
    key_info = "MISSING"
    if snowflake_key_raw:
        has_header = "-----BEGIN" in snowflake_key_raw
        # Check for literal \n vs real newlines (common Railway copy-paste mistake)
        has_literal_backslash_n = r"\n" in snowflake_key_raw and "\n" not in snowflake_key_raw
        if has_literal_backslash_n:
            key_info = "SET but contains literal \\n instead of real newlines - WILL FAIL"
        elif not has_header:
            key_info = "SET but missing PEM header (-----BEGIN ...) - WILL FAIL"
        else:
            key_info = f"SET (length={len(snowflake_key_raw)}, has PEM header=True)"

    cors_origins_raw = os.getenv("CORS_ORIGINS", "")
    parsed_origins = [o.strip() for o in cors_origins_raw.split(",")] if cors_origins_raw else []

    return {
        "environment": ENVIRONMENT,
        "snowflake": {
            "account":   _present((os.getenv("SNOWFLAKE_PROD_ACCOUNT")   or os.getenv("SNOWFLAKE_ACCOUNT"))   if ENVIRONMENT == "production" else os.getenv("SNOWFLAKE_DEV_ACCOUNT")),
            "username":  _present((os.getenv("SNOWFLAKE_PROD_USERNAME")  or os.getenv("SNOWFLAKE_USERNAME"))  if ENVIRONMENT == "production" else os.getenv("SNOWFLAKE_DEV_USERNAME")),
            "warehouse": _present((os.getenv("SNOWFLAKE_PROD_WAREHOUSE") or os.getenv("SNOWFLAKE_WAREHOUSE")) if ENVIRONMENT == "production" else os.getenv("SNOWFLAKE_DEV_WAREHOUSE")),
            "database":  _present((os.getenv("SNOWFLAKE_PROD_DATABASE")  or os.getenv("SNOWFLAKE_DATABASE"))  if ENVIRONMENT == "production" else os.getenv("SNOWFLAKE_DEV_DATABASE")),
            "schema":    _present((os.getenv("SNOWFLAKE_PROD_SCHEMA")    or os.getenv("SNOWFLAKE_SCHEMA"))    if ENVIRONMENT == "production" else os.getenv("SNOWFLAKE_DEV_SCHEMA")),
            "role":      _present((os.getenv("SNOWFLAKE_PROD_ROLE")      or os.getenv("SNOWFLAKE_ROLE"))      if ENVIRONMENT == "production" else os.getenv("SNOWFLAKE_DEV_ROLE")),
            "private_key": key_info,
        },
        "auth": {
            "secret_key": _present(os.getenv("SECRET_KEY")),
        },
        "cors": {
            "origins_env_var_set": bool(cors_origins_raw),
            "parsed_origins": parsed_origins,
        },
        "connection_pool": {
            "initialised": _connection_pool is not None,
            "pool_size_approx": _connection_pool.qsize() if _connection_pool else 0,
        },
    }


@app.get("/health/snowflake")
@offload_read
def test_snowflake_connection(current_user: User = Depends(get_current_user)):
    """Test Snowflake connection for debugging (admin only: failures include a traceback)"""
    if current_user.role != ROLE_ADMIN:
        raise HTTPException(status_code=403, detail="Admin access required")

    import traceback

    try:
        print("Testing Snowflake connection...")
        conn = get_snowflake_connection()
        print("Connection established")
        cursor = conn.cursor()
        cursor.execute("SELECT 1")
        result = cursor.fetchone()
        conn.close()
        print("Connection test successful")
        return {"status": "success", "result": result[0]}
    except Exception as e:
        error_details = {
            "error_type": type(e).__name__,
            "error_message": str(e),
            "traceback": traceback.format_exc(),
        }
        print(f"Snowflake connection failed: {error_details}")
        return {"status": "error", "error": error_details}


@app.get("/debug/scout_reports")
@offload_read
def debug_scout_reports(current_user: User = Depends(get_current_user)):
    """Debug endpoint to check scout reports and USER_ID data"""
    if current_user.role != ROLE_ADMIN:
        raise HTTPException(status_code=403, detail="Admin access required")

    conn = None
    try:
        conn = get_snowflake_connection()
        cursor = conn.cursor()

        # Check table structure
        cursor.execute("DESCRIBE TABLE scout_reports")
        columns = cursor.fetchall()
        column_names = [col[0] for col in columns]

        debug_info = {
            "table_columns": column_names,
            "has_user_id_column": "USER_ID" in column_names,
        }

        if "USER_ID" in column_names:
            # Check USER_ID data quality
            cursor.execute(f"SELECT COUNT(*) FROM {core_table('scout_reports')}")
            total_reports = cursor.fetchone()[0]

            cursor.execute(
                f"SELECT COUNT(*) FROM {core_table('scout_reports')} WHERE USER_ID IS NOT NULL"
            )
            reports_with_user_id = cursor.fetchone()[0]

            cursor.execute(f"SELECT COUNT(*) FROM {core_table('scout_reports')} WHERE USER_ID IS NULL")
            reports_without_user_id = cursor.fetchone()[0]

            # Get sample of USER_ID values
            cursor.execute(
                f"SELECT DISTINCT USER_ID FROM {core_table('scout_reports')} WHERE USER_ID IS NOT NULL LIMIT 10"
            )
            sample_user_ids = [row[0] for row in cursor.fetchall()]

            # Check users table for comparison
            cursor.execute(f"SELECT ID, USERNAME, ROLE FROM {core_table('users')} ORDER BY ID")
            all_users = [
                {"id": row[0], "username": row[1], "role": row[2]}
                for row in cursor.fetchall()
            ]

            debug_info.update(
                {
                    "total_reports": total_reports,
                    "reports_with_user_id": reports_with_user_id,
                    "reports_without_user_id": reports_without_user_id,
                    "sample_user_ids_in_reports": sample_user_ids,
                    "all_users": all_users,
                }
            )

        return debug_info

    except Exception as e:
        return {"error": str(e), "type": type(e).__name__}
    finally:
        if conn:
            conn.close()


@app.post("/reset-password")
async def reset_password(request: PasswordResetRequest):
    """Reset password using username and email verification"""
    # Find user by username
    user = await get_user(request.username)
    if not user:
        raise HTTPException(status_code=400, detail="Invalid username or email")

    # If email column doesn't exist, we can't verify email
    if user.email is None:
        raise HTTPException(
            status_code=400,
            detail="Email verification not available. Please contact admin.",
        )

    # Verify email matches
    if user.email.lower() != request.email.lower():
        raise HTTPException(status_code=400, detail="Invalid username or email")

    # Update password
    new_hashed_password = get_password_hash(request.new_password)
    conn = None
    try:
        conn = get_snowflake_connection()
        cursor = conn.cursor()
        cursor.execute(
            f"UPDATE {core_table('users')} SET HASHED_PASSWORD = %s WHERE ID = %s",
            (new_hashed_password, user.id),
        )
        conn.commit()

        return {"message": "Password reset successfully"}
    except Exception as e:
        if conn:
            conn.rollback()
        logging.exception(e)
        raise HTTPException(status_code=500, detail=f"Error resetting password: {e}")
    finally:
        if conn:
            conn.close()


@app.post("/change-password")
async def change_password(
    request: PasswordChange, current_user: User = Depends(get_current_user)
):
    """Change password for authenticated user"""
    # Verify current password
    user_in_db = await get_user(current_user.username)
    if not user_in_db or not verify_password(
        request.current_password, user_in_db.hashed_password
    ):
        raise HTTPException(status_code=400, detail="Current password is incorrect")

    # Update password
    new_hashed_password = get_password_hash(request.new_password)
    conn = None
    try:
        conn = get_snowflake_connection()
        cursor = conn.cursor()
        cursor.execute(
            f"UPDATE {core_table('users')} SET HASHED_PASSWORD = %s WHERE ID = %s",
            (new_hashed_password, current_user.id),
        )
        conn.commit()

        return {"message": "Password changed successfully"}
    except Exception as e:
        if conn:
            conn.rollback()
        logging.exception(e)
        raise HTTPException(status_code=500, detail=f"Error changing password: {e}")
    finally:
        if conn:
            conn.close()


# --- Admin User Management Endpoints ---
class AdminUserCreate(BaseModel):
    username: str
    email: str
    password: str
    role: str
    firstname: str
    lastname: str


@app.get("/admin/users")
@offload_read
def get_all_users(current_user: User = Depends(get_current_user)):
    """Get all users (admin only)"""
    if current_user.role != ROLE_ADMIN:
        raise HTTPException(status_code=403, detail="Admin access required")

    conn = None
    try:
        conn = get_snowflake_connection()
        cursor = conn.cursor()

        # Check which columns exist (using cached schema)
        try:
            has_email = has_column("users", "EMAIL")
            has_firstname = has_column("users", "FIRSTNAME")
            has_lastname = has_column("users", "LASTNAME")
        except:
            has_email = has_firstname = has_lastname = False

        # Build query based on available columns
        base_columns = "ID, USERNAME, ROLE"
        if has_email:
            base_columns += ", EMAIL"
        if has_firstname:
            base_columns += ", FIRSTNAME"
        if has_lastname:
            base_columns += ", LASTNAME"

        cursor.execute(f"SELECT {base_columns} FROM {core_table('users')} ORDER BY USERNAME")
        users = cursor.fetchall()

        user_list = []
        for row in users:
            user_data = {
                "id": row[0],
                "username": row[1],
                "role": row[2],
                "email": "No email",
                "firstname": "",
                "lastname": "",
            }

            # Map columns based on what exists
            col_index = 3
            if has_email:
                user_data["email"] = row[col_index] if row[col_index] else "No email"
                col_index += 1
            if has_firstname:
                user_data["firstname"] = row[col_index] if row[col_index] else ""
                col_index += 1
            if has_lastname:
                user_data["lastname"] = row[col_index] if row[col_index] else ""

            user_list.append(user_data)

        return {"users": user_list}
    except Exception as e:
        logging.exception(e)
        raise HTTPException(status_code=500, detail=f"Error fetching users: {e}")
    finally:
        if conn:
            conn.close()


@app.post("/admin/users", response_model=User)
async def create_user_as_admin(
    user: AdminUserCreate, current_user: User = Depends(get_current_user)
):
    """Create a new user (admin only)"""
    if current_user.role != ROLE_ADMIN:
        raise HTTPException(status_code=403, detail="Admin access required")

    if user.role not in VALID_ROLES:
        raise HTTPException(
            status_code=400,
            detail=f"Invalid role. Must be one of: {', '.join(VALID_ROLES)}",
        )

    # Check if username exists
    existing_user = await get_user(user.username)
    if existing_user:
        raise HTTPException(status_code=400, detail="Username already exists")

    # Check if email exists
    existing_email = await get_user_by_email(user.email)
    if existing_email:
        raise HTTPException(status_code=400, detail="Email already exists")

    hashed_password = get_password_hash(user.password)
    conn = None
    try:
        conn = get_snowflake_connection()
        cursor = conn.cursor()

        # Check which columns exist and add missing ones
        try:
            cursor.execute("DESCRIBE TABLE users")
            columns = cursor.fetchall()
            column_names = [col[0] for col in columns]

            if "EMAIL" not in column_names:
                cursor.execute("ALTER TABLE users ADD COLUMN EMAIL VARCHAR(255)")
                conn.commit()
            if "FIRSTNAME" not in column_names:
                cursor.execute("ALTER TABLE users ADD COLUMN FIRSTNAME VARCHAR(255)")
                conn.commit()
            if "LASTNAME" not in column_names:
                cursor.execute("ALTER TABLE users ADD COLUMN LASTNAME VARCHAR(255)")
                conn.commit()
        except Exception as e:
            logging.warning(f"Could not add columns: {e}")

        sql = f"INSERT INTO {core_table('users')} (USERNAME, EMAIL, HASHED_PASSWORD, ROLE, FIRSTNAME, LASTNAME) VALUES (%s, %s, %s, %s, %s, %s)"
        cursor.execute(
            sql,
            (
                user.username,
                user.email,
                hashed_password,
                user.role,
                user.firstname,
                user.lastname,
            ),
        )
        conn.commit()

        # Fetch the newly created user
        new_user_data = await get_user(user.username)
        if not new_user_data:
            raise HTTPException(
                status_code=500, detail="Failed to retrieve new user after creation"
            )

        return User(
            id=new_user_data.id,
            username=new_user_data.username,
            role=new_user_data.role,
            email=new_user_data.email,
            firstname=new_user_data.firstname,
            lastname=new_user_data.lastname,
        )
    except Exception as e:
        if conn:
            conn.rollback()
        logging.exception(e)
        raise HTTPException(status_code=500, detail=f"Error creating user: {e}")
    finally:
        if conn:
            conn.close()


@app.delete("/admin/users/{user_id}")
async def delete_user(user_id: int, current_user: User = Depends(get_current_user)):
    """Delete a user (admin only)"""
    if current_user.role != ROLE_ADMIN:
        raise HTTPException(status_code=403, detail="Admin access required")

    if user_id == current_user.id:
        raise HTTPException(status_code=400, detail="Cannot delete yourself")

    conn = None
    try:
        conn = get_snowflake_connection()
        cursor = conn.cursor()

        # Check if user exists
        cursor.execute(f"SELECT USERNAME FROM {core_table('users')} WHERE ID = %s", (user_id,))
        user_data = cursor.fetchone()
        if not user_data:
            raise HTTPException(status_code=404, detail="User not found")

        username = user_data[0]

        # Delete the user
        cursor.execute(f"DELETE FROM {core_table('users')} WHERE ID = %s", (user_id,))
        conn.commit()

        return {"message": f"User '{username}' deleted successfully"}
    except Exception as e:
        if conn:
            conn.rollback()
        logging.exception(e)
        raise HTTPException(status_code=500, detail=f"Error deleting user: {e}")
    finally:
        if conn:
            conn.close()


@app.put("/admin/users/{user_id}/role")
async def update_user_role(
    user_id: int, new_role: str, current_user: User = Depends(get_current_user)
):
    """Update user role (admin only)"""
    if current_user.role != ROLE_ADMIN:
        raise HTTPException(status_code=403, detail="Admin access required")

    if new_role not in VALID_ROLES:
        raise HTTPException(
            status_code=400, detail=f"Invalid role. Must be one of: {', '.join(VALID_ROLES)}"
        )

    if user_id == current_user.id:
        raise HTTPException(status_code=400, detail="Cannot change your own role")

    conn = None
    try:
        conn = get_snowflake_connection()
        cursor = conn.cursor()

        # Check if user exists
        cursor.execute(f"SELECT USERNAME FROM {core_table('users')} WHERE ID = %s", (user_id,))
        user_data = cursor.fetchone()
        if not user_data:
            raise HTTPException(status_code=404, detail="User not found")

        username = user_data[0]

        # Update role
        cursor.execute(f"UPDATE {core_table('users')} SET ROLE = %s WHERE ID = %s", (new_role, user_id))
        conn.commit()

        return {"message": f"User '{username}' role updated to '{new_role}'"}
    except Exception as e:
        if conn:
            conn.rollback()
        logging.exception(e)
        raise HTTPException(status_code=500, detail=f"Error updating user role: {e}")
    finally:
        if conn:
            conn.close()


@app.post("/admin/users/{user_id}/reset-password")
async def admin_reset_user_password(
    user_id: int, new_password: str, current_user: User = Depends(get_current_user)
):
    """Reset user password (admin only)"""
    if current_user.role != ROLE_ADMIN:
        raise HTTPException(status_code=403, detail="Admin access required")

    conn = None
    try:
        conn = get_snowflake_connection()
        cursor = conn.cursor()

        # Check if user exists
        cursor.execute(f"SELECT USERNAME FROM {core_table('users')} WHERE ID = %s", (user_id,))
        user_data = cursor.fetchone()
        if not user_data:
            raise HTTPException(status_code=404, detail="User not found")

        username = user_data[0]

        # Update password
        hashed_password = get_password_hash(new_password)
        cursor.execute(
            f"UPDATE {core_table('users')} SET HASHED_PASSWORD = %s WHERE ID = %s",
            (hashed_password, user_id),
        )
        conn.commit()

        return {"message": f"Password reset for user '{username}'"}
    except Exception as e:
        if conn:
            conn.rollback()
        logging.exception(e)
        raise HTTPException(status_code=500, detail=f"Error resetting password: {e}")
    finally:
        if conn:
            conn.close()


@app.post("/admin/users/{user_id}/reset-link")
async def admin_generate_reset_link(
    user_id: int, current_user: User = Depends(get_current_user)
):
    """Generate a single-use, 24-hour password reset link for a user (admin only).

    The admin delivers the link to the user out-of-band; the user sets their own
    password via the link, so the admin never learns it. If SMTP is configured,
    the link is also emailed to the user automatically.
    """
    if current_user.role != ROLE_ADMIN:
        raise HTTPException(status_code=403, detail="Admin access required")

    conn = None
    try:
        conn = get_snowflake_connection()
        cursor = conn.cursor()

        # Verify user exists and grab email/name for the optional email delivery
        cursor.execute(
            f"SELECT ID, USERNAME, EMAIL, FIRSTNAME, LASTNAME FROM {core_table('users')} WHERE ID = %s",
            (user_id,),
        )
        row = cursor.fetchone()
        if not row:
            raise HTTPException(status_code=404, detail="User not found")
        target_email = row[2]
        display_name = " ".join(p for p in [row[3], row[4]] if p).strip() or row[1]

        # Invalidate any prior unused links for this user
        cursor.execute(
            f"UPDATE {core_table('password_reset_tokens')} SET IS_ACTIVE = FALSE WHERE USER_ID = %s AND USED_AT IS NULL",
            (user_id,),
        )

        raw_token = secrets.token_urlsafe(32)
        token_hash = hash_reset_token(raw_token)
        expires_at = datetime.now() + timedelta(hours=24)

        cursor.execute(
            f"""
            INSERT INTO {core_table('password_reset_tokens')}
            (USER_ID, TOKEN_HASH, EXPIRES_AT, IS_ACTIVE, CREATED_BY)
            VALUES (%s, %s, %s, %s, %s)
            """,
            (user_id, token_hash, expires_at, True, current_user.id),
        )
        conn.commit()

        reset_link = f"{_resolve_frontend_url()}/agents/reset-password?token={raw_token}"
        emailed = send_password_reset_email(
            target_email, display_name, reset_link, expires_at
        )

        return {
            "reset_link": reset_link,
            "expires_at": str(expires_at),
            "emailed": emailed,
        }
    except HTTPException:
        raise
    except Exception as e:
        if conn:
            conn.rollback()
        logging.exception(e)
        raise HTTPException(status_code=500, detail=f"Error generating reset link: {e}")
    finally:
        if conn:
            conn.close()


@app.post("/admin/add-email-column")
async def add_email_column_to_users(current_user: User = Depends(get_current_user)):
    """Add EMAIL column to users table (admin only)"""
    if current_user.role != ROLE_ADMIN:
        raise HTTPException(status_code=403, detail="Admin access required")

    conn = None
    try:
        conn = get_snowflake_connection()
        cursor = conn.cursor()

        # Check if EMAIL column already exists
        cursor.execute("DESCRIBE TABLE users")
        columns = cursor.fetchall()
        column_names = [col[0] for col in columns]

        if "EMAIL" in column_names:
            return {"message": "EMAIL column already exists"}

        # Add EMAIL column
        cursor.execute("ALTER TABLE users ADD COLUMN EMAIL VARCHAR(255)")
        conn.commit()

        return {"message": "EMAIL column added successfully"}
    except Exception as e:
        if conn:
            conn.rollback()
        logging.exception(e)
        raise HTTPException(status_code=500, detail=f"Error adding EMAIL column: {e}")
    finally:
        if conn:
            conn.close()


@app.get("/admin/cafc-system-status")
@offload_read
def get_cafc_system_status(current_user: User = Depends(get_current_user)):
    """Check CAFC Player ID system status (admin only)"""
    if current_user.role != ROLE_ADMIN:
        raise HTTPException(status_code=403, detail="Admin access required")

    conn = None
    try:
        conn = get_snowflake_connection()
        cursor = conn.cursor()

        # Check if CAFC_PLAYER_ID exists in players table
        players_column_names = describe_read_columns(cursor, 'players')
        has_cafc_system = "CAFC_PLAYER_ID" in players_column_names

        stats = {"has_cafc_system": has_cafc_system}

        if has_cafc_system:
            # Count players with CAFC IDs
            cursor.execute(
                f"SELECT COUNT(*) FROM {read_table('players')} WHERE CAFC_PLAYER_ID IS NOT NULL"
            )
            stats["players_with_cafc_id"] = cursor.fetchone()[0]

            # Count scout reports using CAFC IDs
            try:
                cursor.execute(
                    f"SELECT COUNT(*) FROM {core_table('scout_reports')} WHERE CAFC_PLAYER_ID IS NOT NULL"
                )
                stats["scout_reports_migrated"] = cursor.fetchone()[0]
            except:
                stats["scout_reports_migrated"] = 0

            # Count orphaned scout reports
            try:
                cursor.execute(
                    f"""
                    SELECT COUNT(*) FROM {core_table('scout_reports')} sr 
                    WHERE sr.CAFC_PLAYER_ID IS NULL 
                    AND sr.PLAYER_ID IS NOT NULL
                """
                )
                stats["orphaned_scout_reports"] = cursor.fetchone()[0]
            except:
                stats["orphaned_scout_reports"] = 0

        return stats

    except Exception as e:
        logging.exception(e)
        raise HTTPException(
            status_code=500, detail=f"Error checking CAFC system status: {e}"
        )
    finally:
        if conn:
            conn.close()


@app.post("/admin/setup-cafc-player-ids")
async def setup_cafc_player_ids(current_user: User = Depends(get_current_user)):
    """Retired. This one-off migration backfilled CAFC_PLAYER_ID onto the legacy
    RECRUITMENT_TEST tables. Canonical IDs are owned by CAFC_DB.CORE (minted via
    CAFC_PLAYER_ID_SEQ), so re-running it is never valid post-cutover."""
    if current_user.role != ROLE_ADMIN:
        raise HTTPException(status_code=403, detail="Admin access required")
    raise HTTPException(
        status_code=410,
        detail=(
            "This migration has been retired. CAFC player IDs are owned by the "
            "canonical platform (CAFC_DB.CORE) and must not be regenerated here."
        ),
    )


# --- Modified Endpoints with Authorization ---
@app.get("/admin/player-safety-check/{player_id}")
@offload_read
def check_player_deletion_safety(
    player_id: int, current_user: User = Depends(get_current_user)
):
    """Check if a player can be safely deleted (admin only)"""
    if current_user.role != ROLE_ADMIN:
        raise HTTPException(status_code=403, detail="Admin access required")

    conn = None
    try:
        conn = get_snowflake_connection()
        cursor = conn.cursor()

        # Get player info
        cursor.execute(
            f"SELECT CAFC_PLAYER_ID, PLAYERNAME FROM {read_table('players')} WHERE PLAYERID = %s",
            (player_id,),
        )
        player_data = cursor.fetchone()
        if not player_data:
            raise HTTPException(status_code=404, detail="Player not found")

        cafc_player_id, player_name = player_data

        # Check for dependencies
        dependencies = {}

        # Scout reports
        cursor.execute(
            f"SELECT COUNT(*) FROM {core_table('scout_reports')} WHERE CAFC_PLAYER_ID = %s OR PLAYER_ID = %s",
            (cafc_player_id, player_id),
        )
        dependencies["scout_reports"] = cursor.fetchone()[0]

        # Intel reports
        try:
            cursor.execute(
                f"""
                SELECT COUNT(*) FROM {core_table('player_information')} pi
                LEFT JOIN {core_table('core_player_id_resolutions')} r
                  ON r.source_system = 'IMPECT' AND r.source_player_id = pi.PLAYER_ID::varchar
                WHERE r.cafc_player_id = %s OR pi.PLAYER_ID = %s
                """,
                (cafc_player_id, player_id),
            )
            dependencies["intel_reports"] = cursor.fetchone()[0]
        except Exception as e:
            logging.warning(f"Could not count intel reports for player {player_id}: {e}")
            dependencies["intel_reports"] = 0

        # Player notes
        try:
            cursor.execute(
                f"""
                SELECT COUNT(*) FROM {core_table('player_notes')} pn
                LEFT JOIN {core_table('core_player_id_resolutions')} r
                  ON r.source_system = 'IMPECT' AND r.source_player_id = pn.PLAYER_ID::varchar
                WHERE r.cafc_player_id = %s OR pn.PLAYER_ID = %s
                """,
                (cafc_player_id, player_id),
            )
            dependencies["player_notes"] = cursor.fetchone()[0]
        except Exception as e:
            logging.warning(f"Could not count player notes for player {player_id}: {e}")
            dependencies["player_notes"] = 0

        total_dependencies = sum(dependencies.values())

        return {
            "player_id": player_id,
            "cafc_player_id": cafc_player_id,
            "player_name": player_name,
            "dependencies": dependencies,
            "total_dependencies": total_dependencies,
            "safe_to_delete": total_dependencies == 0,
            "warning": (
                "This player has associated data that will be lost!"
                if total_dependencies > 0
                else None
            ),
        }

    except HTTPException:
        raise
    except Exception as e:
        logging.exception(e)
        raise HTTPException(
            status_code=500, detail=f"Error checking player safety: {e}"
        )
    finally:
        if conn:
            conn.close()


@app.post("/admin/merge-players")
async def merge_players(
    keep_universal_id: str,
    remove_universal_id: str,
    current_user: User = Depends(get_current_user),
):
    """Merge two player records: reassign all dependent rows from the losing
    player onto the surviving player, then delete the losing player's row.
    Works in either direction (keep internal or keep external) — the caller
    picks which universal ID survives. (admin only)"""
    if current_user.role != ROLE_ADMIN:
        raise HTTPException(status_code=403, detail="Admin access required")

    if WRITES_TO_CORE:
        # Legacy-only tool: it reassigns + DELETEs through the compat layer,
        # which is a view over canonical CORE post-cutover. Canonical player
        # duplicates are merged with the platform tooling (merge.py /
        # candidates.py) instead. See docs/runbooks/phase-5-cutover.md.
        raise HTTPException(
            status_code=410,
            detail=(
                "Merging players in-app is retired post-cutover. Use the data "
                "platform's merge tooling for canonical duplicates."
            ),
        )

    if keep_universal_id == remove_universal_id:
        raise HTTPException(
            status_code=400, detail="keep_universal_id and remove_universal_id must differ"
        )

    conn = None
    cursor = None
    try:
        conn = get_snowflake_connection()
        cursor = conn.cursor()
        # NOTE: `conn.autocommit = False` is a no-op here — snowflake-connector-python's
        # `autocommit` is a plain method (`autocommit(mode)`), not a property, and
        # PooledSnowflakeConnection has no __setattr__ override, so assignment merely
        # shadows the attribute on the wrapper instead of calling the method or issuing
        # any SQL. Sessions from _create_new_connection() are never opened with
        # autocommit=False either. Toggle it explicitly via the cursor so the DELETE
        # below is actually covered by a real transaction that conn.rollback() can undo.
        cursor.execute("ALTER SESSION SET AUTOCOMMIT = FALSE")

        keep_condition, keep_params = resolve_player_lookup(keep_universal_id)
        remove_condition, remove_params = resolve_player_lookup(remove_universal_id)

        cursor.execute(
            f"SELECT CAFC_PLAYER_ID, PLAYERID, PLAYERNAME, DATA_SOURCE FROM {read_table('players')} WHERE {keep_condition}",
            keep_params,
        )
        keep_row = cursor.fetchone()
        if not keep_row:
            raise HTTPException(status_code=404, detail="Target player (keep_universal_id) not found")
        keep_cafc_id, keep_player_id, keep_name, keep_source = keep_row

        cursor.execute(
            f"SELECT CAFC_PLAYER_ID, PLAYERID, PLAYERNAME, DATA_SOURCE FROM {read_table('players')} WHERE {remove_condition}",
            remove_params,
        )
        remove_row = cursor.fetchone()
        if not remove_row:
            raise HTTPException(status_code=404, detail="Player to remove (remove_universal_id) not found")
        remove_cafc_id, remove_player_id, remove_name, remove_source = remove_row

        # Guard against merging a player into itself when the two universal
        # IDs are textually different but resolve to the same underlying
        # player (e.g. "internal_5" vs "internal_05" both resolve to
        # CAFC_PLAYER_ID=5 via int()). If this slipped through, every
        # reassignment below would be a no-op and the final DELETE would
        # remove the player that was supposed to survive.
        keep_identity = (keep_source, keep_cafc_id if keep_source == "internal" else keep_player_id)
        remove_identity = (remove_source, remove_cafc_id if remove_source == "internal" else remove_player_id)
        if keep_identity == remove_identity:
            raise HTTPException(
                status_code=400,
                detail="keep_universal_id and remove_universal_id resolve to the same player",
            )

        results = []

        # Reassign scout_reports, player_information, player_notes: these
        # tables carry both a legacy PLAYER_ID (external) column and a
        # CAFC_PLAYER_ID (internal) column. Move whichever of the loser's
        # id columns is populated onto the corresponding survivor id column,
        # and null out the loser's id so no row can resolve to the deleted
        # player after this transaction commits.
        #
        # Any exception here is allowed to propagate to the outer except
        # blocks (which roll back) instead of being swallowed: this
        # reassignment runs immediately before the losing player's row is
        # permanently deleted, so a silently-skipped UPDATE would leave
        # those rows pointing at a row that no longer exists. Snowflake does
        # not auto-abort an open transaction on a statement error, so
        # tolerating a failure here would let the DELETE and COMMIT still go
        # through.
        for table_name in ("scout_reports", "player_information", "player_notes"):
            # player_information and player_notes never got the CAFC_PLAYER_ID
            # migration applied (unlike scout_reports) — they only have a
            # single PLAYER_ID column. Confirmed against add_player_note()
            # (line ~11314) and add_player_information()'s actual_player_id
            # computation (line ~11690: `player_data[0] if data_source ==
            # "external" else player_data[1]`, i.e. PLAYERID for external
            # rows, CAFC_PLAYER_ID for internal rows): this single column is
            # OVERLOADED — it stores whichever ID actually matches the
            # player's DATA_SOURCE, not always players.PLAYERID. Using the
            # literal CAFC_PLAYER_ID column name against these tables raises
            # "invalid identifier 'CAFC_PLAYER_ID'" (no such column exists).
            # Reassign using the same source-aware "overloaded id" each side
            # actually has, mirroring the keep_list_id/remove_list_id pattern
            # used for player_list_items below.
            reassign_table = write_table(table_name)
            if not has_column(table_name, "CAFC_PLAYER_ID"):
                keep_overloaded_id = keep_cafc_id if keep_source == "internal" else keep_player_id
                remove_overloaded_id = remove_cafc_id if remove_source == "internal" else remove_player_id
                cursor.execute(
                    f"UPDATE {reassign_table} SET PLAYER_ID = %s WHERE PLAYER_ID = %s",
                    (keep_overloaded_id, remove_overloaded_id),
                )
            elif remove_source == "external" and keep_source == "internal":
                # Guard: only move rows whose CAFC_PLAYER_ID isn't already
                # pointing at some other (third) internal player — otherwise
                # a dual-populated row would silently have its real link
                # overwritten and its PLAYER_ID erased.
                cursor.execute(
                    f"""
                    UPDATE {reassign_table}
                    SET CAFC_PLAYER_ID = %s, PLAYER_ID = NULL
                    WHERE PLAYER_ID = %s AND (CAFC_PLAYER_ID IS NULL OR CAFC_PLAYER_ID = %s)
                    """,
                    (keep_cafc_id, remove_player_id, keep_cafc_id),
                )
            elif remove_source == "internal" and keep_source == "external":
                cursor.execute(
                    f"""
                    UPDATE {reassign_table}
                    SET PLAYER_ID = %s, CAFC_PLAYER_ID = NULL
                    WHERE CAFC_PLAYER_ID = %s AND (PLAYER_ID IS NULL OR PLAYER_ID = %s)
                    """,
                    (keep_player_id, remove_cafc_id, keep_player_id),
                )
            elif remove_source == "internal" and keep_source == "internal":
                cursor.execute(
                    f"""
                    UPDATE {reassign_table}
                    SET CAFC_PLAYER_ID = %s
                    WHERE CAFC_PLAYER_ID = %s
                    """,
                    (keep_cafc_id, remove_cafc_id),
                )
            else:  # both external
                cursor.execute(
                    f"""
                    UPDATE {reassign_table}
                    SET PLAYER_ID = %s
                    WHERE PLAYER_ID = %s
                    """,
                    (keep_player_id, remove_player_id),
                )
            results.append(f"Updated {cursor.rowcount} rows in {table_name}")

        # Reassign player_list_items (same dual PLAYER_ID/CAFC_PLAYER_ID
        # pattern). List membership should stay unique per player, so first
        # drop any of the loser's list_items rows for a LIST_ID the survivor
        # is already on (otherwise reassigning would create a duplicate
        # entry for that player on that list), then reassign whatever's
        # left. As with the loop above, any failure here aborts the merge.
        keep_list_col = "CAFC_PLAYER_ID" if keep_source == "internal" else "PLAYER_ID"
        keep_list_id = keep_cafc_id if keep_source == "internal" else keep_player_id
        remove_list_col = "CAFC_PLAYER_ID" if remove_source == "internal" else "PLAYER_ID"
        remove_list_id = remove_cafc_id if remove_source == "internal" else remove_player_id

        cursor.execute(
            f"""
            DELETE FROM {core_table('player_list_items')}
            WHERE {remove_list_col} = %s
              AND LIST_ID IN (
                  SELECT LIST_ID FROM {core_table('player_list_items')} WHERE {keep_list_col} = %s
              )
            """,
            (remove_list_id, keep_list_id),
        )
        results.append(
            f"Removed {cursor.rowcount} duplicate player_list_items rows (already on survivor's lists)"
        )

        if remove_source == "external" and keep_source == "internal":
            cursor.execute(
                f"""
                UPDATE {core_table('player_list_items')}
                SET CAFC_PLAYER_ID = %s, PLAYER_ID = NULL
                WHERE PLAYER_ID = %s AND (CAFC_PLAYER_ID IS NULL OR CAFC_PLAYER_ID = %s)
                """,
                (keep_cafc_id, remove_player_id, keep_cafc_id),
            )
        elif remove_source == "internal" and keep_source == "external":
            cursor.execute(
                f"""
                UPDATE {core_table('player_list_items')}
                SET PLAYER_ID = %s, CAFC_PLAYER_ID = NULL
                WHERE CAFC_PLAYER_ID = %s AND (PLAYER_ID IS NULL OR PLAYER_ID = %s)
                """,
                (keep_player_id, remove_cafc_id, keep_player_id),
            )
        elif remove_source == "internal" and keep_source == "internal":
            cursor.execute(
                f"UPDATE {core_table('player_list_items')} SET CAFC_PLAYER_ID = %s WHERE CAFC_PLAYER_ID = %s",
                (keep_cafc_id, remove_cafc_id),
            )
        else:
            cursor.execute(
                f"UPDATE {core_table('player_list_items')} SET PLAYER_ID = %s WHERE PLAYER_ID = %s",
                (keep_player_id, remove_player_id),
            )
        results.append(f"Updated {cursor.rowcount} rows in player_list_items")
        repoint_canonical_player(cursor, remove_cafc_id, keep_cafc_id)

        # Reassign player_list_flags (keyed by UNIVERSAL_ID text, not a dual
        # column pair). Snowflake does not enforce a uniqueness constraint on
        # UNIVERSAL_ID, so a blind UPDATE could create two rows for the same
        # survivor if both players already had a flags row. Delete the
        # loser's row instead when the survivor already has one (last-write
        # on flags is an acceptable trade-off; a duplicate row is not).
        cursor.execute(
            f"SELECT 1 FROM {core_table('player_list_flags')} WHERE UNIVERSAL_ID = %s",
            (keep_universal_id,),
        )
        if cursor.fetchone():
            cursor.execute(
                f"DELETE FROM {core_table('player_list_flags')} WHERE UNIVERSAL_ID = %s",
                (remove_universal_id,),
            )
            results.append(
                f"Deleted {cursor.rowcount} duplicate player_list_flags row(s) (survivor already had flags)"
            )
        else:
            cursor.execute(
                f"UPDATE {core_table('player_list_flags')} SET UNIVERSAL_ID = %s WHERE UNIVERSAL_ID = %s",
                (keep_universal_id, remove_universal_id),
            )
            results.append(f"Updated {cursor.rowcount} rows in player_list_flags")

        # Reassign player_recommendations (also keyed by UNIVERSAL_ID text,
        # same "internal_<id>" / "external_<id>" format as player_list_flags
        # above). Unlike player_list_flags, this table is many-rows-per-player
        # by design (a player can have multiple recommendation submissions),
        # so a plain UPDATE is correct here — no dedupe/delete branch needed.
        # The column is schema-conditional (older tables may not have it),
        # so guard with the same recommendation_column_exists() check used
        # when building the player_recommendations SELECT elsewhere in this
        # file.
        if recommendation_column_exists("player_recommendations", "LINKED_UNIVERSAL_ID"):
            cursor.execute(
                f"UPDATE {core_table('player_recommendations')} SET LINKED_UNIVERSAL_ID = %s WHERE LINKED_UNIVERSAL_ID = %s",
                (keep_universal_id, remove_universal_id),
            )
            results.append(f"Updated {cursor.rowcount} rows in player_recommendations")

        # Delete the losing player's row now that everything referencing it
        # has been reassigned.
        cursor.execute(f"DELETE FROM {write_table('players')} WHERE {remove_condition}", remove_params)
        results.append(f"Deleted losing player record ({remove_universal_id})")

        conn.commit()

        return {
            "message": f"Successfully merged {remove_name or remove_universal_id} into {keep_name or keep_universal_id}",
            "target_player": keep_name,
            "results": results,
        }

    except HTTPException:
        if conn:
            conn.rollback()
        raise
    except Exception as e:
        if conn:
            conn.rollback()
        logging.exception(e)
        raise HTTPException(status_code=500, detail=f"Error merging players: {e}")
    finally:
        if conn:
            reset_ok = True
            try:
                if cursor:
                    cursor.execute("ALTER SESSION SET AUTOCOMMIT = TRUE")
            except Exception:
                # Don't let a reset failure mask the original error.
                reset_ok = False
            if reset_ok:
                conn.close()
            else:
                # PooledSnowflakeConnection.close() returns the underlying
                # connection to the pool rather than actually closing it, so
                # if we couldn't confirm AUTOCOMMIT was reset to TRUE, do NOT
                # let this connection go back into circulation — a stuck
                # AUTOCOMMIT=FALSE session handed to an unrelated future
                # request would silently accumulate uncommitted DML with no
                # commit. Bypass the pooling close() and shut the real
                # connection down instead.
                try:
                    real_conn = getattr(conn, "_real_conn", None)
                    if real_conn is not None:
                        real_conn.close()
                    else:
                        conn.close()
                except Exception:
                    pass


@app.get("/admin/detect-clashes")
@offload_read
def detect_data_clashes(
    current_user: User = Depends(get_current_user),
    max_results: int = 100,
    name_filter: str = None
):
    """Detect potential duplicate players and fixtures (admin only).
    Optional name_filter to search for specific player names."""
    if current_user.role != ROLE_ADMIN:
        raise HTTPException(status_code=403, detail="Admin access required")

    conn = None
    try:
        from rapidfuzz.distance import Levenshtein as levenshtein_module
        from collections import defaultdict

        conn = get_snowflake_connection()
        cursor = conn.cursor()

        player_clashes = []
        fixture_clashes = []

        # Detect player clashes - OPTIMIZED: compare across all clubs
        # Optional name filter for targeted search
        has_transfermarkt = has_column("players", "TRANSFERMARKT_LINK")
        transfermarkt_select = ", TRANSFERMARKT_LINK" if has_transfermarkt else ""

        if name_filter:
            cursor.execute(
                f"""
                SELECT
                    CAFC_PLAYER_ID,
                    PLAYERID,
                    PLAYERNAME,
                    SQUADNAME,
                    COALESCE(DATA_SOURCE, 'external') as DATA_SOURCE,
                    FIRSTNAME,
                    LASTNAME,
                    BIRTHDATE
                    {transfermarkt_select}
                FROM {read_table('players')}
                WHERE PLAYERNAME IS NOT NULL
                  AND PLAYERNAME ILIKE %s
                ORDER BY PLAYERNAME
            """,
                (f"%{name_filter}%",)
            )
        else:
            cursor.execute(
                f"""
                SELECT
                    CAFC_PLAYER_ID,
                    PLAYERID,
                    PLAYERNAME,
                    SQUADNAME,
                    COALESCE(DATA_SOURCE, 'external') as DATA_SOURCE,
                    FIRSTNAME,
                    LASTNAME,
                    BIRTHDATE
                    {transfermarkt_select}
                FROM {read_table('players')}
                WHERE PLAYERNAME IS NOT NULL
                ORDER BY PLAYERNAME
            """
            )
        players = cursor.fetchall()

        # Build a list of all players
        all_players = []
        for player in players:
            if has_transfermarkt:
                cafc_id, player_id, name, squad, data_source, firstname, lastname, birthdate, transfermarkt = player
            else:
                cafc_id, player_id, name, squad, data_source, firstname, lastname, birthdate = player
                transfermarkt = None
            all_players.append({
                "cafc_player_id": cafc_id,
                "player_id": player_id,
                "name": name,
                "squad": squad,
                "data_source": data_source,
                "firstname": firstname,
                "lastname": lastname,
                "birthdate": birthdate,
                "transfermarkt_link": transfermarkt,
            })

        # PRIORITY: First check for exact name duplicates (100% matches)
        # This ensures we catch obvious duplicates like "Scofield Lonmeni" x2
        from collections import defaultdict
        players_by_name = defaultdict(list)
        for p in all_players:
            normalized_name = (p["name"] or "").lower().strip()
            if normalized_name:
                players_by_name[normalized_name].append(p)

        # Find all exact name duplicates
        for name, name_players in players_by_name.items():
            if len(name_players) > 1:
                # Multiple players with exact same name - definitely a clash!
                for i, p1 in enumerate(name_players):
                    for p2 in name_players[i + 1:]:
                        # Skip if they're actually the same player (same IDs)
                        if (p1["cafc_player_id"] == p2["cafc_player_id"] and
                            p1["cafc_player_id"] is not None):
                            continue
                        if (p1["player_id"] == p2["player_id"] and
                            p1["player_id"] is not None):
                            continue

                        if p1["data_source"] != p2["data_source"]:
                            # Internal-vs-external duplicates are handled by
                            # the Internal Player Audit tab, not here.
                            continue

                        scored = score_player_match(
                            name_a=p1["name"], name_b=p2["name"],
                            dob_a=p1["birthdate"], dob_b=p2["birthdate"],
                            squad_a=p1["squad"], squad_b=p2["squad"],
                            transfermarkt_a=p1["transfermarkt_link"],
                            transfermarkt_b=p2["transfermarkt_link"],
                        )
                        confidence = scored["confidence"] if scored else "low"
                        evidence = scored["evidence"] if scored else ["Name exact"]

                        # Agent-portal manual entries (pre-Task-5) never
                        # collected squad, so exact-name external/external
                        # duplicates with no squad, DOB, or Transfermarkt
                        # evidence on either side land at "low" (either via
                        # score_player_match's squad-emptiness branch, or —
                        # for pairs it can't score at all — the "low"
                        # fallback above). That buries exactly the
                        # duplicates this tool exists to surface. Promote
                        # this narrow, evidence-free case to "medium" so it
                        # doesn't get lost at the bottom of the list or past
                        # max_results. Any other combination (internal
                        # pairs, or pairs with squad/DOB/Transfermarkt
                        # evidence on either side) is left untouched.
                        if (
                            confidence == "low"
                            and p1["data_source"] == "external"
                            and p2["data_source"] == "external"
                            and p1["birthdate"] is None
                            and p2["birthdate"] is None
                            and not (p1["transfermarkt_link"] or "").strip()
                            and not (p2["transfermarkt_link"] or "").strip()
                            and not (p1["squad"] or "").strip()
                            and not (p2["squad"] or "").strip()
                        ):
                            confidence = "medium"
                            evidence = ["Name exact, no squad on file"]

                        player_clashes.append({
                            "player1": {
                                "universal_id": get_player_universal_id({
                                    "CAFC_PLAYER_ID": p1["cafc_player_id"],
                                    "PLAYERID": p1["player_id"],
                                    "DATA_SOURCE": p1["data_source"],
                                }),
                                "cafc_player_id": p1["cafc_player_id"],
                                "player_id": p1["player_id"],
                                "name": p1["name"],
                                "firstname": p1["firstname"],
                                "lastname": p1["lastname"],
                                "data_source": p1["data_source"],
                            },
                            "player2": {
                                "universal_id": get_player_universal_id({
                                    "CAFC_PLAYER_ID": p2["cafc_player_id"],
                                    "PLAYERID": p2["player_id"],
                                    "DATA_SOURCE": p2["data_source"],
                                }),
                                "cafc_player_id": p2["cafc_player_id"],
                                "player_id": p2["player_id"],
                                "name": p2["name"],
                                "firstname": p2["firstname"],
                                "lastname": p2["lastname"],
                                "data_source": p2["data_source"],
                            },
                            "squad1": p1["squad"],
                            "squad2": p2["squad"],
                            "similarity": 100.0,
                            "confidence": confidence,
                            "evidence": evidence,
                            "clash_type": "player",
                        })

        # Now check for similar names (70-99% matches) if we haven't hit limit
        total_comparisons = 0
        max_comparisons = 50000  # Safety limit

        for i, p1 in enumerate(all_players):
            if len(player_clashes) >= max_results:
                break

            for p2 in all_players[i + 1:]:
                total_comparisons += 1
                if total_comparisons > max_comparisons:
                    break

                # Skip if comparing same player
                if (p1["cafc_player_id"] == p2["cafc_player_id"] and
                    p1["cafc_player_id"] is not None):
                    continue

                if (p1["player_id"] == p2["player_id"] and
                    p1["player_id"] is not None):
                    continue

                if p1["data_source"] != p2["data_source"]:
                    continue

                # Calculate Levenshtein distance
                name1 = (p1["name"] or "").lower().strip()
                name2 = (p2["name"] or "").lower().strip()

                if not name1 or not name2:
                    continue

                # Skip exact matches (already handled above)
                if name1 == name2:
                    continue

                # Quick length check for early exit
                len_diff = abs(len(name1) - len(name2))
                max_len = max(len(name1), len(name2))
                if len_diff / max_len > 0.3:  # If length difference > 30%, skip
                    continue

                dist = levenshtein_module.distance(name1, name2)
                similarity = (1 - (dist / max_len)) * 100 if max_len > 0 else 0

                # Flag if similarity > 70% AND < 100% (70-99% similar, not exact)
                if similarity > 70 and similarity < 100:
                    scored = score_player_match(
                        name_a=p1["name"], name_b=p2["name"],
                        dob_a=p1["birthdate"], dob_b=p2["birthdate"],
                        squad_a=p1["squad"], squad_b=p2["squad"],
                        transfermarkt_a=p1["transfermarkt_link"],
                        transfermarkt_b=p2["transfermarkt_link"],
                    )
                    if scored is None:
                        # Below every confidence threshold (e.g. fuzzy name
                        # 71-87% with no squad corroboration) — still surface
                        # it as low, matching this endpoint's existing
                        # behavior of showing all 70%+ matches.
                        confidence = "low"
                        evidence = [f"Fuzzy {round(similarity, 1)}%"]
                    else:
                        confidence = scored["confidence"]
                        evidence = scored["evidence"]

                    player_clashes.append({
                        "player1": {
                            "universal_id": get_player_universal_id({
                                "CAFC_PLAYER_ID": p1["cafc_player_id"],
                                "PLAYERID": p1["player_id"],
                                "DATA_SOURCE": p1["data_source"],
                            }),
                            "cafc_player_id": p1["cafc_player_id"],
                            "player_id": p1["player_id"],
                            "name": p1["name"],
                            "firstname": p1["firstname"],
                            "lastname": p1["lastname"],
                            "data_source": p1["data_source"],
                        },
                        "player2": {
                            "universal_id": get_player_universal_id({
                                "CAFC_PLAYER_ID": p2["cafc_player_id"],
                                "PLAYERID": p2["player_id"],
                                "DATA_SOURCE": p2["data_source"],
                            }),
                            "cafc_player_id": p2["cafc_player_id"],
                            "player_id": p2["player_id"],
                            "name": p2["name"],
                            "firstname": p2["firstname"],
                            "lastname": p2["lastname"],
                            "data_source": p2["data_source"],
                        },
                        "squad1": p1["squad"],
                        "squad2": p2["squad"],
                        "similarity": round(similarity, 1),
                        "confidence": confidence,
                        "evidence": evidence,
                        "clash_type": "player",
                    })

            if total_comparisons > max_comparisons:
                break

        # Annotate each player clash with whether both sides already have
        # their own scout reports — a caution signal (not a confidence
        # input) since merging two actively-reported players is higher risk.
        if player_clashes:
            all_ids = set()
            for clash in player_clashes:
                for side in ("player1", "player2"):
                    p = clash[side]
                    if p["data_source"] == "internal" and p["cafc_player_id"] is not None:
                        all_ids.add(("internal", p["cafc_player_id"]))
                    elif p["player_id"] is not None:
                        all_ids.add(("external", p["player_id"]))

            internal_ids = [pid for source, pid in all_ids if source == "internal"]
            external_ids = [pid for source, pid in all_ids if source == "external"]

            has_reports = set()
            if internal_ids:
                placeholders = ",".join(["%s"] * len(internal_ids))
                cursor.execute(
                    f"SELECT DISTINCT CAFC_PLAYER_ID FROM {core_table('scout_reports')} WHERE CAFC_PLAYER_ID IN ({placeholders})",
                    internal_ids,
                )
                for row in cursor.fetchall():
                    has_reports.add(("internal", row[0]))
            if external_ids:
                placeholders = ",".join(["%s"] * len(external_ids))
                cursor.execute(
                    f"SELECT DISTINCT PLAYER_ID FROM {core_table('scout_reports')} WHERE PLAYER_ID IN ({placeholders})",
                    external_ids,
                )
                for row in cursor.fetchall():
                    has_reports.add(("external", row[0]))

            def _player_has_reports(p):
                if p["data_source"] == "internal" and p["cafc_player_id"] is not None:
                    return ("internal", p["cafc_player_id"]) in has_reports
                if p["player_id"] is not None:
                    return ("external", p["player_id"]) in has_reports
                return False

            for clash in player_clashes:
                clash["both_have_reports"] = (
                    _player_has_reports(clash["player1"]) and _player_has_reports(clash["player2"])
                )

        # Detect fixture clashes - same teams on same date
        cursor.execute(
            f"""
            SELECT
                CAFC_MATCH_ID,
                ID,
                HOMESQUADNAME,
                AWAYSQUADNAME,
                SCHEDULEDDATE,
                DATA_SOURCE
            FROM {read_table('matches')}
            ORDER BY SCHEDULEDDATE, HOMESQUADNAME, AWAYSQUADNAME
        """
        )
        matches = cursor.fetchall()

        # Group by home team, away team, and date
        matches_by_key = defaultdict(list)
        for match in matches:
            cafc_id, match_id, home, away, date, data_source = match
            key = (home, away, str(date))
            matches_by_key[key].append(
                {
                    "cafc_match_id": cafc_id,
                    "match_id": match_id,
                    "home": home,
                    "away": away,
                    "date": str(date),
                    "data_source": data_source,
                }
            )

        # Find duplicates
        for key, key_matches in matches_by_key.items():
            if len(key_matches) > 1:
                # Multiple matches with same teams and date
                for i, m1 in enumerate(key_matches):
                    for m2 in key_matches[i + 1 :]:
                        fixture_clashes.append(
                            {
                                "match1": {
                                    "universal_id": get_match_universal_id(
                                        {
                                            "CAFC_MATCH_ID": m1["cafc_match_id"],
                                            "ID": m1["match_id"],
                                            "DATA_SOURCE": m1["data_source"],
                                        }
                                    ),
                                    "cafc_match_id": m1["cafc_match_id"],
                                    "match_id": m1["match_id"],
                                    "home": m1["home"],
                                    "away": m1["away"],
                                    "date": m1["date"],
                                    "data_source": m1["data_source"],
                                },
                                "match2": {
                                    "universal_id": get_match_universal_id(
                                        {
                                            "CAFC_MATCH_ID": m2["cafc_match_id"],
                                            "ID": m2["match_id"],
                                            "DATA_SOURCE": m2["data_source"],
                                        }
                                    ),
                                    "cafc_match_id": m2["cafc_match_id"],
                                    "match_id": m2["match_id"],
                                    "home": m2["home"],
                                    "away": m2["away"],
                                    "date": m2["date"],
                                    "data_source": m2["data_source"],
                                },
                                "clash_type": "fixture",
                            }
                        )

        return {
            "player_clashes": player_clashes,
            "fixture_clashes": fixture_clashes,
            "total_clashes": len(player_clashes) + len(fixture_clashes),
            "debug_info": {
                "total_players_checked": len(all_players),
                "total_comparisons_made": total_comparisons,
                "hit_comparison_limit": total_comparisons >= max_comparisons,
                "hit_result_limit": len(player_clashes) >= max_results,
            }
        }

    except Exception as e:
        logging.exception(e)
        raise HTTPException(status_code=500, detail=f"Error detecting clashes: {e}")
    finally:
        if conn:
            conn.close()


@app.get("/admin/check-player-duplicates")
@offload_read
def check_player_duplicates(
    name: str,
    current_user: User = Depends(get_current_user)
):
    """Check if a specific player name has duplicates in the database"""
    if current_user.role != ROLE_ADMIN:
        raise HTTPException(status_code=403, detail="Admin access required")

    conn = None
    try:
        conn = get_snowflake_connection()
        cursor = conn.cursor()

        cursor.execute(
            f"""
            SELECT CAFC_PLAYER_ID, PLAYERID, PLAYERNAME, SQUADNAME, DATA_SOURCE
            FROM {read_table('players')}
            WHERE TRANSLATE(NORMALIZE_TEXT_UDF(PLAYERNAME), 'łđøħı', 'ldohi') ILIKE %s
            ORDER BY PLAYERNAME
            """,
            (f"%{search_text(name)}%",)
        )

        players = cursor.fetchall()

        result = []
        for row in players:
            cafc_id, player_id, pname, squad, source = row
            result.append({
                "cafc_player_id": cafc_id,
                "player_id": player_id,
                "name": pname,
                "squad": squad,
                "data_source": source,
                "universal_id": get_player_universal_id({
                    "CAFC_PLAYER_ID": cafc_id,
                    "PLAYERID": player_id,
                    "DATA_SOURCE": source
                })
            })

        return {
            "search": name,
            "count": len(result),
            "players": result
        }

    except Exception as e:
        logging.exception(e)
        raise HTTPException(status_code=500, detail=f"Error: {e}")
    finally:
        if conn:
            conn.close()


@app.get("/admin/internal-player-audit")
@offload_read
def internal_player_audit(
    page: int = 1,
    limit: int = 50,
    confidence: str = "all",
    name: Optional[str] = None,
    squad: Optional[str] = None,
    current_user: User = Depends(get_current_user),
):
    """Internal-first duplicate audit: internal anchors with ranked external candidates."""
    if current_user.role != ROLE_ADMIN:
        raise HTTPException(status_code=403, detail="Admin access required")

    if page < 1:
        page = 1
    if limit < 1:
        limit = 1
    if limit > 200:
        limit = 200

    allowed_confidence = {"all", "high", "medium", "low"}
    confidence = (confidence or "all").lower()
    if confidence not in allowed_confidence:
        raise HTTPException(
            status_code=400,
            detail="confidence must be one of: all, high, medium, low",
        )

    conn = None
    try:
        from rapidfuzz.distance import Levenshtein as levenshtein_module

        conn = get_snowflake_connection()
        cursor = conn.cursor()

        # Pull internal anchors (manual/internal records)
        params = []
        internal_filters = ["CAFC_PLAYER_ID IS NOT NULL", "PLAYERID IS NULL"]
        if name:
            internal_filters.append("TRANSLATE(NORMALIZE_TEXT_UDF(PLAYERNAME), 'łđøħı', 'ldohi') ILIKE %s")
            params.append(f"%{search_text(name)}%")
        if squad:
            internal_filters.append("TRANSLATE(NORMALIZE_TEXT_UDF(COALESCE(SQUADNAME, '')), 'łđøħı', 'ldohi') ILIKE %s")
            params.append(f"%{search_text(squad)}%")

        cursor.execute(
            f"""
            SELECT
                CAFC_PLAYER_ID,
                PLAYERNAME,
                FIRSTNAME,
                LASTNAME,
                BIRTHDATE,
                SQUADNAME,
                POSITION,
                COALESCE(DATA_SOURCE, 'internal') as DATA_SOURCE
            FROM {read_table('players')}
            WHERE {' AND '.join(internal_filters)}
            ORDER BY PLAYERNAME, CAFC_PLAYER_ID
        """,
            params,
        )
        internal_rows = cursor.fetchall()

        # Pull external candidates once
        external_params = []
        external_filters = ["PLAYERID IS NOT NULL", "COALESCE(DATA_SOURCE, 'external') = 'external'"]
        if name:
            external_filters.append("TRANSLATE(NORMALIZE_TEXT_UDF(PLAYERNAME), 'łđøħı', 'ldohi') ILIKE %s")
            external_params.append(f"%{search_text(name)}%")
        if squad:
            external_filters.append("TRANSLATE(NORMALIZE_TEXT_UDF(COALESCE(SQUADNAME, '')), 'łđøħı', 'ldohi') ILIKE %s")
            external_params.append(f"%{search_text(squad)}%")

        cursor.execute(
            f"""
            SELECT
                PLAYERID,
                PLAYERNAME,
                FIRSTNAME,
                LASTNAME,
                BIRTHDATE,
                SQUADNAME,
                POSITION,
                COALESCE(DATA_SOURCE, 'external') as DATA_SOURCE
            FROM {read_table('players')}
            WHERE {' AND '.join(external_filters)}
            ORDER BY PLAYERNAME, PLAYERID
        """,
            external_params,
        )
        external_rows = cursor.fetchall()

        # Build fast lookup buckets for external rows by normalized name
        by_exact_name: Dict[str, list] = {}
        for ext in external_rows:
            ext_name = normalize_text(ext[1] or "")
            if not ext_name:
                continue
            by_exact_name.setdefault(ext_name, []).append(ext)

        def score_candidate(internal_row, external_row):
            scored = score_player_match(
                name_a=internal_row[1],
                name_b=external_row[1],
                dob_a=internal_row[4],
                dob_b=external_row[4],
                squad_a=internal_row[5],
                squad_b=external_row[5],
            )
            if scored is None:
                return None

            return {
                "external": {
                    "player_id": external_row[0],
                    "player_name": external_row[1],
                    "first_name": external_row[2],
                    "last_name": external_row[3],
                    "birth_date": external_row[4].isoformat() if external_row[4] else None,
                    "squad_name": external_row[5],
                    "position": external_row[6],
                    "data_source": external_row[7],
                    "universal_id": f"external_{external_row[0]}",
                },
                "confidence": scored["confidence"],
                "name_similarity": scored["name_similarity"],
                "squad_similarity": scored["squad_similarity"],
                "evidence": scored["evidence"],
            }

        confidence_rank = {"high": 3, "medium": 2, "low": 1}
        items = []
        summary_counts = {"high": 0, "medium": 0, "low": 0}
        unresolved_count = 0

        # Precompute normalized external keys for low-confidence pass
        external_for_fuzzy = [
            {
                "row": ext,
                "name_norm": normalize_text(ext[1] or ""),
                "squad_norm": normalize_text(ext[5] or ""),
            }
            for ext in external_rows
        ]

        for internal in internal_rows:
            internal_name_norm = normalize_text(internal[1] or "")
            internal_squad_norm = normalize_text(internal[5] or "")

            # Candidate pool:
            # 1) exact normalized name matches
            # 2) for low confidence: near-name + same/near squad across externals
            candidate_rows = list(by_exact_name.get(internal_name_norm, []))

            if internal_squad_norm:
                for ext_item in external_for_fuzzy:
                    if ext_item["row"] in candidate_rows:
                        continue
                    if not ext_item["name_norm"]:
                        continue

                    max_len_name = max(len(internal_name_norm), len(ext_item["name_norm"]), 1)
                    name_dist = levenshtein_module.distance(internal_name_norm, ext_item["name_norm"])
                    name_similarity = (1 - (name_dist / max_len_name)) * 100
                    if name_similarity < 88:
                        continue

                    max_len_squad = max(len(internal_squad_norm), len(ext_item["squad_norm"]), 1)
                    squad_dist = levenshtein_module.distance(internal_squad_norm, ext_item["squad_norm"])
                    squad_similarity = (1 - (squad_dist / max_len_squad)) * 100
                    if internal_squad_norm == ext_item["squad_norm"] or squad_similarity >= 90:
                        candidate_rows.append(ext_item["row"])

            candidate_matches = []
            for external in candidate_rows:
                scored = score_candidate(internal, external)
                if scored:
                    candidate_matches.append(scored)

            candidate_matches.sort(
                key=lambda c: (
                    confidence_rank[c["confidence"]],
                    c["name_similarity"],
                    c["squad_similarity"],
                    c["external"]["player_name"] or "",
                ),
                reverse=True,
            )

            if not candidate_matches:
                unresolved_count += 1
                continue

            best_conf = candidate_matches[0]["confidence"]
            if confidence != "all" and best_conf != confidence:
                continue

            summary_counts[best_conf] += 1
            items.append(
                {
                    "internal_player": {
                        "cafc_player_id": internal[0],
                        "player_name": internal[1],
                        "first_name": internal[2],
                        "last_name": internal[3],
                        "birth_date": internal[4].isoformat() if internal[4] else None,
                        "squad_name": internal[5],
                        "position": internal[6],
                        "data_source": internal[7],
                        "universal_id": f"internal_{internal[0]}",
                    },
                    "best_confidence": best_conf,
                    "candidate_count": len(candidate_matches),
                    "candidates": candidate_matches[:5],  # keep payload practical
                }
            )

        items.sort(
            key=lambda i: (
                confidence_rank[i["best_confidence"]],
                i["internal_player"]["player_name"] or "",
                i["internal_player"]["cafc_player_id"],
            ),
            reverse=True,
        )

        total = len(items)
        start = (page - 1) * limit
        end = start + limit
        paginated = items[start:end]

        return {
            "items": paginated,
            "summary": {
                "high": summary_counts["high"],
                "medium": summary_counts["medium"],
                "low": summary_counts["low"],
                "unresolved": unresolved_count,
                "total_candidates": total,
                "last_scan_at": datetime.utcnow().isoformat(),
            },
            "page": page,
            "limit": limit,
            "total": total,
            "total_pages": (total + limit - 1) // limit if limit else 1,
        }
    except HTTPException:
        raise
    except Exception as e:
        logging.exception(e)
        raise HTTPException(status_code=500, detail=f"Error running internal player audit: {e}")
    finally:
        if conn:
            conn.close()


@app.post("/admin/internal-player-audit/bulk-merge")
async def internal_player_audit_bulk_merge(
    dry_run: bool = True,
    current_user: User = Depends(get_current_user),
):
    """Merge every internal anchor whose best candidate is High or Medium
    confidence, always keeping the EXTERNAL record as survivor. Internal
    anchors with more than one Medium-confidence candidate are skipped as
    ambiguous. Set dry_run=false to actually perform the merges; dry_run=true
    (default) returns the pair list without writing anything, for the
    confirmation-modal preview. (admin only)"""
    if current_user.role != ROLE_ADMIN:
        raise HTTPException(status_code=403, detail="Admin access required")

    conn = None
    try:
        conn = get_snowflake_connection()
        cursor = conn.cursor()

        cursor.execute(
            f"""
            SELECT CAFC_PLAYER_ID, PLAYERNAME, FIRSTNAME, LASTNAME, BIRTHDATE, SQUADNAME, POSITION,
                   COALESCE(DATA_SOURCE, 'internal') as DATA_SOURCE
            FROM {read_table('players')}
            WHERE CAFC_PLAYER_ID IS NOT NULL AND PLAYERID IS NULL
            ORDER BY PLAYERNAME, CAFC_PLAYER_ID
            """
        )
        internal_rows = cursor.fetchall()

        cursor.execute(
            f"""
            SELECT PLAYERID, PLAYERNAME, FIRSTNAME, LASTNAME, BIRTHDATE, SQUADNAME, POSITION,
                   COALESCE(DATA_SOURCE, 'external') as DATA_SOURCE
            FROM {read_table('players')}
            WHERE PLAYERID IS NOT NULL AND COALESCE(DATA_SOURCE, 'external') = 'external'
            ORDER BY PLAYERNAME, PLAYERID
            """
        )
        external_rows = cursor.fetchall()

        by_exact_name: Dict[str, list] = {}
        for ext in external_rows:
            ext_name = dd_normalize_text(ext[1] or "")
            if ext_name:
                by_exact_name.setdefault(ext_name, []).append(ext)

        confidence_rank = {"high": 3, "medium": 2, "low": 1}
        pairs = []
        skipped = []

        for internal in internal_rows:
            internal_name_norm = dd_normalize_text(internal[1] or "")
            candidate_rows = by_exact_name.get(internal_name_norm, [])

            scored_candidates = []
            for external in candidate_rows:
                scored = score_player_match(
                    name_a=internal[1], name_b=external[1],
                    dob_a=internal[4], dob_b=external[4],
                    squad_a=internal[5], squad_b=external[5],
                )
                if scored and scored["confidence"] in ("high", "medium"):
                    scored_candidates.append((scored, external))

            if not scored_candidates:
                continue

            scored_candidates.sort(key=lambda sc: confidence_rank[sc[0]["confidence"]], reverse=True)
            best_confidence = scored_candidates[0][0]["confidence"]
            same_tier = [sc for sc in scored_candidates if sc[0]["confidence"] == best_confidence]

            if len(same_tier) > 1:
                skipped.append({
                    "internal_universal_id": f"internal_{internal[0]}",
                    "internal_name": internal[1],
                    "reason": f"Ambiguous: {len(same_tier)} candidates tied at {best_confidence} confidence",
                })
                continue

            external = same_tier[0][1]
            pairs.append({
                "internal_universal_id": f"internal_{internal[0]}",
                "internal_name": internal[1],
                "external_universal_id": f"external_{external[0]}",
                "external_name": external[1],
                "confidence": best_confidence,
            })

        # Second ambiguity pass: the loop above only catches one internal
        # anchor having multiple tied candidates. It does not catch the
        # reverse collision — two DIFFERENT internal anchors each
        # independently landing on the SAME external candidate as their
        # single best match. Since merges always keep the external record
        # as survivor, letting both proceed would delete both internal
        # players into one external row (a silent double-collapse). Move
        # every pair sharing a contested external_universal_id into
        # `skipped` before the dry_run/live branch so the dry-run preview
        # and the live run agree on what will/won't be merged.
        external_id_counts: Dict[str, int] = {}
        for pair in pairs:
            external_id_counts[pair["external_universal_id"]] = (
                external_id_counts.get(pair["external_universal_id"], 0) + 1
            )
        contested_external_ids = {
            ext_id for ext_id, count in external_id_counts.items() if count > 1
        }
        if contested_external_ids:
            still_ok = []
            for pair in pairs:
                if pair["external_universal_id"] in contested_external_ids:
                    n = external_id_counts[pair["external_universal_id"]]
                    skipped.append({
                        "internal_universal_id": pair["internal_universal_id"],
                        "internal_name": pair["internal_name"],
                        "reason": (
                            f"Ambiguous: {n} internal anchors matched to the same "
                            f"external candidate ({pair['external_name']})"
                        ),
                    })
                else:
                    still_ok.append(pair)
            pairs = still_ok

        if dry_run:
            return {
                "dry_run": True,
                "merged_count": 0,
                "pairs": pairs,
                "skipped": skipped,
                "failed": [],
            }

        merged_count = 0
        failed = []
        for pair in pairs:
            # Reuse the exact same merge logic as the per-row Review modal
            # (Task 3's merge_players) instead of reimplementing reassignment
            # and deletion here — merge_players is a plain async function,
            # directly callable in-process, so this is a normal function
            # call, not an HTTP round-trip.
            try:
                await merge_players(
                    keep_universal_id=pair["external_universal_id"],
                    remove_universal_id=pair["internal_universal_id"],
                    current_user=current_user,
                )
                merged_count += 1
            except HTTPException as e:
                failed.append({
                    "internal_universal_id": pair["internal_universal_id"],
                    "external_universal_id": pair["external_universal_id"],
                    "error": e.detail,
                })
            except Exception as e:
                failed.append({
                    "internal_universal_id": pair["internal_universal_id"],
                    "external_universal_id": pair["external_universal_id"],
                    "error": str(e),
                })

        return {
            "dry_run": False,
            "merged_count": merged_count,
            "pairs": pairs,
            "skipped": skipped,
            "failed": failed,
        }

    except HTTPException:
        raise
    except Exception as e:
        logging.exception(e)
        raise HTTPException(status_code=500, detail=f"Error running bulk merge: {e}")
    finally:
        if conn:
            conn.close()


@app.post("/admin/merge-duplicate-match")
async def merge_duplicate_match(
    keep_match_universal_id: str,
    remove_match_universal_id: str,
    current_user: User = Depends(get_current_user),
):
    """Merge duplicate match records (admin only)"""
    if current_user.role != ROLE_ADMIN:
        raise HTTPException(status_code=403, detail="Admin access required")

    conn = None
    try:
        conn = get_snowflake_connection()
        cursor = conn.cursor()

        # Parse universal IDs
        keep_condition, keep_params = resolve_match_lookup(keep_match_universal_id)
        remove_condition, remove_params = resolve_match_lookup(remove_match_universal_id)

        # Get the match to keep
        cursor.execute(
            f"SELECT CAFC_MATCH_ID, ID, HOMESQUADNAME, AWAYSQUADNAME FROM {read_table('matches')} WHERE {keep_condition}",
            keep_params,
        )
        keep_match = cursor.fetchone()
        if not keep_match:
            raise HTTPException(status_code=404, detail="Target match not found")

        keep_cafc_id, keep_id, home, away = keep_match

        # Get the match to remove
        cursor.execute(
            f"SELECT CAFC_MATCH_ID, ID FROM {read_table('matches')} WHERE {remove_condition}",
            remove_params,
        )
        remove_match = cursor.fetchone()
        if not remove_match:
            raise HTTPException(status_code=404, detail="Match to remove not found")

        remove_cafc_id, remove_id = remove_match

        results = []

        # Update scout reports - handle both CAFC_MATCH_ID and MATCH_ID
        if remove_cafc_id:
            cursor.execute(
                f"""
                UPDATE {core_table('scout_reports')}
                SET MATCH_ID = %s
                WHERE MATCH_ID = %s
            """,
                (keep_cafc_id if keep_cafc_id else keep_id, remove_cafc_id),
            )
            results.append(f"Updated {cursor.rowcount} scout reports (CAFC)")

        if remove_id:
            cursor.execute(
                f"""
                UPDATE {core_table('scout_reports')}
                SET MATCH_ID = %s
                WHERE MATCH_ID = %s
            """,
                (keep_cafc_id if keep_cafc_id else keep_id, remove_id),
            )
            results.append(f"Updated {cursor.rowcount} scout reports (external)")

        # Delete the duplicate match
        cursor.execute(f"DELETE FROM {read_table('matches')} WHERE {remove_condition}", remove_params)
        results.append(f"Deleted duplicate match")

        conn.commit()

        return {
            "message": f"Successfully merged match: {home} vs {away}",
            "results": results,
        }

    except HTTPException:
        raise
    except Exception as e:
        if conn:
            conn.rollback()
        logging.exception(e)
        raise HTTPException(status_code=500, detail=f"Error merging matches: {e}")
    finally:
        if conn:
            conn.close()


@app.post("/admin/delete-duplicate")
async def delete_duplicate(
    entity_type: str,
    universal_id: str,
    current_user: User = Depends(get_current_user),
):
    """Delete a duplicate player or match (admin only)"""
    if current_user.role != ROLE_ADMIN:
        raise HTTPException(status_code=403, detail="Admin access required")

    if entity_type not in ["player", "match"]:
        raise HTTPException(
            status_code=400, detail="entity_type must be 'player' or 'match'"
        )

    if WRITES_TO_CORE:
        # Legacy-only tool: it DELETEs through the compat layer, which is a
        # view over canonical CORE post-cutover. Canonical duplicates are
        # merged with the platform tooling (merge.py) instead.
        raise HTTPException(
            status_code=410,
            detail=(
                "Deleting players/matches is retired post-cutover. Use the "
                "data platform's merge tooling for canonical duplicates."
            ),
        )

    conn = None
    try:
        conn = get_snowflake_connection()
        cursor = conn.cursor()

        if entity_type == "player":
            condition, params = resolve_player_lookup(universal_id)

            # Check if player has any reports. scout_reports has no
            # DATA_SOURCE column — internal players link via CAFC_PLAYER_ID,
            # external via PLAYER_ID.
            if universal_id.startswith("internal_"):
                report_check = "sr.CAFC_PLAYER_ID = %s"
            else:
                report_check = "sr.PLAYER_ID = %s"
            cursor.execute(
                f"""
                SELECT COUNT(*) FROM {core_table('scout_reports')} sr
                WHERE {report_check}
            """,
                params[:1],
            )
            report_count = cursor.fetchone()[0]

            if report_count > 0:
                raise HTTPException(
                    status_code=400,
                    detail=f"Cannot delete player with {report_count} associated reports. Use merge instead.",
                )

            # Delete player
            cursor.execute(f"DELETE FROM {read_table('players')} WHERE {condition}", params)
            deleted_count = cursor.rowcount

        else:  # match
            condition, params = resolve_match_lookup(universal_id)

            # Check if match has any reports
            cursor.execute(
                f"""
                SELECT COUNT(*) FROM {core_table('scout_reports')}
                WHERE MATCH_ID IN (
                    SELECT COALESCE(CAFC_MATCH_ID, ID) FROM {read_table('matches')} WHERE {condition}
                )
            """,
                params,
            )
            report_count = cursor.fetchone()[0]

            if report_count > 0:
                raise HTTPException(
                    status_code=400,
                    detail=f"Cannot delete match with {report_count} associated reports. Use merge instead.",
                )

            # Delete match
            cursor.execute(f"DELETE FROM {read_table('matches')} WHERE {condition}", params)
            deleted_count = cursor.rowcount

        conn.commit()

        return {
            "message": f"Successfully deleted {entity_type}",
            "deleted_count": deleted_count,
        }

    except HTTPException:
        raise
    except Exception as e:
        if conn:
            conn.rollback()
        logging.exception(e)
        raise HTTPException(status_code=500, detail=f"Error deleting {entity_type}: {e}")
    finally:
        if conn:
            conn.close()


@app.post("/players")
async def add_player(player: Player, current_user: User = Depends(get_current_user)):
    """Add a manual player to the database with separate ID system"""
    conn = None
    try:
        conn = get_snowflake_connection()
        cursor = conn.cursor()

        # Create combined player name from first and last name
        player_name = f"{player.firstName} {player.lastName}".strip()

        # Check for duplicate players by name and team (across both manual and external)
        cursor.execute(
            f"""
            SELECT CAFC_PLAYER_ID, PLAYERID, PLAYERNAME, DATA_SOURCE FROM {read_table('players')}
            WHERE PLAYERNAME = %s AND SQUADNAME = %s
        """,
            (player_name, player.squadName),
        )
        existing = cursor.fetchone()

        if existing:
            cafc_id, external_id, name, data_source = existing
            universal_id = get_player_universal_id(
                {
                    "CAFC_PLAYER_ID": cafc_id,
                    "PLAYERID": external_id,
                    "DATA_SOURCE": data_source,
                }
            )
            return {
                "message": "Player already exists",
                "existing_player": {
                    "cafc_player_id": cafc_id,
                    "external_player_id": external_id,
                    "player_name": name,
                    "data_source": data_source,
                    "universal_id": universal_id,
                },
                "note": f"Use existing {data_source} player with universal ID: {universal_id}",
            }

        # Parse birth date string to date object
        birth_date_obj = None
        if player.birthDate:
            try:
                from datetime import datetime

                birth_date_obj = datetime.strptime(player.birthDate, "%Y-%m-%d").date()
            except ValueError:
                raise HTTPException(
                    status_code=400, detail="Invalid birth date format. Use YYYY-MM-DD"
                )

        if WRITES_TO_CORE:
            # Mint a canonical player (same shape as the platform's mint.py):
            # CORE sequence + PLAYERS row + a MANUAL identity row. The player
            # surfaces through APP_COMPAT.players as DATA_SOURCE='internal'
            # with PLAYERID NULL, matching the legacy manual-player contract.
            # POSITION/SQUADNAME have no canonical home for manual players yet
            # (context columns are derived from provider iteration data) — see
            # REFACTOR_BACKLOG.md.
            cursor.execute("SELECT CAFC_DB.CORE.CAFC_PLAYER_ID_SEQ.NEXTVAL")
            cafc_player_id = cursor.fetchone()[0]
            cursor.execute(
                """
                INSERT INTO CAFC_DB.CORE.PLAYERS
                  (CAFC_PLAYER_ID, DISPLAY_NAME, COMMON_NAME, FIRST_NAME,
                   LAST_NAME, BIRTH_DATE, CREATED_FROM_SOURCE)
                VALUES (%s, %s, %s, %s, %s, %s, 'MANUAL')
                """,
                (
                    cafc_player_id,
                    player_name,
                    player_name,
                    player.firstName,
                    player.lastName,
                    birth_date_obj,
                ),
            )
            cursor.execute(
                """
                INSERT INTO CAFC_DB.CORE.PLAYER_IDENTITIES
                  (CAFC_PLAYER_ID, SOURCE_SYSTEM, SOURCE_PLAYER_ID,
                   SOURCE_CONTEXT, SOURCE_NAME, SOURCE_BIRTH_DATE,
                   MATCH_CONFIDENCE, IS_PRIMARY)
                VALUES (%s, 'MANUAL', %s, 'recruitment-app add-player', %s, %s, 100, TRUE)
                """,
                (cafc_player_id, f"app_{cafc_player_id}", player_name, birth_date_obj),
            )
        else:
            # Get next CAFC ID for manual player using sequence
            cursor.execute("SELECT manual_player_seq.NEXTVAL")
            cafc_player_id = cursor.fetchone()[0]

            # Insert manual player with CAFC_PLAYER_ID, PLAYERID stays NULL.
            # Legacy (non-CORE) path only — CORE mode mints above.
            cursor.execute(
                f"""
                INSERT INTO {write_table('players')} (
                    FIRSTNAME, LASTNAME, PLAYERNAME, BIRTHDATE, SQUADNAME, POSITION,
                    CAFC_PLAYER_ID, DATA_SOURCE
                ) VALUES (%s, %s, %s, %s, %s, %s, %s, %s)
                """,
                (
                    player.firstName,
                    player.lastName,
                    player_name,
                    birth_date_obj,
                    player.squadName,
                    player.position,
                    cafc_player_id,
                    "internal",
                ),
            )
        conn.commit()

        universal_id = f"internal_{cafc_player_id}"

        return {
            "message": "Internal player added successfully",
            "player": player,
            "cafc_player_id": cafc_player_id,
            "universal_id": universal_id,
            "data_source": "internal",
            "note": "This player has a separate ID space from external players - zero collision risk",
        }
    except HTTPException:
        if conn:
            conn.rollback()
        raise
    except Exception as e:
        if conn:
            conn.rollback()
        logging.exception(e)
        raise HTTPException(status_code=500, detail=f"Error adding manual player: {e}")
    finally:
        if conn:
            conn.close()


@app.get("/players/by-cafc-id/{cafc_player_id}")
@offload_read
def get_player_by_cafc_id(
    cafc_player_id: int, current_user: User = Depends(get_current_user)
):
    """Get player by CAFC Player ID (internal stable ID)"""
    conn = None
    try:
        conn = get_snowflake_connection()
        cursor = conn.cursor()

        # Check if CAFC_PLAYER_ID column exists (using cached schema)
        has_cafc_id = has_column("players", "CAFC_PLAYER_ID")

        if not has_cafc_id:
            raise HTTPException(
                status_code=400,
                detail="CAFC Player ID system not set up yet. Contact admin.",
            )

        # Get player by CAFC_PLAYER_ID
        cursor.execute(
            f"""
            SELECT CAFC_PLAYER_ID, PLAYERID, FIRSTNAME, LASTNAME, PLAYERNAME, 
                   BIRTHDATE, SQUADNAME, POSITION
            FROM {read_table('players')} 
            WHERE CAFC_PLAYER_ID = %s
        """,
            (cafc_player_id,),
        )

        player_data = cursor.fetchone()
        if not player_data:
            raise HTTPException(status_code=404, detail="Player not found")

        return {
            "cafc_player_id": player_data[0],
            "external_player_id": player_data[1],  # Data provider ID
            "firstName": player_data[2],
            "lastName": player_data[3],
            "playerName": player_data[4],
            "birthDate": player_data[5],
            "squadName": player_data[6],
            "position": player_data[7],
        }

    except HTTPException:
        raise
    except Exception as e:
        logging.exception(e)
        raise HTTPException(status_code=500, detail=f"Error fetching player: {e}")
    finally:
        if conn:
            conn.close()


@app.get("/")
async def read_root():
    return {"message": "Welcome to the Football Recruitment Platform API"}


@app.get("/players/search")
@offload_read
def search_players(query: str, limit: int = 10, offset: int = 0, current_user: User = Depends(get_current_user)):
    """Search players with support for CAFC_PLAYER_ID system and accent-insensitive matching

    Uses Snowflake NORMALIZE_TEXT_UDF() for accent-insensitive search.
    This automatically handles all Unicode diacritics without hardcoded mappings.
    """
    conn = None
    try:
        conn = get_snowflake_connection()
        cursor = conn.cursor()

        # Check if CAFC_PLAYER_ID column exists (using cached schema)
        has_cafc_id = has_column("players", "CAFC_PLAYER_ID")

        # Clean up and normalize the query client-side
        query = query.strip()
        if not query:
            return []

        # Normalize search term client-side to match UDF behavior
        normalized_query = search_text(query)
        search_pattern = f"%{normalized_query}%"

        # Use Snowflake's NORMALIZE_TEXT_UDF() for accent-insensitive matching
        # This works for ALL Unicode characters (Róbert=Robert, José=Jose, etc.)
        # Order by relevance: exact matches first, then prefix matches, then any match
        # Fetch one extra row to determine if there are more results
        fetch_limit = limit + 1

        if has_cafc_id:
            cursor.execute(
                f"""
                SELECT CAFC_PLAYER_ID, PLAYERID, PLAYERNAME, POSITION, SQUADNAME, DATA_SOURCE, BIRTHDATE
                FROM {read_table('players')}
                WHERE TRANSLATE(NORMALIZE_TEXT_UDF(PLAYERNAME), 'łđøħı', 'ldohi') ILIKE %s
                ORDER BY
                    CASE
                        WHEN TRANSLATE(NORMALIZE_TEXT_UDF(PLAYERNAME), 'łđøħı', 'ldohi') = %s THEN 1
                        WHEN TRANSLATE(NORMALIZE_TEXT_UDF(PLAYERNAME), 'łđøħı', 'ldohi') ILIKE %s THEN 2
                        ELSE 3
                    END,
                    PLAYERNAME, CAFC_PLAYER_ID, PLAYERID
                LIMIT %s OFFSET %s
            """,
                (search_pattern, normalized_query, normalized_query + '%', fetch_limit, offset),
            )
        else:
            cursor.execute(
                f"""
                SELECT NULL as CAFC_PLAYER_ID, PLAYERID, PLAYERNAME, POSITION, SQUADNAME, 'external' as DATA_SOURCE, BIRTHDATE
                FROM {read_table('players')}
                WHERE TRANSLATE(NORMALIZE_TEXT_UDF(PLAYERNAME), 'łđøħı', 'ldohi') ILIKE %s
                ORDER BY
                    CASE
                        WHEN TRANSLATE(NORMALIZE_TEXT_UDF(PLAYERNAME), 'łđøħı', 'ldohi') = %s THEN 1
                        WHEN TRANSLATE(NORMALIZE_TEXT_UDF(PLAYERNAME), 'łđøħı', 'ldohi') ILIKE %s THEN 2
                        ELSE 3
                    END,
                    PLAYERNAME, PLAYERID
                LIMIT %s OFFSET %s
            """,
                (search_pattern, normalized_query, normalized_query + '%', fetch_limit, offset),
            )

        rows = cursor.fetchall()
        has_more = len(rows) > limit
        players = rows[:limit]  # Trim the extra row
        player_list = []

        # Process results
        for row in players:
            player_name = row[2]
            if player_name:
                # Generate universal_id using the helper function
                player_row = {
                    "CAFC_PLAYER_ID": row[0],
                    "PLAYERID": row[1],
                    "DATA_SOURCE": row[5],
                }
                universal_id = get_player_universal_id(player_row)

                # Calculate age from birthdate
                age = None
                birthdate = row[6]
                if birthdate:
                    from datetime import date
                    try:
                        if isinstance(birthdate, str):
                            birthdate = date.fromisoformat(birthdate.split('T')[0])
                        today = date.today()
                        age = today.year - birthdate.year - ((today.month, today.day) < (birthdate.month, birthdate.day))
                    except:
                        age = None

                player_data = {
                    "player_id": row[
                        1
                    ],  # External player ID (backwards compatibility)
                    "cafc_player_id": row[
                        0
                    ],  # Internal stable ID (None if not set up)
                    "universal_id": universal_id,  # New universal ID format
                    "player_name": player_name,
                    "position": row[3],
                    "squad_name": row[4],
                    "data_source": row[5],
                    "age": age,
                }
                player_list.append(player_data)

        return {"players": player_list, "has_more": has_more, "offset": offset}

    except Exception as e:
        print(f"❌ ERROR in /players/search: {type(e).__name__}: {str(e)}")
        import traceback
        traceback.print_exc()
        logging.exception(e)
        raise HTTPException(status_code=500, detail=f"Error searching players: {e}")
    finally:
        if conn:
            conn.close()


@app.post("/scout_reports")
async def create_scout_report(
    report: ScoutReport,
    request: Request,
    current_user: User = Depends(get_current_user),
):
    print(f"🔍 DEBUG: Scout report creation started")
    print(f"🔍 DEBUG: player_id={report.player_id}, reportType={report.reportType}")

    conn = None
    try:
        conn = get_snowflake_connection()
        cursor = conn.cursor()
        conn.autocommit = False

        report_type = report.reportType

        # Prepare common fields
        player_id = report.player_id
        print(f"🔍 DEBUG: About to validate player_id={player_id}")
        position = report.playerPosition
        build = report.playerBuild
        height = report.playerHeight
        summary = report.assessmentSummary
        scouting_type = report.scoutingType
        performance_score = report.performanceScore
        strengths = ", ".join(report.strengths) if report.strengths else None
        weaknesses = ", ".join(report.weaknesses) if report.weaknesses else None

        # Initialize fields that might be null
        justification_rationale = None
        attribute_score = None
        purpose_of_assessment = None
        flag_category = None
        clip_category = None
        match_id = None
        formation = None
        opposition_details = None

        if report_type == "Player Assessment":
            justification_rationale = report.justificationRationale
            purpose_of_assessment = report.purposeOfAssessment
            opposition_details = report.oppositionDetails
            match_id = report.selectedMatch
            formation = report.formation
            if report.attributeScores:
                attribute_score = sum(report.attributeScores.values())

        elif report_type == "Flag":
            flag_category = report.flagCategory
            match_id = report.selectedMatch
            formation = report.formation

        elif report_type == "Clips":
            clip_category = report.clipCategory  # Clip sentiment (Positive/Neutral/Negative)

        # Validate and resolve player_id using universal ID or dual ID lookup
        if player_id:
            print(f"🔍 DEBUG: Validating player_id={player_id}")

            # Check if player_id is universal ID format (string with internal_/external_ prefix)
            if isinstance(player_id, str) and (
                "internal_" in player_id or "external_" in player_id
            ):
                print(f"🔍 DEBUG: Universal ID detected: {player_id}")
                # Use universal ID resolution
                where_clause, params = resolve_player_lookup(player_id)
                cursor.execute(
                    f"""
                    SELECT PLAYERID, CAFC_PLAYER_ID, PLAYERNAME, FIRSTNAME, LASTNAME,
                           BIRTHDATE, SQUADNAME, POSITION, DATA_SOURCE
                    FROM {read_table('players')}
                    WHERE {where_clause}
                """,
                    params,
                )
                player_data = cursor.fetchone()

                if not player_data:
                    print(f"❌ DEBUG: Player with universal ID {player_id} not found!")
                    raise HTTPException(
                        status_code=404,
                        detail=f"Player with universal ID {player_id} not found",
                    )

                # Determine data source and actual ID
                player_data_source = (
                    "internal" if "internal_" in player_id else "external"
                )
                actual_player_id = (
                    player_data[0]
                    if player_data_source == "external"
                    else player_data[1]
                )
                print(
                    f"🔍 DEBUG: Universal ID resolved - source={player_data_source}, actual_player_id={actual_player_id}"
                )

            else:
                # Fallback to legacy dual ID lookup for backwards compatibility
                print(f"🔍 DEBUG: Legacy ID format detected, using dual lookup")
                player_data, player_data_source = find_player_by_any_id(
                    player_id, cursor
                )
                print(
                    f"🔍 DEBUG: Player lookup result: player_data={player_data}, source={player_data_source}"
                )
                if not player_data:
                    print(f"❌ DEBUG: Player with ID {player_id} not found!")
                    raise HTTPException(
                        status_code=404, detail=f"Player with ID {player_id} not found"
                    )
                # Use the actual database player ID for the insert
                actual_player_id = (
                    player_data[0]
                    if player_data_source == "external"
                    else player_data[1]
                )
                print(
                    f"🔍 DEBUG: Using actual_player_id={actual_player_id} for database insert"
                )
        else:
            actual_player_id = None
            player_data_source = None
            print(f"🔍 DEBUG: No player_id provided")

        # Validate and resolve match_id using dual ID lookup if provided
        actual_match_id = None
        if match_id:
            match_data, match_data_source = find_match_by_any_id(match_id, cursor)
            if not match_data:
                raise HTTPException(
                    status_code=404, detail=f"Match with ID {match_id} not found"
                )
            # Use the actual database match ID for the insert
            actual_match_id = (
                match_data[0] if match_data_source == "external" else match_data[1]
            )

        # Determine which column to populate based on player source
        external_player_id = (
            actual_player_id if player_data_source == "external" else None
        )
        internal_player_id = (
            actual_player_id if player_data_source == "internal" else None
        )

        # Try to insert with USER_ID first, fallback to without USER_ID if column doesn't exist
        try:
            sql = f"""
                INSERT INTO {core_table('scout_reports')} (
                    PLAYER_ID, CAFC_PLAYER_ID, POSITION, BUILD, HEIGHT, STRENGTHS, WEAKNESSES,
                    SUMMARY, JUSTIFICATION, ATTRIBUTE_SCORE, PERFORMANCE_SCORE, IS_POTENTIAL,
                    PURPOSE, SCOUTING_TYPE, FLAG_CATEGORY, CLIP_CATEGORY, REPORT_TYPE, MATCH_ID, FORMATION, OPPOSITION_DETAILS, USER_ID
                ) VALUES (%s, %s, %s, %s, %s, %s, %s, %s, %s, %s, %s, %s, %s, %s, %s, %s, %s, %s, %s, %s, %s)
            """

            values = (
                external_player_id,
                internal_player_id,
                position,
                build,
                height,
                strengths,
                weaknesses,
                summary,
                justification_rationale,
                attribute_score,
                performance_score,
                report.isPotential if report.isPotential is not None else False,
                purpose_of_assessment,
                scouting_type,
                flag_category,
                clip_category,
                report_type,
                actual_match_id,
                formation,
                opposition_details,
                current_user.id,
            )
            cursor.execute(sql, values)
            use_user_id = True
        except Exception as e:
            # If USER_ID column doesn't exist, use the old query
            if "invalid identifier 'USER_ID'" in str(e) or "USER_ID" in str(e):
                sql = f"""
                    INSERT INTO {core_table('scout_reports')} (
                        PLAYER_ID, CAFC_PLAYER_ID, POSITION, BUILD, HEIGHT, STRENGTHS, WEAKNESSES,
                        SUMMARY, JUSTIFICATION, ATTRIBUTE_SCORE, PERFORMANCE_SCORE, IS_POTENTIAL,
                        PURPOSE, SCOUTING_TYPE, FLAG_CATEGORY, REPORT_TYPE, MATCH_ID, FORMATION, OPPOSITION_DETAILS
                    ) VALUES (%s, %s, %s, %s, %s, %s, %s, %s, %s, %s, %s, %s, %s, %s, %s, %s, %s, %s, %s)
                """

                values = (
                    external_player_id,
                    internal_player_id,
                    position,
                    build,
                    height,
                    strengths,
                    weaknesses,
                    summary,
                    justification_rationale,
                    attribute_score,
                    performance_score,
                    report.isPotential if report.isPotential is not None else False,
                    purpose_of_assessment,
                    scouting_type,
                    flag_category,
                    report_type,
                    actual_match_id,
                    formation,
                    opposition_details,
                )
                cursor.execute(sql, values)
                use_user_id = False
            else:
                raise e

        # Get the ID of the report just inserted using dual column approach
        print(
            f"🔍 DEBUG: Retrieving report ID using player_data_source={player_data_source}, actual_player_id={actual_player_id}"
        )
        if use_user_id:
            if player_data_source == "external":
                cursor.execute(
                    f"SELECT ID FROM {core_table('scout_reports')} WHERE PLAYER_ID = %s AND USER_ID = %s AND SUMMARY = %s AND REPORT_TYPE = %s ORDER BY CREATED_AT DESC LIMIT 1",
                    (actual_player_id, current_user.id, summary, report_type),
                )
            else:
                cursor.execute(
                    f"SELECT ID FROM {core_table('scout_reports')} WHERE CAFC_PLAYER_ID = %s AND USER_ID = %s AND SUMMARY = %s AND REPORT_TYPE = %s ORDER BY CREATED_AT DESC LIMIT 1",
                    (actual_player_id, current_user.id, summary, report_type),
                )
        else:
            if player_data_source == "external":
                cursor.execute(
                    f"SELECT ID FROM {core_table('scout_reports')} WHERE PLAYER_ID = %s AND SUMMARY = %s AND REPORT_TYPE = %s ORDER BY CREATED_AT DESC LIMIT 1",
                    (actual_player_id, summary, report_type),
                )
            else:
                cursor.execute(
                    f"SELECT ID FROM {core_table('scout_reports')} WHERE CAFC_PLAYER_ID = %s AND SUMMARY = %s AND REPORT_TYPE = %s ORDER BY CREATED_AT DESC LIMIT 1",
                    (actual_player_id, summary, report_type),
                )
        report_id_row = cursor.fetchone()

        if not report_id_row:
            raise Exception(
                "Failed to retrieve report ID after insert. The report may not have been saved."
            )

        report_id = report_id_row[0]
        print(f"🔍 DEBUG: Report created successfully with ID={report_id}")
        record_report_canonical_keys(cursor, report_id, player_data if player_id else None, match_id)

        # Batch insert individual attribute scores for better performance
        if report_type == "Player Assessment" and report.attributeScores:
            # Prepare batch data for attribute scores
            attribute_data = [
                (report_id, attribute, score)
                for attribute, score in report.attributeScores.items()
            ]

            # Use executemany for batch insert
            cursor.executemany(
                f"""INSERT INTO {core_table('scout_report_attribute_scores')} (SCOUT_REPORT_ID, ATTRIBUTE_NAME, ATTRIBUTE_SCORE) VALUES (%s, %s, %s)""",
                attribute_data,
            )

        conn.commit()
        invalidate_scout_report_caches()

        return {
            "message": "Scout report submitted successfully",
            "report_id": report_id,
        }
    except Exception as e:
        if conn:
            conn.rollback()
        logging.exception(e)
        raise HTTPException(status_code=500, detail=f"Error creating scout report: {e}")
    finally:
        if conn:
            conn.autocommit = True
            conn.close()


@app.post("/scout_reports/batch")
async def create_scout_reports_batch(
    request: Request,
    current_user: User = Depends(get_current_user),
):
    """Create multiple scout reports in a single transaction"""
    conn = None
    try:
        # Get the reports array from request body
        body = await request.json()
        reports_data = body.get("reports", [])

        if not reports_data or len(reports_data) == 0:
            raise HTTPException(status_code=400, detail="No reports provided")

        # Parse reports into ScoutReport objects
        reports = [ScoutReport(**report_data) for report_data in reports_data]

        conn = get_snowflake_connection()
        cursor = conn.cursor()
        conn.autocommit = False  # Start transaction

        created_report_ids = []

        for report in reports:
            report_type = report.reportType

            # Prepare common fields
            player_id = report.player_id
            position = report.playerPosition
            build = report.playerBuild
            height = report.playerHeight
            summary = report.assessmentSummary
            scouting_type = report.scoutingType
            performance_score = report.performanceScore
            strengths = ", ".join(report.strengths) if report.strengths else None
            weaknesses = ", ".join(report.weaknesses) if report.weaknesses else None

            # Initialize fields that might be null
            justification_rationale = None
            attribute_score = None
            purpose_of_assessment = None
            flag_category = None
            clip_category = None
            match_id = None
            formation = None
            opposition_details = None

            if report_type == "Player Assessment":
                justification_rationale = report.justificationRationale
                purpose_of_assessment = report.purposeOfAssessment
                opposition_details = report.oppositionDetails
                match_id = report.selectedMatch
                formation = report.formation
                if report.attributeScores:
                    attribute_score = sum(report.attributeScores.values())

            elif report_type == "Flag":
                flag_category = report.flagCategory
                match_id = report.selectedMatch
                formation = report.formation

            elif report_type == "Clips":
                clip_category = report.clipCategory  # Clip sentiment (Positive/Neutral/Negative)

            # Validate and resolve player_id using universal ID or dual ID lookup
            if player_id:
                # Check if player_id is universal ID format
                if isinstance(player_id, str) and (
                    "internal_" in player_id or "external_" in player_id
                ):
                    where_clause, params = resolve_player_lookup(player_id)
                    cursor.execute(
                        f"""
                        SELECT PLAYERID, CAFC_PLAYER_ID, PLAYERNAME, FIRSTNAME, LASTNAME,
                               BIRTHDATE, SQUADNAME, POSITION, DATA_SOURCE
                        FROM {read_table('players')}
                        WHERE {where_clause}
                    """,
                        params,
                    )
                    player_data = cursor.fetchone()

                    if not player_data:
                        raise HTTPException(
                            status_code=404,
                            detail=f"Player with universal ID {player_id} not found",
                        )

                    player_data_source = (
                        "internal" if "internal_" in player_id else "external"
                    )
                    actual_player_id = (
                        player_data[0]
                        if player_data_source == "external"
                        else player_data[1]
                    )
                else:
                    # Fallback to legacy dual ID lookup
                    player_data, player_data_source = find_player_by_any_id(
                        player_id, cursor
                    )
                    if not player_data:
                        raise HTTPException(
                            status_code=404, detail=f"Player with ID {player_id} not found"
                        )
                    actual_player_id = (
                        player_data[0]
                        if player_data_source == "external"
                        else player_data[1]
                    )
            else:
                actual_player_id = None
                player_data_source = None

            # Validate and resolve match_id if provided
            actual_match_id = None
            if match_id:
                match_data, match_data_source = find_match_by_any_id(match_id, cursor)
                if not match_data:
                    raise HTTPException(
                        status_code=404, detail=f"Match with ID {match_id} not found"
                    )
                actual_match_id = (
                    match_data[0] if match_data_source == "external" else match_data[1]
                )

            # Determine which column to populate based on player source
            external_player_id = (
                actual_player_id if player_data_source == "external" else None
            )
            internal_player_id = (
                actual_player_id if player_data_source == "internal" else None
            )

            # Insert report
            sql = f"""
                INSERT INTO {core_table('scout_reports')} (
                    PLAYER_ID, CAFC_PLAYER_ID, POSITION, BUILD, HEIGHT, STRENGTHS, WEAKNESSES,
                    SUMMARY, JUSTIFICATION, ATTRIBUTE_SCORE, PERFORMANCE_SCORE,
                    PURPOSE, SCOUTING_TYPE, FLAG_CATEGORY, CLIP_CATEGORY, REPORT_TYPE, MATCH_ID, FORMATION, OPPOSITION_DETAILS, USER_ID
                ) VALUES (%s, %s, %s, %s, %s, %s, %s, %s, %s, %s, %s, %s, %s, %s, %s, %s, %s, %s, %s, %s)
            """

            values = (
                external_player_id,
                internal_player_id,
                position,
                build,
                height,
                strengths,
                weaknesses,
                summary,
                justification_rationale,
                attribute_score,
                performance_score,
                purpose_of_assessment,
                scouting_type,
                flag_category,
                clip_category,
                report_type,
                actual_match_id,
                formation,
                opposition_details,
                current_user.id,
            )
            cursor.execute(sql, values)

            # Get the ID of the inserted report
            if player_data_source == "external":
                cursor.execute(
                    f"SELECT ID FROM {core_table('scout_reports')} WHERE PLAYER_ID = %s AND USER_ID = %s AND SUMMARY = %s AND REPORT_TYPE = %s ORDER BY CREATED_AT DESC LIMIT 1",
                    (actual_player_id, current_user.id, summary, report_type),
                )
            else:
                cursor.execute(
                    f"SELECT ID FROM {core_table('scout_reports')} WHERE CAFC_PLAYER_ID = %s AND USER_ID = %s AND SUMMARY = %s AND REPORT_TYPE = %s ORDER BY CREATED_AT DESC LIMIT 1",
                    (actual_player_id, current_user.id, summary, report_type),
                )

            report_row = cursor.fetchone()
            if report_row:
                report_id = report_row[0]
                created_report_ids.append(report_id)
                record_report_canonical_keys(cursor, report_id, player_data if player_id else None, match_id)

                # Insert attribute scores if present
                if report_type == "Player Assessment" and report.attributeScores:
                    for attribute_name, score_value in report.attributeScores.items():
                        cursor.execute(
                            f"""
                            INSERT INTO {core_table('scout_report_attribute_scores')}
                            (SCOUT_REPORT_ID, ATTRIBUTE_NAME, ATTRIBUTE_SCORE)
                            VALUES (%s, %s, %s)
                            """,
                            (report_id, attribute_name, score_value),
                        )

        # Commit the transaction
        conn.commit()
        invalidate_scout_report_caches()

        return {
            "message": f"Successfully created {len(created_report_ids)} scout reports",
            "report_ids": created_report_ids,
        }

    except HTTPException:
        if conn:
            conn.rollback()
        raise
    except Exception as e:
        if conn:
            conn.rollback()
        logging.error(f"Error creating batch scout reports: {str(e)}")
        raise HTTPException(
            status_code=500, detail=f"Failed to create batch scout reports: {str(e)}"
        )
    finally:
        if conn:
            conn.close()


@app.put("/scout_reports/{report_id}")
async def update_scout_report(
    report_id: int, report: ScoutReport, current_user: User = Depends(get_current_user)
):
    conn = None
    try:
        conn = get_snowflake_connection()
        cursor = conn.cursor()
        conn.autocommit = False

        # Check if report exists and user has permission to edit it
        cursor.execute(f"SELECT USER_ID FROM {core_table('scout_reports')} WHERE ID = %s", (report_id,))
        existing_report = cursor.fetchone()

        if not existing_report:
            raise HTTPException(status_code=404, detail="Scout report not found")

        # Check if user has permission (either admin or report owner)
        if current_user.role != "admin" and existing_report[0] != current_user.id:
            raise HTTPException(
                status_code=403, detail="Not authorized to edit this report"
            )

        report_type = report.reportType

        # Prepare common fields and resolve player ID
        player_id = report.player_id
        position = report.playerPosition

        # Resolve player_id using the same logic as create endpoint
        if player_id:
            if isinstance(player_id, str) and (
                "internal_" in player_id or "external_" in player_id
            ):
                # Universal ID resolution
                where_clause, params = resolve_player_lookup(player_id)
                cursor.execute(
                    f"""
                    SELECT PLAYERID, CAFC_PLAYER_ID, PLAYERNAME, FIRSTNAME, LASTNAME,
                           BIRTHDATE, SQUADNAME, POSITION, DATA_SOURCE
                    FROM {read_table('players')}
                    WHERE {where_clause}
                """,
                    params,
                )
                player_data = cursor.fetchone()

                if not player_data:
                    raise HTTPException(
                        status_code=404,
                        detail=f"Player with universal ID {player_id} not found",
                    )

                player_data_source = (
                    "internal" if "internal_" in player_id else "external"
                )
                actual_player_id = (
                    player_data[0]
                    if player_data_source == "external"
                    else player_data[1]
                )
            else:
                # Legacy lookup
                player_data, player_data_source = find_player_by_any_id(
                    player_id, cursor
                )
                if not player_data:
                    raise HTTPException(
                        status_code=404, detail=f"Player with ID {player_id} not found"
                    )
                actual_player_id = (
                    player_data[0]
                    if player_data_source == "external"
                    else player_data[1]
                )
        else:
            actual_player_id = None
            player_data_source = None
        build = report.playerBuild
        height = report.playerHeight
        summary = report.assessmentSummary
        scouting_type = report.scoutingType
        performance_score = report.performanceScore
        strengths = ", ".join(report.strengths) if report.strengths else None
        weaknesses = ", ".join(report.weaknesses) if report.weaknesses else None

        # Initialize fields that might be null
        justification_rationale = None
        attribute_score = None
        purpose_of_assessment = None
        flag_category = None
        clip_category = None
        match_id = None
        formation = None
        opposition_details = None

        if report_type == "Player Assessment":
            justification_rationale = report.justificationRationale
            purpose_of_assessment = report.purposeOfAssessment
            opposition_details = report.oppositionDetails
            match_id = report.selectedMatch
            formation = report.formation
            if report.attributeScores:
                attribute_score = sum(report.attributeScores.values())
        elif report_type == "Flag":
            flag_category = report.flagCategory
            match_id = report.selectedMatch
            formation = report.formation
        elif report_type == "Clips":
            clip_category = report.clipCategory  # Clip sentiment (Positive/Neutral/Negative)

        # Determine which columns to update based on player source
        external_player_id = (
            actual_player_id if player_data_source == "external" else None
        )
        internal_player_id = (
            actual_player_id if player_data_source == "internal" else None
        )

        # Update the scout report with dual column approach
        sql = f"""
            UPDATE {core_table('scout_reports')} SET
                PLAYER_ID = %s, CAFC_PLAYER_ID = %s, POSITION = %s, BUILD = %s, HEIGHT = %s, STRENGTHS = %s, WEAKNESSES = %s,
                SUMMARY = %s, JUSTIFICATION = %s, ATTRIBUTE_SCORE = %s, PERFORMANCE_SCORE = %s, IS_POTENTIAL = %s,
                PURPOSE = %s, SCOUTING_TYPE = %s, FLAG_CATEGORY = %s, CLIP_CATEGORY = %s, REPORT_TYPE = %s, MATCH_ID = %s, FORMATION = %s, OPPOSITION_DETAILS = %s
            WHERE ID = %s
        """

        values = (
            external_player_id,
            internal_player_id,
            position,
            build,
            height,
            strengths,
            weaknesses,
            summary,
            justification_rationale,
            attribute_score,
            performance_score,
            report.isPotential if report.isPotential is not None else False,
            purpose_of_assessment,
            scouting_type,
            flag_category,
            clip_category,
            report_type,
            match_id,
            formation,
            opposition_details,
            report_id,
        )

        cursor.execute(sql, values)
        record_report_canonical_keys(cursor, report_id, player_data if player_id else None, match_id)

        # Delete existing attribute scores and insert new ones
        cursor.execute(
            f"DELETE FROM {core_table('scout_report_attribute_scores')} WHERE SCOUT_REPORT_ID = %s",
            (report_id,),
        )

        if report_type == "Player Assessment" and report.attributeScores:
            attribute_data = [
                (report_id, attribute, score)
                for attribute, score in report.attributeScores.items()
            ]
            cursor.executemany(
                f"""INSERT INTO {core_table('scout_report_attribute_scores')} (SCOUT_REPORT_ID, ATTRIBUTE_NAME, ATTRIBUTE_SCORE) VALUES (%s, %s, %s)""",
                attribute_data,
            )

        conn.commit()
        invalidate_scout_report_caches()
        return {"message": "Scout report updated successfully", "report_id": report_id}

    except HTTPException:
        if conn:
            conn.rollback()
        raise
    except Exception as e:
        if conn:
            conn.rollback()
        logging.exception(e)
        raise HTTPException(status_code=500, detail=f"Error updating scout report: {e}")
    finally:
        if conn:
            conn.autocommit = True
            conn.close()


@app.delete("/scout_reports/{report_id}")
async def delete_scout_report(
    report_id: int, current_user: User = Depends(get_current_user)
):
    conn = None
    try:
        conn = get_snowflake_connection()
        cursor = conn.cursor()
        conn.autocommit = False

        # Check if report exists and user has permission to delete it
        cursor.execute(f"SELECT USER_ID FROM {core_table('scout_reports')} WHERE ID = %s", (report_id,))
        existing_report = cursor.fetchone()

        if not existing_report:
            raise HTTPException(status_code=404, detail="Scout report not found")

        # Check if user has permission (either admin or report owner)
        if current_user.role != "admin" and existing_report[0] != current_user.id:
            raise HTTPException(
                status_code=403, detail="Not authorized to delete this report"
            )

        # Delete attribute scores first (foreign key constraint)
        cursor.execute(
            f"DELETE FROM {core_table('scout_report_attribute_scores')} WHERE SCOUT_REPORT_ID = %s",
            (report_id,),
        )

        # Delete the scout report
        cursor.execute(f"DELETE FROM {core_table('scout_reports')} WHERE ID = %s", (report_id,))

        conn.commit()
        invalidate_scout_report_caches()
        return {"message": "Scout report deleted successfully"}

    except HTTPException:
        if conn:
            conn.rollback()
        raise
    except Exception as e:
        if conn:
            conn.rollback()
        logging.exception(e)
        raise HTTPException(status_code=500, detail=f"Error deleting scout report: {e}")
    finally:
        if conn:
            conn.autocommit = True
            conn.close()


@app.get("/scout_reports/details/{report_id}")
@offload_read
def get_scout_report(
    report_id: int, current_user: User = Depends(require_scout_report_reader)
):
    conn = None
    try:
        conn = get_snowflake_connection()
        cursor = conn.cursor()

        # Get the scout report with all details
        cursor.execute(
            f"""
            SELECT sr.ID, sr.PLAYER_ID, sr.CAFC_PLAYER_ID, sr.POSITION, sr.BUILD, sr.HEIGHT, sr.STRENGTHS, sr.WEAKNESSES,
                   sr.SUMMARY, sr.JUSTIFICATION, sr.ATTRIBUTE_SCORE, sr.PERFORMANCE_SCORE, sr.PURPOSE,
                   sr.SCOUTING_TYPE, sr.FLAG_CATEGORY, sr.REPORT_TYPE, sr.MATCH_ID, sr.FORMATION,
                   p.PLAYERNAME, p.DATA_SOURCE, m.HOMESQUADNAME, m.AWAYSQUADNAME, DATE(m.SCHEDULEDDATE) as FIXTURE_DATE,
                   sr.OPPOSITION_DETAILS, sr.IS_POTENTIAL
            FROM {core_table('scout_reports')} sr
            LEFT JOIN {read_table('players')} p ON (
                (sr.PLAYER_ID = p.PLAYERID AND p.DATA_SOURCE = 'external') OR
                (sr.CAFC_PLAYER_ID = p.CAFC_PLAYER_ID AND p.DATA_SOURCE = 'internal')
            )
            LEFT JOIN {read_table('matches')} m ON (
                (sr.MATCH_ID = m.ID AND m.DATA_SOURCE = 'external') OR
                (sr.MATCH_ID = m.CAFC_MATCH_ID AND m.DATA_SOURCE = 'internal')
            )
            WHERE sr.ID = %s
        """,
            (report_id,),
        )

        report = cursor.fetchone()
        if not report:
            raise HTTPException(status_code=404, detail="Scout report not found")

        # Get attribute scores
        cursor.execute(
            f"""
            SELECT ATTRIBUTE_NAME, ATTRIBUTE_SCORE 
            FROM {core_table('scout_report_attribute_scores')} 
            WHERE SCOUT_REPORT_ID = %s
        """,
            (report_id,),
        )

        attribute_scores = dict(cursor.fetchall())

        # Convert strengths and weaknesses from comma-separated strings to arrays
        strengths = [s.strip() for s in report[6].split(",")] if report[6] else []
        weaknesses = [w.strip() for w in report[7].split(",")] if report[7] else []

        # Determine the universal player ID based on data source
        external_player_id = report[1]  # sr.PLAYER_ID
        internal_player_id = report[2]  # sr.CAFC_PLAYER_ID
        data_source = report[19]  # p.DATA_SOURCE

        if data_source == "internal" and internal_player_id:
            universal_player_id = f"internal_{internal_player_id}"
        elif data_source == "external" and external_player_id:
            universal_player_id = f"external_{external_player_id}"
        else:
            # Fallback for legacy data or edge cases
            universal_player_id = external_player_id or internal_player_id

        report_data = {
            "report_id": report[0],
            "player_id": universal_player_id,
            "playerPosition": report[3],
            "playerBuild": report[4],
            "playerHeight": report[5],
            "strengths": strengths,
            "weaknesses": weaknesses,
            "assessmentSummary": report[8],
            "justificationRationale": report[9],
            "performanceScore": report[11],
            "isPotential": report[24] if report[24] is not None else False,
            "purposeOfAssessment": report[12],
            "scoutingType": report[13],
            "flagCategory": report[14],
            "reportType": report[15],
            "selectedMatch": report[16],
            "formation": report[17],
            "attributeScores": attribute_scores,
            "player_name": report[18],
            "fixtureDate": str(report[22]) if report[22] else None,
            "matchLabel": (
                f"{report[20]} vs {report[21]}" if report[20] and report[21] else None
            ),
            "oppositionDetails": report[23],
        }

        return report_data

    except HTTPException:
        raise
    except Exception as e:
        logging.exception(e)
        raise HTTPException(status_code=500, detail=f"Error fetching scout report: {e}")
    finally:
        if conn:
            conn.close()


@app.get("/tables")
@offload_read
def get_tables(current_user: User = Depends(get_current_user)):
    conn = None
    try:
        conn = get_snowflake_connection()
        cursor = conn.cursor()
        cursor.execute("SHOW TABLES")
        tables = cursor.fetchall()
        table_list = [row[1] for row in tables]
        return {"tables": table_list}
    except Exception as e:
        logging.exception(e)  # Log the error for debugging
        raise HTTPException(status_code=500, detail=f"Error fetching tables: {e}")
    finally:
        if conn:
            conn.close()


@app.post("/admin/add-user-id-column")
async def add_user_id_column(current_user: User = Depends(get_current_user)):
    if current_user.role != ROLE_ADMIN:
        raise HTTPException(status_code=403, detail="Admin access required")

    conn = None
    try:
        conn = get_snowflake_connection()
        cursor = conn.cursor()

        # Check if column already exists
        cursor.execute("DESCRIBE TABLE scout_reports")
        columns = cursor.fetchall()
        column_names = [col[0] for col in columns]

        if "USER_ID" not in column_names:
            # Add the USER_ID column
            cursor.execute("ALTER TABLE scout_reports ADD COLUMN USER_ID INTEGER")
            return {"message": "USER_ID column added successfully"}
        else:
            return {"message": "USER_ID column already exists"}

    except Exception as e:
        logging.exception(e)
        raise HTTPException(status_code=500, detail=f"Error adding USER_ID column: {e}")
    finally:
        if conn:
            conn.close()


@app.post("/admin/create-scout-user")
async def create_scout_user(current_user: User = Depends(get_current_user)):
    if current_user.role != ROLE_ADMIN:
        raise HTTPException(status_code=403, detail="Admin access required")

    # Create a test scout user
    scout_user = UserCreate(username="testscout", password="testpass", role="scout")

    existing_user = await get_user(scout_user.username)
    if existing_user:
        return {"message": "Scout user already exists"}

    hashed_password = get_password_hash(scout_user.password)
    conn = None
    try:
        conn = get_snowflake_connection()
        cursor = conn.cursor()
        sql = f"INSERT INTO {core_table('users')} (USERNAME, HASHED_PASSWORD, ROLE) VALUES (%s, %s, %s)"
        cursor.execute(sql, (scout_user.username, hashed_password, scout_user.role))
        conn.commit()
        return {"message": "Scout user 'testscout' created with password 'testpass'"}
    except Exception as e:
        if conn:
            conn.rollback()
        logging.exception(e)
        raise HTTPException(status_code=500, detail=f"Error creating scout user: {e}")
    finally:
        if conn:
            conn.close()


@app.post("/admin/update-intel-table")
async def update_intel_table(current_user: User = Depends(get_current_user)):
    if current_user.role != ROLE_ADMIN:
        raise HTTPException(status_code=403, detail="Admin access required")

    conn = None
    try:
        conn = get_snowflake_connection()
        cursor = conn.cursor()

        # Check if PLAYER_ID column exists, if not add it
        cursor.execute("DESCRIBE TABLE player_information")
        columns = cursor.fetchall()
        column_names = [col[0] for col in columns]

        missing_columns = []
        if "PLAYER_ID" not in column_names:
            missing_columns.append(
                "ALTER TABLE player_information ADD COLUMN PLAYER_ID INTEGER"
            )
        if "USER_ID" not in column_names:
            missing_columns.append(
                "ALTER TABLE player_information ADD COLUMN USER_ID INTEGER"
            )

        for sql in missing_columns:
            cursor.execute(sql)

        if missing_columns:
            return {
                "message": f"Added missing columns to player_information table: {', '.join([col.split()[-2] for col in missing_columns])}"
            }
        else:
            return {"message": "Player information table is already up to date"}

    except Exception as e:
        logging.exception(e)
        raise HTTPException(status_code=500, detail=f"Error updating intel table: {e}")
    finally:
        if conn:
            conn.close()


@app.post("/admin/optimize-database")
async def optimize_database(current_user: User = Depends(get_current_user)):
    """Create indexes to improve query performance"""
    if current_user.role != ROLE_ADMIN:
        raise HTTPException(status_code=403, detail="Admin access required")

    conn = None
    try:
        conn = get_snowflake_connection()
        cursor = conn.cursor()

        # Create indexes for better performance
        optimization_queries = [
            # Indexes for scout_reports table
            "CREATE INDEX IF NOT EXISTS idx_scout_reports_created_at ON scout_reports (CREATED_AT DESC)",
            "CREATE INDEX IF NOT EXISTS idx_scout_reports_player_id ON scout_reports (PLAYER_ID)",
            "CREATE INDEX IF NOT EXISTS idx_scout_reports_user_id ON scout_reports (USER_ID)",
            # Indexes for player_information table
            "CREATE INDEX IF NOT EXISTS idx_player_info_created_at ON player_information (CREATED_AT DESC)",
            "CREATE INDEX IF NOT EXISTS idx_player_info_player_id ON player_information (PLAYER_ID)",
            "CREATE INDEX IF NOT EXISTS idx_player_info_user_id ON player_information (USER_ID)",
            # Indexes for players table
            "CREATE INDEX IF NOT EXISTS idx_players_name ON players (PLAYERNAME)",
            "CREATE INDEX IF NOT EXISTS idx_players_position ON players (POSITION)",
            # Indexes for users table
            "CREATE INDEX IF NOT EXISTS idx_users_username ON users (USERNAME)",
            "CREATE INDEX IF NOT EXISTS idx_users_role ON users (ROLE)",
        ]

        created_indexes = []
        for query in optimization_queries:
            try:
                cursor.execute(query)
                created_indexes.append(query.split()[-3])  # Extract index name
            except Exception as e:
                # Index might already exist, continue
                logging.warning(f"Index creation failed: {e}")
                continue

        return {
            "message": f"Database optimization completed. Created/verified {len(created_indexes)} indexes",
            "indexes": created_indexes,
        }

    except Exception as e:
        logging.exception(e)
        raise HTTPException(status_code=500, detail=f"Error optimizing database: {e}")
    finally:
        if conn:
            conn.close()


def parse_fixture_search_query(query: str) -> dict:
    """
    Parse fixture search query to handle various formats:
    - Single team: "Celtic Glasgow"
    - Two teams: "Celtic Glasgow vs Rangers" or "Celtic v Rangers"
    - Incomplete: "Celtic Glasgow vs" (strips incomplete delimiter)

    Returns dict with:
    - mode: 'both_teams' or 'single_team'
    - team1, team2: for both_teams mode
    - query: for single_team mode
    """
    normalized = search_text(query).strip()

    # Try splitting on common delimiters (order matters - try longer patterns first)
    delimiters = [' vs ', ' v ', ' - ', ' vs', ' v']
    for delimiter in delimiters:
        if delimiter in normalized:
            parts = [p.strip() for p in normalized.split(delimiter, 1)]
            parts = [p for p in parts if p]  # Remove empty strings

            if len(parts) == 2:
                # Full match with both teams
                return {
                    'mode': 'both_teams',
                    'team1': parts[0],
                    'team2': parts[1]
                }
            elif len(parts) == 1:
                # Incomplete query like "Celtic vs" - search for first team only
                return {
                    'mode': 'single_team',
                    'query': parts[0]
                }

    # No delimiter found - single team search
    return {
        'mode': 'single_team',
        'query': normalized
    }


@app.get("/matches/search")
@offload_read
def search_matches(
    query: str, current_user: User = Depends(get_current_user)
):
    """Search for historic matches by team name (autocomplete for fixture filter)"""
    conn = None
    try:
        conn = get_snowflake_connection()
        cursor = conn.cursor()

        # Parse query to handle different search formats
        parsed = parse_fixture_search_query(query)

        if parsed['mode'] == 'both_teams':
            # Search for matches with both specific teams (in either order)
            team1_pattern = f"%{parsed['team1']}%"
            team2_pattern = f"%{parsed['team2']}%"

            cursor.execute(
                f"""
                SELECT
                    ID as match_id,
                    HOMESQUADNAME as home_team,
                    AWAYSQUADNAME as away_team,
                    SCHEDULEDDATE as fixture_date,
                    DATA_SOURCE,
                    'external' as id_type
                FROM {read_table('matches')}
                WHERE (
                    (TRANSLATE(NORMALIZE_TEXT_UDF(HOMESQUADNAME), 'łđøħı', 'ldohi') ILIKE %s AND TRANSLATE(NORMALIZE_TEXT_UDF(AWAYSQUADNAME), 'łđøħı', 'ldohi') ILIKE %s)
                    OR
                    (TRANSLATE(NORMALIZE_TEXT_UDF(HOMESQUADNAME), 'łđøħı', 'ldohi') ILIKE %s AND TRANSLATE(NORMALIZE_TEXT_UDF(AWAYSQUADNAME), 'łđøħı', 'ldohi') ILIKE %s)
                )
                  AND SCHEDULEDDATE < CURRENT_DATE()
                  AND ID IS NOT NULL
                  AND DATA_SOURCE = 'external'

                UNION ALL

                SELECT
                    CAFC_MATCH_ID as match_id,
                    HOMESQUADNAME as home_team,
                    AWAYSQUADNAME as away_team,
                    SCHEDULEDDATE as fixture_date,
                    DATA_SOURCE,
                    'manual' as id_type
                FROM {read_table('matches')}
                WHERE (
                    (TRANSLATE(NORMALIZE_TEXT_UDF(HOMESQUADNAME), 'łđøħı', 'ldohi') ILIKE %s AND TRANSLATE(NORMALIZE_TEXT_UDF(AWAYSQUADNAME), 'łđøħı', 'ldohi') ILIKE %s)
                    OR
                    (TRANSLATE(NORMALIZE_TEXT_UDF(HOMESQUADNAME), 'łđøħı', 'ldohi') ILIKE %s AND TRANSLATE(NORMALIZE_TEXT_UDF(AWAYSQUADNAME), 'łđøħı', 'ldohi') ILIKE %s)
                )
                  AND SCHEDULEDDATE < CURRENT_DATE()
                  AND CAFC_MATCH_ID IS NOT NULL
                  AND DATA_SOURCE = 'internal'

                ORDER BY fixture_date DESC
                LIMIT 50
            """,
                (team1_pattern, team2_pattern, team2_pattern, team1_pattern,
                 team1_pattern, team2_pattern, team2_pattern, team1_pattern),
            )
        else:
            # Single team search (original logic)
            search_pattern = f"%{parsed['query']}%"

            cursor.execute(
                f"""
                SELECT
                    ID as match_id,
                    HOMESQUADNAME as home_team,
                    AWAYSQUADNAME as away_team,
                    SCHEDULEDDATE as fixture_date,
                    DATA_SOURCE,
                    'external' as id_type
                FROM {read_table('matches')}
                WHERE (TRANSLATE(NORMALIZE_TEXT_UDF(HOMESQUADNAME), 'łđøħı', 'ldohi') ILIKE %s
                       OR TRANSLATE(NORMALIZE_TEXT_UDF(AWAYSQUADNAME), 'łđøħı', 'ldohi') ILIKE %s)
                  AND SCHEDULEDDATE < CURRENT_DATE()
                  AND ID IS NOT NULL
                  AND DATA_SOURCE = 'external'

                UNION ALL

                SELECT
                    CAFC_MATCH_ID as match_id,
                    HOMESQUADNAME as home_team,
                    AWAYSQUADNAME as away_team,
                    SCHEDULEDDATE as fixture_date,
                    DATA_SOURCE,
                    'manual' as id_type
                FROM {read_table('matches')}
                WHERE (TRANSLATE(NORMALIZE_TEXT_UDF(HOMESQUADNAME), 'łđøħı', 'ldohi') ILIKE %s
                       OR TRANSLATE(NORMALIZE_TEXT_UDF(AWAYSQUADNAME), 'łđøħı', 'ldohi') ILIKE %s)
                  AND SCHEDULEDDATE < CURRENT_DATE()
                  AND CAFC_MATCH_ID IS NOT NULL
                  AND DATA_SOURCE = 'internal'

                ORDER BY fixture_date DESC
                LIMIT 50
            """,
                (search_pattern, search_pattern, search_pattern, search_pattern),
            )

        matches = cursor.fetchall()
        match_list = []
        for row in matches:
            match_id, home_team, away_team, scheduled_date, data_source, id_type = row

            # Format date as DD/MM/YYYY
            formatted_date = scheduled_date.strftime("%d/%m/%Y") if scheduled_date else ""

            # Create display label: "Team A vs Team B - DD/MM/YYYY"
            display_label = f"{home_team} vs {away_team} - {formatted_date}"

            universal_id = get_match_universal_id(
                {
                    "ID": match_id if id_type == "external" else None,
                    # The UNION branches label internal rows 'manual'.
                    "CAFC_MATCH_ID": match_id if id_type == "manual" else None,
                    "DATA_SOURCE": data_source,
                }
            )

            match_list.append(
                {
                    "match_id": match_id,
                    "home_team": home_team,
                    "away_team": away_team,
                    "fixture_date": str(scheduled_date),
                    "formatted_date": formatted_date,
                    "display_label": display_label,
                    "data_source": data_source,
                    "universal_id": universal_id,
                }
            )
        return match_list
    except Exception as e:
        logging.exception(e)
        raise HTTPException(status_code=500, detail=f"Error searching matches: {e}")
    finally:
        if conn:
            conn.close()


@app.get("/matches/date")
@offload_read
def get_matches_by_date(
    fixture_date: str, current_user: User = Depends(get_current_user)
):
    conn = None
    try:
        conn = get_snowflake_connection()
        cursor = conn.cursor()
        # Fetch both external and manual matches using UNION
        cursor.execute(
            f"""
            SELECT
                ID as match_id,
                HOMESQUADNAME as home_team,
                AWAYSQUADNAME as away_team,
                SCHEDULEDDATE as fixture_date,
                DATA_SOURCE,
                'external' as id_type
            FROM {read_table('matches')}
            WHERE DATE(SCHEDULEDDATE) = %s AND ID IS NOT NULL AND DATA_SOURCE = 'external'

            UNION ALL

            SELECT
                CAFC_MATCH_ID as match_id,
                HOMESQUADNAME as home_team,
                AWAYSQUADNAME as away_team,
                SCHEDULEDDATE as fixture_date,
                DATA_SOURCE,
                'manual' as id_type
            FROM {read_table('matches')}
            WHERE DATE(SCHEDULEDDATE) = %s AND CAFC_MATCH_ID IS NOT NULL AND DATA_SOURCE = 'internal'

            ORDER BY home_team, away_team
        """,
            (fixture_date, fixture_date),
        )

        matches = cursor.fetchall()
        match_list = []
        for row in matches:
            match_id, home_team, away_team, scheduled_date, data_source, id_type = row
            universal_id = get_match_universal_id(
                {
                    "ID": match_id if id_type == "external" else None,
                    # The UNION branches label internal rows 'manual'.
                    "CAFC_MATCH_ID": match_id if id_type == "manual" else None,
                    "DATA_SOURCE": data_source,
                }
            )
            match_list.append(
                {
                    "match_id": match_id,
                    "home_team": home_team,
                    "away_team": away_team,
                    "fixture_date": str(scheduled_date),
                    "data_source": data_source,
                    "universal_id": universal_id,
                }
            )
        return match_list
    except Exception as e:
        logging.exception(e)  # Log the error for debugging
        raise HTTPException(status_code=500, detail=f"Error fetching matches: {e}")
    finally:
        if conn:
            conn.close()


# Map specific positions to attribute groups for assessment forms
POSITION_TO_ATTRIBUTE_GROUP = {
    # Goalkeeper
    "GK": "GOALKEEPER",
    # Full Backs (store as RB/LB, use FULL BACK attributes)
    "RB": "FULL BACK",
    "LB": "FULL BACK",
    # Wing Backs (store as RWB/LWB, use WINGBACK attributes)
    "RWB": "WINGBACK",
    "LWB": "WINGBACK",
    # Centre Backs - Wide (store specific positions, use WIDE CB attributes)
    "RCB(3)": "WIDE CB",  # Right CB in back 3
    "LCB(3)": "WIDE CB",  # Left CB in back 3
    "RCB(2)": "CENTRAL CB",  # Right CB in back 2
    "LCB(2)": "CENTRAL CB",  # Left CB in back 2
    # Centre Backs - Central (store as CCB(3), use CENTRAL CB attributes)
    "CCB(3)": "CENTRAL CB",  # Central CB in back 3
    # Midfielders (store as DM/CM/AM/RAM/LAM, use respective attributes)
    "DM": "DEFENSIVE MIDFIELDER",
    "CM": "CENTRAL MIDFIELDER",
    "AM": "ATTACKING MIDFIELDER",
    "RAM": "ATTACKING MIDFIELDER",
    "LAM": "ATTACKING MIDFIELDER",
    # Wingers (store as RW/LW, use WINGER attributes)
    "RW": "WINGER",
    "LW": "WINGER",
    # Centre Forwards (store as Target Man CF/In Behind CF, use respective attributes)
    "Target Man CF": "TARGET CF",
    "In Behind CF": "IN BEHIND CF",
}


# POSITION_ATTRIBUTES.ATTRIBUTE_GROUP values -> the three chart groups the
# report screens colour and order by.
_ATTRIBUTE_GROUP_SHORT_NAMES = {
    "PHYSICAL / PSYCHOLOGICAL": "PHYSICAL / PSYCHOLOGICAL",
    "ATTACKING // IN POSSESSION": "ATTACKING",
    "DEFENDING // OUT OF POSSESSION": "DEFENDING",
}

_attribute_groups_cache = {}


def get_attribute_groups_for_position(cursor, position):
    """Map each attribute of a report position (e.g. "RCB(2)") to its chart
    group ("PHYSICAL / PSYCHOLOGICAL", "ATTACKING" or "DEFENDING"), read from
    POSITION_ATTRIBUTES. The same attribute name can sit in different groups
    for different positions (Aerial Ability is defending for a centre back but
    attacking for a target CF), so the group must come from the position."""
    if not position:
        return {}
    if position in _attribute_groups_cache:
        return _attribute_groups_cache[position]
    attribute_group = POSITION_TO_ATTRIBUTE_GROUP.get(position, position)
    cursor.execute(
        f"""
        SELECT ATTRIBUTE_NAME, ATTRIBUTE_GROUP
        FROM {core_table('position_attributes')}
        WHERE POSITION = %s
        """,
        (attribute_group,),
    )
    groups = {
        name: _ATTRIBUTE_GROUP_SHORT_NAMES.get(
            (group or "").upper(), (group or "").upper()
        )
        for name, group in cursor.fetchall()
    }
    _attribute_groups_cache[position] = groups
    return groups


# Simple in-memory cache for position attributes (they rarely change)
_attributes_cache = {}

@app.get("/attributes/{position}")
@offload_read
def get_attributes_by_position(
    position: str, current_user: User = Depends(get_current_user)
):
    # Check cache first
    if position in _attributes_cache:
        return _attributes_cache[position]

    conn = None
    try:

        # Get the attribute group for this position
        attribute_group = POSITION_TO_ATTRIBUTE_GROUP.get(position, position)

        conn = get_snowflake_connection()
        cursor = conn.cursor()
        cursor.execute(
            f"""
            SELECT ATTRIBUTE_NAME
            FROM {core_table('position_attributes')}
            WHERE POSITION = %s
            ORDER BY DISPLAY_ORDER
        """,
            (attribute_group,),
        )
        attributes = cursor.fetchall()
        attribute_list = [row[0] for row in attributes]

        # Cache the result
        _attributes_cache[position] = attribute_list

        return attribute_list
    except Exception as e:
        logging.exception(e)
        raise HTTPException(status_code=500, detail=f"Error fetching attributes: {e}")
    finally:
        if conn:
            conn.close()


@app.get("/attribute_groups/{position}")
@offload_read
def get_attribute_groups_by_position(
    position: str, current_user: User = Depends(get_current_user)
):
    """{attribute name: chart group} for a report position."""
    conn = None
    try:
        conn = get_snowflake_connection()
        return get_attribute_groups_for_position(conn.cursor(), position)
    except Exception as e:
        logging.exception(e)
        raise HTTPException(
            status_code=500, detail=f"Error fetching attribute groups: {e}"
        )
    finally:
        if conn:
            conn.close()


@app.get("/positions/distinct")
@offload_read
def get_distinct_positions(current_user: User = Depends(get_current_user)):
    """Get list of all available positions for dropdown filters"""
    # Return the same positions used throughout the application
    positions = [
        "GK",
        "RB",
        "LB",
        "RWB",
        "LWB",
        "RCB(3)",
        "LCB(3)",
        "CCB(3)",
        "RCB(2)",
        "LCB(2)",
        "DM",
        "CM",
        "AM",
        "RAM",
        "LAM",
        "RW",
        "LW",
        "Target Man CF",
        "In Behind CF",
    ]
    return positions


@app.post("/matches")
async def add_match(match: Match, current_user: User = Depends(get_current_user)):
    """Add a manual match to the database with separate ID system"""
    conn = None
    try:
        conn = get_snowflake_connection()
        cursor = conn.cursor()

        # Check for duplicate matches by teams and date
        cursor.execute(
            f"""
            SELECT CAFC_MATCH_ID, ID, HOMESQUADNAME, AWAYSQUADNAME, SCHEDULEDDATE, DATA_SOURCE
            FROM {read_table('matches')}
            WHERE HOMESQUADNAME = %s AND AWAYSQUADNAME = %s AND SCHEDULEDDATE = %s
        """,
            (match.homeTeam, match.awayTeam, match.date),
        )
        existing = cursor.fetchone()

        if existing:
            cafc_id, external_id, home, away, date, data_source = existing
            universal_id = get_match_universal_id(
                {
                    "CAFC_MATCH_ID": cafc_id,
                    "ID": external_id,
                    "DATA_SOURCE": data_source,
                }
            )
            return {
                "message": "Match already exists",
                "existing_match": {
                    "cafc_match_id": cafc_id,
                    "external_match_id": external_id,
                    "home_team": home,
                    "away_team": away,
                    "date": date,
                    "data_source": data_source,
                    "universal_id": universal_id,
                },
                "note": f"Use existing {data_source} match with universal ID: {universal_id}",
            }

        if WRITES_TO_CORE:
            # Canonical fixtures reference squads by id (names come from the
            # squads dimension at read time), so both teams must be picked
            # from the existing team list — free-text team names would render
            # as a nameless fixture in APP_COMPAT.matches.
            if match.homeTeamId is None or match.awayTeamId is None:
                raise HTTPException(
                    status_code=400,
                    detail=(
                        "Home and away teams must be selected from the team "
                        "list. Free-text team entry is not supported for "
                        "manual matches."
                    ),
                )
            cursor.execute("SELECT CAFC_DB.CORE.CAFC_FIXTURE_ID_SEQ.NEXTVAL")
            cafc_match_id = cursor.fetchone()[0]
            cursor.execute(
                """
                INSERT INTO CAFC_DB.CORE.FIXTURES
                  (CAFC_FIXTURE_ID, HOME_SQUAD_ID, AWAY_SQUAD_ID,
                   FIXTURE_DATE, CREATED_FROM_SOURCE)
                VALUES (%s, %s, %s, %s, 'MANUAL')
                """,
                (cafc_match_id, match.homeTeamId, match.awayTeamId, match.date),
            )
            cursor.execute(
                """
                INSERT INTO CAFC_DB.CORE.FIXTURE_IDENTITIES
                  (CAFC_FIXTURE_ID, SOURCE_SYSTEM, SOURCE_FIXTURE_ID,
                   SOURCE_CONTEXT, SOURCE_HOME_SQUAD_ID, SOURCE_AWAY_SQUAD_ID,
                   SOURCE_FIXTURE_DATE, MATCH_CONFIDENCE, IS_PRIMARY)
                VALUES (%s, 'MANUAL', %s, 'recruitment-app add-match', %s, %s, %s, 100, TRUE)
                """,
                (
                    cafc_match_id,
                    f"app_{cafc_match_id}",
                    str(match.homeTeamId),
                    str(match.awayTeamId),
                    match.date,
                ),
            )
        else:
            # Get next CAFC ID for manual match using sequence
            cursor.execute("SELECT manual_match_seq.NEXTVAL")
            cafc_match_id = cursor.fetchone()[0]

            # Insert manual match with CAFC_MATCH_ID and all squad metadata if
            # provided. Legacy (non-CORE) path only — CORE mode mints above.
            sql = f"""
                INSERT INTO {write_table('matches')} (
                    HOMESQUADNAME, AWAYSQUADNAME, SCHEDULEDDATE,
                    HOMESQUADID, AWAYSQUADID,
                    HOMESQUADTYPE, AWAYSQUADTYPE,
                    HOMESQUADCOUNTRYID, AWAYSQUADCOUNTRYID,
                    HOMESQUADCOUNTRYNAME, AWAYSQUADCOUNTRYNAME,
                    HOMESQUADSKILLCORNERID, AWAYSQUADSKILLCORNERID,
                    HOMESQUADHEIMSPIELID, AWAYSQUADHEIMSPIELID,
                    HOMESQUADWYSCOUTID, AWAYSQUADWYSCOUTID,
                    CAFC_MATCH_ID, DATA_SOURCE
                ) VALUES (%s, %s, %s, %s, %s, %s, %s, %s, %s, %s, %s, %s, %s, %s, %s, %s, %s, %s, %s)
            """
            values = (
                match.homeTeam,
                match.awayTeam,
                match.date,
                match.homeTeamId,
                match.awayTeamId,
                match.homeTeamType,
                match.awayTeamType,
                match.homeTeamCountryId,
                match.awayTeamCountryId,
                match.homeTeamCountryName,
                match.awayTeamCountryName,
                match.homeTeamSkillCornerId,
                match.awayTeamSkillCornerId,
                match.homeTeamHeimspielId,
                match.awayTeamHeimspielId,
                match.homeTeamWyscoutId,
                match.awayTeamWyscoutId,
                cafc_match_id,
                "internal"
            )
            cursor.execute(sql, values)
        conn.commit()

        universal_id = f"internal_{cafc_match_id}"

        return {
            "message": "Internal match added successfully",
            "match": match,
            "cafc_match_id": cafc_match_id,
            "universal_id": universal_id,
            "data_source": "internal",
            "note": "This match has a separate ID space from external matches - zero collision risk",
        }
    except HTTPException:
        if conn:
            conn.rollback()
        raise
    except Exception as e:
        if conn:
            conn.rollback()
        logging.exception(e)
        raise HTTPException(status_code=500, detail=f"Error adding manual match: {e}")
    finally:
        if conn:
            conn.close()


@app.get("/scout_reports/all")
@offload_read
def get_all_scout_reports(
    current_user: User = Depends(get_current_user),
    page: int = 1,
    limit: int = 20,
    recency_days: Optional[int] = None,
    # Server-side filtering parameters
    performance_scores: Optional[str] = None,  # Comma-separated: "7,8,9,10"
    min_age: Optional[int] = None,
    max_age: Optional[int] = None,
    scout_name: Optional[str] = None,
    player_name: Optional[str] = None,
    report_types: Optional[str] = None,  # Comma-separated: "Player Assessment,Flag"
    purpose: Optional[str] = None,  # "Player Report" or "Loan Report"
    scouting_type: Optional[str] = None,  # "Live" or "Video"
    position: Optional[str] = None,
    match_id: Optional[str] = None,  # Filter by match ID (universal_id format)
    date_from: Optional[str] = None,  # YYYY-MM-DD format (report creation date)
    date_to: Optional[str] = None,  # YYYY-MM-DD format (report creation date)
    fixture_date_from: Optional[str] = None,  # YYYY-MM-DD format (match/fixture date)
    fixture_date_to: Optional[str] = None,  # YYYY-MM-DD format (match/fixture date)
):
    conn = None
    try:
        conn = get_snowflake_connection()
        cursor = conn.cursor()

        offset = (page - 1) * limit

        # Base SQL query for fetching reports - dual column approach for player separation
        base_sql = f"""
            FROM {core_table('scout_reports')} sr
            LEFT JOIN {read_table('players')} p ON (
                (sr.PLAYER_ID = p.PLAYERID AND p.DATA_SOURCE = 'external') OR
                (sr.CAFC_PLAYER_ID = p.CAFC_PLAYER_ID AND p.DATA_SOURCE = 'internal')
            )
            LEFT JOIN {read_table('matches')} m ON (
                (sr.MATCH_ID = m.ID AND m.DATA_SOURCE = 'external') OR
                (sr.MATCH_ID = m.CAFC_MATCH_ID AND m.DATA_SOURCE = 'internal')
            )
            LEFT JOIN {core_table('users')} u ON sr.USER_ID = u.ID
            LEFT JOIN {core_table('scout_report_views')} srv ON (
                sr.ID = srv.SCOUT_REPORT_ID AND srv.USER_ID = {current_user.id}
            )
        """

        where_clauses = []
        sql_params = []

        # Apply role-based filtering
        print(f"🔍 START FILTERING - User: {current_user.username}, Role: {current_user.role}")
        try:
            test_cursor = conn.cursor()
            # Check if USER_ID column exists (using cached schema)
            user_id_exists = has_column("scout_reports", "USER_ID")
            print(f"🔍 USER_ID column exists: {user_id_exists}")

            if user_id_exists:
                # Column exists, apply role-based filtering
                print(f"🔍 Applying filter for role: {current_user.role}")
                if current_user.role == ROLE_SCOUT:
                    # Scouts see ONLY their own reports
                    where_clauses.append("sr.USER_ID = %s")
                    sql_params.append(current_user.id)
                    logging.info(
                        f"Applied scout filtering for user ID: {current_user.id}"
                    )
                elif current_user.role in [ROLE_LOAN_MANAGER, "loan"]:
                    # Loan scouts see ALL loan reports and nothing else
                    where_clauses.append("UPPER(sr.PURPOSE) = UPPER(%s)")
                    sql_params.append("Loan Report")
                    print(f"🔍 LOAN SCOUT FILTER APPLIED - User: {current_user.username} (ID: {current_user.id})")
                    print("🔍 Filter: UPPER(PURPOSE) = UPPER('Loan Report')")
                    logging.info(
                        f"Applied loan scout filtering for user ID: {current_user.id}, username: {current_user.username}"
                    )
                    logging.info("Loan scout filter: UPPER(PURPOSE) = UPPER('Loan Report')")
                elif current_user.role == ROLE_INTEL_REVIEWER:
                    # Intel reviewers see NO scout reports (intel/recs only)
                    where_clauses.append("1 = 0")
                # Admin, Senior Manager, and Manager see ALL reports (no filtering)
                else:
                    logging.info(
                        f"User role '{current_user.role}' - no filtering applied (sees all reports)"
                    )
            else:
                logging.warning("USER_ID column does not exist in scout_reports table")
        except Exception as e:
            logging.error(f"Error checking USER_ID column: {e}")
            # If we can't determine column existence, skip role filtering for safety

        # Apply recency filter
        if recency_days is not None and recency_days > 0:
            # For Snowflake, use DATEADD to filter by date
            where_clauses.append("sr.CREATED_AT >= DATEADD(day, -%s, CURRENT_DATE())")
            sql_params.append(recency_days)

        # Apply server-side filters
        # Performance scores filter (comma-separated)
        if performance_scores:
            scores = [int(s.strip()) for s in performance_scores.split(",") if s.strip().isdigit()]
            if scores:
                placeholders = ", ".join(["%s"] * len(scores))
                where_clauses.append(f"sr.PERFORMANCE_SCORE IN ({placeholders})")
                sql_params.extend(scores)

        # Age range filter
        if min_age is not None:
            where_clauses.append("DATEDIFF(year, p.BIRTHDATE, CURRENT_DATE()) >= %s")
            sql_params.append(min_age)
        if max_age is not None:
            where_clauses.append("DATEDIFF(year, p.BIRTHDATE, CURRENT_DATE()) <= %s")
            sql_params.append(max_age)

        # Scout name filter (case-insensitive partial match)
        # Each word must match first name, last name, full name or username, so
        # a full name like "Phil Chapple" matches across FIRSTNAME + LASTNAME.
        if scout_name:
            for token in scout_name.split():
                where_clauses.append(
                    "(UPPER(u.FIRSTNAME) LIKE UPPER(%s) OR UPPER(u.LASTNAME) LIKE UPPER(%s) "
                    "OR UPPER(u.USERNAME) LIKE UPPER(%s) "
                    "OR UPPER(CONCAT(u.FIRSTNAME, ' ', u.LASTNAME)) LIKE UPPER(%s))"
                )
                search_pattern = f"%{token}%"
                sql_params.extend([search_pattern] * 4)

        # Player name filter (case-insensitive and accent-insensitive partial match)
        if player_name:
            where_clauses.append("p.PLAYERNAME ILIKE %s")
            sql_params.append(f"%{player_name}%")

        # Report types filter (comma-separated)
        if report_types:
            types = [t.strip() for t in report_types.split(",") if t.strip()]
            if types:
                placeholders = ", ".join(["%s"] * len(types))
                where_clauses.append(f"UPPER(sr.REPORT_TYPE) IN ({placeholders})")
                sql_params.extend([t.upper() for t in types])

        # Purpose filter
        if purpose:
            where_clauses.append("UPPER(sr.PURPOSE) = UPPER(%s)")
            sql_params.append(purpose)

        # Scouting type filter (case-insensitive to handle "Live"/"live" and "Video"/"video")
        if scouting_type:
            where_clauses.append("UPPER(sr.SCOUTING_TYPE) = UPPER(%s)")
            sql_params.append(scouting_type)

        # Position filter (case-insensitive partial match)
        if position:
            where_clauses.append("UPPER(sr.POSITION) LIKE UPPER(%s)")
            sql_params.append(f"%{position}%")

        # Match ID filter (exact match for fixture filter)
        if match_id:
            where_clauses.append("sr.MATCH_ID = %s")
            sql_params.append(match_id)

        # Date range filters. Both ends are inclusive of the whole calendar day:
        # the upper bound is "< day after date_to", because CREATED_AT /
        # SCHEDULEDDATE carry a time and "<= 'YYYY-MM-DD'" would drop that day.
        def _parse_day(value: str, name: str) -> str:
            try:
                return date.fromisoformat(value).isoformat()
            except ValueError:
                raise HTTPException(
                    status_code=400, detail=f"{name} must be YYYY-MM-DD"
                )

        if date_from:
            where_clauses.append("sr.CREATED_AT >= TO_DATE(%s)")
            sql_params.append(_parse_day(date_from, "date_from"))
        if date_to:
            where_clauses.append("sr.CREATED_AT < DATEADD(day, 1, TO_DATE(%s))")
            sql_params.append(_parse_day(date_to, "date_to"))

        if fixture_date_from:
            where_clauses.append("m.SCHEDULEDDATE >= TO_DATE(%s)")
            sql_params.append(_parse_day(fixture_date_from, "fixture_date_from"))
        if fixture_date_to:
            where_clauses.append("m.SCHEDULEDDATE < DATEADD(day, 1, TO_DATE(%s))")
            sql_params.append(_parse_day(fixture_date_to, "fixture_date_to"))

        # Construct WHERE clause
        if where_clauses:
            base_sql += " WHERE " + " AND ".join(where_clauses)

        # Get total count. DISTINCT on the report id so it matches the QUALIFY
        # de-duplication in the select below (the players/matches joins can
        # fan a report out into several rows, which inflated the total and
        # produced phantom/short pages, worst on "All Time").
        count_sql = f"SELECT COUNT(DISTINCT sr.ID) {base_sql}"

        # Debug logging for fixture date filter
        if fixture_date_from or fixture_date_to:
            logging.info(f"🗓️ FIXTURE DATE FILTER ACTIVE")
            logging.info(f"  fixture_date_from: {fixture_date_from}")
            logging.info(f"  fixture_date_to: {fixture_date_to}")
            logging.info(f"  Count SQL: {count_sql}")
            logging.info(f"  SQL params: {sql_params}")

        # Log the actual SQL query for debugging
        if current_user.role == "loan":
            logging.info(f"Executing count query: {count_sql}")
            logging.info(f"With params: {sql_params}")

        cursor.execute(count_sql, sql_params)
        total_reports = cursor.fetchone()[0]

        if current_user.role == "loan":
            print(f"🔍 LOAN USER QUERY RESULT: {total_reports} total reports")
            logging.info(f"Loan user sees {total_reports} total reports")

        # Get paginated reports
        # Use QUALIFY to deduplicate scout reports that might match multiple matches
        select_sql = f"""
            SELECT
                sr.CREATED_AT,
                p.PLAYERNAME,
                p.BIRTHDATE,
                m.SCHEDULEDDATE,
                m.HOMESQUADNAME,
                m.AWAYSQUADNAME,
                sr.POSITION,
                sr.PERFORMANCE_SCORE,
                sr.ATTRIBUTE_SCORE,
                sr.ID,
                sr.REPORT_TYPE,
                sr.SCOUTING_TYPE,
                COALESCE(TRIM(CONCAT(u.FIRSTNAME, ' ', u.LASTNAME)), u.USERNAME, 'Unknown Scout') as SCOUT_NAME,
                p.PLAYERID,
                sr.FLAG_CATEGORY,
                sr.PURPOSE,
                p.CAFC_PLAYER_ID,
                p.DATA_SOURCE,
                sr.IS_ARCHIVED,
                CASE WHEN srv.VIEWED_AT IS NOT NULL THEN TRUE ELSE FALSE END as HAS_BEEN_VIEWED,
                sr.IS_POTENTIAL
            {base_sql}
            QUALIFY ROW_NUMBER() OVER (PARTITION BY sr.ID ORDER BY sr.CREATED_AT DESC) = 1
            ORDER BY sr.CREATED_AT DESC, sr.ID DESC
            LIMIT %s OFFSET %s
        """
        sql_params.extend([limit, offset])

        # Debug logging for fixture date filter (SELECT query)
        if fixture_date_from or fixture_date_to:
            logging.info(f"  Select SQL: {select_sql}")
            logging.info(f"  Select params: {sql_params}")

        cursor.execute(select_sql, sql_params)
        reports = cursor.fetchall()

        # Debug logging: Show fixture dates in results
        if fixture_date_from or fixture_date_to:
            fixture_dates = [str(row[3]) if row[3] else "NULL" for row in reports]
            logging.info(f"  Returned {len(reports)} reports with fixture dates: {fixture_dates[:10]}")  # Show first 10

        report_list = []
        for row in reports:
            player_birthdate = row[2]
            age = None
            if player_birthdate:
                today = date.today()
                age = (
                    today.year
                    - player_birthdate.year
                    - (
                        (today.month, today.day)
                        < (player_birthdate.month, player_birthdate.day)
                    )
                )

            # Format fixture details
            fixture_details = "N/A"
            if row[3]:  # fixture_date exists
                fixture_date = str(row[3])
                home_team = row[4] if row[4] else "Unknown"
                away_team = row[5] if row[5] else "Unknown"
                fixture_details = f"{home_team} vs {away_team}"

            # Generate universal_id for navigation using existing helper function
            player_row = {
                "CAFC_PLAYER_ID": row[16],  # cafc_player_id
                "PLAYERID": row[13],  # player_id
                "DATA_SOURCE": row[17],  # data_source
            }
            nav_universal_id = get_player_universal_id(player_row)

            report_list.append(
                {
                    "created_at": str(row[0]),
                    "player_name": row[1],
                    "age": age,
                    "fixture_date": str(row[3]) if row[3] else "N/A",
                    "fixture_details": fixture_details,
                    "home_team": row[4] if row[4] else None,
                    "away_team": row[5] if row[5] else None,
                    "position_played": row[6],
                    "performance_score": row[7],
                    "attribute_score": row[8],
                    "report_id": row[9],
                    "report_type": row[10],
                    "scouting_type": row[11],
                    "scout_name": row[12] if row[12] else "Unknown Scout",
                    "player_id": nav_universal_id,  # Use universal ID for collision-safe navigation
                    "flag_category": row[14],
                    "purpose": row[15] if row[15] else None,
                    "cafc_player_id": row[16],
                    "data_source": row[17],
                    "is_archived": row[18] if row[18] is not None else False,
                    "has_been_viewed": row[19] if row[19] is not None else False,
                    "is_potential": row[20] if row[20] is not None else False,
                    "universal_id": nav_universal_id,  # Also include separately for clarity
                }
            )
        return {
            "total_reports": total_reports,
            "page": page,
            "limit": limit,
            "reports": report_list,
        }
    except HTTPException:
        raise
    except Exception as e:
        logging.exception(e)
        raise HTTPException(
            status_code=500, detail=f"Error fetching scout reports: {e}"
        )
    finally:
        if conn:
            conn.close()


@app.get("/scout_reports/recent")
@offload_read
def get_recent_scout_reports(
    current_user: User = Depends(require_scout_report_reader),
    report_type: Optional[str] = None,  # "Player Assessment", "Flag", etc.
    limit: int = 20,
    offset: int = 0,
    recency_days: Optional[int] = None,
):
    """
    Get recent scout reports for homepage dashboard with infinite scroll support.
    Optimized endpoint with caching for faster homepage loads.
    """
    # Generate cache key
    # Keyed per user: each row carries that user's own read/unread state, so a
    # role-wide key would show one user's viewed flags to another.
    cache_key = f"recent_reports_{report_type}_{limit}_{offset}_{recency_days}_{current_user.role}_{current_user.id}"

    # Check cache
    cached_result = get_cache(cache_key)
    if cached_result is not None:
        return cached_result

    conn = None
    try:
        conn = get_snowflake_connection()
        cursor = conn.cursor()

        # Base SQL query
        base_sql = f"""
            FROM {core_table('scout_reports')} sr
            LEFT JOIN {read_table('players')} p ON (
                (sr.PLAYER_ID = p.PLAYERID AND p.DATA_SOURCE = 'external') OR
                (sr.CAFC_PLAYER_ID = p.CAFC_PLAYER_ID AND p.DATA_SOURCE = 'internal')
            )
            LEFT JOIN {read_table('matches')} m ON (
                (sr.MATCH_ID = m.ID AND m.DATA_SOURCE = 'external') OR
                (sr.MATCH_ID = m.CAFC_MATCH_ID AND m.DATA_SOURCE = 'internal')
            )
            LEFT JOIN {core_table('users')} u ON sr.USER_ID = u.ID
            LEFT JOIN {core_table('scout_report_views')} srv ON (
                sr.ID = srv.SCOUT_REPORT_ID AND srv.USER_ID = {current_user.id}
            )
        """

        where_clauses = []
        sql_params = []

        # Apply role-based filtering
        try:
            user_id_exists = has_column("scout_reports", "USER_ID")
            if user_id_exists:
                if current_user.role == ROLE_SCOUT:
                    # Scouts see ONLY their own reports
                    where_clauses.append("sr.USER_ID = %s")
                    sql_params.append(current_user.id)
                elif current_user.role in [ROLE_LOAN_MANAGER, "loan"]:
                    # Loan scouts see ALL loan reports and nothing else
                    where_clauses.append("UPPER(sr.PURPOSE) = UPPER(%s)")
                    sql_params.append("Loan Report")
                # Admin, Senior Manager, and Manager see ALL reports (no filtering)
        except Exception as e:
            logging.error(f"Error checking USER_ID column: {e}")

        # Apply report type filter
        if report_type:
            where_clauses.append("UPPER(sr.REPORT_TYPE) = UPPER(%s)")
            sql_params.append(report_type)

        # Apply recency filter
        if recency_days is not None and recency_days > 0:
            # Match /scout_reports/all so "Last 7 Days" uses whole calendar days,
            # not an exact rolling 7 x 24 hour window from the current time.
            where_clauses.append("sr.CREATED_AT >= DATEADD(day, -%s, CURRENT_DATE())")
            sql_params.append(recency_days)

        # Construct WHERE clause
        if where_clauses:
            base_sql += " WHERE " + " AND ".join(where_clauses)

        # Get total count (DISTINCT: the players/matches joins can fan a report
        # out into several rows, which inflated the total and has_more)
        count_sql = f"SELECT COUNT(DISTINCT sr.ID) {base_sql}"
        cursor.execute(count_sql, sql_params)
        total_reports = cursor.fetchone()[0]

        # Get paginated reports
        select_sql = f"""
            SELECT
                sr.CREATED_AT,
                p.PLAYERNAME,
                p.BIRTHDATE,
                m.SCHEDULEDDATE,
                m.HOMESQUADNAME,
                m.AWAYSQUADNAME,
                sr.POSITION,
                sr.PERFORMANCE_SCORE,
                sr.ATTRIBUTE_SCORE,
                sr.ID,
                sr.REPORT_TYPE,
                sr.SCOUTING_TYPE,
                COALESCE(TRIM(CONCAT(u.FIRSTNAME, ' ', u.LASTNAME)), u.USERNAME, 'Unknown Scout') as SCOUT_NAME,
                p.PLAYERID,
                sr.FLAG_CATEGORY,
                sr.PURPOSE,
                p.CAFC_PLAYER_ID,
                p.DATA_SOURCE,
                sr.IS_ARCHIVED,
                CASE WHEN srv.VIEWED_AT IS NOT NULL THEN TRUE ELSE FALSE END as HAS_BEEN_VIEWED,
                sr.IS_POTENTIAL,
                sr.SUMMARY
            {base_sql}
            QUALIFY ROW_NUMBER() OVER (PARTITION BY sr.ID ORDER BY sr.CREATED_AT DESC) = 1
            ORDER BY sr.CREATED_AT DESC, sr.ID DESC
            LIMIT %s OFFSET %s
        """
        sql_params.extend([limit, offset])
        cursor.execute(select_sql, sql_params)
        reports = cursor.fetchall()

        report_list = []
        for row in reports:
            player_birthdate = row[2]
            age = None
            if player_birthdate:
                today = date.today()
                age = (
                    today.year
                    - player_birthdate.year
                    - (
                        (today.month, today.day)
                        < (player_birthdate.month, player_birthdate.day)
                    )
                )

            # Format fixture details
            fixture_details = "N/A"
            if row[3]:
                fixture_date = str(row[3])
                home_team = row[4] if row[4] else "Unknown"
                away_team = row[5] if row[5] else "Unknown"
                fixture_details = f"{home_team} vs {away_team}"

            # Generate universal_id
            player_row = {
                "CAFC_PLAYER_ID": row[16],
                "PLAYERID": row[13],
                "DATA_SOURCE": row[17],
            }
            nav_universal_id = get_player_universal_id(player_row)

            report_list.append(
                {
                    "created_at": str(row[0]),
                    "player_name": row[1],
                    "age": age,
                    "fixture_date": str(row[3]) if row[3] else "N/A",
                    "fixture_details": fixture_details,
                    "home_team": row[4] if row[4] else None,
                    "away_team": row[5] if row[5] else None,
                    "position_played": row[6],
                    "performance_score": row[7],
                    "attribute_score": row[8],
                    "report_id": row[9],
                    "report_type": row[10],
                    "scouting_type": row[11],
                    "scout_name": row[12] if row[12] else "Unknown Scout",
                    "player_id": nav_universal_id,
                    "flag_category": row[14],
                    "purpose": row[15] if row[15] else None,
                    "cafc_player_id": row[16],
                    "data_source": row[17],
                    "is_archived": row[18] if row[18] is not None else False,
                    "has_been_viewed": row[19] if row[19] is not None else False,
                    "is_potential": row[20] if row[20] is not None else False,
                    "summary": row[21] if row[21] else None,
                    "universal_id": nav_universal_id,
                }
            )

        result = {
            "total_reports": total_reports,
            "limit": limit,
            "offset": offset,
            "has_more": (offset + limit) < total_reports,
            "reports": report_list,
        }

        # Cache result for 5 minutes
        set_cache(cache_key, result, expiry_minutes=5)

        return result
    except Exception as e:
        error_msg = f"Error fetching recent scout reports: {str(e)}"
        print(f"\n{'='*80}")
        print(f"ERROR in get_recent_scout_reports: {error_msg}")
        print(f"Error type: {type(e).__name__}")
        print(f"{'='*80}\n")
        import traceback
        traceback.print_exc()
        logging.exception(e)
        raise HTTPException(
            status_code=500, detail=error_msg
        )
    finally:
        if conn:
            conn.close()


@app.get("/scout_reports/top-attributes")
@offload_read
def get_top_attribute_reports(
    current_user: User = Depends(require_scout_report_reader),
    recency_days: Optional[int] = None,
    limit: int = 10,
):
    """
    Get top reports sorted by attribute score (for dashboard "Top Attribute Scores" widget).
    This endpoint fetches the ACTUAL top N reports by attribute score within a time period,
    not just the top N from the most recent reports.
    """
    # Generate cache key based on parameters and user role
    cache_key = f"top_attributes_{recency_days}_{limit}_{current_user.role}_{current_user.id if current_user.role in [ROLE_SCOUT, ROLE_LOAN_MANAGER] else 'all'}"

    # Check cache first (5 min TTL for dashboard widgets)
    cached_data = get_cache(cache_key)
    if cached_data is not None:
        return cached_data

    conn = None
    try:
        conn = get_snowflake_connection()
        cursor = conn.cursor()

        # Base SQL query
        base_sql = f"""
            FROM {core_table('scout_reports')} sr
            LEFT JOIN {read_table('players')} p ON (
                (sr.PLAYER_ID = p.PLAYERID AND p.DATA_SOURCE = 'external') OR
                (sr.CAFC_PLAYER_ID = p.CAFC_PLAYER_ID AND p.DATA_SOURCE = 'internal')
            )
            LEFT JOIN {read_table('matches')} m ON (
                (sr.MATCH_ID = m.ID AND m.DATA_SOURCE = 'external') OR
                (sr.MATCH_ID = m.CAFC_MATCH_ID AND m.DATA_SOURCE = 'internal')
            )
            LEFT JOIN {core_table('users')} u ON sr.USER_ID = u.ID
        """

        where_clauses = []
        sql_params = []

        # Apply role-based filtering (same as /scout_reports/all)
        try:
            user_id_exists = has_column("scout_reports", "USER_ID")
            if user_id_exists:
                if current_user.role == ROLE_SCOUT:
                    # Scouts see ONLY their own reports
                    where_clauses.append("sr.USER_ID = %s")
                    sql_params.append(current_user.id)
                elif current_user.role in [ROLE_LOAN_MANAGER, "loan"]:
                    # Loan scouts see ALL loan reports and nothing else
                    where_clauses.append("UPPER(sr.PURPOSE) = UPPER(%s)")
                    sql_params.append("Loan Report")
                # Admin, Senior Manager, and Manager see ALL reports (no filtering)
        except Exception as e:
            logging.error(f"Error checking USER_ID column: {e}")

        # Only include Player Assessment reports
        where_clauses.append("sr.REPORT_TYPE = 'Player Assessment'")

        # Only include reports with valid attribute scores
        where_clauses.append("sr.ATTRIBUTE_SCORE IS NOT NULL")
        where_clauses.append("sr.ATTRIBUTE_SCORE > 0")

        # Apply recency filter
        if recency_days is not None and recency_days > 0:
            # Match /scout_reports/all so dashboard widgets use day boundaries.
            where_clauses.append("sr.CREATED_AT >= DATEADD(day, -%s, CURRENT_DATE())")
            sql_params.append(recency_days)

        # Construct WHERE clause
        if where_clauses:
            base_sql += " WHERE " + " AND ".join(where_clauses)

        # Get top reports ordered by attribute score DESC
        select_sql = f"""
            SELECT
                sr.CREATED_AT,
                p.PLAYERNAME,
                p.BIRTHDATE,
                m.SCHEDULEDDATE,
                m.HOMESQUADNAME,
                m.AWAYSQUADNAME,
                sr.POSITION,
                sr.PERFORMANCE_SCORE,
                sr.ATTRIBUTE_SCORE,
                sr.ID,
                sr.REPORT_TYPE,
                sr.SCOUTING_TYPE,
                COALESCE(TRIM(CONCAT(u.FIRSTNAME, ' ', u.LASTNAME)), u.USERNAME, 'Unknown Scout') as scout_name,
                COALESCE(sr.PLAYER_ID, sr.CAFC_PLAYER_ID) as player_id,
                sr.FLAG_CATEGORY,
                sr.PURPOSE,
                sr.CAFC_PLAYER_ID,
                p.DATA_SOURCE
            {base_sql}
            QUALIFY ROW_NUMBER() OVER (PARTITION BY sr.ID ORDER BY sr.CREATED_AT DESC) = 1
            ORDER BY sr.ATTRIBUTE_SCORE DESC
            LIMIT %s
        """
        sql_params.append(limit)

        cursor.execute(select_sql, sql_params)
        rows = cursor.fetchall()

        report_list = []
        for row in rows:
            # Determine universal ID for navigation (collision-safe)
            data_source = row[17] if row[17] else "external"
            if data_source == "internal":
                nav_universal_id = f"internal_{row[16]}"  # CAFC_PLAYER_ID
            else:
                nav_universal_id = f"external_{row[13]}"  # PLAYER_ID

            fixture_details = None
            if row[3] and row[4] and row[5]:  # SCHEDULEDDATE, HOME, AWAY
                fixture_details = f"{row[4]} vs {row[5]} ({row[3].strftime('%Y-%m-%d') if row[3] else 'N/A'})"

            report_list.append(
                {
                    "created_at": str(row[0]),
                    "player_name": row[1] if row[1] else "Unknown Player",
                    "birth_date": str(row[2]) if row[2] else None,
                    "fixture_date": str(row[3]) if row[3] else None,
                    "fixture_details": fixture_details,
                    "home_team": row[4] if row[4] else None,
                    "away_team": row[5] if row[5] else None,
                    "position_played": row[6],
                    "performance_score": row[7],
                    "attribute_score": row[8],
                    "report_id": row[9],
                    "report_type": row[10],
                    "scouting_type": row[11],
                    "scout_name": row[12] if row[12] else "Unknown Scout",
                    "player_id": nav_universal_id,
                    "flag_category": row[14],
                    "purpose": row[15] if row[15] else None,
                    "cafc_player_id": row[16],
                    "data_source": row[17],
                    "universal_id": nav_universal_id,
                }
            )

        result = {"reports": report_list}

        # Cache for 5 minutes
        set_cache(cache_key, result, expiry_minutes=5)

        return result

    except Exception as e:
        logging.exception(e)
        raise HTTPException(
            status_code=500, detail=f"Error fetching top attribute reports: {e}"
        )
    finally:
        if conn:
            conn.close()


@app.get("/scout_reports/{report_id}")
@offload_read
def get_single_scout_report(
    report_id: int, current_user: User = Depends(require_scout_report_reader)
):
    conn = None
    try:
        conn = get_snowflake_connection()
        cursor = conn.cursor()

        # Fetch main report details
        sql = f"""
            SELECT
                sr.CREATED_AT,
                p.PLAYERNAME,
                p.BIRTHDATE,
                m.HOMESQUADNAME,
                m.AWAYSQUADNAME,
                m.SCHEDULEDDATE,
                sr.POSITION,
                sr.BUILD,
                sr.HEIGHT,
                sr.STRENGTHS,
                sr.WEAKNESSES,
                sr.SUMMARY,
                sr.JUSTIFICATION,
                sr.PERFORMANCE_SCORE,
                sr.SCOUTING_TYPE,
                sr.PURPOSE,
                sr.FORMATION,
                sr.ATTRIBUTE_SCORE,
                COALESCE(TRIM(CONCAT(u.FIRSTNAME, ' ', u.LASTNAME)), u.USERNAME, 'Unknown Scout') as SCOUT_NAME,
                sr.REPORT_TYPE,
                sr.FLAG_CATEGORY,
                sr.OPPOSITION_DETAILS,
                sr.IS_ARCHIVED,
                sr.IS_POTENTIAL,
                sr.CLIP_CATEGORY,
                p.SQUADNAME,
                p.DATA_SOURCE,
                sr.PLAYER_ID,
                sr.CAFC_PLAYER_ID
            FROM {core_table('scout_reports')} sr
            LEFT JOIN {read_table('players')} p ON (
                (sr.PLAYER_ID = p.PLAYERID AND p.DATA_SOURCE = 'external') OR
                (sr.CAFC_PLAYER_ID = p.CAFC_PLAYER_ID AND p.DATA_SOURCE = 'internal')
            )
            LEFT JOIN {read_table('matches')} m ON (
                (sr.MATCH_ID = m.ID AND m.DATA_SOURCE = 'external') OR
                (sr.MATCH_ID = m.CAFC_MATCH_ID AND m.DATA_SOURCE = 'internal')
            )
            LEFT JOIN {core_table('users')} u ON sr.USER_ID = u.ID
            WHERE sr.ID = %s
        """
        values = (report_id,)

        cursor.execute(sql, values)
        report_data = cursor.fetchone()

        if not report_data:
            raise HTTPException(status_code=404, detail="Scout report not found")

        # Calculate age
        player_birthdate = report_data[2]
        age = None
        if player_birthdate:
            today = date.today()
            age = (
                today.year
                - player_birthdate.year
                - (
                    (today.month, today.day)
                    < (player_birthdate.month, player_birthdate.day)
                )
            )

        # Fetch individual attribute scores
        cursor.execute(
            f"""
            SELECT ATTRIBUTE_NAME, ATTRIBUTE_SCORE
            FROM {core_table('scout_report_attribute_scores')}
            WHERE SCOUT_REPORT_ID = %s
            """,
            (report_id,),
        )
        attribute_scores_data = cursor.fetchall()
        individual_attribute_scores = {row[0]: row[1] for row in attribute_scores_data}

        # Calculate non-zero average attribute score
        non_zero_scores = [
            score for score in individual_attribute_scores.values() if score > 0
        ]
        average_attribute_score = (
            sum(non_zero_scores) / len(non_zero_scores) if non_zero_scores else 0
        )

        # Universal ID of the report's actual player, so the frontend never has
        # to re-resolve the player by (non-unique) name.
        if report_data[26] == "internal" and report_data[28]:
            universal_player_id = f"internal_{report_data[28]}"
        elif report_data[26] == "external" and report_data[27]:
            universal_player_id = f"external_{report_data[27]}"
        else:
            universal_player_id = None

        report = {
            "report_id": report_id,
            "created_at": str(report_data[0]),
            "player_name": report_data[1],
            "player_id": universal_player_id,
            "squad_name": report_data[25],
            "age": age,
            "home_squad_name": report_data[3],
            "away_squad_name": report_data[4],
            "fixture_date": str(report_data[5]) if report_data[5] else "N/A",
            "position_played": report_data[6],
            "build": report_data[7],
            "height": report_data[8],
            "strengths": report_data[9].split(", ") if report_data[9] else [],
            "weaknesses": report_data[10].split(", ") if report_data[10] else [],
            "summary": report_data[11],
            "justification": report_data[12],
            "performance_score": report_data[13],
            "scouting_type": report_data[14],
            "purpose_of_assessment": report_data[15],
            "formation": report_data[16],
            "total_attribute_score": report_data[17],
            "scout_name": report_data[18] if report_data[18] else "Unknown Scout",
            "report_type": report_data[19] if report_data[19] else "Player Assessment",
            "flag_category": report_data[20],
            "opposition_details": report_data[21],
            "is_archived": report_data[22] if report_data[22] is not None else False,
            "is_potential": report_data[23] if report_data[23] is not None else False,
            "clip_category": report_data[24],
            "birth_date": str(report_data[2]) if report_data[2] else None,
            "individual_attribute_scores": individual_attribute_scores,
            "attribute_groups": get_attribute_groups_for_position(
                cursor, report_data[6]
            ),
            "average_attribute_score": round(average_attribute_score, 2),
        }

        return report
    except Exception as e:
        logging.exception(e)
        raise HTTPException(
            status_code=500, detail=f"Error fetching single scout report: {e}"
        )
    finally:
        if conn:
            conn.close()


# --- Shareable Report Links Endpoints ---

@app.post("/scout_reports/{report_id}/share")
async def create_shareable_link(
    report_id: int,
    expires_days: Optional[int] = 30,
    current_user: User = Depends(get_current_user)
):
    """
    Generate a shareable link for a scout report.
    Only Manager, Senior Manager, and Admin roles can create links.
    """
    # Check role permission
    if current_user.role not in [ROLE_ADMIN, ROLE_SENIOR_MANAGER, ROLE_MANAGER]:
        raise HTTPException(
            status_code=403,
            detail="Access denied. Manager, Senior Manager, or Admin role required to generate share links."
        )

    conn = None
    try:
        conn = get_snowflake_connection()
        cursor = conn.cursor()

        # Verify report exists
        cursor.execute(f"SELECT ID FROM {core_table('scout_reports')} WHERE ID = %s", (report_id,))
        if not cursor.fetchone():
            raise HTTPException(status_code=404, detail="Scout report not found")

        # Generate unique token
        share_token = str(uuid.uuid4())

        # Calculate expiration date
        expires_at = None
        if expires_days and expires_days > 0:
            # Maximum 90 days
            expires_days = min(expires_days, 90)
            expires_at = datetime.now() + timedelta(days=expires_days)

        # Insert share link
        cursor.execute(
            f"""
            INSERT INTO {core_table('shared_report_links')}
            (REPORT_ID, SHARE_TOKEN, CREATED_BY, EXPIRES_AT, IS_ACTIVE)
            VALUES (%s, %s, %s, %s, %s)
            """,
            (report_id, share_token, current_user.id, expires_at, True)
        )
        conn.commit()

        # Get frontend URL - auto-detect based on environment
        environment = os.getenv("ENVIRONMENT", "development")

        if environment == "production":
            # In production, require explicit FRONTEND_URL or fail with helpful message
            frontend_url = os.getenv("FRONTEND_URL")
            if not frontend_url:
                raise HTTPException(
                    status_code=500,
                    detail="FRONTEND_URL environment variable must be set in production. Please add it in your Railway dashboard."
                )
        else:
            # Development: use localhost or explicit override
            frontend_url = os.getenv("FRONTEND_URL", "http://localhost:3001")

        share_url = f"{frontend_url}/shared-report/{share_token}"

        return {
            "success": True,
            "share_token": share_token,
            "share_url": share_url,
            "expires_at": str(expires_at) if expires_at else None,
            "expires_days": expires_days
        }

    except HTTPException:
        raise
    except Exception as e:
        logging.exception(e)
        if conn:
            conn.rollback()
        raise HTTPException(
            status_code=500,
            detail=f"Error creating shareable link: {e}"
        )
    finally:
        if conn:
            conn.close()


@app.get("/public/report/{token}")
@offload_read
def get_public_report(token: str):
    """
    Get a scout report via public shareable link.
    No authentication required.
    """
    conn = None
    try:
        conn = get_snowflake_connection()
        cursor = conn.cursor()

        # Validate token and get report_id
        cursor.execute(
            f"""
            SELECT REPORT_ID, EXPIRES_AT, IS_ACTIVE
            FROM {core_table('shared_report_links')}
            WHERE SHARE_TOKEN = %s
            """,
            (token,)
        )
        link_data = cursor.fetchone()

        if not link_data:
            raise HTTPException(status_code=404, detail="Share link not found")

        report_id, expires_at, is_active = link_data

        # Check if link is active
        if not is_active:
            raise HTTPException(status_code=403, detail="This share link has been revoked")

        # Check if link has expired
        if expires_at and datetime.now() > expires_at:
            raise HTTPException(status_code=403, detail="This share link has expired")

        # Update access count and last accessed
        cursor.execute(
            f"""
            UPDATE {core_table('shared_report_links')}
            SET ACCESS_COUNT = ACCESS_COUNT + 1,
                LAST_ACCESSED = CURRENT_TIMESTAMP
            WHERE SHARE_TOKEN = %s
            """,
            (token,)
        )
        conn.commit()

        # Fetch full report data (same query as get_single_scout_report)
        sql = f"""
            SELECT
                sr.CREATED_AT,
                p.PLAYERNAME,
                p.BIRTHDATE,
                m.HOMESQUADNAME,
                m.AWAYSQUADNAME,
                m.SCHEDULEDDATE,
                sr.POSITION,
                sr.BUILD,
                sr.HEIGHT,
                sr.STRENGTHS,
                sr.WEAKNESSES,
                sr.SUMMARY,
                sr.JUSTIFICATION,
                sr.PERFORMANCE_SCORE,
                sr.SCOUTING_TYPE,
                sr.PURPOSE,
                sr.FORMATION,
                sr.ATTRIBUTE_SCORE,
                COALESCE(TRIM(CONCAT(u.FIRSTNAME, ' ', u.LASTNAME)), u.USERNAME, 'Unknown Scout') as SCOUT_NAME,
                sr.REPORT_TYPE,
                sr.FLAG_CATEGORY,
                sr.OPPOSITION_DETAILS,
                sr.IS_ARCHIVED,
                sr.IS_POTENTIAL,
                p.POSITION as PLAYER_POSITION,
                p.SQUADNAME
            FROM {core_table('scout_reports')} sr
            LEFT JOIN {read_table('players')} p ON (
                (sr.PLAYER_ID = p.PLAYERID AND p.DATA_SOURCE = 'external') OR
                (sr.CAFC_PLAYER_ID = p.CAFC_PLAYER_ID AND p.DATA_SOURCE = 'internal')
            )
            LEFT JOIN {read_table('matches')} m ON (
                (sr.MATCH_ID = m.ID AND m.DATA_SOURCE = 'external') OR
                (sr.MATCH_ID = m.CAFC_MATCH_ID AND m.DATA_SOURCE = 'internal')
            )
            LEFT JOIN {core_table('users')} u ON sr.USER_ID = u.ID
            WHERE sr.ID = %s
        """
        cursor.execute(sql, (report_id,))
        report_data = cursor.fetchone()

        if not report_data:
            raise HTTPException(status_code=404, detail="Scout report not found")

        # Calculate age
        player_birthdate = report_data[2]
        age = None
        if player_birthdate:
            today = date.today()
            age = (
                today.year
                - player_birthdate.year
                - (
                    (today.month, today.day)
                    < (player_birthdate.month, player_birthdate.day)
                )
            )

        # Fetch individual attribute scores
        cursor.execute(
            f"""
            SELECT ATTRIBUTE_NAME, ATTRIBUTE_SCORE
            FROM {core_table('scout_report_attribute_scores')}
            WHERE SCOUT_REPORT_ID = %s
            """,
            (report_id,),
        )
        attribute_scores_data = cursor.fetchall()
        individual_attribute_scores = {row[0]: row[1] for row in attribute_scores_data}

        # Calculate non-zero average attribute score
        non_zero_scores = [
            score for score in individual_attribute_scores.values() if score > 0
        ]
        average_attribute_score = (
            sum(non_zero_scores) / len(non_zero_scores) if non_zero_scores else 0
        )

        report = {
            "report_id": report_id,
            "created_at": str(report_data[0]),
            "player_name": report_data[1],
            "age": age,
            "birth_date": str(player_birthdate) if player_birthdate else None,
            "home_squad_name": report_data[3],
            "away_squad_name": report_data[4],
            "fixture_date": str(report_data[5]) if report_data[5] else "N/A",
            "position_played": report_data[6],
            "build": report_data[7],
            "height": report_data[8],
            "strengths": report_data[9].split(", ") if report_data[9] else [],
            "weaknesses": report_data[10].split(", ") if report_data[10] else [],
            "summary": report_data[11],
            "justification": report_data[12],
            "performance_score": report_data[13],
            "scouting_type": report_data[14],
            "purpose_of_assessment": report_data[15],
            "formation": report_data[16],
            "total_attribute_score": report_data[17],
            "scout_name": report_data[18] if report_data[18] else "Unknown Scout",
            "report_type": report_data[19] if report_data[19] else "Player Assessment",
            "flag_category": report_data[20],
            "opposition_details": report_data[21],
            "is_archived": report_data[22] if report_data[22] is not None else False,
            "is_potential": report_data[23] if report_data[23] is not None else False,
            "player_position": report_data[24],
            "squad_name": report_data[25],
            "individual_attribute_scores": individual_attribute_scores,
            "attribute_groups": get_attribute_groups_for_position(
                cursor, report_data[6]
            ),
            "average_attribute_score": round(average_attribute_score, 2),
            "is_shared_view": True  # Flag to indicate this is a public/shared view
        }

        return report

    except HTTPException:
        raise
    except Exception as e:
        logging.exception(e)
        raise HTTPException(
            status_code=500,
            detail=f"Error fetching public report: {e}"
        )
    finally:
        if conn:
            conn.close()


@app.get("/scout_reports/{report_id}/shares")
@offload_read
def get_report_share_links(
    report_id: int,
    current_user: User = Depends(get_current_user)
):
    """
    Get all share links for a specific report.
    Only Manager, Senior Manager, and Admin roles can view share links.
    """
    # Check role permission
    if current_user.role not in [ROLE_ADMIN, ROLE_SENIOR_MANAGER, ROLE_MANAGER]:
        raise HTTPException(
            status_code=403,
            detail="Access denied. Manager, Senior Manager, or Admin role required."
        )

    conn = None
    try:
        conn = get_snowflake_connection()
        cursor = conn.cursor()

        # Verify report exists
        cursor.execute(f"SELECT ID FROM {core_table('scout_reports')} WHERE ID = %s", (report_id,))
        if not cursor.fetchone():
            raise HTTPException(status_code=404, detail="Scout report not found")

        # Get all share links for this report
        cursor.execute(
            f"""
            SELECT
                sl.SHARE_TOKEN,
                sl.CREATED_AT,
                sl.EXPIRES_AT,
                sl.ACCESS_COUNT,
                sl.LAST_ACCESSED,
                sl.IS_ACTIVE,
                COALESCE(TRIM(CONCAT(u.FIRSTNAME, ' ', u.LASTNAME)), u.USERNAME, 'Unknown') as CREATED_BY_NAME
            FROM {core_table('shared_report_links')} sl
            LEFT JOIN {core_table('users')} u ON sl.CREATED_BY = u.ID
            WHERE sl.REPORT_ID = %s
            ORDER BY sl.CREATED_AT DESC
            """,
            (report_id,)
        )

        links_data = cursor.fetchall()

        # Get frontend URL - auto-detect based on environment
        environment = os.getenv("ENVIRONMENT", "development")

        if environment == "production":
            # In production, require explicit FRONTEND_URL
            frontend_url = os.getenv("FRONTEND_URL")
            if not frontend_url:
                raise HTTPException(
                    status_code=500,
                    detail="FRONTEND_URL environment variable must be set in production. Please add it in your Railway dashboard."
                )
        else:
            # Development: use localhost or explicit override
            frontend_url = os.getenv("FRONTEND_URL", "http://localhost:3001")

        links = []
        for link in links_data:
            links.append({
                "share_token": link[0],
                "share_url": f"{frontend_url}/shared-report/{link[0]}",
                "created_at": str(link[1]),
                "expires_at": str(link[2]) if link[2] else None,
                "access_count": link[3],
                "last_accessed": str(link[4]) if link[4] else None,
                "is_active": link[5],
                "created_by": link[6]
            })

        return {
            "report_id": report_id,
            "links": links,
            "total_links": len(links)
        }

    except HTTPException:
        raise
    except Exception as e:
        logging.exception(e)
        raise HTTPException(
            status_code=500,
            detail=f"Error fetching share links: {e}"
        )
    finally:
        if conn:
            conn.close()


@app.delete("/shared-reports/{token}")
async def revoke_share_link(
    token: str,
    current_user: User = Depends(get_current_user)
):
    """
    Revoke (deactivate) a share link.
    Only Manager, Senior Manager, Admin roles, or the creator can revoke.
    """
    # Check role permission
    if current_user.role not in [ROLE_ADMIN, ROLE_SENIOR_MANAGER, ROLE_MANAGER]:
        raise HTTPException(
            status_code=403,
            detail="Access denied. Manager, Senior Manager, or Admin role required."
        )

    conn = None
    try:
        conn = get_snowflake_connection()
        cursor = conn.cursor()

        # Check if link exists and get creator
        cursor.execute(
            f"SELECT CREATED_BY FROM {core_table('shared_report_links')} WHERE SHARE_TOKEN = %s",
            (token,)
        )
        result = cursor.fetchone()

        if not result:
            raise HTTPException(status_code=404, detail="Share link not found")

        created_by = result[0]

        # Allow if user is admin/senior_manager/manager OR is the creator
        if current_user.role not in [ROLE_ADMIN, ROLE_SENIOR_MANAGER, ROLE_MANAGER] and created_by != current_user.id:
            raise HTTPException(
                status_code=403,
                detail="You can only revoke your own share links"
            )

        # Deactivate the link
        cursor.execute(
            f"UPDATE {core_table('shared_report_links')} SET IS_ACTIVE = FALSE WHERE SHARE_TOKEN = %s",
            (token,)
        )
        conn.commit()

        return {
            "success": True,
            "message": "Share link has been revoked"
        }

    except HTTPException:
        raise
    except Exception as e:
        logging.exception(e)
        if conn:
            conn.rollback()
        raise HTTPException(
            status_code=500,
            detail=f"Error revoking share link: {e}"
        )
    finally:
        if conn:
            conn.close()


@app.post("/scout_reports/{report_id}/mark-viewed")
async def mark_report_viewed(
    report_id: int, current_user: User = Depends(get_current_user)
):
    """
    Mark a scout report as viewed by the current user.
    This tracks which reports each user has opened for unread indicators.
    """
    conn = None
    try:
        conn = get_snowflake_connection()
        cursor = conn.cursor()

        # Use MERGE to insert if not exists, or update if already exists
        cursor.execute(
            f"""
            MERGE INTO {core_table('scout_report_views')} AS target
            USING (SELECT %s AS SCOUT_REPORT_ID, %s AS USER_ID) AS source
            ON target.SCOUT_REPORT_ID = source.SCOUT_REPORT_ID
               AND target.USER_ID = source.USER_ID
            WHEN NOT MATCHED THEN
                INSERT (SCOUT_REPORT_ID, USER_ID, VIEWED_AT)
                VALUES (source.SCOUT_REPORT_ID, source.USER_ID, CURRENT_TIMESTAMP())
            WHEN MATCHED THEN
                UPDATE SET VIEWED_AT = CURRENT_TIMESTAMP()
        """,
            (report_id, current_user.id),
        )

        conn.commit()
        invalidate_cache_by_prefix(["recent_reports_"])
        return {"success": True, "message": "Report marked as viewed"}

    except Exception as e:
        logging.exception(e)
        raise HTTPException(
            status_code=500, detail=f"Error marking report as viewed: {e}"
        )
    finally:
        if conn:
            conn.close()


@app.post("/scout_reports/mark-all-viewed")
async def mark_all_reports_viewed(current_user: User = Depends(get_current_user)):
    """
    Mark all visible scout reports as viewed for the current user.
    Respects role-based filtering (scouts see only their reports, loan users see their reports + loan reports, etc.)
    Returns the count of reports marked as viewed.
    """
    conn = None
    try:
        conn = get_snowflake_connection()
        cursor = conn.cursor()

        # Build WHERE clause based on user role (same logic as GET /scout_reports/all)
        where_clauses = []
        sql_params = []

        # Check if USER_ID column exists
        user_id_exists = has_column("scout_reports", "USER_ID")

        if user_id_exists:
            if current_user.role == "scout":
                # Scout sees only their own reports
                where_clauses.append("sr.USER_ID = %s")
                sql_params.append(current_user.id)
                logging.info(f"Marking all reports for scout user ID: {current_user.id}")
            elif current_user.role in [ROLE_LOAN_MANAGER, "loan"]:
                # Loan scouts see ALL loan reports and nothing else
                where_clauses.append("UPPER(sr.PURPOSE) = UPPER(%s)")
                sql_params.append("Loan Report")
                logging.info(f"Marking all reports for loan user ID: {current_user.id}")
            else:
                # Manager/Admin see all reports - no filter needed
                logging.info(f"Marking all reports for {current_user.role} user")

        # Get all report IDs that match the filter
        where_clause_sql = ""
        if where_clauses:
            where_clause_sql = " WHERE " + " AND ".join(where_clauses)

        get_report_ids_sql = f"""
            SELECT sr.ID
            FROM {core_table('scout_reports')} sr
            {where_clause_sql}
        """

        cursor.execute(get_report_ids_sql, sql_params)
        report_ids = [row[0] for row in cursor.fetchall()]

        if not report_ids:
            return {
                "success": True,
                "reports_marked": 0,
                "message": "No reports to mark as viewed"
            }

        # Use MERGE to bulk insert/update viewed status for all reports
        # Build dynamic SQL for bulk MERGE operation
        merge_sql = f"""
            MERGE INTO {core_table('scout_report_views')} AS target
            USING (
                SELECT sr.ID AS SCOUT_REPORT_ID, %s AS USER_ID
                FROM {core_table('scout_reports')} sr
                WHERE sr.ID IN ({{placeholders}})
            ) AS source
            ON target.SCOUT_REPORT_ID = source.SCOUT_REPORT_ID
               AND target.USER_ID = source.USER_ID
            WHEN NOT MATCHED THEN
                INSERT (SCOUT_REPORT_ID, USER_ID, VIEWED_AT)
                VALUES (source.SCOUT_REPORT_ID, source.USER_ID, CURRENT_TIMESTAMP())
            WHEN MATCHED THEN
                UPDATE SET VIEWED_AT = CURRENT_TIMESTAMP()
        """.format(placeholders=", ".join(["%s"] * len(report_ids)))

        # Parameters: current_user.id first, then all report_ids
        merge_params = [current_user.id] + report_ids

        cursor.execute(merge_sql, merge_params)
        conn.commit()
        invalidate_cache_by_prefix(["recent_reports_"])

        logging.info(f"Marked {len(report_ids)} reports as viewed for user {current_user.username} (ID: {current_user.id})")

        return {
            "success": True,
            "reports_marked": len(report_ids),
            "message": f"Marked {len(report_ids)} report(s) as viewed"
        }

    except Exception as e:
        logging.exception(e)
        raise HTTPException(
            status_code=500, detail=f"Error marking all reports as viewed: {e}"
        )
    finally:
        if conn:
            conn.close()


# --- Player Profile Endpoints ---
class PlayerNote(BaseModel):
    player_id: int
    note_content: str
    is_private: Optional[bool] = True


# PlayerPipelineStatus removed - will be added later


def build_flow_history_actor_name(first_name, last_name, username) -> Optional[str]:
    return " ".join(part for part in [first_name, last_name] if part) or username or None


def format_flow_history_deal_type(deal_type: Optional[str]) -> Optional[str]:
    if not deal_type:
        return None

    labels = {
        "free": "Free Transfer",
        "permanent": "Permanent",
        "loan": "Loan",
        "loan_with_option": "Loan With Option",
        "na": "N/A",
    }
    return labels.get(deal_type.lower(), deal_type)


@app.get("/players/{player_id}/flow-history")
@offload_read
def get_player_flow_history(
    player_id: str, current_user: User = Depends(get_current_user)
):
    if current_user.role not in [ROLE_ADMIN, ROLE_SENIOR_MANAGER]:
        raise HTTPException(status_code=403, detail="Not authorized to view flow history")

    cache_key = f"player_flow_history_{player_id}_{current_user.role}_{current_user.id if current_user.role in [ROLE_SCOUT, ROLE_LOAN_MANAGER] else 'all'}"

    cached_data = get_cache(cache_key)
    if cached_data is not None:
        return cached_data

    conn = None
    try:
        conn = get_snowflake_connection()
        cursor = conn.cursor()

        # These tables are optional in some environments and may not be present
        # in older in-memory schema caches if they were created after startup.
        ensure_table_schema("player_list_items")
        ensure_table_schema("player_stage_history")

        player_data, data_source = find_player_by_universal_or_legacy_id(player_id, cursor)
        if not player_data:
            raise HTTPException(status_code=404, detail="Player not found")

        external_player_id = player_data[0]
        cafc_player_id = player_data[1]
        player_name = player_data[2]
        player_dob = player_data[5]
        actual_player_id = external_player_id if data_source == "external" else cafc_player_id

        events = []

        def append_event(event_at, **payload):
            events.append(
                {
                    **payload,
                    "event_at": serialize_datetime(event_at),
                    "_sort_at": event_at,
                }
            )

        if get_table_columns("player_list_items"):
            try:
                cursor.execute(
                    f"""
                    SELECT
                        pli.ID,
                        pli.LIST_ID,
                        pl.LIST_NAME,
                        pli.STAGE,
                        pli.CREATED_AT,
                        u.FIRSTNAME,
                        u.LASTNAME,
                        u.USERNAME
                    FROM {core_table('player_list_items')} pli
                    LEFT JOIN {core_table('player_lists')} pl ON pli.LIST_ID = pl.ID
                    LEFT JOIN {core_table('users')} u ON pli.ADDED_BY = u.ID
                    WHERE pli.PLAYER_ID = %s OR pli.CAFC_PLAYER_ID = %s
                    ORDER BY pli.CREATED_AT DESC
                """,
                    (external_player_id, cafc_player_id),
                )
                for row in cursor.fetchall():
                    actor_name = build_flow_history_actor_name(row[5], row[6], row[7])
                    stage_label = row[3] or "Stage 1"
                    append_event(
                        row[4],
                        id=f"list_added_{row[0]}",
                        event_type="list_added",
                        title=f"Added to {row[2] or 'Player List'}",
                        subtitle=f"Entered at {stage_label}",
                        actor_name=actor_name,
                        source_table="PLAYER_LIST_ITEMS",
                        list_name=row[2],
                        new_stage=stage_label,
                    )
            except Exception as e:
                logging.warning(f"Could not build player flow list events for {player_id}: {e}")

        if get_table_columns("player_stage_history"):
            try:
                cursor.execute(
                    f"""
                    SELECT
                        psh.ID,
                        pl.LIST_NAME,
                        psh.OLD_STAGE,
                        psh.NEW_STAGE,
                        psh.REASON,
                        psh.DESCRIPTION,
                        psh.CHANGED_AT,
                        u.FIRSTNAME,
                        u.LASTNAME,
                        u.USERNAME
                    FROM {core_table('player_stage_history')} psh
                    LEFT JOIN {core_table('player_lists')} pl ON psh.LIST_ID = pl.ID
                    LEFT JOIN {core_table('users')} u ON psh.CHANGED_BY = u.ID
                    WHERE psh.PLAYER_ID = %s
                    ORDER BY psh.CHANGED_AT DESC
                """,
                    (actual_player_id,),
                )
                for row in cursor.fetchall():
                    actor_name = build_flow_history_actor_name(row[7], row[8], row[9])
                    old_stage = row[2]
                    new_stage = row[3]
                    stage_transition = (
                        f"{old_stage or 'Unassigned'} → {new_stage}"
                        if old_stage
                        else f"Moved to {new_stage}"
                    )
                    append_event(
                        row[6],
                        id=f"stage_changed_{row[0]}",
                        event_type="stage_changed",
                        title=stage_transition,
                        subtitle=f"{row[1] or 'Player List'}{f' · {row[4]}' if row[4] else ''}",
                        actor_name=actor_name,
                        source_table="PLAYER_STAGE_HISTORY",
                        list_name=row[1],
                        old_stage=old_stage,
                        new_stage=new_stage,
                        reason=row[4],
                        description=row[5],
                    )
            except Exception as e:
                logging.warning(f"Could not build player flow stage events for {player_id}: {e}")

        # Agent recommendations are intel-sensitive: only SMT roles (admin /
        # senior manager / manager) see recommendation events in the flow
        # history. Scouts and loan managers are excluded, matching the player
        # profile's intel-report restriction.
        if (
            current_user.role in (ROLE_ADMIN, ROLE_SENIOR_MANAGER, ROLE_MANAGER)
            and get_table_columns("player_recommendations")
        ):
            try:
                recommendation_select = build_recommendation_select()
                cursor.execute(
                    f"""
                    WITH recommendation_feed AS (
                        {recommendation_select}
                    )
                    SELECT *
                    FROM recommendation_feed rf
                    WHERE
                        (rf.LINKED_PLAYER_ID = %s)
                        OR (rf.LINKED_CAFC_PLAYER_ID = %s)
                        OR (
                            NORMALIZE_TEXT_UDF(rf.PLAYER_NAME) = NORMALIZE_TEXT_UDF(%s)
                            AND (
                                %s IS NULL
                                OR rf.PLAYER_DATE_OF_BIRTH IS NULL
                                OR rf.PLAYER_DATE_OF_BIRTH = %s
                            )
                        )
                    ORDER BY rf.CREATED_AT DESC
                """,
                    (external_player_id, cafc_player_id, player_name, player_dob, player_dob),
                )
                recommendation_rows = cursor.fetchall()

                for row in recommendation_rows:
                    recommendation_id = row[0]
                    agent_name = row[1]
                    agency = row[2]
                    submitted_by_name = " ".join(part for part in [row[37], row[38]] if part) or row[36]
                    submission_at = row[29] or row[5]
                    deal_type = format_flow_history_deal_type(row[11])
                    recommendation_status = row[25]
                    agent_status = row[44] or "Active"
                    agent_status_updated_at = row[45]

                    # Reuse the same serializer/formatting used everywhere else recommendation
                    # deal details are shown (e.g. the Intel History agent card), so the flow
                    # history figures always match - asking fee, wages, contract, positions,
                    # deal types.
                    recommendation_detail = serialize_recommendation_row(row)

                    submit_parts = [part for part in [agent_name, agency, deal_type] if part]
                    append_event(
                        submission_at,
                        id=f"recommendation_submitted_{recommendation_id}",
                        event_type="recommendation_submitted",
                        title="External recommendation submitted",
                        subtitle=" · ".join(submit_parts) if submit_parts else "Agent recommendation received",
                        actor_name=submitted_by_name,
                        source_table="PLAYER_RECOMMENDATIONS",
                        recommendation_status=recommendation_status,
                        agent_status=agent_status,
                        agent_name=agent_name,
                        agency=agency,
                        description=row[23],
                        recommended_position=recommendation_detail.recommended_position,
                        potential_deal_type=recommendation_detail.potential_deal_type,
                        transfer_fee=recommendation_detail.transfer_fee,
                        expected_wages_per_week=recommendation_detail.expected_wages_per_week,
                        expected_wages_currency=recommendation_detail.expected_wages_currency,
                        wage_basis=recommendation_detail.wage_basis,
                        confirmed_contract_expiry=recommendation_detail.confirmed_contract_expiry,
                        contract_options=recommendation_detail.contract_options,
                        agreement_type=recommendation_detail.agreement_type,
                    )

                    # Fetch notes history first so status-change events can absorb any
                    # note written at the exact same moment (same request writes both
                    # rows with an identical timestamp - see insert_recommendation_note_
                    # history_if_changed's changed_at param). A note only becomes its
                    # own standalone timeline event when nothing else happened with it.
                    notes_by_timestamp = {}
                    try:
                        ensure_recommendation_notes_history_table(cursor)
                        notes_history = fetch_recommendation_notes_history(
                            cursor,
                            recommendation_id,
                            include_actor_names=True,
                        )
                        for note_item in notes_history:
                            notes_by_timestamp.setdefault(note_item.created_at, []).append(note_item)
                    except Exception as e:
                        logging.warning(
                            f"Could not fetch recommendation notes history for player {player_id}, recommendation {recommendation_id}: {e}"
                        )

                    consumed_note_ids = set()

                    if get_table_columns("status_history"):
                        try:
                            status_history = fetch_recommendation_status_history(
                                cursor,
                                recommendation_id,
                                include_actor_names=True,
                            )
                            for history_item in status_history:
                                changed_at = history_item.changed_at
                                matched_notes = notes_by_timestamp.get(changed_at, [])
                                for matched_note in matched_notes:
                                    consumed_note_ids.add(matched_note.id)
                                append_event(
                                    datetime.fromisoformat(changed_at) if changed_at else None,
                                    id=f"recommendation_status_changed_{history_item.id}",
                                    event_type="recommendation_status_changed",
                                    title=f"Recommendation review updated to {history_item.new_status}",
                                    subtitle=" → ".join(
                                        part
                                        for part in [history_item.old_status, history_item.new_status]
                                        if part
                                    ),
                                    actor_name=history_item.changed_by_name,
                                    source_table="STATUS_HISTORY",
                                    recommendation_status=history_item.new_status,
                                    agent_status=agent_status,
                                    agent_name=agent_name,
                                    agency=agency,
                                    description=matched_notes[0].note_content if matched_notes else None,
                                )
                        except Exception as e:
                            logging.warning(
                                f"Could not build recommendation status history for player {player_id}, recommendation {recommendation_id}: {e}"
                            )

                    for notes_at_timestamp in notes_by_timestamp.values():
                        for note_item in notes_at_timestamp:
                            if note_item.id in consumed_note_ids:
                                continue
                            created_at = note_item.created_at
                            append_event(
                                datetime.fromisoformat(created_at) if created_at else None,
                                id=f"recommendation_note_added_{note_item.id}",
                                event_type="recommendation_note_added",
                                title="Shared note added",
                                subtitle=note_item.note_content[:80],
                                actor_name=note_item.created_by_name,
                                source_table="RECOMMENDATION_NOTES_HISTORY",
                                agent_name=agent_name,
                                agency=agency,
                                description=note_item.note_content,
                            )

                    if agent_status_updated_at:
                        append_event(
                            agent_status_updated_at,
                            id=f"recommendation_agent_status_changed_{recommendation_id}",
                            event_type="recommendation_agent_status_changed",
                            title=f"Agent availability marked as {agent_status}",
                            subtitle=" · ".join(part for part in [agent_name, agency] if part) or "Agent update",
                            actor_name=agent_name or agency,
                            source_table="PLAYER_RECOMMENDATIONS",
                            recommendation_status=recommendation_status,
                            agent_status=agent_status,
                            agent_name=agent_name,
                            agency=agency,
                        )
            except Exception as e:
                logging.warning(f"Could not build recommendation flow history for {player_id}: {e}")

        events.sort(
            key=lambda event: (
                event["_sort_at"] is not None,
                event["_sort_at"] or datetime.min,
            ),
            reverse=True,
        )

        response = {
            "player_id": player_id,
            "total_events": len(events),
            "events": [{k: v for k, v in event.items() if k != "_sort_at"} for event in events],
        }
        set_cache(cache_key, response, expiry_minutes=5)
        return response

    except HTTPException:
        raise
    except Exception as e:
        logging.exception(e)
        raise HTTPException(
            status_code=500, detail=f"Error fetching player flow history: {e}"
        )
    finally:
        if conn:
            conn.close()


@app.get("/players/{player_id}/profile")
@offload_read
def get_player_profile(
    player_id: str, current_user: User = Depends(get_current_user)
):
    # Generate cache key based on player_id and user role (scouts/loan_manager see filtered data)
    cache_key = f"player_profile_v2_{player_id}_{current_user.role}_{current_user.id if current_user.role in [ROLE_SCOUT, ROLE_LOAN_MANAGER] else 'all'}"

    # Check cache first
    cached_data = get_cache(cache_key)
    if cached_data is not None:
        return cached_data

    conn = None
    try:
        conn = get_snowflake_connection()
        cursor = conn.cursor()

        # Get player basic info using universal ID or dual ID lookup
        player_data, data_source = find_player_by_universal_or_legacy_id(
            player_id, cursor
        )

        if not player_data:
            raise HTTPException(status_code=404, detail="Player not found")

        # Determine which player ID to use for scout reports lookup
        # Extract the actual ID being used for this player from the found data
        actual_player_id = (
            player_data[0] if data_source == "external" else player_data[1]
        )  # PLAYERID vs CAFC_PLAYER_ID

        # Use correct column based on data source
        player_id_column = "sr.PLAYER_ID" if data_source == "external" else "sr.CAFC_PLAYER_ID"

        # Get scout reports
        scout_sql = f"""
            SELECT sr.ID, sr.CREATED_AT, sr.REPORT_TYPE, sr.SCOUTING_TYPE,
                   sr.PERFORMANCE_SCORE, sr.ATTRIBUTE_SCORE, sr.SUMMARY,
                   u.USERNAME, sr.IS_POTENTIAL
            FROM {core_table('scout_reports')} sr
            LEFT JOIN {core_table('users')} u ON sr.USER_ID = u.ID
            WHERE {player_id_column} = %s
            ORDER BY sr.CREATED_AT DESC
        """

        # Apply role-based filtering for scout reports
        scout_values = (actual_player_id,)
        try:
            # Check if USER_ID column exists
            test_cursor = conn.cursor()
            test_cursor.execute(f"SELECT USER_ID, PURPOSE FROM {core_table('scout_reports')} LIMIT 1")
            if current_user.role == ROLE_SCOUT:
                # Scouts see ONLY their own reports
                scout_sql = scout_sql.replace(
                    f"WHERE {player_id_column} = %s",
                    f"WHERE {player_id_column} = %s AND sr.USER_ID = %s",
                )
                scout_values = (actual_player_id, current_user.id)
            elif current_user.role in [ROLE_LOAN_MANAGER, "loan"]:
                # Loan scouts see ALL loan reports and nothing else
                scout_sql = scout_sql.replace(
                    f"WHERE {player_id_column} = %s",
                    f"WHERE {player_id_column} = %s AND UPPER(sr.PURPOSE) = UPPER(%s)",
                )
                scout_values = (actual_player_id, "Loan Report")
            elif current_user.role == ROLE_INTEL_REVIEWER:
                # Intel reviewers see NO scout reports (intel/recs only)
                scout_sql = scout_sql.replace(
                    f"WHERE {player_id_column} = %s",
                    f"WHERE {player_id_column} = %s AND 1 = 0",
                )
            # Admin, Senior Manager, and Manager see ALL reports (no filtering)
        except:
            pass

        cursor.execute(scout_sql, scout_values)
        scout_reports = cursor.fetchall()

        has_current_wages_min = has_column("player_information", "CURRENT_WAGES_MIN")
        has_current_wages_max = has_column("player_information", "CURRENT_WAGES_MAX")
        has_expected_wages_min = has_column("player_information", "EXPECTED_WAGES_MIN")
        has_expected_wages_max = has_column("player_information", "EXPECTED_WAGES_MAX")
        has_intel_type = has_column("player_information", "INTEL_TYPE")

        # Get intel reports
        intel_sql = f"""
            SELECT pi.ID, pi.CREATED_AT, pi.CONTACT_NAME, pi.CONTACT_ORGANISATION,
                   pi.ACTION_REQUIRED, pi.CONVERSATION_NOTES, pi.TRANSFER_FEE,
                   pi.CURRENT_WAGES, pi.EXPECTED_WAGES, pi.CONTRACT_EXPIRY,
                   pi.POTENTIAL_DEAL_TYPE, u.USERNAME, u.FIRSTNAME, u.LASTNAME,
                   pi.DATE_OF_INFORMATION,
                   {"pi.CURRENT_WAGES_MIN" if has_current_wages_min else "NULL"},
                   {"pi.CURRENT_WAGES_MAX" if has_current_wages_max else "NULL"},
                   {"pi.EXPECTED_WAGES_MIN" if has_expected_wages_min else "NULL"},
                   {"pi.EXPECTED_WAGES_MAX" if has_expected_wages_max else "NULL"},
                   {("pi.INTEL_TYPE" if has_intel_type else "'player_information'")}
            FROM {core_table('player_information')} pi
            LEFT JOIN {core_table('users')} u ON pi.USER_ID = u.ID
            WHERE pi.PLAYER_ID = %s
            ORDER BY pi.CREATED_AT DESC
        """

        # Apply role-based filtering for intel reports. Intel carries
        # transfer/wage/contact data, so it follows the same access rule as
        # agent recommendations: SMT roles (admin / senior manager / manager)
        # see all of a player's intel; scouts see only their own; everyone
        # else (e.g. loan managers, agents) sees none.
        intel_reports = []
        intel_values = (actual_player_id,)
        run_intel_query = True
        if current_user.role in (ROLE_ADMIN, ROLE_SENIOR_MANAGER, ROLE_MANAGER, ROLE_INTEL_REVIEWER):
            pass  # SMT roles + intel reviewer see all intel for the player
        elif current_user.role == ROLE_SCOUT:
            try:
                # Check if USER_ID column exists (using cached schema)
                if has_column("player_information", "USER_ID"):
                    intel_sql = intel_sql.replace(
                        "WHERE pi.PLAYER_ID = %s",
                        "WHERE pi.PLAYER_ID = %s AND pi.USER_ID = %s",
                    )
                    intel_values = (actual_player_id, current_user.id)
            except:
                pass
        else:
            # Loan managers and any other non-SMT role: no intel access.
            run_intel_query = False

        if run_intel_query:
            cursor.execute(intel_sql, intel_values)
            intel_reports = cursor.fetchall()

        # Get agent recommendations linked to this player. New rows match
        # exactly via LINKED_UNIVERSAL_ID (set at submission time by
        # /agents/recommendations); legacy rows fall through to the same
        # fuzzy name-match used by the flow history endpoint, so historical
        # submissions still surface even though they pre-date the linked column.
        #
        # Agent recommendations carry transfer/agent intel, so they follow the
        # same access rule as intel reports on the player profile: visible to
        # SMT roles plus the read-only intel reviewer. Scouts and loan managers
        # never see them on the player profile.
        agent_recommendations: List[Dict[str, Any]] = []
        if current_user.role in (
            ROLE_ADMIN,
            ROLE_SENIOR_MANAGER,
            ROLE_MANAGER,
            ROLE_INTEL_REVIEWER,
        ):
            try:
                external_player_id_for_link = player_data[0]
                cafc_player_id_for_link = player_data[1]
                player_name_for_link = player_data[2]
                player_dob_for_link = player_data[5]
                if data_source == "internal" and cafc_player_id_for_link is not None:
                    universal_id_for_player = f"internal_{cafc_player_id_for_link}"
                elif external_player_id_for_link is not None:
                    universal_id_for_player = f"external_{external_player_id_for_link}"
                else:
                    universal_id_for_player = None

                recommendation_select = build_recommendation_select()
                cursor.execute(
                    f"""
                    WITH recommendation_feed AS (
                        {recommendation_select}
                    )
                    SELECT *
                    FROM recommendation_feed rf
                    WHERE
                        rf.LINKED_UNIVERSAL_ID = %s
                        OR rf.LINKED_PLAYER_ID = %s
                        OR rf.LINKED_CAFC_PLAYER_ID = %s
                        OR (
                            NORMALIZE_TEXT_UDF(rf.PLAYER_NAME) = NORMALIZE_TEXT_UDF(%s)
                            AND (
                                %s IS NULL
                                OR rf.PLAYER_DATE_OF_BIRTH IS NULL
                                OR rf.PLAYER_DATE_OF_BIRTH = %s
                            )
                        )
                    ORDER BY rf.CREATED_AT DESC
                """,
                    (
                        universal_id_for_player,
                        external_player_id_for_link,
                        cafc_player_id_for_link,
                        player_name_for_link,
                        player_dob_for_link,
                        player_dob_for_link,
                    ),
                )
                agent_recommendations = [
                    serialize_recommendation_row(row).model_dump()
                    for row in cursor.fetchall()
                ]
            except Exception as agent_rec_error:
                # Never let a recommendation-side failure 500 the whole profile load.
                logging.warning(
                    f"Could not load agent recommendations for player {player_id}: {agent_rec_error}"
                )

        # Get player notes (if table exists)
        notes = []
        try:
            cursor.execute(
                f"""
                SELECT pn.ID, pn.NOTE_CONTENT, pn.IS_PRIVATE, pn.CREATED_AT, u.USERNAME
                FROM {core_table('player_notes')} pn
                LEFT JOIN {core_table('users')} u ON pn.USER_ID = u.ID
                WHERE pn.PLAYER_ID = %s
                ORDER BY pn.CREATED_AT DESC
            """,
                (actual_player_id,),
            )
            notes_data = cursor.fetchall()
            notes = [
                {
                    "id": row[0],
                    "content": row[1],
                    "is_private": row[2],
                    "created_at": str(row[3]),
                    "author": row[4],
                }
                for row in notes_data
            ]
        except:
            pass

        # Default recruitment status (pipeline will be added later)
        recruitment_status = "scouted"

        # Calculate age
        birthdate = player_data[5]  # BIRTHDATE is at index 5
        age = None
        if birthdate:
            # Handle both date objects and string dates
            if isinstance(birthdate, str):
                from datetime import datetime

                try:
                    birthdate = datetime.strptime(birthdate, "%Y-%m-%d").date()
                except ValueError:
                    birthdate = None

            if birthdate:
                today = date.today()
                age = (
                    today.year
                    - birthdate.year
                    - ((today.month, today.day) < (birthdate.month, birthdate.day))
                )

        # Format response
        profile = {
            "player_id": player_data[0],
            "player_name": player_data[2],  # PLAYERNAME is at index 2
            "first_name": player_data[3],  # FIRSTNAME is at index 3
            "last_name": player_data[4],  # LASTNAME is at index 4
            "age": age,
            "birth_date": (
                str(player_data[5]) if player_data[5] else None
            ),  # BIRTHDATE is at index 5
            "squad_name": player_data[6],  # SQUADNAME is at index 6
            "position": player_data[7],  # POSITION is at index 7
            "recruitment_status": recruitment_status,
            "scout_reports": [
                {
                    "report_id": row[0],
                    "created_at": str(row[1]),
                    "report_type": row[2],
                    "scouting_type": row[3],
                    "performance_score": row[4],
                    "attribute_score": row[5],
                    "summary": (
                        row[6][:100] + "..." if row[6] and len(row[6]) > 100 else row[6]
                    ),
                    "scout_name": row[7] or "Unknown",
                    "is_potential": row[8] if row[8] is not None else False,
                }
                for row in scout_reports
            ],
            "intel_reports": [
                {
                    "intel_id": row[0],
                    "created_at": str(row[1]),
                    "contact_name": row[2],
                    "contact_organisation": row[3],
                    "recommendation": row[4],
                    "conversation_notes": (
                        row[5][:100] + "..." if row[5] and len(row[5]) > 100 else row[5]
                    ),
                    "notes": row[5],
                    "transfer_fee": row[6],
                    "current_wages": format_numeric_range_for_response(row[15], row[16], row[7]),
                    "expected_wages": format_numeric_range_for_response(row[17], row[18], row[8]),
                    "confirmed_contract_expiry": str(row[9]) if row[9] else None,
                    "potential_deal_types": row[10].split(",") if row[10] else [],
                    "submitted_by": f"{row[12] or ''} {row[13] or ''}".strip() if (row[12] or row[13]) else (row[11] or "Unknown"),
                    "date_of_information": str(row[14]) if row[14] else None,
                    "intel_type": normalize_intel_type(row[19] if len(row) > 19 else None),
                }
                for row in intel_reports
            ],
            "agent_recommendations": agent_recommendations,
            "notes": notes,
        }

        # Cache for 5 minutes (player profiles are accessed frequently but data changes moderately)
        set_cache(cache_key, profile, expiry_minutes=5)

        return profile

    except Exception as e:
        logging.exception(e)
        raise HTTPException(
            status_code=500, detail=f"Error fetching player profile: {e}"
        )
    finally:
        if conn:
            conn.close()


@app.get("/players/{player_id}/attributes")
@offload_read
def get_player_attributes(
    player_id: str,
    report_ids: Optional[str] = None,  # Comma-separated report IDs
    position_filter: Optional[str] = None,  # Comma-separated positions
    current_user: User = Depends(get_current_user)
):
    """Get player attribute averages grouped by categories from all scout reports, with optional filtering"""
    # Generate cache key based on player_id, user role, and filters (disable cache when filters are active)
    if report_ids or position_filter:
        # Don't use cache when filters are active
        cache_key = None
    else:
        cache_key = f"player_attributes_{player_id}_{current_user.role}_{current_user.id if current_user.role in [ROLE_SCOUT, ROLE_LOAN_MANAGER] else 'all'}"

    # Check cache first (only if cache_key is not None)
    if cache_key:
        cached_data = get_cache(cache_key)
        if cached_data is not None:
            return cached_data

    conn = None
    try:
        conn = get_snowflake_connection()
        cursor = conn.cursor()

        # Check if player exists using universal ID or dual ID lookup
        player_data, data_source = find_player_by_universal_or_legacy_id(
            player_id, cursor
        )
        if not player_data:
            raise HTTPException(status_code=404, detail="Player not found")

        # Extract the actual player ID and position for queries
        actual_player_id = (
            player_data[0] if data_source == "external" else player_data[1]
        )
        player_position = player_data[7]  # POSITION is the 8th column (index 7)

        # Get all scout report attribute scores for this player
        # Apply role-based filtering for scout reports
        # Use correct column based on data source
        if data_source == "external":
            where_clause = "sr.PLAYER_ID = %s"
        else:
            where_clause = "sr.CAFC_PLAYER_ID = %s"

        base_query = f"""
            SELECT
                sras.ATTRIBUTE_NAME,
                AVG(CAST(sras.ATTRIBUTE_SCORE AS FLOAT)) as avg_score,
                COUNT(sras.ATTRIBUTE_SCORE) as report_count
            FROM {core_table('scout_report_attribute_scores')} sras
            JOIN {core_table('scout_reports')} sr ON sras.SCOUT_REPORT_ID = sr.ID
            WHERE {where_clause} AND sras.ATTRIBUTE_SCORE > 0
        """

        query_params = [actual_player_id]

        # Apply optional report ID filtering
        if report_ids:
            report_id_list = [int(rid.strip()) for rid in report_ids.split(',') if rid.strip()]
            if report_id_list:
                placeholders = ', '.join(['%s'] * len(report_id_list))
                base_query += f" AND sr.ID IN ({placeholders})"
                query_params.extend(report_id_list)

        # Apply optional position filtering
        if position_filter:
            position_list = [pos.strip() for pos in position_filter.split(',') if pos.strip()]
            if position_list:
                placeholders = ', '.join(['%s'] * len(position_list))
                base_query += f" AND sr.POSITION IN ({placeholders})"
                query_params.extend(position_list)

        # Apply role-based filtering for scout users and loan scouts
        try:
            # Check if USER_ID column exists
            test_cursor = conn.cursor()
            test_cursor.execute(f"SELECT USER_ID, PURPOSE FROM {core_table('scout_reports')} LIMIT 1")
            if current_user.role == ROLE_SCOUT:
                # Scouts see ONLY their own reports
                base_query += " AND sr.USER_ID = %s"
                query_params.append(current_user.id)
            elif current_user.role in [ROLE_LOAN_MANAGER, "loan"]:
                # Loan scouts see ALL loan reports and nothing else
                base_query += " AND UPPER(sr.PURPOSE) = UPPER(%s)"
                query_params.append("Loan Report")
            elif current_user.role == ROLE_INTEL_REVIEWER:
                # Intel reviewers see NO scout reports (intel/recs only)
                base_query += " AND 1 = 0"
            # Admin, Senior Manager, and Manager see ALL reports (no filtering)
        except:
            # USER_ID column doesn't exist, skip filtering
            pass

        base_query += " GROUP BY sras.ATTRIBUTE_NAME ORDER BY sras.ATTRIBUTE_NAME"

        cursor.execute(base_query, query_params)
        attribute_data = cursor.fetchall()

        if not attribute_data:
            return {
                "player_id": player_id,
                "player_position": player_position,
                "attribute_groups": {},
                "total_reports": 0,
                "message": "No attribute data found for this player",
            }

        # Create a mapping of attributes to their averages
        attribute_averages = {}
        total_reports = 0
        for row in attribute_data:
            attribute_name, avg_score, report_count = row
            attribute_averages[attribute_name] = {
                "average_score": round(float(avg_score), 1),
                "report_count": report_count,
            }
            total_reports = max(total_reports, report_count)

        # Since players don't have positions, get attributes directly from their scout reports
        # and look up their ATTRIBUTE_GROUP from POSITION_ATTRIBUTES table
        # Use MIN(DISPLAY_ORDER) to avoid duplicates when same attribute has multiple display orders
        # Use the attributes we already fetched to avoid parameter mismatch
        if not attribute_averages:
            position_attributes = []
        else:
            attribute_names = list(attribute_averages.keys())
            placeholders = ', '.join(['%s'] * len(attribute_names))
            cursor.execute(
                f"""
                SELECT pa.ATTRIBUTE_NAME, MIN(pa.DISPLAY_ORDER) as display_order, pa.ATTRIBUTE_GROUP
                FROM {core_table('position_attributes')} pa
                WHERE pa.ATTRIBUTE_NAME IN ({placeholders})
                GROUP BY pa.ATTRIBUTE_NAME, pa.ATTRIBUTE_GROUP
                ORDER BY pa.ATTRIBUTE_GROUP, display_order
            """,
                attribute_names,
            )
            position_attributes = cursor.fetchall()

        # Use the real ATTRIBUTE_GROUP column from database
        attribute_groups = {}

        # Organize attributes by their ATTRIBUTE_GROUP from database
        for attr_row in position_attributes:
            attribute_name, display_order, attr_group = attr_row

            if attribute_name in attribute_averages:
                # Initialize group if it doesn't exist
                if attr_group not in attribute_groups:
                    attribute_groups[attr_group] = []

                attr_data = {
                    "name": attribute_name,
                    "average_score": attribute_averages[attribute_name][
                        "average_score"
                    ],
                    "report_count": attribute_averages[attribute_name]["report_count"],
                    "display_order": display_order,
                    "attribute_group": attr_group,
                }

                attribute_groups[attr_group].append(attr_data)

        # Remove empty groups
        attribute_groups = {k: v for k, v in attribute_groups.items() if v}

        # Sort attributes within each group by display_order
        for group in attribute_groups.values():
            group.sort(key=lambda x: x["display_order"])

        # DEBUG: Get what attributes exist in scout reports for this player
        # Use the same query we used earlier to avoid parameter mismatch
        scout_report_attributes = list(attribute_averages.keys())

        # DEBUG: Check if these attributes exist in POSITION_ATTRIBUTES
        if scout_report_attributes:
            cursor.execute(
                f"""
                SELECT ATTRIBUTE_NAME, ATTRIBUTE_GROUP
                FROM {core_table('position_attributes')}
                WHERE ATTRIBUTE_NAME IN ({{}})
                ORDER BY ATTRIBUTE_NAME
            """.format(
                    ",".join(["%s"] * len(scout_report_attributes))
                ),
                scout_report_attributes,
            )
            matching_attributes = cursor.fetchall()
        else:
            matching_attributes = []

        result = {
            "player_id": player_id,
            "player_position": player_position,
            "attribute_groups": attribute_groups,
            "total_reports": total_reports,
            "total_attributes": len(attribute_averages),
            "debug_scout_attributes": scout_report_attributes,
            "debug_matching_attributes": [
                {"name": row[0], "group": row[1]} for row in matching_attributes
            ],
            "debug_position_attributes_found": len(position_attributes),
        }

        # Cache for 15 minutes (attribute aggregations change slowly) - only if not filtered
        if cache_key:
            set_cache(cache_key, result, expiry_minutes=15)

        return result

    except Exception as e:
        logging.exception(e)
        raise HTTPException(
            status_code=500, detail=f"Error fetching player attributes: {e}"
        )
    finally:
        if conn:
            conn.close()


TECHNICAL_ALL_OUTFIELD = {
    "central_centre_back", "full_back", "defensive_midfielder",
    "central_midfielder", "attacking_midfielder", "winger",
    "in_behind_centre_forward",
}
TECHNICAL_METRICS = (
    {"id": "passes", "category": "Possession", "label": "Passes", "roles": TECHNICAL_ALL_OUTFIELD | {"goalkeeper"}},
    {"id": "pass_completion", "category": "Possession", "label": "Pass completion", "roles": TECHNICAL_ALL_OUTFIELD | {"goalkeeper"}, "unit": "%"},
    {"id": "progressive_passes", "category": "Possession", "label": "Progressive passes", "roles": TECHNICAL_ALL_OUTFIELD | {"goalkeeper"}},
    {"id": "crosses", "category": "Attacking", "label": "Crosses", "roles": {"full_back", "attacking_midfielder", "winger"}},
    {"id": "successful_crosses", "category": "Attacking", "label": "Successful crosses", "roles": {"full_back", "attacking_midfielder", "winger"}},
    {"id": "dribbles", "category": "Possession", "label": "Dribbles", "roles": TECHNICAL_ALL_OUTFIELD - {"central_centre_back"}},
    {"id": "successful_dribbles", "category": "Possession", "label": "Successful dribbles", "roles": TECHNICAL_ALL_OUTFIELD - {"central_centre_back"}},
    {"id": "shots", "category": "Attacking", "label": "Shots", "roles": TECHNICAL_ALL_OUTFIELD},
    {"id": "goals", "category": "Attacking", "label": "Goals", "roles": TECHNICAL_ALL_OUTFIELD},
    {"id": "box_receptions", "category": "Attacking", "label": "Box receptions", "roles": TECHNICAL_ALL_OUTFIELD - {"central_centre_back"}},
    {"id": "hold_up_receptions", "category": "Attacking", "label": "Hold-up receptions", "roles": {"in_behind_centre_forward"}},
    {"id": "interceptions", "category": "Defending", "label": "Interceptions", "roles": TECHNICAL_ALL_OUTFIELD},
    {"id": "loose_ball_regains", "category": "Defending", "label": "Loose-ball regains", "roles": TECHNICAL_ALL_OUTFIELD | {"goalkeeper"}},
    {"id": "ground_duels", "category": "Defending", "label": "Ground duels", "roles": TECHNICAL_ALL_OUTFIELD},
    {"id": "clearances", "category": "Defending", "label": "Clearances", "roles": {"central_centre_back", "full_back", "defensive_midfielder", "goalkeeper"}},
    {"id": "blocks", "category": "Defending", "label": "Blocks", "roles": {"central_centre_back", "full_back", "defensive_midfielder"}},
    {"id": "fouls", "category": "Defending", "label": "Fouls committed", "roles": TECHNICAL_ALL_OUTFIELD, "invert": True},
    {"id": "offsides", "category": "Attacking", "label": "Offsides", "roles": {"winger", "in_behind_centre_forward"}, "invert": True},
    {"id": "saves", "category": "Goalkeeping", "label": "Saves", "roles": {"goalkeeper"}},
    {"id": "catches", "category": "Goalkeeping", "label": "Catches", "roles": {"goalkeeper"}},
    {"id": "goal_kicks", "category": "Goalkeeping", "label": "Goal kicks", "roles": {"goalkeeper"}},
)

TECHNICAL_RADAR_METRICS = {
    "goalkeeper": ("saves", "catches", "pass_completion", "passes", "progressive_passes", "clearances", "loose_ball_regains"),
    "central_centre_back": ("pass_completion", "passes", "progressive_passes", "interceptions", "loose_ball_regains", "clearances", "blocks", "ground_duels"),
    "full_back": ("progressive_passes", "crosses", "successful_crosses", "successful_dribbles", "box_receptions", "interceptions", "loose_ball_regains", "ground_duels"),
    "defensive_midfielder": ("pass_completion", "passes", "progressive_passes", "interceptions", "loose_ball_regains", "ground_duels", "clearances", "successful_dribbles"),
    "central_midfielder": ("pass_completion", "passes", "progressive_passes", "successful_dribbles", "box_receptions", "shots", "interceptions", "loose_ball_regains"),
    "attacking_midfielder": ("goals", "shots", "box_receptions", "successful_dribbles", "progressive_passes", "crosses", "loose_ball_regains", "interceptions"),
    "winger": ("goals", "shots", "box_receptions", "dribbles", "successful_dribbles", "crosses", "successful_crosses", "progressive_passes"),
    "in_behind_centre_forward": ("goals", "shots", "box_receptions", "hold_up_receptions", "successful_dribbles", "pass_completion", "offsides", "loose_ball_regains"),
}


def select_metric_season(available_pairs, competition=None, season=None):
    """Prefer the requested competition when its season is being reset."""
    return next(
        (pair for pair in available_pairs if pair["competition"] == competition and pair["season"] == season),
        next((pair for pair in available_pairs if pair["competition"] == competition), available_pairs[0]),
    )


def _season_end(season) -> tuple:
    """Rough end of a season label: "2026" ends late 2026, "26/27" mid-2027.
    Only a tie-break for seasons without match dates."""
    text = str(season or "")
    match = re.fullmatch(r"(\d{2}|\d{4})/(\d{2}|\d{4})", text)
    if match:
        return (2000 + int(match.group(2)) % 100, 6)
    if re.fullmatch(r"\d{4}", text):
        return (int(text), 11)
    return (0, 0)


def order_position_pairs(rows):
    """Competition-seasons for the pitch map, the default first.

    `rows` are (competition, season, competition_type, seconds,
    last_match_datetime). The latest season is the one holding the player's
    most recent match (labels mix calendar "2026" and split "26/27" seasons,
    so they cannot be sorted as text). Within it, the league with the most
    minutes comes first; cups, friendlies and play-offs only when that season
    has no league. Older seasons follow, most recent first, ordered the same way.
    """
    seasons = {}
    for competition, season, _type, seconds, last_match in rows:
        current = seasons.get(season)
        if last_match is not None and (current is None or last_match > current):
            seasons[season] = last_match
        else:
            seasons.setdefault(season, current)
    def season_key(season):
        last = seasons.get(season)
        return (last is not None, last.isoformat() if hasattr(last, "isoformat") else str(last or ""), _season_end(season))
    ranked = sorted(seasons, key=season_key, reverse=True)
    rank = {season: index for index, season in enumerate(ranked)}
    ordered = sorted(rows, key=lambda row: (
        rank[row[1]], str(row[2] or "").lower() != "league", -float(row[3] or 0), str(row[0]),
    ))
    return [{"competition": row[0], "season": row[1]} for row in ordered]


def position_selection_reason(requested_competition, requested_season, competition, season) -> str:
    """Why the pitch map shows this competition-season, for its label.

    default: nothing was asked for, so the latest season and its league with
    the most minutes ("default_no_league" when that season has no league).
    competition_latest: a competition was picked and its latest season shown.
    chosen: both were picked.
    """
    if not requested_competition and not requested_season:
        return "default"
    if requested_competition == competition and requested_season == season:
        return "chosen"
    return "competition_latest"


PITCH_CENTRAL_POSITIONS = {
    "CENTRAL_DEFENDER", "DEFENSE_MIDFIELD", "CENTRAL_MIDFIELD",
    "ATTACKING_MIDFIELD", "CENTER_FORWARD",
}
PITCH_HEATMAP_X_BINS = 12  # across the pitch (68m)
PITCH_HEATMAP_Y_BINS = 16  # along the pitch (105m)
# Actions where the player plays or wins the ball. Excludes RECEPTION (it sits
# on exactly the same spot as the player's next pass/dribble, so it double
# counts), ball-out/kick-off/whistle markers, fouls, cards, offsides and the
# GOAL/OWN_GOAL rows that duplicate the shot.
PITCH_HEATMAP_ACTION_TYPES = (
    "PASS", "DRIBBLE", "SHOT", "LOOSE_BALL_REGAIN", "INTERCEPTION", "CLEARANCE",
    "BLOCK", "THROW_IN", "FREE_KICK", "CORNER", "GOAL_KICK", "GK_CATCH", "GK_SAVE",
)
# How a player came to occupy a slot in a match, strongest first. A slot gets
# the strongest entry seen that match (e.g. started at RW, moved, back to RW =
# a RW start).
PITCH_ENTRY_PRIORITY = ("start", "bench", "moved", "unknown")


def _normalise_position_side(position: str, side: Optional[str]) -> Optional[str]:
    """Central slots keep their left/centre/right split; wide slots and the
    goalkeeper already encode their side in the position code."""
    if position not in PITCH_CENTRAL_POSITIONS:
        return None
    if side in ("CENTRE_LEFT", "LEFT"):
        return "CENTRE_LEFT"
    if side in ("CENTRE_RIGHT", "RIGHT"):
        return "CENTRE_RIGHT"
    return "CENTRE"


# Impect codes every wide defender as a wing-back, even in a flat back four.
# The pitch map tells them apart by the team's formation at the time: a back
# four makes them full-backs (LB/RB), a back three/five keeps them wing-backs.
PITCH_FULL_BACKS = {"LEFT_WINGBACK_DEFENDER": "LEFT_BACK", "RIGHT_WINGBACK_DEFENDER": "RIGHT_BACK"}


def _formation_back_line(formation: Optional[str]) -> Optional[int]:
    """Defenders in an Impect formation ('4-2-3-1' -> 4, '5-4-1 (flat)' -> 5)."""
    head = (formation or "").split("-", 1)[0].strip()
    return int(head) if head.isdigit() else None


def _formation_timeline(raw_formations):
    """[(from_sec, back_line)] for one team in one match. UNKNOWN spells keep
    the last known shape (the first known one before any is seen); [] when the
    match has no known formation at all."""
    timeline = sorted(
        (float(item["gameTimeInSec"]), _formation_back_line(item.get("formation")))
        for item in _parse_variant(raw_formations)
        if item.get("gameTimeInSec") is not None
    )
    known = [back_line for _, back_line in timeline if back_line]
    if not known:
        return []
    current = known[0]
    resolved = []
    for at, back_line in timeline:
        current = back_line or current
        resolved.append((at, current))
    return resolved


def _formation_segments(timeline, start: float, end: float):
    """Split [start, end) at formation changes: [(seg_start, seg_end, back_line)]."""
    if not timeline:
        return [(start, end, None)]
    segments = []
    for index, (at, back_line) in enumerate(timeline):
        seg_start = max(start, at if index else float("-inf"))
        seg_end = min(end, timeline[index + 1][0] if index + 1 < len(timeline) else float("inf"))
        if seg_end > seg_start:
            segments.append((seg_start, seg_end, back_line))
    return segments


def _match_back_line(timeline) -> Optional[int]:
    """Shape the team spent the longest in, for matches estimated from events."""
    if not timeline:
        return None
    durations = {}
    for index, (at, back_line) in enumerate(timeline):
        until = timeline[index + 1][0] if index + 1 < len(timeline) else at + 1
        durations[back_line] = durations.get(back_line, 0.0) + max(until - at, 0.0)
    return max(durations, key=durations.get)


def _display_slot(position: str, side: Optional[str], back_line: Optional[int] = None):
    """Collapse Impect slots to the 16 profile pitch-map positions: LCM/RCM and
    LDM/RDM -> CM, LCF/RCF -> CF, wide defenders -> LB/RB in a back four
    (LWB/RWB otherwise, including when the formation is unknown)."""
    if position in PITCH_FULL_BACKS:
        return (PITCH_FULL_BACKS[position] if back_line == 4 else position, None)
    if position == "CENTRAL_MIDFIELD" or (position == "DEFENSE_MIDFIELD" and side != "CENTRE"):
        return ("CENTRAL_MIDFIELD", "CENTRE")
    if position == "CENTER_FORWARD":
        return ("CENTER_FORWARD", "CENTRE")
    return (position, side)


def _parse_variant(value):
    import json

    if value is None:
        return []
    if isinstance(value, str):
        try:
            return json.loads(value) or []
        except ValueError:
            return []
    return value


def _replay_lineup_seconds(match_info_row, source_player_id: int, periods, formation_timeline=None):
    """Replay Impect starting positions + substitution timeline for one match.

    Every timeline entry for the player moves them to `toPosition` /
    `positionSide` (SUB_ON, POSITION_CHANGE, POSITION_SIDE_CHANGE and untyped
    side shuffles) or off the pitch when `toPosition` is BANK (SUB_OFF,
    RED_CARD). GAME_TIME_IN_SEC is offset per period, so time is only counted
    inside each period's [first event, last event] window.

    Returns ({(position, side): seconds}, {(position, side): entry}) or
    (None, None) when the player does not appear in the lineup data. `entry`
    says how the player came into that slot this match: "start" (starting
    slot only), "bench" (came on as a substitute into it), "moved" (switched
    into it from another slot on the pitch) or "unknown" (timeline without a
    starting slot or a bench entry, i.e. incomplete lineup data).

    Slots are the collapsed pitch-map positions (`_display_slot`). A wide
    defender's time is split by the team's `formation_timeline`; when the
    shape changes mid-stint, the later slot counts as "moved".
    """
    if not periods:
        return None, None
    _, home_start, away_start, home_subs, away_subs = match_info_row
    starters = _parse_variant(home_start) + _parse_variant(away_start)
    changes = [
        entry for entry in _parse_variant(home_subs) + _parse_variant(away_subs)
        if entry.get("playerId") == source_player_id
        and (entry.get("gameTime") or {}).get("gameTimeInSec") is not None
    ]
    changes.sort(key=lambda entry: float(entry["gameTime"]["gameTimeInSec"]))

    seconds = {}
    entries = {}

    def enter(slot, kind):
        current = entries.get(slot)
        if current is None or PITCH_ENTRY_PRIORITY.index(kind) < PITCH_ENTRY_PRIORITY.index(current):
            entries[slot] = kind

    # state = (raw Impect slot, how the player entered it this stint)
    state = None
    for starter in starters:
        if starter.get("playerId") == source_player_id and starter.get("position"):
            state = ((starter["position"], _normalise_position_side(starter["position"], starter.get("positionSide"))), "start")
            break
    if state is None and not changes:
        return None, None

    def add(stint, start, end):
        (position, side), kind = stint
        windows = (
            _formation_segments(formation_timeline or [], start, end)
            if position in PITCH_FULL_BACKS else [(start, end, None)]
        )
        first_slot = None
        for window_start, window_end, back_line in windows:
            slot = _display_slot(position, side, back_line)
            counted = 0.0
            for period_start, period_end in periods:
                overlap = min(window_end, period_end) - max(window_start, period_start)
                if overlap > 0:
                    counted += overlap
            if counted <= 0:
                continue
            seconds[slot] = seconds.get(slot, 0.0) + counted
            first_slot = first_slot or slot
            enter(slot, kind if slot == first_slot else "moved")

    segment_start = periods[0][0]
    for change in changes:
        at = float(change["gameTime"]["gameTimeInSec"])
        if state:
            add(state, segment_start, at)
        target = change.get("toPosition")
        if not target or target == "BANK":
            state = None
        else:
            from_bench = change.get("fromPosition") == "BANK" or change.get("substitutionType") == "SUB_ON"
            kind = "bench" if from_bench else ("moved" if state else "unknown")
            state = ((target, _normalise_position_side(target, change.get("positionSide"))), kind)
        segment_start = at
    if state:
        add(state, segment_start, periods[-1][1])
    return seconds, entries


@app.get("/players/{player_id}/position-history")
@offload_read
def get_player_position_history(
    player_id: str,
    competition: Optional[str] = None,
    season: Optional[str] = None,
    current_user: User = Depends(get_current_user),
):
    """Seasonal position minutes (from Impect lineups) and a touch heatmap
    (from Impect events) for the profile header pitch map."""
    conn = None
    try:
        conn = get_snowflake_connection()
        cursor = conn.cursor()
        player_data, data_source = find_player_by_universal_or_legacy_id(player_id, cursor)
        if not player_data:
            raise HTTPException(status_code=404, detail="Player not found")
        if data_source != "external":
            return {"available": False, "message": "Position history is unavailable for this player.", "filters": {"available": []}, "positions": [], "heatmap": None}

        source_player_id = int(player_data[0])
        # Minutes per competition-season (event spans per period) and the date
        # of the player's last match in it, to open on the latest season.
        cursor.execute(
            """
            WITH spans AS (
                SELECT i."COMPETITION.NAME" AS comp, i.SEASON AS season, e.MATCH_ID AS match_id,
                       MAX(i."COMPETITION.TYPE") AS comp_type,
                       MAX(e.GAME_TIME_IN_SEC) - MIN(e.GAME_TIME_IN_SEC) AS span
                FROM CAFC_DB.IMPECT_RAW.EVENTS e
                JOIN CAFC_DB.IMPECT_RAW.ITERATIONS i ON i.ID = e.ITERATION_ID
                WHERE e.PLAYER_ID = %s AND e.PLAYER_POSITION IS NOT NULL
                GROUP BY 1, 2, 3, e.PERIOD_ID
            ), matches AS (
                SELECT comp, season, match_id, MAX(comp_type) AS comp_type, SUM(span) AS seconds
                FROM spans GROUP BY 1, 2, 3
            )
            SELECT m.comp, m.season, MAX(m.comp_type), SUM(m.seconds), MAX(mi.MATCH_DATETIME)
            FROM matches m
            LEFT JOIN (
                SELECT MATCH_ID, MAX(MATCH_DATETIME) AS MATCH_DATETIME
                FROM CAFC_DB.IMPECT_RAW.MATCH_INFO GROUP BY 1
            ) mi ON mi.MATCH_ID = m.match_id
            GROUP BY 1, 2
            """,
            (source_player_id,),
        )
        pair_rows = cursor.fetchall()
        available_pairs = order_position_pairs(pair_rows)
        if not available_pairs:
            return {"available": False, "message": "No position history is available.", "filters": {"available": []}, "positions": [], "heatmap": None}

        requested = (competition, season)
        selected = select_metric_season(available_pairs, competition, season)
        competition, season = selected["competition"], selected["season"]
        competition_types = {(row[0], row[1]): row[2] for row in pair_rows}
        selection = {
            "reason": position_selection_reason(*requested, competition, season),
            "competition_type": competition_types.get((competition, season)),
        }
        cache_key = f"player_position_history_v8_{source_player_id}_{competition}_{season}"
        cached = get_cache(cache_key)
        if cached is not None:
            return {**cached, "selection": selection}

        # Player's own event spans per slot: identifies the matches played and
        # is the fallback estimate when a match has no usable lineup data.
        cursor.execute(
            """
            SELECT e.MATCH_ID, e.PERIOD_ID, e.PLAYER_POSITION, e.PLAYER_POSITION_SIDE,
                   MAX(e.GAME_TIME_IN_SEC) - MIN(e.GAME_TIME_IN_SEC), MAX(e.SQUAD_ID)
            FROM CAFC_DB.IMPECT_RAW.EVENTS e
            JOIN CAFC_DB.IMPECT_RAW.ITERATIONS i ON i.ID = e.ITERATION_ID
            WHERE e.PLAYER_ID = %s
              AND i."COMPETITION.NAME" = %s AND i.SEASON = %s
              AND e.PLAYER_POSITION IS NOT NULL
            GROUP BY 1,2,3,4
            """,
            (source_player_id, competition, season),
        )
        event_spans = {}  # raw Impect slots; collapsed per match once the formation is known
        squad_by_match = {}
        for match_id, _period, position, side, span, squad_id in cursor.fetchall():
            slot = (position, _normalise_position_side(position, side))
            match_spans = event_spans.setdefault(int(match_id), {})
            match_spans[slot] = match_spans.get(slot, 0.0) + float(span or 0)
            if squad_id is not None:
                squad_by_match[int(match_id)] = int(squad_id)
        match_ids = sorted(event_spans)

        periods_by_match = {}
        lineups_by_match = {}
        formations_by_match = {}
        if match_ids:
            placeholders = ",".join(["%s"] * len(match_ids))
            cursor.execute(
                f"""
                SELECT MATCH_ID, PERIOD_ID, MIN(GAME_TIME_IN_SEC), MAX(GAME_TIME_IN_SEC)
                FROM CAFC_DB.IMPECT_RAW.EVENTS
                WHERE MATCH_ID IN ({placeholders}) AND GAME_TIME_IN_SEC IS NOT NULL
                GROUP BY 1,2
                ORDER BY 1,2
                """,
                match_ids,
            )
            for match_id, _period, start, end in cursor.fetchall():
                periods_by_match.setdefault(int(match_id), []).append((float(start), float(end)))
            cursor.execute(
                f"""
                SELECT MATCH_ID, HOME_STARTING_POSITIONS, AWAY_STARTING_POSITIONS,
                       HOME_SUBSTITUTIONS, AWAY_SUBSTITUTIONS,
                       HOME_SQUAD_ID, AWAY_SQUAD_ID, HOME_FORMATIONS, AWAY_FORMATIONS
                FROM CAFC_DB.IMPECT_RAW.MATCH_INFO
                WHERE MATCH_ID IN ({placeholders})
                """,
                match_ids,
            )
            for row in cursor.fetchall():
                match_id = int(row[0])
                lineups_by_match[match_id] = row[:5]
                home_squad, away_squad, home_formations, away_formations = row[5:]
                squad = squad_by_match.get(match_id)
                if squad is not None and home_squad is not None and int(home_squad) == squad:
                    formations_by_match[match_id] = _formation_timeline(home_formations)
                elif squad is not None and away_squad is not None and int(away_squad) == squad:
                    formations_by_match[match_id] = _formation_timeline(away_formations)

        totals = {}
        estimated_matches = 0
        for match_id in match_ids:
            seconds, entries = (None, None)
            if match_id in lineups_by_match:
                seconds, entries = _replay_lineup_seconds(
                    lineups_by_match[match_id], source_player_id, periods_by_match.get(match_id, []),
                    formations_by_match.get(match_id),
                )
            if not seconds:
                # No usable lineup: minutes come from event spans and how the
                # player entered each slot is unknown, never inferred. Wide
                # defenders take the team's main shape for the match.
                back_line = _match_back_line(formations_by_match.get(match_id))
                seconds, entries = {}, {}
                for (position, side), span in event_spans[match_id].items():
                    slot = _display_slot(position, side, back_line)
                    seconds[slot] = seconds.get(slot, 0.0) + span
                estimated_matches += 1
            for slot, slot_seconds in seconds.items():
                if slot_seconds <= 0:
                    continue
                entry = totals.setdefault(slot, {"seconds": 0.0, "matches": 0, **{kind: 0 for kind in PITCH_ENTRY_PRIORITY}})
                entry["seconds"] += slot_seconds
                entry["matches"] += 1
                entry[entries.get(slot, "unknown")] += 1

        total_seconds = sum(entry["seconds"] for entry in totals.values())
        positions = sorted(
            (
                {
                    "position": position, "side": side,
                    "match_count": entry["matches"],
                    "starts": entry["start"],
                    "sub_appearances": entry["bench"],
                    "moved_in": entry["moved"],
                    "unknown_entry": entry["unknown"],
                    "minutes": round(entry["seconds"] / 60),
                    "share_pct": round(entry["seconds"] * 100 / total_seconds, 1) if total_seconds else 0,
                }
                for (position, side), entry in totals.items()
            ),
            key=lambda item: item["minutes"],
            reverse=True,
        )

        # Touch heatmap: Impect adjCoordinates are normalised so the player's
        # team always attacks +x (105m long) and +y is the player's left (68m).
        cursor.execute(
            f"""
            WITH touches AS (
                SELECT TRY_TO_DOUBLE(TO_VARCHAR(e.START_DETAIL:adjCoordinates:x)) AS X,
                       TRY_TO_DOUBLE(TO_VARCHAR(e.START_DETAIL:adjCoordinates:y)) AS Y
                FROM CAFC_DB.IMPECT_RAW.EVENTS e
                JOIN CAFC_DB.IMPECT_RAW.ITERATIONS i ON i.ID = e.ITERATION_ID
                WHERE e.PLAYER_ID = %s
                  AND i."COMPETITION.NAME" = %s AND i.SEASON = %s
                  AND e.ACTION_TYPE IN ({",".join(["%s"] * len(PITCH_HEATMAP_ACTION_TYPES))})
            )
            SELECT LEAST(GREATEST(FLOOR((Y + 34) / 68 * {PITCH_HEATMAP_X_BINS}), 0), {PITCH_HEATMAP_X_BINS - 1}) AS ACROSS_BIN,
                   LEAST(GREATEST(FLOOR((X + 52.5) / 105 * {PITCH_HEATMAP_Y_BINS}), 0), {PITCH_HEATMAP_Y_BINS - 1}) AS ALONG_BIN,
                   COUNT(*)
            FROM touches
            WHERE X IS NOT NULL AND Y IS NOT NULL
            GROUP BY 1,2
            """,
            (source_player_id, competition, season, *PITCH_HEATMAP_ACTION_TYPES),
        )
        heatmap_cells = [
            {"across": int(row[0]), "along": int(row[1]), "count": int(row[2])}
            for row in cursor.fetchall()
        ]
        heatmap = {
            "across_bins": PITCH_HEATMAP_X_BINS,
            "along_bins": PITCH_HEATMAP_Y_BINS,
            "total": sum(cell["count"] for cell in heatmap_cells),
            "cells": heatmap_cells,
        } if heatmap_cells else None

        response = {
            "available": bool(positions), "message": None if positions else "No position history is available.",
            "player_id": player_id,
            "filters": {"competition": competition, "season": season, "available": available_pairs},
            "positions": positions,
            "minutes_source": "lineups" if not estimated_matches else ("estimated" if estimated_matches == len(match_ids) else "mixed"),
            "estimated_matches": estimated_matches,
            "totals": {"matches": len(match_ids), "minutes": round(total_seconds / 60)},
            "heatmap": heatmap,
        }
        set_cache(cache_key, response, expiry_minutes=60)
        return {**response, "selection": selection}
    except HTTPException:
        raise
    except Exception as exc:
        logging.exception(exc)
        raise HTTPException(status_code=500, detail=f"Error fetching position history: {exc}")
    finally:
        if conn:
            conn.close()


@app.get("/players/{player_id}/technical-metrics")
@offload_read
def get_player_technical_metrics(
    player_id: str,
    competition: Optional[str] = None,
    season: Optional[str] = None,
    position: Optional[str] = None,
    current_user: User = Depends(get_current_user),
):
    """Event-derived historical technical metrics, normalised per 90 minutes."""
    conn = None
    try:
        conn = get_snowflake_connection()
        cursor = conn.cursor()
        player_data, data_source = find_player_by_universal_or_legacy_id(player_id, cursor)
        if not player_data:
            raise HTTPException(status_code=404, detail="Player not found")
        if data_source != "external":
            return {"available": False, "message": "Technical event data is only available for external players.", "player_id": player_id, "filters": {}, "entries": []}

        source_player_id = int(player_data[0])
        cursor.execute(
            """
            SELECT DISTINCT c.COMPETITION_NAME, k.SEASON
            FROM CAFC_DB.CORE.CORE_PLAYER_FIXTURE_KPIS k
            JOIN CAFC_DB.CORE.CORE_COMPETITIONS c
              ON c.CAFC_COMPETITION_ID = k.CAFC_COMPETITION_ID
            JOIN CAFC_DB.IMPECT_RAW.EVENTS e
              ON e.MATCH_ID = k.SOURCE_FIXTURE_ID AND e.PLAYER_ID = k.SOURCE_PLAYER_ID
            WHERE k.SOURCE_PLAYER_ID = %s AND k.PLAY_DURATION_SECONDS > 0
            ORDER BY k.SEASON DESC, c.COMPETITION_NAME
            """,
            (source_player_id,),
        )
        available_pairs = [{"competition": r[0], "season": r[1]} for r in cursor.fetchall()]
        if not available_pairs:
            return {"available": False, "message": "There is no technical event data for this player.", "player_id": player_id, "filters": {"available": []}, "entries": []}

        selected = select_metric_season(available_pairs, competition, season)
        competition, season = selected["competition"], selected["season"]
        cache_key = f"technical_metrics_v2_{source_player_id}_{competition}_{season}_{position or 'Overall'}"
        cached = get_cache(cache_key)
        if cached is not None:
            return cached

        # CORE fixture KPI rows repeat once per KPI. Dedupe them before using the
        # authoritative provider play duration as the per-90 denominator.
        cursor.execute(
            """
            WITH minutes AS (
                SELECT k.SOURCE_PLAYER_ID AS PLAYER_ID, k.SOURCE_FIXTURE_ID AS MATCH_ID,
                       k.POSITION_CODE AS POSITION, MAX(k.PLAY_DURATION_SECONDS) AS SECONDS
                FROM CAFC_DB.CORE.CORE_PLAYER_FIXTURE_KPIS k
                JOIN CAFC_DB.CORE.CORE_COMPETITIONS c
                  ON c.CAFC_COMPETITION_ID = k.CAFC_COMPETITION_ID
                WHERE c.COMPETITION_NAME = %s AND k.SEASON = %s
                  AND k.PLAY_DURATION_SECONDS > 0
                GROUP BY 1,2,3
            ), event_match AS (
                SELECT e.PLAYER_ID, e.MATCH_ID, e.PLAYER_POSITION AS POSITION,
                    COUNT_IF(e.ACTION_TYPE = 'PASS') AS PASS_ATTEMPTS,
                    COUNT_IF(e.ACTION_TYPE = 'PASS' AND e.RESULT = 'SUCCESS') AS COMPLETED_PASSES,
                    COUNT_IF(e.ACTION_TYPE = 'PASS' AND e.RESULT = 'SUCCESS'
                             AND TRY_TO_DOUBLE(TO_VARCHAR(e.END_DETAIL:adjCoordinates:x)) > TRY_TO_DOUBLE(TO_VARCHAR(e.START_DETAIL:adjCoordinates:x)) + 10) AS PROGRESSIVE_PASSES,
                    COUNT_IF(e.ACTION_TYPE = 'PASS' AND e.ACTION IN ('HIGH_CROSS','LOW_CROSS')) AS CROSSES,
                    COUNT_IF(e.ACTION_TYPE = 'PASS' AND e.ACTION IN ('HIGH_CROSS','LOW_CROSS') AND e.RESULT = 'SUCCESS') AS SUCCESSFUL_CROSSES,
                    COUNT_IF(e.ACTION_TYPE = 'DRIBBLE') AS DRIBBLES,
                    COUNT_IF(e.ACTION_TYPE = 'DRIBBLE' AND e.RESULT = 'SUCCESS') AS SUCCESSFUL_DRIBBLES,
                    COUNT_IF(e.ACTION_TYPE IN ('SHOT','GOAL')) AS SHOTS,
                    COUNT_IF(e.ACTION_TYPE = 'GOAL') AS GOALS,
                    COUNT_IF(e.ACTION_TYPE = 'RECEPTION' AND e.ACTION = 'AVAILABILITY_IN_THE_BOX') AS BOX_RECEPTIONS,
                    COUNT_IF(e.ACTION_TYPE = 'RECEPTION' AND e.ACTION = 'HOLD_UP_PLAY') AS HOLD_UP_RECEPTIONS,
                    COUNT_IF(e.ACTION_TYPE = 'INTERCEPTION') AS INTERCEPTIONS,
                    COUNT_IF(e.ACTION_TYPE = 'LOOSE_BALL_REGAIN') AS LOOSE_BALL_REGAINS,
                    COUNT_IF(e.ACTION_TYPE = 'GROUND_DUEL') AS GROUND_DUELS,
                    COUNT_IF(e.ACTION_TYPE = 'CLEARANCE') AS CLEARANCES,
                    COUNT_IF(e.ACTION_TYPE = 'BLOCK') AS BLOCKS,
                    COUNT_IF(e.ACTION_TYPE = 'FOUL') AS FOULS,
                    COUNT_IF(e.ACTION_TYPE = 'OFFSIDE') AS OFFSIDES,
                    COUNT_IF(e.ACTION_TYPE = 'GK_SAVE') AS SAVES,
                    COUNT_IF(e.ACTION_TYPE = 'GK_CATCH') AS CATCHES,
                    COUNT_IF(e.ACTION_TYPE = 'GOAL_KICK') AS GOAL_KICKS
                FROM CAFC_DB.IMPECT_RAW.EVENTS e
                JOIN CAFC_DB.IMPECT_RAW.ITERATIONS i ON i.ID = e.ITERATION_ID
                WHERE i.\"COMPETITION.NAME\" = %s AND i.SEASON = %s AND e.PLAYER_ID IS NOT NULL
                GROUP BY 1,2,3
            ), combined AS (
                SELECT em.*, m.SECONDS
                FROM event_match em JOIN minutes m
                  ON m.PLAYER_ID=em.PLAYER_ID AND m.MATCH_ID=em.MATCH_ID AND m.POSITION=em.POSITION
            )
            SELECT PLAYER_ID, COALESCE(POSITION, 'Overall') AS POSITION,
                   COUNT(DISTINCT MATCH_ID) MATCH_COUNT, SUM(SECONDS)/60.0 MINUTES,
                   SUM(PASS_ATTEMPTS), SUM(COMPLETED_PASSES), SUM(PROGRESSIVE_PASSES),
                   SUM(CROSSES), SUM(SUCCESSFUL_CROSSES), SUM(DRIBBLES), SUM(SUCCESSFUL_DRIBBLES),
                   SUM(SHOTS), SUM(GOALS), SUM(BOX_RECEPTIONS), SUM(HOLD_UP_RECEPTIONS), SUM(INTERCEPTIONS),
                   SUM(LOOSE_BALL_REGAINS), SUM(GROUND_DUELS), SUM(CLEARANCES), SUM(BLOCKS), SUM(FOULS),
                   SUM(OFFSIDES), SUM(SAVES), SUM(CATCHES), SUM(GOAL_KICKS)
            FROM combined
            GROUP BY GROUPING SETS ((PLAYER_ID, POSITION), (PLAYER_ID))
            """,
            (competition, season, competition, season),
        )
        rows = cursor.fetchall()
        peer_rows = []
        for row in rows:
            minutes = float(row[3] or 0)
            if minutes <= 0:
                continue
            raw = list(row[4:])
            pass_completion = (raw[1] / raw[0] * 100) if raw[0] else None
            values = [raw[0] * 90 / minutes, pass_completion] + [v * 90 / minutes for v in raw[2:]]
            peer_rows.append({"player_id": int(row[0]), "position": row[1], "match_count": int(row[2]), "minutes": minutes, "values": values})

        player_positions = [r for r in peer_rows if r["player_id"] == source_player_id]
        available_positions = sorted((r["position"] for r in player_positions), key=lambda p: (p != "Overall", p))
        selected_position = position if position in available_positions else "Overall"
        dominant_positions = {}
        for peer_row in peer_rows:
            if peer_row["position"] == "Overall":
                continue
            current = dominant_positions.get(peer_row["player_id"])
            if current is None or peer_row["minutes"] > current["minutes"]:
                dominant_positions[peer_row["player_id"]] = {
                    "position": peer_row["position"], "minutes": peer_row["minutes"]
                }
        comparison_position = (
            dominant_positions.get(source_player_id, {}).get("position")
            if selected_position == "Overall" else selected_position
        )
        cursor.execute(
            """
            SELECT PROFILE_KEY, PROFILE_LABEL, COHORT, POSITION_GROUP
            FROM CAFC_DB.SCOUT_TOOL.POSITION_PROFILE_MAP
            WHERE SOURCE_SYSTEM = 'IMPECT' AND SOURCE_POSITION_CODE = %s
              AND IS_PRIMARY = TRUE AND MAPPING_STATUS = 'APPROVED'
            LIMIT 1
            """,
            (comparison_position,),
        )
        profile_row = cursor.fetchone()
        if not profile_row:
            raise HTTPException(status_code=422, detail=f"No approved technical profile mapping for {comparison_position}")
        profile_key, profile_label, cohort, position_group = profile_row
        eligible_metrics = [m for m in TECHNICAL_METRICS if profile_key in m["roles"]]

        overall_minutes = next((r["minutes"] for r in player_positions if r["position"] == "Overall"), 0)
        position_breakdown = [
            {"position": r["position"], "matches": r["match_count"], "minutes": round(r["minutes"]), "share_pct": round(r["minutes"] * 100 / overall_minutes, 1) if overall_minutes else 0}
            for r in player_positions if r["position"] != "Overall"
        ]
        position_breakdown.sort(key=lambda item: item["minutes"], reverse=True)

        metric_indexes = {metric["id"]: index for index, metric in enumerate(TECHNICAL_METRICS)}

        def quantile(values, fraction):
            if not values:
                return None
            offset = (len(values) - 1) * fraction
            lower = math.floor(offset)
            upper = math.ceil(offset)
            if lower == upper:
                return values[lower]
            return values[lower] + (values[upper] - values[lower]) * (offset - lower)

        def histogram(values, bin_count=12):
            if not values:
                return []
            low, high = values[0], values[-1]
            if low == high:
                return [{"start": round(low, 3), "end": round(high, 3), "count": len(values)}]
            width = (high - low) / bin_count
            counts = [0] * bin_count
            for value in values:
                index = min(int((value - low) / width), bin_count - 1)
                counts[index] += 1
            return [
                {"start": round(low + index * width, 3), "end": round(low + (index + 1) * width, 3), "count": count}
                for index, count in enumerate(counts)
            ]

        entries = []
        for player_row in player_positions:
            if player_row["position"] != selected_position:
                continue
            metrics = []
            for metric in eligible_metrics:
                index = metric_indexes[metric["id"]]
                metric_id, category, label = metric["id"], metric["category"], metric["label"]
                invert = bool(metric.get("invert", False))
                value = player_row["values"][index]
                peers = sorted(
                    r["values"][index] for r in peer_rows
                    if r["position"] == selected_position
                    and r["minutes"] >= 450
                    and r["values"][index] is not None
                    and (
                        selected_position != "Overall"
                        or dominant_positions.get(r["player_id"], {}).get("position") == comparison_position
                    )
                )
                percentile = None
                mean_value = statistics.fmean(peers) if peers else None
                std_value = statistics.stdev(peers) if len(peers) > 1 else None
                z_score = None
                if value is not None and peers:
                    below = sum(v < value for v in peers)
                    equal = sum(v == value for v in peers)
                    percentile = 100.0 * (below + 0.5 * equal) / len(peers)
                    if invert:
                        percentile = 100.0 - percentile
                if value is not None and std_value:
                    z_score = (value - mean_value) / std_value
                    if invert:
                        z_score *= -1
                metrics.append({
                    "metric_id": metric_id, "category": category, "label": label,
                    "value": round(value, 2) if value is not None else None,
                    "percentile": round(percentile, 1) if percentile is not None else None,
                    "z_score": round(z_score, 2) if z_score is not None else None,
                    "mean": round(mean_value, 2) if mean_value is not None else None,
                    "median": round(statistics.median(peers), 2) if peers else None,
                    "std": round(std_value, 2) if std_value is not None else None,
                    "q1": round(quantile(peers, 0.25), 2) if peers else None,
                    "q3": round(quantile(peers, 0.75), 2) if peers else None,
                    "invert": invert, "peer_count": len(peers),
                    "unit": metric.get("unit", "per 90"),
                    "is_profile_metric": metric_id in TECHNICAL_RADAR_METRICS.get(profile_key, ()),
                    "distribution": histogram(peers),
                })
            profile_metrics = [m for m in metrics if m["is_profile_metric"] and m["percentile"] is not None]
            ordered = sorted(profile_metrics, key=lambda m: m["percentile"], reverse=True)
            categories = []
            for category in ("Attacking", "Possession", "Defending", "Goalkeeping"):
                values = [m["percentile"] for m in metrics if m["category"] == category and m["percentile"] is not None]
                if values:
                    categories.append({"category": category, "percentile": round(statistics.fmean(values), 1), "metric_count": len(values)})
            entries.append({
                "position": selected_position, "match_count": player_row["match_count"],
                "minutes": round(player_row["minutes"]), "metrics": metrics,
                "profile_metric_ids": list(TECHNICAL_RADAR_METRICS.get(profile_key, ())),
                "category_summaries": categories,
                "strengths": ordered[:3], "weaknesses": sorted(profile_metrics, key=lambda m: m["percentile"])[:2],
            })

        response = {
            "available": bool(entries), "message": None if entries else "There is no technical data for this selection.",
            "player_id": player_id, "player_name": player_data[2],
            "profile": {"key": profile_key, "label": profile_label, "cohort": cohort, "position_group": position_group, "comparison_position": comparison_position},
            "filters": {"competition": competition, "season": season, "position": selected_position, "available": available_pairs, "positions": available_positions, "position_breakdown": position_breakdown, "minimum_peer_minutes": 450},
            "entries": entries,
        }
        set_cache(cache_key, response, expiry_minutes=60)
        return response
    except HTTPException:
        raise
    except Exception as e:
        logging.exception(e)
        raise HTTPException(status_code=500, detail=f"Error fetching technical metrics: {e}")
    finally:
        if conn:
            conn.close()


@app.get("/players/{player_id}/style-data")
@offload_read
def get_player_style_data(player_id: str, current_user: User = Depends(get_current_user)):
    """CAFC Style role, attribute and metric readings from the private scout snapshot."""
    if current_user.role not in [ROLE_ADMIN, ROLE_SENIOR_MANAGER]:
        raise HTTPException(status_code=403, detail="Not authorized to view style data")
    conn = None
    try:
        conn = get_snowflake_connection()
        cursor = conn.cursor()
        player_data, data_source = find_player_by_universal_or_legacy_id(player_id, cursor)
        if not player_data:
            raise HTTPException(status_code=404, detail="Player not found")
        if data_source != "external" or player_data[0] is None:
            return {"available": False, "message": "Style data is only available for external players.",
                    "run": None, "rows": []}
        return data_scores.style_for_player(int(player_data[0]))
    except HTTPException:
        raise
    except Exception as e:
        logging.exception(e)
        raise HTTPException(status_code=500, detail="Error fetching style data")
    finally:
        if conn:
            conn.close()


@app.get("/players/{player_id}/technical-data")
@offload_read
def get_player_technical_data(player_id: str, current_user: User = Depends(get_current_user)):
    """Category and metric Championship scores behind the Data Score, for the profile's Technical data tab."""
    if current_user.role not in [ROLE_ADMIN, ROLE_SENIOR_MANAGER]:  # same audience as the Data Score
        raise HTTPException(status_code=403, detail="Not authorized to view technical data")
    conn = None
    try:
        conn = get_snowflake_connection()
        cursor = conn.cursor()
        player_data, data_source = find_player_by_universal_or_legacy_id(player_id, cursor)
        if not player_data:
            raise HTTPException(status_code=404, detail="Player not found")
        if data_source != "external" or player_data[0] is None:
            return {"available": False, "message": "Technical data is only available for external players.", "run": None, "rows": []}
        result = data_scores.technical_for_player(int(player_data[0]))
        _link_similar_players(result, cursor)
        return result
    except HTTPException:
        raise
    except Exception as e:
        logging.exception(e)
        raise HTTPException(status_code=500, detail=f"Error fetching technical data: {e}")
    finally:
        if conn:
            conn.close()


def _link_similar_players(result, cursor):
    """Give each similar player a profile link when the platform has him (external players are keyed by Impect ID),
    and the platform's name when the scoring page has none."""
    ids = sorted({p["impect_id"] for row in result.get("rows", []) for p in row.get("similar") or []})
    if not ids:
        return
    known = {}
    try:
        placeholders = ", ".join(["%s"] * len(ids))
        cursor.execute(
            f"SELECT PLAYERID, PLAYERNAME FROM {read_table('players')} "
            f"WHERE DATA_SOURCE = 'external' AND PLAYERID IN ({placeholders})", ids)
        known = {int(pid): name for pid, name in cursor.fetchall()}
    except Exception as e:  # the list still shows, just without links
        logging.error("technical data: similar player lookup failed: %s", e)
    for row in result.get("rows", []):
        for p in row.get("similar") or []:
            pid = p["impect_id"]
            p["profile_id"] = f"external_{pid}" if pid in known else None
            p["name"] = p.get("name") or known.get(pid)


@app.get("/players/{player_id}/physical-data")
@offload_read
def get_player_physical_data(
    player_id: str, response: Response, current_user: User = Depends(require_scout_app_user),
):
    """Staff-only per-player tracking data. The private snapshot itself is never served."""
    response.headers["Cache-Control"] = "private, no-store"
    conn = None
    try:
        conn = get_snowflake_connection()
        player_data, data_source = find_player_by_universal_or_legacy_id(player_id, conn.cursor())
        if not player_data:
            raise HTTPException(status_code=404, detail="Player not found")
        impect_id = int(player_data[0]) if data_source == "external" and player_data[0] is not None else None
        return {
            "scale": PHYSICAL_SCALE,
            "benchmark": target_for_player(player_data[1], impect_id),
        }
    except HTTPException:
        raise
    except Exception:
        logging.exception("Physical data profile lookup failed")
        raise HTTPException(status_code=500, detail="Could not load physical data.")
    finally:
        if conn:
            conn.close()


@app.get("/players/{player_id}/eligibility")
@offload_read
def get_player_eligibility(player_id: str, current_user: User = Depends(get_current_user)):
    """GBE and ESC pills and FMDB's GBE points breakdown. available is False when FMDB is not configured or has
    no record linked to the player."""
    if not fmdb_eligibility.enabled:
        return {"available": False, "connected": False, "message": "FMDB data is not connected.", "fmdb": None}
    conn = None
    try:
        conn = get_snowflake_connection()
        cursor = conn.cursor()
        player_data, _ = find_player_by_universal_or_legacy_id(player_id, cursor)
        if not player_data:
            raise HTTPException(status_code=404, detail="Player not found")
        fmdb = fmdb_eligibility.for_player(cursor, player_data[1])
        if not fmdb:
            return {"available": False, "connected": True, "message": "No FMDB record is linked to this player.", "fmdb": None}
        return {"available": True, "connected": True, "message": None, "fmdb": fmdb}
    except HTTPException:
        raise
    except Exception:
        logging.exception("FMDB eligibility lookup failed")
        raise HTTPException(status_code=500, detail="Could not load GBE / ESC eligibility.")
    finally:
        if conn:
            conn.close()


@app.get("/players/{player_id}/data-scores")
@offload_read
def get_player_data_scores(player_id: str, current_user: User = Depends(get_current_user)):
    """The data-scoring app's weekly CH index for this player, read from its Railway bucket."""
    if current_user.role not in [ROLE_ADMIN, ROLE_SENIOR_MANAGER]:  # same audience as the scout app
        raise HTTPException(status_code=403, detail="Not authorized to view data scores")
    conn = None
    try:
        conn = get_snowflake_connection()
        cursor = conn.cursor()
        player_data, data_source = find_player_by_universal_or_legacy_id(player_id, cursor)
        if not player_data:
            raise HTTPException(status_code=404, detail="Player not found")
        if data_source != "external" or player_data[0] is None:
            return {"available": False, "message": "Data scores are only available for external players.", "run": None, "headline": None, "rows": []}
        return data_scores.for_player(int(player_data[0]))
    except HTTPException:
        raise
    except Exception as e:
        logging.exception(e)
        raise HTTPException(status_code=500, detail=f"Error fetching data scores: {e}")
    finally:
        if conn:
            conn.close()


@app.get("/players/{player_id}/scout-reports")
@offload_read
def get_player_scout_reports(
    player_id: str, current_user: User = Depends(get_current_user)
):
    """Get scout reports timeline for a player"""
    # Generate cache key based on player_id and user role (scouts/loan_manager see filtered data)
    cache_key = f"player_scout_reports_{player_id}_{current_user.role}_{current_user.id if current_user.role in [ROLE_SCOUT, ROLE_LOAN_MANAGER] else 'all'}"

    # Check cache first
    cached_data = get_cache(cache_key)
    if cached_data is not None:
        return cached_data

    conn = None
    try:
        conn = get_snowflake_connection()
        cursor = conn.cursor()

        # Check if player exists using universal ID or dual ID lookup
        player_data, data_source = find_player_by_universal_or_legacy_id(
            player_id, cursor
        )
        if not player_data:
            raise HTTPException(status_code=404, detail="Player not found")

        # Extract the actual player ID for queries
        actual_player_id = (
            player_data[0] if data_source == "external" else player_data[1]
        )

        # Get scout reports with role-based filtering
        # Use correct column based on data source
        if data_source == "external":
            where_clause = "sr.PLAYER_ID = %s"
        else:
            where_clause = "sr.CAFC_PLAYER_ID = %s"

        base_query = f"""
            SELECT
                sr.ID as report_id,
                sr.CREATED_AT as report_date,
                COALESCE(TRIM(CONCAT(u.FIRSTNAME, ' ', u.LASTNAME)), u.USERNAME, 'Unknown Scout') as scout_name,
                DATE(m.SCHEDULEDDATE) as game_date,
                CONCAT(m.HOMESQUADNAME, ' vs ', m.AWAYSQUADNAME) as fixture,
                m.SCHEDULEDDATE as fixture_date,
                sr.PERFORMANCE_SCORE as overall_rating,
                COUNT(sras.ATTRIBUTE_NAME) as attribute_count,
                sr.REPORT_TYPE as report_type,
                sr.POSITION as position_played,
                sr.FLAG_CATEGORY as flag_category,
                sr.CLIP_CATEGORY as clip_category,
                sr.SCOUTING_TYPE as scouting_type,
                sr.IS_ARCHIVED as is_archived,
                sr.SUMMARY as summary,
                sr.IS_POTENTIAL as is_potential,
                sr.USER_ID as user_id
            FROM {core_table('scout_reports')} sr
            LEFT JOIN {core_table('users')} u ON sr.USER_ID = u.ID
            LEFT JOIN {read_table('matches')} m ON (
                (sr.MATCH_ID = m.ID AND m.DATA_SOURCE = 'external') OR
                (sr.MATCH_ID = m.CAFC_MATCH_ID AND m.DATA_SOURCE = 'internal')
            )
            LEFT JOIN {core_table('scout_report_attribute_scores')} sras ON sr.ID = sras.SCOUT_REPORT_ID
            WHERE {where_clause}
        """

        query_params = [actual_player_id]

        # Apply role-based filtering for scout users and loan scouts
        try:
            test_cursor = conn.cursor()
            test_cursor.execute(f"SELECT USER_ID, PURPOSE FROM {core_table('scout_reports')} LIMIT 1")
            if current_user.role == ROLE_SCOUT:
                # Scouts see ONLY their own reports
                base_query += " AND sr.USER_ID = %s"
                query_params.append(current_user.id)
            elif current_user.role in [ROLE_LOAN_MANAGER, "loan"]:
                # Loan scouts see ALL loan reports and nothing else
                base_query += " AND UPPER(sr.PURPOSE) = UPPER(%s)"
                query_params.append("Loan Report")
            elif current_user.role == ROLE_INTEL_REVIEWER:
                # Intel reviewers see NO scout reports (intel/recs only)
                base_query += " AND 1 = 0"
            # Admin, Senior Manager, and Manager see ALL reports (no filtering)
        except:
            pass

        base_query += """
            GROUP BY sr.ID, sr.CREATED_AT, u.FIRSTNAME, u.LASTNAME, u.USERNAME, sr.PERFORMANCE_SCORE, m.SCHEDULEDDATE, m.HOMESQUADNAME, m.AWAYSQUADNAME, sr.REPORT_TYPE, sr.POSITION, sr.FLAG_CATEGORY, sr.CLIP_CATEGORY, sr.SCOUTING_TYPE, sr.IS_ARCHIVED, sr.SUMMARY, sr.IS_POTENTIAL, sr.USER_ID
            -- Compare calendar report dates so import times do not override fixture order.
            ORDER BY DATE(sr.CREATED_AT) DESC NULLS LAST,
                     DATE(m.SCHEDULEDDATE) DESC NULLS LAST,
                     sr.CREATED_AT DESC NULLS LAST, sr.ID DESC
        """

        cursor.execute(base_query, query_params)
        reports = cursor.fetchall()

        reports_data = []
        for report in reports:
            (
                report_id,
                report_date,
                scout_name,
                game_date,
                fixture,
                fixture_date,
                overall_rating,
                attribute_count,
                report_type,
                position_played,
                flag_category,
                clip_category,
                scouting_type,
                is_archived,
                summary,
                is_potential,
                user_id,
            ) = report
            reports_data.append(
                {
                    "report_id": report_id,
                    "report_date": report_date.isoformat() if report_date else None,
                    "scout_name": scout_name,
                    "game_date": game_date.isoformat() if game_date else None,
                    "fixture": fixture,
                    "fixture_date": fixture_date.isoformat() if fixture_date else None,
                    "overall_rating": overall_rating,
                    "attribute_count": attribute_count,
                    "report_type": report_type,
                    "position_played": position_played,
                    "flag_category": flag_category,
                    "clip_category": clip_category,
                    "scouting_type": scouting_type,
                    "is_archived": is_archived if is_archived is not None else False,
                    "summary": summary,
                    "is_potential": is_potential if is_potential is not None else False,
                    "user_id": user_id,
                }
            )

        result = {
            "player_id": player_id,
            "total_reports": len(reports_data),
            "reports": reports_data,
        }

        # Cache for 5 minutes (scout reports timeline accessed frequently)
        set_cache(cache_key, result, expiry_minutes=5)

        return result

    except Exception as e:
        logging.exception(e)
        raise HTTPException(
            status_code=500, detail=f"Error fetching scout reports: {e}"
        )
    finally:
        if conn:
            conn.close()


@app.get("/players/{player_id}/position-counts")
@offload_read
def get_player_position_counts(
    player_id: str, current_user: User = Depends(get_current_user)
):
    """Get count of scout reports by position for a player"""
    # Generate cache key based on player_id and user role (scouts/loan_manager see filtered data)
    cache_key = f"player_position_counts_{player_id}_{current_user.role}_{current_user.id if current_user.role in [ROLE_SCOUT, ROLE_LOAN_MANAGER] else 'all'}"

    # Check cache first
    cached_data = get_cache(cache_key)
    if cached_data is not None:
        return cached_data

    conn = None
    try:
        conn = get_snowflake_connection()
        cursor = conn.cursor()

        # Check if player exists using universal ID or dual ID lookup
        player_data, data_source = find_player_by_universal_or_legacy_id(
            player_id, cursor
        )
        if not player_data:
            raise HTTPException(status_code=404, detail="Player not found")

        # Extract the actual player ID for queries
        actual_player_id = (
            player_data[0] if data_source == "external" else player_data[1]
        )

        # Get position counts with role-based filtering
        # Use correct column based on data source
        if data_source == "external":
            where_clause = "sr.PLAYER_ID = %s"
        else:
            where_clause = "sr.CAFC_PLAYER_ID = %s"

        base_query = f"""
            SELECT
                sr.POSITION as position,
                COUNT(*) as report_count
            FROM {core_table('scout_reports')} sr
            WHERE {where_clause}
        """

        query_params = [actual_player_id]

        # Apply role-based filtering for scout users and loan scouts
        try:
            test_cursor = conn.cursor()
            test_cursor.execute(f"SELECT USER_ID, PURPOSE FROM {core_table('scout_reports')} LIMIT 1")
            if current_user.role == ROLE_SCOUT:
                # Scouts see ONLY their own reports
                base_query += " AND sr.USER_ID = %s"
                query_params.append(current_user.id)
            elif current_user.role in [ROLE_LOAN_MANAGER, "loan"]:
                # Loan scouts see ALL loan reports and nothing else
                base_query += " AND UPPER(sr.PURPOSE) = UPPER(%s)"
                query_params.append("Loan Report")
            elif current_user.role == ROLE_INTEL_REVIEWER:
                # Intel reviewers see NO scout reports (intel/recs only)
                base_query += " AND 1 = 0"
            # Admin, Senior Manager, and Manager see ALL reports (no filtering)
        except:
            pass

        base_query += """
            GROUP BY sr.POSITION
            ORDER BY report_count DESC, sr.POSITION
        """

        cursor.execute(base_query, query_params)
        positions = cursor.fetchall()

        position_counts = []
        for position_row in positions:
            position_name, count = position_row
            if position_name and position_name.strip():  # Only include non-empty positions
                position_counts.append(
                    {
                        "position": position_name,
                        "report_count": count,
                    }
                )

        result = {
            "player_id": player_id,
            "position_counts": position_counts,
            "total_positions": len(position_counts),
        }

        # Cache for 5 minutes (position counts accessed frequently)
        set_cache(cache_key, result, expiry_minutes=5)

        return result

    except Exception as e:
        logging.exception(e)
        raise HTTPException(
            status_code=500, detail=f"Error fetching position counts: {e}"
        )
    finally:
        if conn:
            conn.close()


@app.post("/players/{player_id}/notes")
async def add_player_note(
    player_id: int, note: PlayerNote, current_user: User = Depends(get_current_user)
):
    conn = None
    try:
        conn = get_snowflake_connection()
        cursor = conn.cursor()

        # Check if player_notes table exists, create if not
        try:
            cursor.execute(
                """
                CREATE TABLE IF NOT EXISTS player_notes (
                    ID INTEGER AUTOINCREMENT,
                    PLAYER_ID INTEGER,
                    USER_ID INTEGER,
                    NOTE_CONTENT VARCHAR(2000),
                    IS_PRIVATE BOOLEAN DEFAULT TRUE,
                    CREATED_AT TIMESTAMP DEFAULT CURRENT_TIMESTAMP,
                    PRIMARY KEY (ID)
                )
            """
            )
        except:
            pass

        cursor.execute(
            f"""
            INSERT INTO {core_table('player_notes')} (PLAYER_ID, USER_ID, NOTE_CONTENT, IS_PRIVATE)
            VALUES (%s, %s, %s, %s)
        """,
            (player_id, current_user.id, note.note_content, note.is_private),
        )

        conn.commit()
        return {"message": "Note added successfully"}

    except Exception as e:
        if conn:
            conn.rollback()
        logging.exception(e)
        raise HTTPException(status_code=500, detail=f"Error adding note: {e}")
    finally:
        if conn:
            conn.close()


# Pipeline status endpoint removed - will be added later when pipeline table exists


@app.get("/players/all")
@offload_read
def get_all_players(
    page: int = 1,
    limit: int = 20,
    search: str = None,
    position: str = None,
    team: str = None,
    current_user: User = Depends(get_current_user),
):
    if current_user.role not in [ROLE_ADMIN, ROLE_SENIOR_MANAGER]:
        raise HTTPException(
            status_code=403, detail="Access denied. Admin or Senior Manager role required."
        )

    conn = None
    try:
        conn = get_snowflake_connection()
        cursor = conn.cursor()

        # Build WHERE conditions
        where_conditions = ["p.PLAYERID IS NOT NULL"]
        params = []

        if search:
            where_conditions.append(
                "(TRANSLATE(NORMALIZE_TEXT_UDF(p.PLAYERNAME), 'łđøħı', 'ldohi') ILIKE %s OR TRANSLATE(NORMALIZE_TEXT_UDF(p.FIRSTNAME), 'łđøħı', 'ldohi') ILIKE %s OR TRANSLATE(NORMALIZE_TEXT_UDF(p.LASTNAME), 'łđøħı', 'ldohi') ILIKE %s)"
            )
            search_param = f"%{search_text(search)}%"
            params.extend([search_param, search_param, search_param])

        if position:
            where_conditions.append("UPPER(p.POSITION) = UPPER(%s)")
            params.append(position)

        if team:
            where_conditions.append("UPPER(p.SQUADNAME) LIKE UPPER(%s)")
            params.append(f"%{team}%")

        where_clause = " AND ".join(where_conditions)

        # Get total count
        count_sql = f"""
            SELECT COUNT(DISTINCT p.PLAYERID)
            FROM {read_table('players')} p
            WHERE {where_clause}
        """
        cursor.execute(count_sql, params)
        total_count = cursor.fetchone()[0]

        # Calculate pagination
        offset = (page - 1) * limit
        total_pages = (total_count + limit - 1) // limit

        # Get paginated players with report counts
        sql = f"""
            SELECT 
                p.PLAYERID,
                p.PLAYERNAME,
                p.FIRSTNAME,
                p.LASTNAME,
                p.BIRTHDATE,
                p.SQUADNAME,
                p.POSITION,
                COUNT(DISTINCT sr.ID) as scout_reports_count,
                COUNT(DISTINCT pi.ID) as intel_reports_count,
                GREATEST(MAX(sr.CREATED_AT), MAX(pi.CREATED_AT)) as last_report_date
            FROM {read_table('players')} p
            LEFT JOIN {core_table('scout_reports')} sr ON p.PLAYERID = sr.PLAYER_ID
            LEFT JOIN {core_table('player_information')} pi ON p.PLAYERID = pi.PLAYER_ID
            WHERE {where_clause}
            GROUP BY p.PLAYERID, p.PLAYERNAME, p.FIRSTNAME, p.LASTNAME, p.BIRTHDATE, p.SQUADNAME, p.POSITION
            ORDER BY p.PLAYERNAME
            LIMIT %s OFFSET %s
        """

        cursor.execute(sql, params + [limit, offset])
        players = cursor.fetchall()

        player_list = []
        for row in players:
            # Calculate age
            birthdate = row[4]
            age = None
            if birthdate:
                today = date.today()
                age = (
                    today.year
                    - birthdate.year
                    - ((today.month, today.day) < (birthdate.month, birthdate.day))
                )

            player_list.append(
                {
                    "player_id": row[0],
                    "player_name": row[1],
                    "first_name": row[2] or "",
                    "last_name": row[3] or "",
                    "age": age,
                    "squad_name": row[5],
                    "position": row[6],
                    "scout_reports_count": row[7],
                    "intel_reports_count": row[8],
                    "last_report_date": str(row[9]) if row[9] else None,
                    "recruitment_status": "scouted",  # Default status for now
                }
            )

        return {
            "players": player_list,
            "pagination": {
                "current_page": page,
                "total_pages": total_pages,
                "total_count": total_count,
                "limit": limit,
                "has_next": page < total_pages,
                "has_prev": page > 1,
            },
        }

    except Exception as e:
        logging.exception(e)
        raise HTTPException(status_code=500, detail=f"Error fetching players: {e}")
    finally:
        if conn:
            conn.close()


@app.get("/players/{player_id}/export-pdf")
@offload_read
def export_player_pdf(
    player_id: str, current_user: User = Depends(require_scout_report_reader)
):
    """Generate a printable HTML report for the player that can be converted to PDF"""
    try:
        # Get player profile data
        conn = get_snowflake_connection()
        cursor = conn.cursor()

        # Check if player exists using universal ID or dual ID lookup
        player_lookup_result, data_source = find_player_by_universal_or_legacy_id(
            player_id, cursor
        )
        if not player_lookup_result:
            raise HTTPException(status_code=404, detail="Player not found")

        # Extract the actual player ID for queries
        actual_player_id = (
            player_lookup_result[0]
            if data_source == "external"
            else player_lookup_result[1]
        )

        # Get player basic info (we already have this from the lookup)
        player_data = player_lookup_result

        # Calculate age
        birthdate = player_data[4]
        age = None
        if birthdate:
            today = date.today()
            age = (
                today.year
                - birthdate.year
                - ((today.month, today.day) < (birthdate.month, birthdate.day))
            )

        # Get scout reports (without role filtering for PDF export)
        cursor.execute(
            f"""
            SELECT sr.CREATED_AT, sr.REPORT_TYPE, sr.SCOUTING_TYPE,
                   sr.PERFORMANCE_SCORE, sr.ATTRIBUTE_SCORE, sr.SUMMARY,
                   sr.STRENGTHS, sr.WEAKNESSES, sr.JUSTIFICATION,
                   u.USERNAME, m.HOMESQUADNAME, m.AWAYSQUADNAME, m.SCHEDULEDDATE
            FROM {core_table('scout_reports')} sr
            LEFT JOIN {core_table('users')} u ON sr.USER_ID = u.ID
            LEFT JOIN {read_table('matches')} m ON (
                (sr.MATCH_ID = m.ID AND m.DATA_SOURCE = 'external') OR
                (sr.MATCH_ID = m.CAFC_MATCH_ID AND m.DATA_SOURCE = 'internal')
            )
            WHERE sr.PLAYER_ID = %s
            ORDER BY sr.CREATED_AT DESC
        """,
            (actual_player_id,),
        )
        scout_reports = cursor.fetchall()

        # Get intel reports (without role filtering for PDF export)
        cursor.execute(
            f"""
            SELECT pi.CREATED_AT, pi.CONTACT_NAME, pi.CONTACT_ORGANISATION,
                   pi.ACTION_REQUIRED, pi.CONVERSATION_NOTES, pi.TRANSFER_FEE,
                   pi.CURRENT_WAGES, pi.EXPECTED_WAGES, pi.CONTRACT_EXPIRY,
                   pi.POTENTIAL_DEAL_TYPE
            FROM {core_table('player_information')} pi
            WHERE pi.PLAYER_ID = %s
            ORDER BY pi.CREATED_AT DESC
        """,
            (actual_player_id,),
        )
        intel_reports = cursor.fetchall()

        # Generate HTML content
        html_content = f"""
        <!DOCTYPE html>
        <html>
        <head>
            <title>Player Report - {player_data[1]}</title>
            <style>
                body {{ font-family: Arial, sans-serif; margin: 40px; line-height: 1.6; }}
                .header {{ text-align: center; margin-bottom: 30px; border-bottom: 3px solid #28a745; padding-bottom: 20px; }}
                .player-info {{ background: #f8f9fa; padding: 20px; margin: 20px 0; border-left: 4px solid #28a745; }}
                .section {{ margin: 30px 0; }}
                .report {{ background: #fff; border: 1px solid #ddd; margin: 15px 0; padding: 15px; }}
                .report-header {{ background: #28a745; color: white; padding: 10px; margin: -15px -15px 15px -15px; }}
                .intel-header {{ background: #17a2b8; color: white; padding: 10px; margin: -15px -15px 15px -15px; }}
                table {{ width: 100%; border-collapse: collapse; margin: 10px 0; }}
                th, td {{ border: 1px solid #ddd; padding: 8px; text-align: left; }}
                th {{ background-color: #f8f9fa; }}
                .no-print {{ display: none; }}
                @media print {{ .no-print {{ display: none; }} }}
            </style>
        </head>
        <body>
            <div class="header">
                <h1>Player Recruitment Report</h1>
                <h2>{player_data[1]}</h2>
                <p>Generated on {datetime.now().strftime('%B %d, %Y')}</p>
            </div>
            
            <div class="player-info">
                <h3>Player Information</h3>
                <table>
                    <tr><td><strong>Full Name:</strong></td><td>{player_data[2]} {player_data[3]}</td></tr>
                    <tr><td><strong>Age:</strong></td><td>{age or 'Unknown'}</td></tr>
                    <tr><td><strong>Position:</strong></td><td>{player_data[6]}</td></tr>
                    <tr><td><strong>Current Club:</strong></td><td>{player_data[5]}</td></tr>
                    <tr><td><strong>Date of Birth:</strong></td><td>{str(player_data[4]) if player_data[4] else 'Unknown'}</td></tr>
                </table>
            </div>
        """

        # Add scout reports section
        if scout_reports:
            html_content += """
            <div class="section">
                <h3>Scout Reports</h3>
            """
            for report in scout_reports:
                match_info = "N/A"
                if report[10] and report[11]:  # home and away team
                    match_info = f"{report[10]} vs {report[11]}"
                    if report[12]:  # match date
                        match_info += f" ({report[12].strftime('%Y-%m-%d')})"

                html_content += f"""
                <div class="report">
                    <div class="report-header">
                        <strong>{report[1]} Report</strong> - {report[0].strftime('%Y-%m-%d')} by {report[9] or 'Unknown Scout'}
                    </div>
                    <table>
                        <tr><td><strong>Type:</strong></td><td>{report[2] or 'N/A'}</td></tr>
                        <tr><td><strong>Match:</strong></td><td>{match_info}</td></tr>
                        <tr><td><strong>Performance Score:</strong></td><td>{report[3] or 'N/A'}/10</td></tr>
                        <tr><td><strong>Attribute Score:</strong></td><td>{report[4] or 'N/A'}</td></tr>
                        <tr><td><strong>Strengths:</strong></td><td>{report[6] or 'N/A'}</td></tr>
                        <tr><td><strong>Weaknesses:</strong></td><td>{report[7] or 'N/A'}</td></tr>
                    </table>
                    <h4>Summary:</h4>
                    <p>{report[5] or 'No summary provided'}</p>
                    {f'<h4>Justification:</h4><p>{report[8]}</p>' if report[8] else ''}
                </div>
                """
            html_content += "</div>"

        # Add intel reports section
        if intel_reports:
            html_content += """
            <div class="section">
                <h3>Intelligence Reports</h3>
            """
            for intel in intel_reports:
                deal_types = intel[9].split(",") if intel[9] else []

                html_content += f"""
                <div class="report">
                    <div class="intel-header">
                        <strong>Intel Report</strong> - {intel[0].strftime('%Y-%m-%d')}
                    </div>
                    <table>
                        <tr><td><strong>Contact:</strong></td><td>{intel[1]} ({intel[2]})</td></tr>
                        <tr><td><strong>Recommendation:</strong></td><td>{intel[3]}</td></tr>
                        <tr><td><strong>Transfer Fee:</strong></td><td>{intel[5] or 'Unknown'}</td></tr>
                        <tr><td><strong>Current Wages:</strong></td><td>{intel[6] or 'Unknown'}</td></tr>
                        <tr><td><strong>Expected Wages:</strong></td><td>{intel[7] or 'Unknown'}</td></tr>
                        <tr><td><strong>Contract Expiry:</strong></td><td>{str(intel[8]) if intel[8] else 'Unknown'}</td></tr>
                        <tr><td><strong>Deal Types:</strong></td><td>{', '.join(deal_types) if deal_types else 'N/A'}</td></tr>
                    </table>
                    <h4>Conversation Notes:</h4>
                    <p>{intel[4] or 'No notes provided'}</p>
                </div>
                """
            html_content += "</div>"

        html_content += """
            <div class="no-print" style="margin-top: 30px; text-align: center;">
                <button onclick="window.print()">Print / Save as PDF</button>
            </div>
        </body>
        </html>
        """

        conn.close()

        from fastapi.responses import HTMLResponse

        return HTMLResponse(content=html_content)

    except Exception as e:
        logging.exception(e)
        raise HTTPException(status_code=500, detail=f"Error generating PDF export: {e}")


# --- Intel Report Endpoints ---
@app.post("/intel_reports")
async def create_intel_report(
    report: IntelReport, current_user: User = Depends(get_current_user)
):
    # Intel reports are only accessible to Admin and Senior Manager
    if current_user.role not in [ROLE_ADMIN, ROLE_SENIOR_MANAGER]:
        raise HTTPException(
            status_code=403,
            detail="Access denied. Intel reports are only accessible to Admin and Senior Manager roles."
        )

    print(f"🔍 DEBUG: Intel report creation started")
    print(f"🔍 DEBUG: player_id={report.player_id}")
    conn = None
    try:
        conn = get_snowflake_connection()
        cursor = conn.cursor()
        normalized_report = normalize_intel_payload(report)

        # Validate and resolve player_id using universal ID or dual ID lookup
        if report.player_id:
            print(f"🔍 DEBUG: About to validate player_id={report.player_id}")
            player_data, player_data_source = find_player_by_universal_or_legacy_id(
                report.player_id, cursor
            )
            if not player_data:
                raise HTTPException(
                    status_code=404,
                    detail=f"Player with ID {report.player_id} not found",
                )
            # Use the actual database player ID for the insert
            actual_player_id = (
                player_data[0] if player_data_source == "external" else player_data[1]
            )
        else:
            actual_player_id = None

        
        # Check which columns exist (using cached schema)
        has_id = has_column("player_information", "ID")
        has_player_id = has_column("player_information", "PLAYER_ID")
        has_user_id = has_column("player_information", "USER_ID")
        has_created_at = has_column("player_information", "CREATED_AT")
        has_data_source = has_column("player_information", "DATA_SOURCE")
        has_current_wages_min = has_column("player_information", "CURRENT_WAGES_MIN")
        has_current_wages_max = has_column("player_information", "CURRENT_WAGES_MAX")
        has_expected_wages_min = has_column("player_information", "EXPECTED_WAGES_MIN")
        has_expected_wages_max = has_column("player_information", "EXPECTED_WAGES_MAX")
        has_intel_type = has_column("player_information", "INTEL_TYPE")
        has_relationship_to_player = has_column("player_information", "RELATIONSHIP_TO_PLAYER")
        has_length_of_relationship = has_column("player_information", "LENGTH_OF_RELATIONSHIP")
        has_relevance_of_relationship = has_column("player_information", "RELEVANCE_OF_RELATIONSHIP")
        has_reference_rating = has_column("player_information", "REFERENCE_RATING")

        if not has_intel_type:
            raise HTTPException(
                status_code=400,
                detail="Intel type support requires an INTEL_TYPE column on player_information",
            )

        if normalized_report["intel_type"] == "reference_form" and not (
            has_relationship_to_player
            and has_length_of_relationship
            and has_relevance_of_relationship
            and has_reference_rating
        ):
            raise HTTPException(
                status_code=400,
                detail="Reference Form support requires RELATIONSHIP_TO_PLAYER, LENGTH_OF_RELATIONSHIP, RELEVANCE_OF_RELATIONSHIP, and REFERENCE_RATING columns on player_information",
            )

        # Convert potential_deal_types list to comma-separated string
        deal_types_str = (
            ",".join(normalized_report["potential_deal_types"])
            if normalized_report["potential_deal_types"]
            else None
        )
        relationship_to_player_str = (
            ",".join(normalized_report["relationship_to_player"])
            if normalized_report["relationship_to_player"]
            else None
        )
        current_wages_min, current_wages_max = parse_numeric_range_field(
            normalized_report["current_wages"], "current wages"
        )
        expected_wages_min, expected_wages_max = parse_numeric_range_field(
            normalized_report["expected_wages"], "expected wages"
        )

        if normalized_report["current_wages"] and not (has_current_wages_min and has_current_wages_max):
            raise HTTPException(
                status_code=400,
                detail="Current wages range support requires CURRENT_WAGES_MIN and CURRENT_WAGES_MAX columns",
            )
        if normalized_report["expected_wages"] and not (has_expected_wages_min and has_expected_wages_max):
            raise HTTPException(
                status_code=400,
                detail="Expected wages range support requires EXPECTED_WAGES_MIN and EXPECTED_WAGES_MAX columns",
            )

        # Prepare dynamic SQL
        sql_columns = ["CREATED_AT"]
        sql_values = ["%s"]
        params = [datetime.utcnow()]

        if has_id:
            sql_columns.insert(0, "ID")
            sql_values.insert(0, "%s")
            params.insert(0, get_next_table_id(cursor, "player_information"))

        # Add fields based on the report and table structure
        if has_player_id:
            sql_columns.append("PLAYER_ID")
            sql_values.append("%s")
            params.append(actual_player_id)

        if has_user_id:
            sql_columns.append("USER_ID")
            sql_values.append("%s")
            params.append(current_user.id)

        # Add data_source if column exists and player_id was provided
        if has_data_source and report.player_id:
            sql_columns.append("DATA_SOURCE")
            sql_values.append("%s")
            params.append(player_data_source)

        sql_columns.append("INTEL_TYPE")
        sql_values.append("%s")
        params.append(normalized_report["intel_type"])

        # Add all other intel report fields
        sql_columns.extend(
            [
                "CONTACT_NAME",
                "CONTACT_ORGANISATION",
                "DATE_OF_INFORMATION",
                "CONTRACT_EXPIRY",
                "CONTRACT_OPTIONS",
                "POTENTIAL_DEAL_TYPE",
                "TRANSFER_FEE",
                "CONVERSATION_NOTES",
                "ACTION_REQUIRED",
            ]
        )
        sql_values.extend(["%s"] * 9)
        params.extend(
            [
                normalized_report["contact_name"],
                normalized_report["contact_organisation"],
                normalized_report["date_of_information"],
                normalized_report["confirmed_contract_expiry"],
                normalized_report["contract_options"],
                deal_types_str,
                normalized_report["transfer_fee"],
                normalized_report["conversation_notes"],
                normalized_report["recommendation"],
            ]
        )

        if has_current_wages_min:
            sql_columns.append("CURRENT_WAGES_MIN")
            sql_values.append("%s")
            params.append(current_wages_min)

        if has_current_wages_max:
            sql_columns.append("CURRENT_WAGES_MAX")
            sql_values.append("%s")
            params.append(current_wages_max)

        if has_expected_wages_min:
            sql_columns.append("EXPECTED_WAGES_MIN")
            sql_values.append("%s")
            params.append(expected_wages_min)

        if has_expected_wages_max:
            sql_columns.append("EXPECTED_WAGES_MAX")
            sql_values.append("%s")
            params.append(expected_wages_max)

        # Keep legacy numeric columns populated for single values only.
        sql_columns.append("CURRENT_WAGES")
        sql_values.append("%s")
        params.append(current_wages_min if current_wages_min is not None and current_wages_min == current_wages_max else None)

        sql_columns.append("EXPECTED_WAGES")
        sql_values.append("%s")
        params.append(expected_wages_min if expected_wages_min is not None and expected_wages_min == expected_wages_max else None)

        if has_relationship_to_player:
            sql_columns.append("RELATIONSHIP_TO_PLAYER")
            sql_values.append("%s")
            params.append(relationship_to_player_str)

        if has_length_of_relationship:
            sql_columns.append("LENGTH_OF_RELATIONSHIP")
            sql_values.append("%s")
            params.append(normalized_report["length_of_relationship"])

        if has_relevance_of_relationship:
            sql_columns.append("RELEVANCE_OF_RELATIONSHIP")
            sql_values.append("%s")
            params.append(normalized_report["relevance_of_relationship"])

        if has_reference_rating:
            sql_columns.append("REFERENCE_RATING")
            sql_values.append("%s")
            params.append(normalized_report["reference_rating"])

        # Construct the final SQL query
        sql = f"""
            INSERT INTO {core_table('player_information')} ({', '.join(sql_columns)})
            VALUES ({', '.join(sql_values)})
        """

        inserted_report_id = params[0] if has_id else None

        cursor.execute(sql, tuple(params))
        conn.commit()
        return {
            "message": "Intel report submitted successfully",
            "intel_id": inserted_report_id,
        }

    except HTTPException:
        if conn:
            conn.rollback()
        raise
    except Exception as e:
        if conn:
            conn.rollback()
        logging.exception(e)
        raise HTTPException(status_code=500, detail=f"Error creating intel report: {e}")
    finally:
        if conn:
            conn.close()


@app.put("/intel_reports/{report_id}")
async def update_intel_report(
    report_id: int,
    report: IntelReport,
    current_user: User = Depends(get_current_user)
):
    # Intel reports are only accessible to Admin and Senior Manager
    if current_user.role not in [ROLE_ADMIN, ROLE_SENIOR_MANAGER]:
        raise HTTPException(
            status_code=403,
            detail="Access denied. Intel reports are only accessible to Admin and Senior Manager roles."
        )

    conn = None
    try:
        conn = get_snowflake_connection()
        cursor = conn.cursor()
        normalized_report = normalize_intel_payload(report)

        # Check if the report exists
        cursor.execute(
            f"SELECT ID, USER_ID FROM {core_table('player_information')} WHERE ID = %s",
            (report_id,)
        )
        existing_report = cursor.fetchone()

        if not existing_report:
            raise HTTPException(status_code=404, detail="Intel report not found")

        # Validate and resolve player_id using universal ID or dual ID lookup
        if report.player_id:
            player_data, player_data_source = find_player_by_universal_or_legacy_id(
                report.player_id, cursor
            )
            if not player_data:
                raise HTTPException(
                    status_code=404,
                    detail=f"Player with ID {report.player_id} not found",
                )
            # Use the actual database player ID for the update
            actual_player_id = (
                player_data[0] if player_data_source == "external" else player_data[1]
            )
        else:
            actual_player_id = None

        # Check which columns exist (using cached schema)
        has_player_id = has_column("player_information", "PLAYER_ID")
        has_data_source = has_column("player_information", "DATA_SOURCE")
        has_current_wages_min = has_column("player_information", "CURRENT_WAGES_MIN")
        has_current_wages_max = has_column("player_information", "CURRENT_WAGES_MAX")
        has_expected_wages_min = has_column("player_information", "EXPECTED_WAGES_MIN")
        has_expected_wages_max = has_column("player_information", "EXPECTED_WAGES_MAX")
        has_intel_type = has_column("player_information", "INTEL_TYPE")
        has_relationship_to_player = has_column("player_information", "RELATIONSHIP_TO_PLAYER")
        has_length_of_relationship = has_column("player_information", "LENGTH_OF_RELATIONSHIP")
        has_relevance_of_relationship = has_column("player_information", "RELEVANCE_OF_RELATIONSHIP")
        has_reference_rating = has_column("player_information", "REFERENCE_RATING")

        if not has_intel_type:
            raise HTTPException(
                status_code=400,
                detail="Intel type support requires an INTEL_TYPE column on player_information",
            )

        if normalized_report["intel_type"] == "reference_form" and not (
            has_relationship_to_player
            and has_length_of_relationship
            and has_relevance_of_relationship
            and has_reference_rating
        ):
            raise HTTPException(
                status_code=400,
                detail="Reference Form support requires RELATIONSHIP_TO_PLAYER, LENGTH_OF_RELATIONSHIP, RELEVANCE_OF_RELATIONSHIP, and REFERENCE_RATING columns on player_information",
            )

        # Convert potential_deal_types list to comma-separated string
        deal_types_str = (
            ",".join(normalized_report["potential_deal_types"])
            if normalized_report["potential_deal_types"]
            else None
        )
        relationship_to_player_str = (
            ",".join(normalized_report["relationship_to_player"])
            if normalized_report["relationship_to_player"]
            else None
        )
        current_wages_min, current_wages_max = parse_numeric_range_field(
            normalized_report["current_wages"], "current wages"
        )
        expected_wages_min, expected_wages_max = parse_numeric_range_field(
            normalized_report["expected_wages"], "expected wages"
        )

        if normalized_report["current_wages"] and not (has_current_wages_min and has_current_wages_max):
            raise HTTPException(
                status_code=400,
                detail="Current wages range support requires CURRENT_WAGES_MIN and CURRENT_WAGES_MAX columns",
            )
        if normalized_report["expected_wages"] and not (has_expected_wages_min and has_expected_wages_max):
            raise HTTPException(
                status_code=400,
                detail="Expected wages range support requires EXPECTED_WAGES_MIN and EXPECTED_WAGES_MAX columns",
            )

        # Prepare dynamic SQL for UPDATE
        update_fields = []
        params = []

        # Add player_id if column exists
        if has_player_id:
            update_fields.append("PLAYER_ID = %s")
            params.append(actual_player_id)

        # Add data_source if column exists and player_id was provided
        if has_data_source and report.player_id:
            update_fields.append("DATA_SOURCE = %s")
            params.append(player_data_source)

        update_fields.append("INTEL_TYPE = %s")
        params.append(normalized_report["intel_type"])

        # Add all other intel report fields
        update_fields.extend([
            "CONTACT_NAME = %s",
            "CONTACT_ORGANISATION = %s",
            "DATE_OF_INFORMATION = %s",
            "CONTRACT_EXPIRY = %s",
            "CONTRACT_OPTIONS = %s",
            "POTENTIAL_DEAL_TYPE = %s",
            "TRANSFER_FEE = %s",
            "CONVERSATION_NOTES = %s",
            "ACTION_REQUIRED = %s",
        ])
        params.extend([
            normalized_report["contact_name"],
            normalized_report["contact_organisation"],
            normalized_report["date_of_information"],
            normalized_report["confirmed_contract_expiry"],
            normalized_report["contract_options"],
            deal_types_str,
            normalized_report["transfer_fee"],
            normalized_report["conversation_notes"],
            normalized_report["recommendation"],
        ])

        if has_current_wages_min:
            update_fields.append("CURRENT_WAGES_MIN = %s")
            params.append(current_wages_min)

        if has_current_wages_max:
            update_fields.append("CURRENT_WAGES_MAX = %s")
            params.append(current_wages_max)

        if has_expected_wages_min:
            update_fields.append("EXPECTED_WAGES_MIN = %s")
            params.append(expected_wages_min)

        if has_expected_wages_max:
            update_fields.append("EXPECTED_WAGES_MAX = %s")
            params.append(expected_wages_max)

        update_fields.append("CURRENT_WAGES = %s")
        params.append(current_wages_min if current_wages_min is not None and current_wages_min == current_wages_max else None)

        update_fields.append("EXPECTED_WAGES = %s")
        params.append(expected_wages_min if expected_wages_min is not None and expected_wages_min == expected_wages_max else None)

        if has_relationship_to_player:
            update_fields.append("RELATIONSHIP_TO_PLAYER = %s")
            params.append(relationship_to_player_str)

        if has_length_of_relationship:
            update_fields.append("LENGTH_OF_RELATIONSHIP = %s")
            params.append(normalized_report["length_of_relationship"])

        if has_relevance_of_relationship:
            update_fields.append("RELEVANCE_OF_RELATIONSHIP = %s")
            params.append(normalized_report["relevance_of_relationship"])

        if has_reference_rating:
            update_fields.append("REFERENCE_RATING = %s")
            params.append(normalized_report["reference_rating"])

        # Add the report_id for the WHERE clause
        params.append(report_id)

        # Construct the final UPDATE SQL query
        sql = f"""
            UPDATE {core_table('player_information')}
            SET {', '.join(update_fields)}
            WHERE ID = %s
        """

        cursor.execute(sql, tuple(params))
        conn.commit()
        return {"message": "Intel report updated successfully"}

    except HTTPException:
        if conn:
            conn.rollback()
        raise
    except Exception as e:
        if conn:
            conn.rollback()
        logging.exception(e)
        raise HTTPException(status_code=500, detail=f"Error updating intel report: {e}")
    finally:
        if conn:
            conn.close()


@app.delete("/intel_reports/{report_id}")
async def delete_intel_report(
    report_id: int,
    current_user: User = Depends(get_current_user)
):
    # Intel reports are only accessible to Admin and Senior Manager
    if current_user.role not in [ROLE_ADMIN, ROLE_SENIOR_MANAGER]:
        raise HTTPException(
            status_code=403,
            detail="Access denied. Intel reports are only accessible to Admin and Senior Manager roles."
        )

    conn = None
    try:
        conn = get_snowflake_connection()
        cursor = conn.cursor()

        # Check if report exists
        cursor.execute(
            f"SELECT ID FROM {core_table('player_information')} WHERE ID = %s",
            (report_id,)
        )
        existing_report = cursor.fetchone()

        if not existing_report:
            raise HTTPException(status_code=404, detail="Intel report not found")

        # Delete the intel report
        cursor.execute(f"DELETE FROM {core_table('player_information')} WHERE ID = %s", (report_id,))

        conn.commit()
        return {"message": "Intel report deleted successfully"}

    except HTTPException:
        if conn:
            conn.rollback()
        raise
    except Exception as e:
        if conn:
            conn.rollback()
        logging.exception(e)
        raise HTTPException(status_code=500, detail=f"Error deleting intel report: {e}")
    finally:
        if conn:
            conn.close()


@app.get("/intel_reports/all")
@offload_read
def get_all_intel_reports(
    current_user: User = Depends(get_current_user),
    page: int = 1,
    limit: int = 10,
    recency_days: Optional[int] = None,
    recommendation: Optional[str] = None,
    contact_name: Optional[str] = None,
    player_name: Optional[str] = None,
    date_from: Optional[str] = None,
    date_to: Optional[str] = None,
):
    # Intel reports are viewable by Admin, Senior Manager and the read-only Intel Reviewer
    if current_user.role not in INTEL_VIEW_ROLES:
        raise HTTPException(
            status_code=403,
            detail="Access denied. Intel reports require Admin, Senior Manager or Intel Reviewer."
        )

    conn = None
    try:
        conn = get_snowflake_connection()
        cursor = conn.cursor()

        offset = (page - 1) * limit

        # Check if columns exist (using cached schema)
        has_player_id = has_column("player_information", "PLAYER_ID")
        has_user_id = has_column("player_information", "USER_ID")
        has_data_source_pi = has_column("player_information", "DATA_SOURCE")
        has_data_source_p = has_column("players", "DATA_SOURCE")
        has_current_wages_min = has_column("player_information", "CURRENT_WAGES_MIN")
        has_current_wages_max = has_column("player_information", "CURRENT_WAGES_MAX")
        has_expected_wages_min = has_column("player_information", "EXPECTED_WAGES_MIN")
        has_expected_wages_max = has_column("player_information", "EXPECTED_WAGES_MAX")
        has_intel_type = has_column("player_information", "INTEL_TYPE")
        has_relationship_to_player = has_column("player_information", "RELATIONSHIP_TO_PLAYER")
        has_length_of_relationship = has_column("player_information", "LENGTH_OF_RELATIONSHIP")
        has_relevance_of_relationship = has_column("player_information", "RELEVANCE_OF_RELATIONSHIP")
        has_reference_rating = has_column("player_information", "REFERENCE_RATING")

        # Build JOIN clause based on whether DATA_SOURCE columns exist
        # Use DATA_SOURCE to prevent ID collisions between internal and external players
        if has_data_source_pi and has_data_source_p:
            join_clause = f"""
            LEFT JOIN {read_table('players')} p ON (
                (pi.PLAYER_ID = p.PLAYERID AND COALESCE(pi.DATA_SOURCE, 'external') = 'external' AND COALESCE(p.DATA_SOURCE, 'external') = 'external') OR
                (pi.PLAYER_ID = p.CAFC_PLAYER_ID AND COALESCE(pi.DATA_SOURCE, 'internal') = 'internal' AND COALESCE(p.DATA_SOURCE, 'internal') = 'internal')
            )
            """
        else:
            # Fallback to old JOIN without DATA_SOURCE check
            join_clause = f"""
            LEFT JOIN {read_table('players')} p ON (pi.PLAYER_ID = p.PLAYERID OR pi.PLAYER_ID = p.CAFC_PLAYER_ID)
            """

        # Base SQL query for fetching reports
        base_sql = f"""
            SELECT pi.ID, pi.CREATED_AT, pi.DATE_OF_INFORMATION, pi.CONTACT_NAME, pi.CONTACT_ORGANISATION,
                   pi.ACTION_REQUIRED, pi.CONVERSATION_NOTES, pi.TRANSFER_FEE,
                   pi.CURRENT_WAGES, pi.EXPECTED_WAGES, pi.CONTRACT_EXPIRY,
                   pi.POTENTIAL_DEAL_TYPE, p.PLAYERNAME, p.POSITION, p.SQUADNAME,
                   p.PLAYERID, p.CAFC_PLAYER_ID, p.DATA_SOURCE, u.USERNAME, u.FIRSTNAME, u.LASTNAME,
                   {"pi.CURRENT_WAGES_MIN" if has_current_wages_min else "NULL"},
                   {"pi.CURRENT_WAGES_MAX" if has_current_wages_max else "NULL"},
                   {"pi.EXPECTED_WAGES_MIN" if has_expected_wages_min else "NULL"},
                   {"pi.EXPECTED_WAGES_MAX" if has_expected_wages_max else "NULL"},
                   {("pi.INTEL_TYPE" if has_intel_type else "'player_information'")},
                   {"pi.RELATIONSHIP_TO_PLAYER" if has_relationship_to_player else "NULL"},
                   {"pi.LENGTH_OF_RELATIONSHIP" if has_length_of_relationship else "NULL"},
                   {"pi.RELEVANCE_OF_RELATIONSHIP" if has_relevance_of_relationship else "NULL"},
                   {"pi.REFERENCE_RATING" if has_reference_rating else "NULL"}
            FROM {core_table('player_information')} pi
            {join_clause}
            LEFT JOIN {core_table('users')} u ON pi.USER_ID = u.ID
        """

        where_clauses = []
        sql_params = []

        # Apply role-based filtering if USER_ID column exists
        # Admin, Senior Manager, and Manager see ALL intel reports (no filtering)
        # Scout and Loan Manager only see their own reports
        if has_user_id and current_user.role in [ROLE_SCOUT, ROLE_LOAN_MANAGER]:
            where_clauses.append("pi.USER_ID = %s")
            sql_params.append(current_user.id)

        # Apply recency filter
        if recency_days is not None and recency_days > 0:
            where_clauses.append("pi.CREATED_AT >= DATEADD(day, -%s, CURRENT_DATE())")
            sql_params.append(recency_days)

        # Apply server-side filters
        if recommendation:
            where_clauses.append("UPPER(pi.ACTION_REQUIRED) = UPPER(%s)")
            sql_params.append(recommendation)

        if contact_name:
            where_clauses.append("UPPER(pi.CONTACT_NAME) LIKE UPPER(%s)")
            sql_params.append(f"%{contact_name}%")

        if player_name:
            where_clauses.append("UPPER(COALESCE(p.PLAYERNAME, '')) LIKE UPPER(%s)")
            sql_params.append(f"%{player_name}%")

        # Date range: inclusive of the whole calendar day at both ends (the
        # upper bound is "< day after date_to" because CREATED_AT has a time)
        def _parse_day(value: str, name: str) -> str:
            try:
                return date.fromisoformat(value).isoformat()
            except ValueError:
                raise HTTPException(
                    status_code=400, detail=f"{name} must be YYYY-MM-DD"
                )

        if date_from:
            where_clauses.append("pi.CREATED_AT >= TO_DATE(%s)")
            sql_params.append(_parse_day(date_from, "date_from"))

        if date_to:
            where_clauses.append("pi.CREATED_AT < DATEADD(day, 1, TO_DATE(%s))")
            sql_params.append(_parse_day(date_to, "date_to"))

        # Construct WHERE clause
        if where_clauses:
            base_sql += " WHERE " + " AND ".join(where_clauses)

        # Get total count - need to modify base_sql for counting
        count_base_sql = f"""
            FROM {core_table('player_information')} pi
            {join_clause}
        """
        if where_clauses:
            count_base_sql += " WHERE " + " AND ".join(where_clauses)

        # DISTINCT on the report id so the total matches the de-duplicated rows
        count_sql = f"SELECT COUNT(DISTINCT pi.ID) {count_base_sql}"
        cursor.execute(count_sql, sql_params)
        total_intel_reports = cursor.fetchone()[0]

        # Get paginated reports - properly construct the query
        final_query = f"""
            {base_sql}
            QUALIFY ROW_NUMBER() OVER (PARTITION BY pi.ID ORDER BY pi.CREATED_AT DESC) = 1
            ORDER BY pi.CREATED_AT DESC, pi.ID DESC
            LIMIT %s OFFSET %s
        """

        sql_params.extend([limit, offset])
        print(f"Executing final query: {final_query}")
        print(f"With params: {sql_params}")
        cursor.execute(final_query, sql_params)
        reports = cursor.fetchall()
        report_list = []

        # Parse results based on the base_sql columns:
        # pi.ID, pi.CREATED_AT, pi.DATE_OF_INFORMATION, pi.CONTACT_NAME, pi.CONTACT_ORGANISATION,
        # pi.ACTION_REQUIRED, pi.CONVERSATION_NOTES, pi.TRANSFER_FEE,
        # pi.CURRENT_WAGES, pi.EXPECTED_WAGES, pi.CONTRACT_EXPIRY,
        # pi.POTENTIAL_DEAL_TYPE, p.PLAYERNAME, p.POSITION, p.SQUADNAME

        for row in reports:
            deal_types = row[11].split(",") if row[11] else []
            relationship_to_player = (
                row[26].split(",") if len(row) > 26 and row[26] else []
            )

            player_id = row[15]
            cafc_player_id = row[16]
            data_source = row[17]
            universal_id = None
            if data_source == 'internal' and cafc_player_id:
                universal_id = f"internal_{cafc_player_id}"
            elif player_id:
                universal_id = f"external_{player_id}"

            report_list.append(
                {
                    "intel_id": row[0],
                    "created_at": str(row[1]),
                    "date_of_information": str(row[2]) if row[2] else None,
                    "contact_name": row[3],
                    "contact_organisation": row[4],
                    "recommendation": row[5],
                    "conversation_notes": row[6],
                    "notes": row[6],
                    "transfer_fee": row[7],
                    "current_wages": format_numeric_range_for_response(row[21], row[22], row[8]),
                    "expected_wages": format_numeric_range_for_response(row[23], row[24], row[9]),
                    "confirmed_contract_expiry": str(row[10]) if row[10] else None,
                    "potential_deal_types": deal_types,
                    "player_name": row[12],
                    "position": row[13],
                    "squad_name": row[14],
                    "player_id": player_id,
                    "universal_id": universal_id,
                    "submitted_by": f"{row[19] or ''} {row[20] or ''}".strip() if (row[19] or row[20]) else (row[18] or "Unknown"),
                    "intel_type": normalize_intel_type(row[25] if len(row) > 25 else None),
                    "relationship_to_player": relationship_to_player,
                    "length_of_relationship": row[27] if len(row) > 27 else None,
                    "relevance_of_relationship": row[28] if len(row) > 28 else None,
                    "reference_rating": row[29] if len(row) > 29 else None,
                }
            )

        return {
            "reports": report_list, 
            "total_intel_reports": total_intel_reports,
            "page": page,
            "limit": limit,
        }

    except HTTPException:
        raise
    except Exception as e:
        logging.exception(e)
        raise HTTPException(
            status_code=500, detail=f"Error fetching intel reports: {e}"
        )
    finally:
        if conn:
            conn.close()


def _fetch_intel_report(cursor, intel_id: int) -> dict:
    """Load one intel report (PLAYER_INFORMATION row) as the API dict.

    Shared by the signed-in endpoint and the public share-link endpoint so both
    return the same shape. Raises 404 if the report does not exist. Callers do
    the access checks.
    """
    # Check which columns exist (using cached schema)
    has_player_id = has_column("player_information", "PLAYER_ID")
    has_current_wages_min = has_column("player_information", "CURRENT_WAGES_MIN")
    has_current_wages_max = has_column("player_information", "CURRENT_WAGES_MAX")
    has_expected_wages_min = has_column("player_information", "EXPECTED_WAGES_MIN")
    has_expected_wages_max = has_column("player_information", "EXPECTED_WAGES_MAX")
    has_intel_type = has_column("player_information", "INTEL_TYPE")
    has_relationship_to_player = has_column("player_information", "RELATIONSHIP_TO_PLAYER")
    has_length_of_relationship = has_column("player_information", "LENGTH_OF_RELATIONSHIP")
    has_relevance_of_relationship = has_column("player_information", "RELEVANCE_OF_RELATIONSHIP")
    has_reference_rating = has_column("player_information", "REFERENCE_RATING")

    if has_player_id:
        sql = f"""
            SELECT
                pi.ID,
                pi.CREATED_AT,
                p.PLAYERNAME,
                pi.CONTACT_NAME,
                pi.CONTACT_ORGANISATION,
                pi.DATE_OF_INFORMATION,
                pi.CONTRACT_EXPIRY,
                pi.CONTRACT_OPTIONS,
                pi.POTENTIAL_DEAL_TYPE,
                pi.TRANSFER_FEE,
                pi.CURRENT_WAGES,
                pi.EXPECTED_WAGES,
                pi.CONVERSATION_NOTES,
                pi.ACTION_REQUIRED,
                pi.PLAYER_ID,
                {{current_wages_min_expr}},
                {{current_wages_max_expr}},
                {{expected_wages_min_expr}},
                {{expected_wages_max_expr}},
                {{intel_type_expr}},
                {{relationship_to_player_expr}},
                {{length_of_relationship_expr}},
                {{relevance_of_relationship_expr}},
                {{reference_rating_expr}}
            FROM {core_table('player_information')} pi
            LEFT JOIN {read_table('players')} p ON (pi.PLAYER_ID = p.PLAYERID OR pi.PLAYER_ID = p.CAFC_PLAYER_ID)
            WHERE pi.ID = %s
        """.format(
            current_wages_min_expr="pi.CURRENT_WAGES_MIN" if has_current_wages_min else "NULL",
            current_wages_max_expr="pi.CURRENT_WAGES_MAX" if has_current_wages_max else "NULL",
            expected_wages_min_expr="pi.EXPECTED_WAGES_MIN" if has_expected_wages_min else "NULL",
            expected_wages_max_expr="pi.EXPECTED_WAGES_MAX" if has_expected_wages_max else "NULL",
            intel_type_expr="pi.INTEL_TYPE" if has_intel_type else "'player_information'",
            relationship_to_player_expr="pi.RELATIONSHIP_TO_PLAYER" if has_relationship_to_player else "NULL",
            length_of_relationship_expr="pi.LENGTH_OF_RELATIONSHIP" if has_length_of_relationship else "NULL",
            relevance_of_relationship_expr="pi.RELEVANCE_OF_RELATIONSHIP" if has_relevance_of_relationship else "NULL",
            reference_rating_expr="pi.REFERENCE_RATING" if has_reference_rating else "NULL",
        )
    else:
        sql = f"""
            SELECT
                pi.ID,
                pi.CREATED_AT,
                pi.CONTACT_NAME,
                pi.CONTACT_ORGANISATION,
                pi.DATE_OF_INFORMATION,
                pi.CONTRACT_EXPIRY,
                pi.CONTRACT_OPTIONS,
                pi.POTENTIAL_DEAL_TYPE,
                pi.TRANSFER_FEE,
                pi.CURRENT_WAGES,
                pi.EXPECTED_WAGES,
                pi.CONVERSATION_NOTES,
                pi.ACTION_REQUIRED,
                {{current_wages_min_expr}},
                {{current_wages_max_expr}},
                {{expected_wages_min_expr}},
                {{expected_wages_max_expr}},
                {{intel_type_expr}},
                {{relationship_to_player_expr}},
                {{length_of_relationship_expr}},
                {{relevance_of_relationship_expr}},
                {{reference_rating_expr}}
            FROM {core_table('player_information')} pi
            WHERE pi.ID = %s
        """.format(
            current_wages_min_expr="pi.CURRENT_WAGES_MIN" if has_current_wages_min else "NULL",
            current_wages_max_expr="pi.CURRENT_WAGES_MAX" if has_current_wages_max else "NULL",
            expected_wages_min_expr="pi.EXPECTED_WAGES_MIN" if has_expected_wages_min else "NULL",
            expected_wages_max_expr="pi.EXPECTED_WAGES_MAX" if has_expected_wages_max else "NULL",
            intel_type_expr="pi.INTEL_TYPE" if has_intel_type else "'player_information'",
            relationship_to_player_expr="pi.RELATIONSHIP_TO_PLAYER" if has_relationship_to_player else "NULL",
            length_of_relationship_expr="pi.LENGTH_OF_RELATIONSHIP" if has_length_of_relationship else "NULL",
            relevance_of_relationship_expr="pi.RELEVANCE_OF_RELATIONSHIP" if has_relevance_of_relationship else "NULL",
            reference_rating_expr="pi.REFERENCE_RATING" if has_reference_rating else "NULL",
        )

    values = (intel_id,)

    cursor.execute(sql, values)
    report_data = cursor.fetchone()

    if not report_data:
        raise HTTPException(status_code=404, detail="Intel report not found")

    if has_player_id:
        # Split potential_deal_types back into a list
        deal_types = report_data[8].split(",") if report_data[8] else []
        intel_type = normalize_intel_type(report_data[19] if len(report_data) > 19 else None)
        relationship_to_player = (
            report_data[20].split(",") if len(report_data) > 20 and report_data[20] else []
        )

        intel_report = {
            "intel_id": report_data[0],
            "created_at": str(report_data[1]),
            "player_name": report_data[2] if report_data[2] else "Unknown Player",
            "contact_name": report_data[3],
            "contact_organisation": report_data[4],
            "date_of_information": str(report_data[5]),
            "confirmed_contract_expiry": (
                str(report_data[6]) if report_data[6] else None
            ),
            "contract_options": report_data[7],
            "potential_deal_types": deal_types,
            "transfer_fee": report_data[9],
            "current_wages": format_numeric_range_for_response(report_data[15], report_data[16], report_data[10]),
            "expected_wages": format_numeric_range_for_response(report_data[17], report_data[18], report_data[11]),
            "conversation_notes": report_data[12],
            "notes": report_data[12],
            "recommendation": report_data[13],
            "player_id": report_data[14],
            "intel_type": intel_type,
            "relationship_to_player": relationship_to_player,
            "length_of_relationship": report_data[21] if len(report_data) > 21 else None,
            "relevance_of_relationship": report_data[22] if len(report_data) > 22 else None,
            "reference_rating": report_data[23] if len(report_data) > 23 else None,
        }
    else:
        # Without PLAYER_ID column, offset indices by 1
        deal_types = report_data[7].split(",") if report_data[7] else []
        intel_type = normalize_intel_type(report_data[17] if len(report_data) > 17 else None)
        relationship_to_player = (
            report_data[18].split(",") if len(report_data) > 18 and report_data[18] else []
        )

        intel_report = {
            "intel_id": report_data[0],
            "created_at": str(report_data[1]),
            "player_name": "Player Name Not Available",
            "contact_name": report_data[2],
            "contact_organisation": report_data[3],
            "date_of_information": str(report_data[4]),
            "confirmed_contract_expiry": (
                str(report_data[5]) if report_data[5] else None
            ),
            "contract_options": report_data[6],
            "potential_deal_types": deal_types,
            "transfer_fee": report_data[8],
            "current_wages": format_numeric_range_for_response(report_data[13], report_data[14], report_data[9]),
            "expected_wages": format_numeric_range_for_response(report_data[15], report_data[16], report_data[10]),
            "conversation_notes": report_data[11],
            "notes": report_data[11],
            "recommendation": report_data[12],
            "intel_type": intel_type,
            "relationship_to_player": relationship_to_player,
            "length_of_relationship": report_data[19] if len(report_data) > 19 else None,
            "relevance_of_relationship": report_data[20] if len(report_data) > 20 else None,
            "reference_rating": report_data[21] if len(report_data) > 21 else None,
        }

    return intel_report


@app.get("/intel_reports/{intel_id}")
@offload_read
def get_single_intel_report(
    intel_id: int, current_user: User = Depends(get_current_user)
):
    # Intel reports are viewable by Admin, Senior Manager and the read-only Intel Reviewer
    if current_user.role not in INTEL_VIEW_ROLES:
        raise HTTPException(
            status_code=403,
            detail="Access denied. Intel reports require Admin, Senior Manager or Intel Reviewer."
        )

    conn = None
    try:
        conn = get_snowflake_connection()
        cursor = conn.cursor()
        return _fetch_intel_report(cursor, intel_id)
    except HTTPException:
        raise
    except Exception as e:
        logging.exception(e)
        raise HTTPException(
            status_code=500, detail=f"Error fetching single intel report: {e}"
        )
    finally:
        if conn:
            conn.close()


# --- Shareable Intel Report Links ---
# Same model as the scout report links (/scout_reports/{id}/share), but in a
# separate SHARED_INTEL_LINKS table so a token can never resolve to a scout
# report with the same id. Only intel managers (Admin, Senior Manager) create
# or revoke links; the Intel Reviewer role stays view-only.
INTEL_SHARE_ROLES = [ROLE_ADMIN, ROLE_SENIOR_MANAGER]


def _require_intel_share_role(current_user: User) -> None:
    if current_user.role not in INTEL_SHARE_ROLES:
        raise HTTPException(
            status_code=403,
            detail="Access denied. Admin or Senior Manager role required to manage intel share links.",
        )


def _intel_share_url(token: str) -> str:
    return f"{_resolve_frontend_url()}/shared-intel/{token}"


@app.post("/intel_reports/{intel_id}/share")
async def create_intel_share_link(
    intel_id: int,
    expires_days: Optional[int] = 30,
    current_user: User = Depends(get_current_user),
):
    """Generate a public share link for an intel report (Admin / Senior Manager)."""
    _require_intel_share_role(current_user)

    conn = None
    try:
        conn = get_snowflake_connection()
        cursor = conn.cursor()

        cursor.execute(
            f"SELECT ID FROM {core_table('player_information')} WHERE ID = %s", (intel_id,)
        )
        if not cursor.fetchone():
            raise HTTPException(status_code=404, detail="Intel report not found")

        share_url_base = _resolve_frontend_url()
        share_token = str(uuid.uuid4())
        expires_at = None
        if expires_days and expires_days > 0:
            expires_days = min(expires_days, 90)
            expires_at = datetime.now() + timedelta(days=expires_days)

        cursor.execute(
            f"""
            INSERT INTO {core_table('shared_intel_links')}
            (INTEL_ID, SHARE_TOKEN, CREATED_BY, EXPIRES_AT, IS_ACTIVE)
            VALUES (%s, %s, %s, %s, %s)
            """,
            (intel_id, share_token, current_user.id, expires_at, True),
        )
        conn.commit()

        return {
            "success": True,
            "share_token": share_token,
            "share_url": f"{share_url_base}/shared-intel/{share_token}",
            "expires_at": str(expires_at) if expires_at else None,
            "expires_days": expires_days,
        }
    except HTTPException:
        raise
    except Exception as e:
        logging.exception(e)
        if conn:
            conn.rollback()
        raise HTTPException(status_code=500, detail=f"Error creating intel share link: {e}")
    finally:
        if conn:
            conn.close()


@app.get("/intel_reports/{intel_id}/shares")
@offload_read
def get_intel_share_links(intel_id: int, current_user: User = Depends(get_current_user)):
    """List every share link made for an intel report (Admin / Senior Manager)."""
    _require_intel_share_role(current_user)

    conn = None
    try:
        conn = get_snowflake_connection()
        cursor = conn.cursor()
        cursor.execute(
            f"""
            SELECT
                sl.SHARE_TOKEN,
                sl.CREATED_AT,
                sl.EXPIRES_AT,
                sl.ACCESS_COUNT,
                sl.LAST_ACCESSED,
                sl.IS_ACTIVE,
                COALESCE(TRIM(CONCAT(u.FIRSTNAME, ' ', u.LASTNAME)), u.USERNAME, 'Unknown') AS CREATED_BY_NAME
            FROM {core_table('shared_intel_links')} sl
            LEFT JOIN {core_table('users')} u ON sl.CREATED_BY = u.ID
            WHERE sl.INTEL_ID = %s
            ORDER BY sl.CREATED_AT DESC
            """,
            (intel_id,),
        )
        rows = cursor.fetchall()
        links = [
            {
                "share_token": r[0],
                "share_url": _intel_share_url(r[0]),
                "created_at": str(r[1]),
                "expires_at": str(r[2]) if r[2] else None,
                "access_count": r[3],
                "last_accessed": str(r[4]) if r[4] else None,
                "is_active": r[5],
                "created_by": r[6],
            }
            for r in rows
        ]
        return {"intel_id": intel_id, "links": links, "total_links": len(links)}
    except HTTPException:
        raise
    except Exception as e:
        logging.exception(e)
        raise HTTPException(status_code=500, detail=f"Error fetching intel share links: {e}")
    finally:
        if conn:
            conn.close()


@app.delete("/shared-intel/{token}")
async def revoke_intel_share_link(token: str, current_user: User = Depends(get_current_user)):
    """Revoke (deactivate) an intel share link (Admin / Senior Manager)."""
    _require_intel_share_role(current_user)

    conn = None
    try:
        conn = get_snowflake_connection()
        cursor = conn.cursor()
        cursor.execute(
            f"SELECT 1 FROM {core_table('shared_intel_links')} WHERE SHARE_TOKEN = %s",
            (token,),
        )
        if not cursor.fetchone():
            raise HTTPException(status_code=404, detail="Share link not found")
        cursor.execute(
            f"UPDATE {core_table('shared_intel_links')} SET IS_ACTIVE = FALSE WHERE SHARE_TOKEN = %s",
            (token,),
        )
        conn.commit()
        return {"success": True, "message": "Share link has been revoked"}
    except HTTPException:
        raise
    except Exception as e:
        logging.exception(e)
        if conn:
            conn.rollback()
        raise HTTPException(status_code=500, detail=f"Error revoking intel share link: {e}")
    finally:
        if conn:
            conn.close()


@app.get("/public/intel/{token}")
@offload_read
def get_public_intel_report(token: str):
    """An intel report via a public share link. No authentication required."""
    conn = None
    try:
        conn = get_snowflake_connection()
        cursor = conn.cursor()
        cursor.execute(
            f"""
            SELECT INTEL_ID, EXPIRES_AT, IS_ACTIVE
            FROM {core_table('shared_intel_links')}
            WHERE SHARE_TOKEN = %s
            """,
            (token,),
        )
        link = cursor.fetchone()
        if not link:
            raise HTTPException(status_code=404, detail="Share link not found")
        intel_id, expires_at, is_active = link
        if not is_active:
            raise HTTPException(status_code=403, detail="This share link has been revoked")
        if expires_at and datetime.now() > expires_at:
            raise HTTPException(status_code=403, detail="This share link has expired")

        intel_report = _fetch_intel_report(cursor, intel_id)

        cursor.execute(
            f"""
            UPDATE {core_table('shared_intel_links')}
            SET ACCESS_COUNT = ACCESS_COUNT + 1,
                LAST_ACCESSED = CURRENT_TIMESTAMP
            WHERE SHARE_TOKEN = %s
            """,
            (token,),
        )
        conn.commit()

        # Internal ids are not needed on the public page.
        intel_report.pop("player_id", None)
        intel_report["is_shared_view"] = True
        return intel_report
    except HTTPException:
        raise
    except Exception as e:
        logging.exception(e)
        raise HTTPException(status_code=500, detail=f"Error fetching shared intel report: {e}")
    finally:
        if conn:
            conn.close()


# --- Dropdown Data Endpoints ---
@app.get("/leagues")
@offload_read
def get_leagues(current_user: User = Depends(get_current_user)):
    """Get all available leagues/competitions with caching"""
    cache_key = "leagues_list_squad_competition_v2"

    # Check cache first
    cached_data = get_cache(cache_key)
    if cached_data is not None:
        return {"leagues": cached_data}

    conn = None
    try:
        conn = get_snowflake_connection()
        cursor = conn.cursor()

        cursor.execute(
            f"""
            SELECT DISTINCT NULLIF(TRIM(sl.COMPETITION_NAME), '') AS LEAGUE
            FROM {squad_current_competition_sql()} sl
            WHERE sl.COMPETITION_NAME IS NOT NULL
              AND EXISTS (
                  SELECT 1 FROM {read_table('players')} p
                  WHERE p.SQUADNAME = sl.SQUAD_NAME
              )
            ORDER BY LEAGUE
            """
        )
        leagues = cursor.fetchall()
        league_list = [row[0] for row in leagues if row[0]]

        # Cache for 60 minutes (leagues don't change often)
        set_cache(cache_key, league_list, expiry_minutes=60)

        return {"leagues": league_list}
    except Exception as e:
        logging.exception(e)
        raise HTTPException(status_code=500, detail=f"Error fetching leagues: {e}")
    finally:
        if conn:
            conn.close()

@app.get("/countries")
@offload_read
def get_countries(current_user: User = Depends(get_current_user)):
    """Get all available player/team countries for dropdown filters"""
    cache_key = "countries_list"

    cached_data = get_cache(cache_key)
    if cached_data is not None:
        return {"countries": cached_data}

    conn = None
    try:
        conn = get_snowflake_connection()
        cursor = conn.cursor()

        if not country_columns:
            return {"countries": []}
        union_parts = []
        for col in country_columns:
            safe_col = col.replace('"', '""')
            union_parts.append(
                f"SELECT NULLIF(TRIM(TRY_TO_VARCHAR(\"{safe_col}\")), '') AS COUNTRY "
                f"FROM {read_table('players')} WHERE \"{safe_col}\" IS NOT NULL"
            )
        country_sql = (
            "SELECT DISTINCT COUNTRY FROM ("
            + " UNION ALL ".join(union_parts)
            + ") WHERE COUNTRY IS NOT NULL ORDER BY COUNTRY"
        )
        cursor.execute(country_sql)

        countries = cursor.fetchall()
        country_list = [row[0] for row in countries if row[0]]

        set_cache(cache_key, country_list, expiry_minutes=60)

        return {"countries": country_list}
    except Exception as e:
        logging.exception(e)
        raise HTTPException(status_code=500, detail=f"Error fetching countries: {e}")
    finally:
        if conn:
            conn.close()

@app.get("/clubs")
@offload_read
def get_clubs(
    league: Optional[str] = None, current_user: User = Depends(get_current_user)
):
    """Get all clubs, optionally filtered by league with caching"""
    cache_key = f"clubs_v2_{league or 'all'}"

    # Check cache first
    cached_data = get_cache(cache_key)
    if cached_data is not None:
        return {"clubs": cached_data}

    conn = None
    try:
        conn = get_snowflake_connection()
        cursor = conn.cursor()

        if league:
            # Get clubs from specific league - use prepared statement
            cursor.execute(
                f"""
                SELECT DISTINCT p.SQUADNAME
                FROM {read_table('players')} p
                JOIN {squad_current_competition_sql()} sl
                  ON sl.SQUAD_NAME = p.SQUADNAME
                WHERE sl.COMPETITION_NAME = %s AND p.SQUADNAME IS NOT NULL
                ORDER BY p.SQUADNAME
            """,
                (league,),
            )
        else:
            # Get all clubs
            cursor.execute(
                f"""
                SELECT DISTINCT SQUADNAME 
                FROM {read_table('players')} 
                WHERE SQUADNAME IS NOT NULL 
                ORDER BY SQUADNAME
            """
            )

        clubs = cursor.fetchall()
        # Clean up club names (some have multiple clubs listed)
        club_list = []
        for row in clubs:
            if row[0]:
                # Split multiple clubs and add individually
                club_names = [name.strip() for name in row[0].split(",")]
                club_list.extend(club_names)

        # Remove duplicates and sort
        unique_clubs = sorted(list(set(club_list)))

        # Cache for 30 minutes
        set_cache(cache_key, unique_clubs, expiry_minutes=30)

        return {"clubs": unique_clubs}
    except Exception as e:
        logging.exception(e)
        raise HTTPException(status_code=500, detail=f"Error fetching clubs: {e}")
    finally:
        if conn:
            conn.close()


@app.get("/teams")
@offload_read
def get_teams(current_user: User = Depends(get_current_user)):
    f"""Get all team names from {read_table('matches')} for fixture creation with caching"""
    cache_key = "teams_list"

    # Check cache first
    cached_data = get_cache(cache_key)
    if cached_data is not None:
        return {"teams": cached_data}

    conn = None
    try:
        conn = get_snowflake_connection()
        cursor = conn.cursor()

        # Optimized query using UNION ALL (faster than UNION)
        cursor.execute(
            f"""
            SELECT DISTINCT team_name FROM (
                SELECT HOMESQUADNAME as team_name FROM {read_table('matches')}
                WHERE HOMESQUADNAME IS NOT NULL
                UNION ALL
                SELECT AWAYSQUADNAME as team_name FROM {read_table('matches')}
                WHERE AWAYSQUADNAME IS NOT NULL
            ) teams
            ORDER BY team_name
        """
        )

        teams = cursor.fetchall()
        team_list = [row[0] for row in teams if row[0]]

        # Cache for 30 minutes
        set_cache(cache_key, team_list, expiry_minutes=30)

        return {"teams": team_list}
    except Exception as e:
        logging.exception(e)
        raise HTTPException(status_code=500, detail=f"Error fetching teams: {e}")
    finally:
        if conn:
            conn.close()


@app.get("/teams-with-ids")
@offload_read
def get_teams_with_ids(current_user: User = Depends(get_current_user)):
    """Get all teams with their squad IDs from external matches for fixture creation"""
    cache_key = "teams_with_ids_list"

    # Check cache first
    cached_data = get_cache(cache_key)
    if cached_data is not None:
        return {"teams": cached_data}

    conn = None
    try:
        conn = get_snowflake_connection()
        cursor = conn.cursor()

        # Get unique teams from external matches with all squad metadata
        cursor.execute(
            f"""
            SELECT DISTINCT
                team_name, squad_id, squad_type, squad_country_id, squad_country_name,
                squad_skillcorner_id, squad_heimspiel_id, squad_wyscout_id
            FROM (
                SELECT
                    HOMESQUADNAME as team_name,
                    HOMESQUADID as squad_id,
                    HOMESQUADTYPE as squad_type,
                    HOMESQUADCOUNTRYID as squad_country_id,
                    HOMESQUADCOUNTRYNAME as squad_country_name,
                    HOMESQUADSKILLCORNERID as squad_skillcorner_id,
                    HOMESQUADHEIMSPIELID as squad_heimspiel_id,
                    HOMESQUADWYSCOUTID as squad_wyscout_id
                FROM {read_table('matches')}
                WHERE DATA_SOURCE = 'external'
                  AND HOMESQUADNAME IS NOT NULL
                  AND HOMESQUADID IS NOT NULL
                UNION
                SELECT
                    AWAYSQUADNAME as team_name,
                    AWAYSQUADID as squad_id,
                    AWAYSQUADTYPE as squad_type,
                    AWAYSQUADCOUNTRYID as squad_country_id,
                    AWAYSQUADCOUNTRYNAME as squad_country_name,
                    AWAYSQUADSKILLCORNERID as squad_skillcorner_id,
                    AWAYSQUADHEIMSPIELID as squad_heimspiel_id,
                    AWAYSQUADWYSCOUTID as squad_wyscout_id
                FROM {read_table('matches')}
                WHERE DATA_SOURCE = 'external'
                  AND AWAYSQUADNAME IS NOT NULL
                  AND AWAYSQUADID IS NOT NULL
            ) teams
            ORDER BY team_name
        """
        )

        teams = cursor.fetchall()
        team_list = [
            {
                "name": row[0],
                "id": row[1],
                "type": row[2],
                "countryId": row[3],
                "countryName": row[4],
                "skillCornerId": row[5],
                "heimspielId": row[6],
                "wyscoutId": row[7]
            }
            for row in teams if row[0] and row[1]
        ]

        # Cache for 30 minutes
        set_cache(cache_key, team_list, expiry_minutes=30)

        return {"teams": team_list}
    except Exception as e:
        logging.exception(e)
        raise HTTPException(status_code=500, detail=f"Error fetching teams with IDs: {e}")
    finally:
        if conn:
            conn.close()


# --- Cache Management Endpoints ---
@app.post("/admin/clear-cache")
async def clear_cache(current_user: User = Depends(get_current_user)):
    """Clear all cached data"""
    if current_user.role != ROLE_ADMIN:
        raise HTTPException(status_code=403, detail="Admin access required")

    global _data_cache, _cache_expiry
    with _cache_lock:
        invalidate_read_caches()
        _data_cache.clear()
        _cache_expiry.clear()

    return {"message": "Cache cleared successfully"}


@app.get("/admin/cache-stats")
async def get_cache_stats(current_user: User = Depends(get_current_user)):
    """Get cache statistics"""
    if current_user.role != ROLE_ADMIN:
        raise HTTPException(status_code=403, detail="Admin access required")

    from datetime import datetime

    current_time = datetime.utcnow()

    with _cache_lock:
        stats = {
            "total_entries": len(_data_cache),
            "expired_entries": sum(
                1 for key, expiry in _cache_expiry.items() if current_time >= expiry
            ),
            "cache_keys": list(_data_cache.keys()),
        }

    return stats


@app.post("/admin/optimize-all")
async def optimize_all_operations(current_user: User = Depends(get_current_user)):
    """Run comprehensive database optimization"""
    if current_user.role != ROLE_ADMIN:
        raise HTTPException(status_code=403, detail="Admin access required")

    conn = None
    try:
        conn = get_snowflake_connection()
        cursor = conn.cursor()

        optimizations = []

        # 1. Update table statistics for better query planning
        try:
            cursor.execute("ALTER TABLE players REBUILD")
            optimizations.append("Rebuilt players table statistics")
        except:
            pass

        try:
            cursor.execute("ALTER TABLE matches REBUILD")
            optimizations.append("Rebuilt matches table statistics")
        except:
            pass

        try:
            cursor.execute("ALTER TABLE scout_reports REBUILD")
            optimizations.append("Rebuilt scout_reports table statistics")
        except:
            pass

        # 2. Create additional performance indexes
        performance_indexes = [
            "CREATE INDEX IF NOT EXISTS idx_players_competition ON players (COMPETITIONNAME)",
            "CREATE INDEX IF NOT EXISTS idx_players_squad_comp ON players (SQUADNAME, COMPETITIONNAME)",
            "CREATE INDEX IF NOT EXISTS idx_matches_home_away ON matches (HOMESQUADNAME, AWAYSQUADNAME)",
            "CREATE INDEX IF NOT EXISTS idx_matches_date ON matches (SCHEDULEDDATE)",
            "CREATE INDEX IF NOT EXISTS idx_scout_reports_composite ON scout_reports (PLAYER_ID, CREATED_AT DESC, USER_ID)",
        ]

        created_indexes = []
        for index_sql in performance_indexes:
            try:
                cursor.execute(index_sql)
                index_name = index_sql.split()[-3]  # Extract index name
                created_indexes.append(index_name)
            except Exception as e:
                logging.warning(f"Index creation failed: {e}")
                continue

        if created_indexes:
            optimizations.append(
                f"Created/verified indexes: {', '.join(created_indexes)}"
            )

        # 3. Update column statistics
        try:
            cursor.execute(
                "SELECT SYSTEM$CLUSTERING_INFORMATION('players', '(competitionname)')"
            )
            optimizations.append("Updated players clustering information")
        except:
            pass

        # 4. Clear application cache to force fresh data
        global _data_cache, _cache_expiry
        with _cache_lock:
            invalidate_read_caches()
            _data_cache.clear()
            _cache_expiry.clear()
        optimizations.append("Cleared application cache")

        return {
            "message": "Database optimization completed successfully",
            "optimizations_applied": optimizations,
            "total_optimizations": len(optimizations),
        }

    except Exception as e:
        logging.exception(e)
        raise HTTPException(status_code=500, detail=f"Error during optimization: {e}")
    finally:
        if conn:
            conn.close()


@app.post("/admin/migrate-purpose-values")
async def migrate_purpose_values(current_user: User = Depends(get_current_user)):
    """Migrate PURPOSE values from Assessment to Report format (admin only)"""
    if current_user.role != ROLE_ADMIN:
        raise HTTPException(status_code=403, detail="Admin access required")

    conn = None
    try:
        conn = get_snowflake_connection()
        cursor = conn.cursor()

        results = []

        # Check current values
        cursor.execute(
            f"SELECT DISTINCT PURPOSE, COUNT(*) FROM {core_table('scout_reports')} WHERE PURPOSE IS NOT NULL GROUP BY PURPOSE ORDER BY PURPOSE"
        )
        current_values = cursor.fetchall()
        results.append(f"Current PURPOSE values: {dict(current_values)}")

        # Update Player Assessment -> Player Report
        cursor.execute(
            f"UPDATE {core_table('scout_reports')} SET PURPOSE = 'Player Report' WHERE PURPOSE = 'Player Assessment'"
        )
        player_updates = cursor.rowcount
        results.append(
            f"Updated {player_updates} records from 'Player Assessment' to 'Player Report'"
        )

        # Update Loan Assessment -> Loan Report
        cursor.execute(
            f"UPDATE {core_table('scout_reports')} SET PURPOSE = 'Loan Report' WHERE PURPOSE = 'Loan Assessment'"
        )
        loan_updates = cursor.rowcount
        results.append(
            f"Updated {loan_updates} records from 'Loan Assessment' to 'Loan Report'"
        )

        conn.commit()

        # Verify updates
        cursor.execute(
            f"SELECT DISTINCT PURPOSE, COUNT(*) FROM {core_table('scout_reports')} WHERE PURPOSE IS NOT NULL GROUP BY PURPOSE ORDER BY PURPOSE"
        )
        updated_values = cursor.fetchall()
        results.append(f"Updated PURPOSE values: {dict(updated_values)}")

        total_updates = player_updates + loan_updates
        results.append(f"Total records updated: {total_updates}")

        return {
            "message": "Purpose values migration completed successfully",
            "results": results,
            "total_updates": total_updates,
        }

    except Exception as e:
        if conn:
            conn.rollback()
        logging.exception(e)
        raise HTTPException(status_code=500, detail=f"Error during migration: {e}")
    finally:
        if conn:
            conn.close()


@app.post("/admin/migrate-roles")
async def migrate_user_roles(current_user: User = Depends(get_current_user)):
    """Normalize legacy role values to the current canonical role set (admin only)"""
    if current_user.role != ROLE_ADMIN:
        raise HTTPException(status_code=403, detail="Admin access required")

    conn = None
    try:
        conn = get_snowflake_connection()
        cursor = conn.cursor()

        results = []

        # Check current role distribution
        cursor.execute(
            f"SELECT ROLE, COUNT(*) FROM {core_table('users')} GROUP BY ROLE ORDER BY ROLE"
        )
        current_roles = cursor.fetchall()
        results.append(f"Current role distribution: {dict(current_roles)}")

        # Migrate 'loan' to 'loan_manager'
        cursor.execute(
            f"UPDATE {core_table('users')} SET ROLE = %s WHERE ROLE = %s",
            (ROLE_LOAN_MANAGER, "loan")
        )
        loan_updates = cursor.rowcount
        results.append(
            f"Migrated {loan_updates} users from 'loan' to 'loan_manager'"
        )

        # Normalize historical capitalized scout rows.
        cursor.execute(
            f"UPDATE {core_table('users')} SET ROLE = %s WHERE ROLE = %s",
            (ROLE_SCOUT, "Scout")
        )
        scout_updates = cursor.rowcount
        results.append(
            f"Normalized {scout_updates} users from 'Scout' to 'scout'"
        )

        conn.commit()

        # Verify updates
        cursor.execute(
            f"SELECT ROLE, COUNT(*) FROM {core_table('users')} GROUP BY ROLE ORDER BY ROLE"
        )
        updated_roles = cursor.fetchall()
        results.append(f"Updated role distribution: {dict(updated_roles)}")

        return {
            "message": "Role migration completed successfully",
            "results": results,
            "loan_to_loan_manager_updates": loan_updates,
            "scout_case_normalization_updates": scout_updates,
        }

    except Exception as e:
        if conn:
            conn.rollback()
        logging.exception(e)
        raise HTTPException(status_code=500, detail=f"Error during role migration: {e}")
    finally:
        if conn:
            conn.close()


@app.post("/admin/create-test-users")
async def create_test_users(current_user: User = Depends(get_current_user)):
    """Create test users for all 5 roles for testing purposes (admin only)"""
    if current_user.role != ROLE_ADMIN:
        raise HTTPException(status_code=403, detail="Admin access required")

    conn = None
    try:
        conn = get_snowflake_connection()
        cursor = conn.cursor()

        test_users = [
            {
                "username": "test_admin",
                "email": "admin@test.com",
                "password": "TestPassword123!",
                "role": ROLE_ADMIN,
                "firstname": "Admin",
                "lastname": "Test"
            },
            {
                "username": "test_senior_manager",
                "email": "senior@test.com",
                "password": "TestPassword123!",
                "role": ROLE_SENIOR_MANAGER,
                "firstname": "Senior",
                "lastname": "Manager"
            },
            {
                "username": "test_manager",
                "email": "manager@test.com",
                "password": "TestPassword123!",
                "role": ROLE_MANAGER,
                "firstname": "Manager",
                "lastname": "Test"
            },
            {
                "username": "test_loan_manager",
                "email": "loan@test.com",
                "password": "TestPassword123!",
                "role": ROLE_LOAN_MANAGER,
                "firstname": "Loan",
                "lastname": "Scout"
            },
            {
                "username": "test_scout",
                "email": "scout@test.com",
                "password": "TestPassword123!",
                "role": ROLE_SCOUT,
                "firstname": "Scout",
                "lastname": "Test"
            }
        ]

        created_users = []
        skipped_users = []

        for user_data in test_users:
            # Check if user already exists
            cursor.execute(
                f"SELECT ID, USERNAME, ROLE FROM {core_table('users')} WHERE USERNAME = %s",
                (user_data["username"],)
            )
            existing_user = cursor.fetchone()

            if existing_user:
                skipped_users.append({
                    "username": user_data["username"],
                    "reason": f"User already exists with role: {existing_user[2]}"
                })
                continue

            # Create user
            hashed_password = get_password_hash(user_data["password"])

            cursor.execute(
                f"""
                INSERT INTO {core_table('users')} (USERNAME, HASHED_PASSWORD, ROLE, EMAIL, FIRSTNAME, LASTNAME)
                VALUES (%s, %s, %s, %s, %s, %s)
                """,
                (
                    user_data["username"],
                    hashed_password,
                    user_data["role"],
                    user_data["email"],
                    user_data["firstname"],
                    user_data["lastname"]
                )
            )

            created_users.append({
                "username": user_data["username"],
                "role": user_data["role"],
                "password": user_data["password"]  # Return password for testing convenience
            })

        conn.commit()

        return {
            "message": f"Test user creation completed. Created: {len(created_users)}, Skipped: {len(skipped_users)}",
            "created_users": created_users,
            "skipped_users": skipped_users,
            "note": "All test users have password: TestPassword123!"
        }

    except Exception as e:
        if conn:
            conn.rollback()
        logging.exception(e)
        raise HTTPException(status_code=500, detail=f"Error creating test users: {e}")
    finally:
        if conn:
            conn.close()


@app.get("/database/metadata")
@offload_read
def get_database_metadata(current_user: User = Depends(require_internal_user)):
    """Get database metadata including counts and recent data info.

    Internal roles only, not admin only: the home page shows these counts to all staff.
    """
    # Same counts for every role. Counting wakes the warehouse, so reuse them for 30 minutes.
    cached_metadata = get_cache("database_metadata")
    if cached_metadata is not None:
        return cached_metadata

    conn = None
    try:
        conn = get_snowflake_connection()
        cursor = conn.cursor()

        metadata = {}

        # Get actual table metadata from INFORMATION_SCHEMA
        try:
            cursor.execute(
                """
                SELECT TABLE_NAME, CREATED, LAST_ALTERED
                FROM INFORMATION_SCHEMA.TABLES
                WHERE TABLE_SCHEMA = CURRENT_SCHEMA()
                AND TABLE_NAME IN ('PLAYERS', 'MATCHES')
                ORDER BY TABLE_NAME
            """
            )
            table_info = cursor.fetchall()

            for row in table_info:
                table_name, created, last_altered = row
                if table_name == "PLAYERS":
                    cursor.execute(f"SELECT COUNT(*) FROM {read_table('players')}")
                    player_count = cursor.fetchone()[0]
                    metadata["players_table"] = {
                        "count": player_count,
                        "created": str(created) if created else None,
                        "last_updated": str(last_altered) if last_altered else None,
                    }
                elif table_name == "MATCHES":
                    cursor.execute(f"SELECT COUNT(*) FROM {read_table('matches')}")
                    matches_count = cursor.fetchone()[0]
                    metadata["matches_table"] = {
                        "count": matches_count,
                        "created": str(created) if created else None,
                        "last_updated": str(last_altered) if last_altered else None,
                    }

        except Exception as e:
            metadata["error"] = str(e)
        else:
            set_cache("database_metadata", metadata, expiry_minutes=30)

        return metadata

    except Exception as e:
        logging.exception(e)
        raise HTTPException(
            status_code=500, detail=f"Error fetching database metadata: {e}"
        )
    finally:
        if conn:
            conn.close()


@app.get("/analytics/player-coverage")
@offload_read
def get_player_coverage_analytics(current_user: User = Depends(get_current_user)):
    """Get analytics on player coverage per game"""
    # Analytics access restricted to Admin, Senior Manager, and Manager
    if current_user.role not in [ROLE_ADMIN, ROLE_SENIOR_MANAGER, ROLE_MANAGER]:
        raise HTTPException(
            status_code=403, detail="Access denied. Admin, Senior Manager, or Manager role required."
        )

    # Generate cache key
    cache_key = "analytics_player_coverage"

    # Check cache first
    cached_data = get_cache(cache_key)
    if cached_data is not None:
        return cached_data

    conn = None
    try:
        conn = get_snowflake_connection()
        cursor = conn.cursor()

        # ALL REPORTS - Count unique games with scout reports
        cursor.execute(
            f"""
            SELECT COUNT(DISTINCT MATCH_ID)
            FROM {core_table('scout_reports')}
            WHERE MATCH_ID IS NOT NULL
            """
        )
        total_games_all = cursor.fetchone()[0] or 0

        # ALL REPORTS - Count unique players (both PLAYER_ID and CAFC_PLAYER_ID)
        cursor.execute(
            f"""
            SELECT COUNT(DISTINCT COALESCE(PLAYER_ID, CAFC_PLAYER_ID))
            FROM {core_table('scout_reports')}
            WHERE PLAYER_ID IS NOT NULL OR CAFC_PLAYER_ID IS NOT NULL
            """
        )
        total_players_all = cursor.fetchone()[0] or 0

        # ALL REPORTS - Count total report IDs
        cursor.execute(
            f"""
            SELECT COUNT(ID)
            FROM {core_table('scout_reports')}
            """
        )
        total_reports_all = cursor.fetchone()[0] or 0

        # LIVE REPORTS - Count unique games with live scout reports
        cursor.execute(
            f"""
            SELECT COUNT(DISTINCT MATCH_ID)
            FROM {core_table('scout_reports')}
            WHERE MATCH_ID IS NOT NULL
            AND UPPER(SCOUTING_TYPE) = 'LIVE'
            """
        )
        total_games_live = cursor.fetchone()[0] or 0

        # LIVE REPORTS - Count unique players
        cursor.execute(
            f"""
            SELECT COUNT(DISTINCT COALESCE(PLAYER_ID, CAFC_PLAYER_ID))
            FROM {core_table('scout_reports')}
            WHERE (PLAYER_ID IS NOT NULL OR CAFC_PLAYER_ID IS NOT NULL)
            AND UPPER(SCOUTING_TYPE) = 'LIVE'
            """
        )
        total_players_live = cursor.fetchone()[0] or 0

        # LIVE REPORTS - Count total report IDs
        cursor.execute(
            f"""
            SELECT COUNT(ID)
            FROM {core_table('scout_reports')}
            WHERE UPPER(SCOUTING_TYPE) = 'LIVE'
            """
        )
        total_reports_live = cursor.fetchone()[0] or 0

        # VIDEO REPORTS - Count unique games with video scout reports
        cursor.execute(
            f"""
            SELECT COUNT(DISTINCT MATCH_ID)
            FROM {core_table('scout_reports')}
            WHERE MATCH_ID IS NOT NULL
            AND UPPER(SCOUTING_TYPE) = 'VIDEO'
            """
        )
        total_games_video = cursor.fetchone()[0] or 0

        # VIDEO REPORTS - Count unique players
        cursor.execute(
            f"""
            SELECT COUNT(DISTINCT COALESCE(PLAYER_ID, CAFC_PLAYER_ID))
            FROM {core_table('scout_reports')}
            WHERE (PLAYER_ID IS NOT NULL OR CAFC_PLAYER_ID IS NOT NULL)
            AND UPPER(SCOUTING_TYPE) = 'VIDEO'
            """
        )
        total_players_video = cursor.fetchone()[0] or 0

        # VIDEO REPORTS - Count total report IDs
        cursor.execute(
            f"""
            SELECT COUNT(ID)
            FROM {core_table('scout_reports')}
            WHERE UPPER(SCOUTING_TYPE) = 'VIDEO'
            """
        )
        total_reports_video = cursor.fetchone()[0] or 0

        # Calculate stats
        all_games_stats = {
            "total_games": total_games_all,
            "total_players_covered": total_players_all,
            "total_reports": total_reports_all,
            "average_players_per_game": round(total_players_all / total_games_all, 2) if total_games_all > 0 else 0,
        }

        live_games_stats = {
            "total_games": total_games_live,
            "total_players_covered": total_players_live,
            "total_reports": total_reports_live,
            "average_players_per_game": round(total_players_live / total_games_live, 2) if total_games_live > 0 else 0,
        }

        video_games_stats = {
            "total_games": total_games_video,
            "total_players_covered": total_players_video,
            "total_reports": total_reports_video,
            "average_players_per_game": round(total_players_video / total_games_video, 2) if total_games_video > 0 else 0,
        }

        # Get per-game coverage data for table
        cursor.execute(
            f"""
            SELECT
                m.ID as match_id,
                m.HOMESQUADNAME,
                m.AWAYSQUADNAME,
                m.SCHEDULEDDATE,
                sr.SCOUTING_TYPE,
                COUNT(DISTINCT COALESCE(sr.PLAYER_ID, sr.CAFC_PLAYER_ID)) as players_covered,
                COUNT(sr.ID) as total_reports
            FROM {read_table('matches')} m
            INNER JOIN {core_table('scout_reports')} sr ON m.ID = sr.MATCH_ID
            WHERE m.ID IS NOT NULL
            AND (sr.PLAYER_ID IS NOT NULL OR sr.CAFC_PLAYER_ID IS NOT NULL)
            GROUP BY m.ID, m.HOMESQUADNAME, m.AWAYSQUADNAME, m.SCHEDULEDDATE, sr.SCOUTING_TYPE
            ORDER BY m.SCHEDULEDDATE DESC
        """
        )

        games_with_coverage = []
        for row in cursor.fetchall():
            match_id, home_team, away_team, scheduled_date, scouting_type, players_covered, total_reports = row
            games_with_coverage.append({
                "match_id": match_id,
                "home_team": home_team,
                "away_team": away_team,
                "scheduled_date": str(scheduled_date),
                "players_covered": players_covered,
                "total_reports": total_reports,
                "scouting_type": scouting_type or "Unknown",
            })

        # Get top covered games (LIVE scouting only)
        cursor.execute(
            f"""
            SELECT
                m.HOMESQUADNAME,
                m.AWAYSQUADNAME,
                m.SCHEDULEDDATE,
                COUNT(DISTINCT COALESCE(sr.PLAYER_ID, sr.CAFC_PLAYER_ID)) as players_covered,
                sr.SCOUTING_TYPE
            FROM {read_table('matches')} m
            INNER JOIN {core_table('scout_reports')} sr ON m.ID = sr.MATCH_ID
            WHERE m.ID IS NOT NULL
            AND (sr.PLAYER_ID IS NOT NULL OR sr.CAFC_PLAYER_ID IS NOT NULL)
            AND UPPER(sr.SCOUTING_TYPE) = 'LIVE'
            GROUP BY m.ID, m.HOMESQUADNAME, m.AWAYSQUADNAME, m.SCHEDULEDDATE, sr.SCOUTING_TYPE
            ORDER BY players_covered DESC
            LIMIT 10
        """
        )

        top_covered_games = []
        for row in cursor.fetchall():
            home_team, away_team, scheduled_date, players_covered, scouting_type = row
            top_covered_games.append(
                {
                    "match": f"{home_team} vs {away_team}",
                    "date": str(scheduled_date),
                    "players_covered": players_covered,
                    "scouting_type": scouting_type,
                }
            )

        result = {
            "all_games_stats": all_games_stats,
            "live_games_stats": live_games_stats,
            "video_games_stats": video_games_stats,
            "games_with_coverage": games_with_coverage,
            "top_covered_games": top_covered_games,
        }

        # Cache for 10 minutes (player coverage analytics don't change rapidly)
        set_cache(cache_key, result, expiry_minutes=10)

        return result

    except Exception as e:
        logging.exception(e)
        raise HTTPException(
            status_code=500, detail=f"Error retrieving player coverage analytics: {e}"
        )
    finally:
        if conn:
            conn.close()



@app.get("/users/me/analytics")
@offload_read
def get_my_analytics(
    current_user: User = Depends(get_current_user),
    months: Optional[int] = None,
    position: Optional[str] = None,
):
    """Get personal scouting analytics for the current internal user."""
    if current_user.role not in INTERNAL_ROLES:
        raise HTTPException(
            status_code=403, detail="Access denied. Internal users only."
        )

    cache_key = f"my_analytics_{current_user.id}_{months}_{position}"
    cached_data = get_cache(cache_key)
    if cached_data is not None:
        return cached_data

    conn = None
    try:
        conn = get_snowflake_connection()
        cursor = conn.cursor(snowflake.connector.DictCursor)

        where_clauses = ["sr.USER_ID = %s"]
        params: list[Any] = [current_user.id]

        if months:
            where_clauses.append("sr.CREATED_AT >= DATEADD(month, %s, CURRENT_DATE())")
            params.append(-months)

        if position:
            where_clauses.append("sr.POSITION = %s")
            params.append(position)

        where_sql = " AND ".join(where_clauses)

        cursor.execute(
            f"""
            SELECT
                COUNT_IF(sr.REPORT_TYPE = 'Player Assessment') AS TOTAL_PLAYER_ASSESSMENTS,
                COUNT_IF(sr.REPORT_TYPE IN ('Player Assessment', 'Flag')) AS TOTAL_ALL_REPORTS,
                COUNT_IF(sr.REPORT_TYPE = 'Flag') AS TOTAL_FLAG_REPORTS,
                AVG(CASE WHEN sr.REPORT_TYPE = 'Player Assessment' AND sr.PERFORMANCE_SCORE IS NOT NULL THEN sr.PERFORMANCE_SCORE END) AS AVG_PERFORMANCE_SCORE,
                COUNT(DISTINCT CASE
                    WHEN sr.REPORT_TYPE = 'Player Assessment' THEN COALESCE(sr.CAFC_PLAYER_ID, sr.PLAYER_ID)
                END) AS UNIQUE_PLAYERS_ASSESSED
            FROM {core_table('scout_reports')} sr
            WHERE {where_sql}
            """,
            params,
        )
        summary_row = cursor.fetchone() or {}

        cursor.execute(
            f"""
            SELECT
                TO_CHAR(DATE_TRUNC('MONTH', sr.CREATED_AT), 'YYYY-MM') AS MONTH,
                COALESCE(SUM(CASE WHEN sr.REPORT_TYPE = 'Player Assessment' THEN 1 ELSE 0 END), 0) AS ASSESSMENTS,
                COALESCE(SUM(CASE WHEN sr.REPORT_TYPE = 'Flag' THEN 1 ELSE 0 END), 0) AS FLAGS
            FROM {core_table('scout_reports')} sr
            WHERE {where_sql}
              AND sr.REPORT_TYPE IN ('Player Assessment', 'Flag')
            GROUP BY DATE_TRUNC('MONTH', sr.CREATED_AT)
            ORDER BY MONTH ASC
            """,
            params,
        )
        monthly_reports_timeline = []
        for row in cursor.fetchall():
            assessments = int(row["ASSESSMENTS"] or 0)
            flags = int(row["FLAGS"] or 0)
            monthly_reports_timeline.append(
                {
                    "month": row["MONTH"] or "",
                    "assessments": assessments,
                    "flags": flags,
                    "total": assessments + flags,
                }
            )

        cursor.execute(
            f"""
            SELECT
                sr.POSITION AS POSITION,
                SUM(CASE WHEN sr.REPORT_TYPE = 'Player Assessment' THEN 1 ELSE 0 END) AS ASSESSMENTS,
                SUM(CASE WHEN sr.REPORT_TYPE = 'Flag' THEN 1 ELSE 0 END) AS FLAGS,
                COUNT(*) AS TOTAL
            FROM {core_table('scout_reports')} sr
            WHERE {where_sql}
              AND sr.POSITION IS NOT NULL
              AND sr.POSITION != ''
              AND sr.REPORT_TYPE IN ('Player Assessment', 'Flag')
            GROUP BY sr.POSITION
            ORDER BY TOTAL DESC, sr.POSITION
            """,
            params,
        )
        reports_by_position = []
        for row in cursor.fetchall():
            reports_by_position.append(
                {
                    "position": row["POSITION"],
                    "assessments": int(row["ASSESSMENTS"] or 0),
                    "flags": int(row["FLAGS"] or 0),
                    "total": int(row["TOTAL"] or 0),
                }
            )

        cursor.execute(
            f"""
            SELECT
                COALESCE(p.PLAYERNAME, 'Unknown Player') AS PLAYER_NAME,
                COALESCE(sr.POSITION, 'Unknown') AS POSITION,
                AVG(sr.PERFORMANCE_SCORE) AS AVG_PERFORMANCE_SCORE,
                COUNT(sr.ID) AS REPORT_COUNT,
                COALESCE(p.CAFC_PLAYER_ID, p.PLAYERID) AS PLAYER_ID,
                COALESCE(p.DATA_SOURCE, 'external') AS DATA_SOURCE
            FROM {core_table('scout_reports')} sr
            LEFT JOIN {read_table('players')} p ON (
                (sr.PLAYER_ID = p.PLAYERID AND p.DATA_SOURCE = 'external') OR
                (sr.CAFC_PLAYER_ID = p.CAFC_PLAYER_ID AND p.DATA_SOURCE = 'internal')
            )
            WHERE {where_sql}
              AND sr.REPORT_TYPE = 'Player Assessment'
              AND sr.PERFORMANCE_SCORE IS NOT NULL
            GROUP BY p.PLAYERNAME, sr.POSITION, p.CAFC_PLAYER_ID, p.PLAYERID, p.DATA_SOURCE
            ORDER BY AVG_PERFORMANCE_SCORE DESC, REPORT_COUNT DESC
            LIMIT 10
            """,
            params,
        )
        top_players_by_performance = []
        for row in cursor.fetchall():
            top_players_by_performance.append(
                {
                    "player_name": row["PLAYER_NAME"] or "Unknown Player",
                    "position": row["POSITION"] or "Unknown",
                    "avg_performance_score": round(
                        float(row["AVG_PERFORMANCE_SCORE"] or 0), 2
                    ),
                    "report_count": int(row["REPORT_COUNT"] or 0),
                    "player_id": int(row["PLAYER_ID"] or 0),
                    "data_source": row["DATA_SOURCE"] or "external",
                }
            )

        cursor.execute(
            f"""
            SELECT
                COALESCE(p.PLAYERNAME, 'Unknown Player') AS PLAYER_NAME,
                COALESCE(sr.POSITION, 'Unknown') AS POSITION,
                AVG(sr.ATTRIBUTE_SCORE) AS AVG_ATTRIBUTE_SCORE,
                COUNT(sr.ID) AS REPORT_COUNT,
                COALESCE(p.CAFC_PLAYER_ID, p.PLAYERID) AS PLAYER_ID,
                COALESCE(p.DATA_SOURCE, 'external') AS DATA_SOURCE
            FROM {core_table('scout_reports')} sr
            LEFT JOIN {read_table('players')} p ON (
                (sr.PLAYER_ID = p.PLAYERID AND p.DATA_SOURCE = 'external') OR
                (sr.CAFC_PLAYER_ID = p.CAFC_PLAYER_ID AND p.DATA_SOURCE = 'internal')
            )
            WHERE {where_sql}
              AND sr.REPORT_TYPE = 'Player Assessment'
              AND sr.ATTRIBUTE_SCORE IS NOT NULL
              AND sr.ATTRIBUTE_SCORE > 0
            GROUP BY p.PLAYERNAME, sr.POSITION, p.CAFC_PLAYER_ID, p.PLAYERID, p.DATA_SOURCE
            ORDER BY AVG_ATTRIBUTE_SCORE DESC, REPORT_COUNT DESC
            LIMIT 10
            """,
            params,
        )
        top_players_by_attributes = []
        for row in cursor.fetchall():
            top_players_by_attributes.append(
                {
                    "player_name": row["PLAYER_NAME"] or "Unknown Player",
                    "position": row["POSITION"] or "Unknown",
                    "avg_attribute_score": round(
                        float(row["AVG_ATTRIBUTE_SCORE"] or 0), 2
                    ),
                    "report_count": int(row["REPORT_COUNT"] or 0),
                    "player_id": int(row["PLAYER_ID"] or 0),
                    "data_source": row["DATA_SOURCE"] or "external",
                }
            )

        cursor.execute(
            f"""
            SELECT COUNT(*) AS TOTAL_COUNT
            FROM (
                SELECT
                    COALESCE(p.CAFC_PLAYER_ID, p.PLAYERID) AS PLAYER_KEY,
                    sr.POSITION
                FROM {core_table('scout_reports')} sr
                LEFT JOIN {read_table('players')} p ON (
                    (sr.PLAYER_ID = p.PLAYERID AND p.DATA_SOURCE = 'external') OR
                    (sr.CAFC_PLAYER_ID = p.CAFC_PLAYER_ID AND p.DATA_SOURCE = 'internal')
                )
                WHERE {where_sql}
                  AND sr.REPORT_TYPE = 'Flag'
                  AND sr.FLAG_CATEGORY = 'Positive'
                GROUP BY COALESCE(p.CAFC_PLAYER_ID, p.PLAYERID), sr.POSITION
            ) flagged_players
            """,
            params,
        )
        total_positive_flagged_count = int(
            (cursor.fetchone() or {}).get("TOTAL_COUNT") or 0
        )

        cursor.execute(
            f"""
            SELECT
                COALESCE(p.PLAYERNAME, 'Unknown Player') AS PLAYER_NAME,
                COALESCE(sr.POSITION, 'Unknown') AS POSITION,
                COUNT(sr.ID) AS FLAG_COUNT,
                MAX(sr.CREATED_AT) AS MOST_RECENT_FLAG,
                COALESCE(p.CAFC_PLAYER_ID, p.PLAYERID) AS PLAYER_ID,
                COALESCE(p.DATA_SOURCE, 'external') AS DATA_SOURCE
            FROM {core_table('scout_reports')} sr
            LEFT JOIN {read_table('players')} p ON (
                (sr.PLAYER_ID = p.PLAYERID AND p.DATA_SOURCE = 'external') OR
                (sr.CAFC_PLAYER_ID = p.CAFC_PLAYER_ID AND p.DATA_SOURCE = 'internal')
            )
            WHERE {where_sql}
              AND sr.REPORT_TYPE = 'Flag'
              AND sr.FLAG_CATEGORY = 'Positive'
            GROUP BY p.PLAYERNAME, sr.POSITION, p.CAFC_PLAYER_ID, p.PLAYERID, p.DATA_SOURCE
            ORDER BY FLAG_COUNT DESC, MOST_RECENT_FLAG DESC
            LIMIT 25
            """,
            params,
        )
        positive_flagged_players = []
        for row in cursor.fetchall():
            positive_flagged_players.append(
                {
                    "player_name": row["PLAYER_NAME"] or "Unknown Player",
                    "position": row["POSITION"] or "Unknown",
                    "flag_count": int(row["FLAG_COUNT"] or 0),
                    "most_recent_flag": row["MOST_RECENT_FLAG"].isoformat()
                    if row["MOST_RECENT_FLAG"]
                    else None,
                    "player_id": int(row["PLAYER_ID"] or 0),
                    "data_source": row["DATA_SOURCE"] or "external",
                    "report_count": int(row["FLAG_COUNT"] or 0),
                }
            )

        reports_limit = 20
        reports_offset = 0
        cursor.execute(
            f"""
            SELECT COUNT(*) AS TOTAL_REPORTS
            FROM {core_table('scout_reports')} sr
            WHERE {where_sql}
            """,
            params,
        )
        my_reports_total = int((cursor.fetchone() or {}).get("TOTAL_REPORTS") or 0)

        cursor.execute(
            f"""
            SELECT
                sr.ID AS REPORT_ID,
                sr.CREATED_AT AS CREATED_AT,
                COALESCE(p.PLAYERNAME, 'Unknown Player') AS PLAYER_NAME,
                COALESCE(p.CAFC_PLAYER_ID, p.PLAYERID) AS PLAYER_ID,
                COALESCE(p.DATA_SOURCE, 'external') AS DATA_SOURCE,
                CASE
                    WHEN p.DATA_SOURCE = 'internal' AND p.CAFC_PLAYER_ID IS NOT NULL THEN CONCAT('internal_', p.CAFC_PLAYER_ID)
                    WHEN p.DATA_SOURCE = 'external' AND p.PLAYERID IS NOT NULL THEN CONCAT('external_', p.PLAYERID)
                    ELSE NULL
                END AS UNIVERSAL_ID,
                DATEDIFF(YEAR, p.BIRTHDATE, CURRENT_DATE()) AS AGE,
                DATE(m.SCHEDULEDDATE) AS FIXTURE_DATE,
                CONCAT(m.HOMESQUADNAME, ' vs ', m.AWAYSQUADNAME) AS FIXTURE_DETAILS,
                COALESCE(TRIM(CONCAT(u.FIRSTNAME, ' ', u.LASTNAME)), u.USERNAME, 'Unknown Scout') AS SCOUT_NAME,
                COALESCE(sr.REPORT_TYPE, 'Player Assessment') AS REPORT_TYPE,
                COALESCE(sr.POSITION, 'Unknown') AS POSITION,
                sr.PERFORMANCE_SCORE AS PERFORMANCE_SCORE,
                sr.ATTRIBUTE_SCORE AS ATTRIBUTE_SCORE,
                sr.FLAG_CATEGORY AS FLAG_CATEGORY,
                sr.SCOUTING_TYPE AS SCOUTING_TYPE,
                COALESCE(sr.IS_POTENTIAL, FALSE) AS IS_POTENTIAL,
                COALESCE(sr.IS_ARCHIVED, FALSE) AS IS_ARCHIVED,
                CASE WHEN srv.VIEWED_AT IS NOT NULL THEN TRUE ELSE FALSE END AS HAS_BEEN_VIEWED,
                LEFT(sr.SUMMARY, 180) AS SUMMARY
            FROM {core_table('scout_reports')} sr
            LEFT JOIN {read_table('players')} p ON (
                (sr.PLAYER_ID = p.PLAYERID AND p.DATA_SOURCE = 'external') OR
                (sr.CAFC_PLAYER_ID = p.CAFC_PLAYER_ID AND p.DATA_SOURCE = 'internal')
            )
            LEFT JOIN {read_table('matches')} m ON (
                (sr.MATCH_ID = m.ID AND m.DATA_SOURCE = 'external') OR
                (sr.MATCH_ID = m.CAFC_MATCH_ID AND m.DATA_SOURCE = 'internal')
            )
            LEFT JOIN {core_table('users')} u ON sr.USER_ID = u.ID
            LEFT JOIN {core_table('scout_report_views')} srv ON sr.ID = srv.SCOUT_REPORT_ID AND srv.USER_ID = %s
            WHERE {where_sql}
            ORDER BY sr.CREATED_AT DESC, sr.ID DESC
            LIMIT %s OFFSET %s
            """,
            [current_user.id, *params, reports_limit, reports_offset],
        )
        my_reports = []
        for row in cursor.fetchall():
            my_reports.append(
                {
                    "report_id": int(row["REPORT_ID"]),
                    "created_at": row["CREATED_AT"].isoformat()
                    if row["CREATED_AT"]
                    else None,
                    "player_name": row["PLAYER_NAME"] or "Unknown Player",
                    "player_id": int(row["PLAYER_ID"] or 0),
                    "data_source": row["DATA_SOURCE"] or "external",
                    "universal_id": row["UNIVERSAL_ID"] or None,
                    "age": int(row["AGE"]) if row["AGE"] is not None else None,
                    "fixture_date": row["FIXTURE_DATE"].isoformat()
                    if row["FIXTURE_DATE"]
                    else None,
                    "fixture_details": row["FIXTURE_DETAILS"] or None,
                    "scout_name": row["SCOUT_NAME"] or "Unknown Scout",
                    "report_type": row["REPORT_TYPE"] or "Player Assessment",
                    "position": row["POSITION"] or "Unknown",
                    "performance_score": float(row["PERFORMANCE_SCORE"])
                    if row["PERFORMANCE_SCORE"] is not None
                    else None,
                    "attribute_score": float(row["ATTRIBUTE_SCORE"])
                    if row["ATTRIBUTE_SCORE"] is not None
                    else None,
                    "flag_category": row["FLAG_CATEGORY"],
                    "scouting_type": row["SCOUTING_TYPE"],
                    "is_potential": bool(row["IS_POTENTIAL"]),
                    "is_archived": bool(row["IS_ARCHIVED"]),
                    "has_been_viewed": bool(row["HAS_BEEN_VIEWED"]),
                    "summary": row["SUMMARY"] or None,
                }
            )

        result = {
            "summary": {
                "total_player_assessments": int(
                    summary_row.get("TOTAL_PLAYER_ASSESSMENTS") or 0
                ),
                "total_all_reports": int(summary_row.get("TOTAL_ALL_REPORTS") or 0),
                "total_flag_reports": int(summary_row.get("TOTAL_FLAG_REPORTS") or 0),
                "avg_performance_score": round(
                    float(summary_row.get("AVG_PERFORMANCE_SCORE") or 0), 2
                ),
                "unique_players_assessed": int(
                    summary_row.get("UNIQUE_PLAYERS_ASSESSED") or 0
                ),
            },
            "monthly_reports_timeline": monthly_reports_timeline,
            "reports_by_position": reports_by_position,
            "top_players_by_performance": top_players_by_performance,
            "top_players_by_attributes": top_players_by_attributes,
            "positive_flagged_players": positive_flagged_players,
            "total_positive_flagged_count": total_positive_flagged_count,
            "position_options": [
                item["position"] for item in reports_by_position if item.get("position")
            ],
            "my_reports": my_reports,
            "my_reports_total": my_reports_total,
            "my_reports_limit": reports_limit,
            "my_reports_offset": reports_offset,
        }

        set_cache(cache_key, result, expiry_minutes=10)
        return result
    except Exception as e:
        logging.exception(e)
        raise HTTPException(
            status_code=500, detail=f"Error retrieving personal analytics: {e}"
        )
    finally:
        if conn:
            conn.close()


@app.get("/users/me/reports")
@offload_read
def get_my_reports(
    current_user: User = Depends(get_current_user),
    months: Optional[int] = None,
    position: Optional[str] = None,
    limit: int = 20,
    offset: int = 0,
    sort_by: str = "created_at",
    sort_direction: str = "desc",
):
    """Get paginated personal reports for the current internal user."""
    if current_user.role not in INTERNAL_ROLES:
        raise HTTPException(
            status_code=403, detail="Access denied. Internal users only."
        )

    limit = max(1, min(limit, 100))
    offset = max(0, offset)
    sort_direction = "asc" if str(sort_direction).lower() == "asc" else "desc"

    sort_columns = {
        "created_at": "sr.CREATED_AT",
        "player_name": "PLAYER_NAME",
        "report_type": "REPORT_TYPE",
        "position": "POSITION",
        "performance_score": "PERFORMANCE_SCORE",
        "attribute_score": "ATTRIBUTE_SCORE",
        "flag_category": "FLAG_CATEGORY",
        "scouting_type": "SCOUTING_TYPE",
    }
    resolved_sort_by = sort_by if sort_by in sort_columns else "created_at"

    cache_key = (
        f"my_reports_{current_user.id}_{months}_{position}_{limit}_{offset}_"
        f"{resolved_sort_by}_{sort_direction}"
    )
    cached_data = get_cache(cache_key)
    if cached_data is not None:
        return cached_data

    conn = None
    try:
        conn = get_snowflake_connection()
        cursor = conn.cursor(snowflake.connector.DictCursor)

        where_clauses = ["sr.USER_ID = %s"]
        params: list[Any] = [current_user.id]

        if months:
            where_clauses.append("sr.CREATED_AT >= DATEADD(month, %s, CURRENT_DATE())")
            params.append(-months)

        if position:
            where_clauses.append("sr.POSITION = %s")
            params.append(position)

        where_sql = " AND ".join(where_clauses)

        cursor.execute(
            f"""
            SELECT COUNT(*) AS TOTAL_REPORTS
            FROM {core_table('scout_reports')} sr
            WHERE {where_sql}
            """,
            params,
        )
        total = int((cursor.fetchone() or {}).get("TOTAL_REPORTS") or 0)

        cursor.execute(
            f"""
            SELECT
                sr.ID AS REPORT_ID,
                sr.CREATED_AT AS CREATED_AT,
                COALESCE(p.PLAYERNAME, 'Unknown Player') AS PLAYER_NAME,
                COALESCE(p.CAFC_PLAYER_ID, p.PLAYERID) AS PLAYER_ID,
                COALESCE(p.DATA_SOURCE, 'external') AS DATA_SOURCE,
                CASE
                    WHEN p.DATA_SOURCE = 'internal' AND p.CAFC_PLAYER_ID IS NOT NULL THEN CONCAT('internal_', p.CAFC_PLAYER_ID)
                    WHEN p.DATA_SOURCE = 'external' AND p.PLAYERID IS NOT NULL THEN CONCAT('external_', p.PLAYERID)
                    ELSE NULL
                END AS UNIVERSAL_ID,
                DATEDIFF(YEAR, p.BIRTHDATE, CURRENT_DATE()) AS AGE,
                DATE(m.SCHEDULEDDATE) AS FIXTURE_DATE,
                CONCAT(m.HOMESQUADNAME, ' vs ', m.AWAYSQUADNAME) AS FIXTURE_DETAILS,
                COALESCE(TRIM(CONCAT(u.FIRSTNAME, ' ', u.LASTNAME)), u.USERNAME, 'Unknown Scout') AS SCOUT_NAME,
                COALESCE(sr.REPORT_TYPE, 'Player Assessment') AS REPORT_TYPE,
                COALESCE(sr.POSITION, 'Unknown') AS POSITION,
                sr.PERFORMANCE_SCORE AS PERFORMANCE_SCORE,
                sr.ATTRIBUTE_SCORE AS ATTRIBUTE_SCORE,
                sr.FLAG_CATEGORY AS FLAG_CATEGORY,
                sr.SCOUTING_TYPE AS SCOUTING_TYPE,
                COALESCE(sr.IS_POTENTIAL, FALSE) AS IS_POTENTIAL,
                COALESCE(sr.IS_ARCHIVED, FALSE) AS IS_ARCHIVED,
                CASE WHEN srv.VIEWED_AT IS NOT NULL THEN TRUE ELSE FALSE END AS HAS_BEEN_VIEWED,
                LEFT(sr.SUMMARY, 180) AS SUMMARY
            FROM {core_table('scout_reports')} sr
            LEFT JOIN {read_table('players')} p ON (
                (sr.PLAYER_ID = p.PLAYERID AND p.DATA_SOURCE = 'external') OR
                (sr.CAFC_PLAYER_ID = p.CAFC_PLAYER_ID AND p.DATA_SOURCE = 'internal')
            )
            LEFT JOIN {read_table('matches')} m ON (
                (sr.MATCH_ID = m.ID AND m.DATA_SOURCE = 'external') OR
                (sr.MATCH_ID = m.CAFC_MATCH_ID AND m.DATA_SOURCE = 'internal')
            )
            LEFT JOIN {core_table('users')} u ON sr.USER_ID = u.ID
            LEFT JOIN {core_table('scout_report_views')} srv ON sr.ID = srv.SCOUT_REPORT_ID AND srv.USER_ID = %s
            WHERE {where_sql}
            ORDER BY {sort_columns[resolved_sort_by]} {sort_direction.upper()}, sr.ID DESC
            LIMIT %s OFFSET %s
            """,
            [current_user.id, *params, limit, offset],
        )

        reports = []
        for row in cursor.fetchall():
            reports.append(
                {
                    "report_id": int(row["REPORT_ID"]),
                    "created_at": row["CREATED_AT"].isoformat()
                    if row["CREATED_AT"]
                    else None,
                    "player_name": row["PLAYER_NAME"] or "Unknown Player",
                    "player_id": int(row["PLAYER_ID"] or 0),
                    "data_source": row["DATA_SOURCE"] or "external",
                    "universal_id": row["UNIVERSAL_ID"] or None,
                    "age": int(row["AGE"]) if row["AGE"] is not None else None,
                    "fixture_date": row["FIXTURE_DATE"].isoformat()
                    if row["FIXTURE_DATE"]
                    else None,
                    "fixture_details": row["FIXTURE_DETAILS"] or None,
                    "scout_name": row["SCOUT_NAME"] or "Unknown Scout",
                    "report_type": row["REPORT_TYPE"] or "Player Assessment",
                    "position": row["POSITION"] or "Unknown",
                    "performance_score": float(row["PERFORMANCE_SCORE"])
                    if row["PERFORMANCE_SCORE"] is not None
                    else None,
                    "attribute_score": float(row["ATTRIBUTE_SCORE"])
                    if row["ATTRIBUTE_SCORE"] is not None
                    else None,
                    "flag_category": row["FLAG_CATEGORY"],
                    "scouting_type": row["SCOUTING_TYPE"],
                    "is_potential": bool(row["IS_POTENTIAL"]),
                    "is_archived": bool(row["IS_ARCHIVED"]),
                    "has_been_viewed": bool(row["HAS_BEEN_VIEWED"]),
                    "summary": row["SUMMARY"] or None,
                }
            )

        result = {
            "reports": reports,
            "total": total,
            "limit": limit,
            "offset": offset,
            "sort_by": resolved_sort_by,
            "sort_direction": sort_direction,
        }
        set_cache(cache_key, result, expiry_minutes=5)
        return result
    except Exception as e:
        logging.exception(e)
        raise HTTPException(
            status_code=500, detail=f"Error retrieving personal reports: {e}"
        )
    finally:
        if conn:
            conn.close()


@app.get("/analytics/recruitment")
def get_recruitment_analytics(
    current_user: User = Depends(get_current_user),
    start_date: Optional[str] = None, end_date: Optional[str] = None,
    stages: Optional[str] = None, competitions: Optional[str] = None,
    countries: Optional[str] = None, positions: Optional[str] = None,
    clubs: Optional[str] = None, scouts: Optional[str] = None,
    mode: Optional[str] = None,
):
    from services.recruitment_analytics import aggregate, load_dataset, STAGES
    if current_user.role not in [ROLE_ADMIN, ROLE_SENIOR_MANAGER, ROLE_MANAGER]:
        raise HTTPException(status_code=403, detail="Analytics access required.")
    try:
        end = date.fromisoformat(end_date) if end_date else date.today()
        start = date.fromisoformat(start_date) if start_date else end - timedelta(days=89)
    except ValueError:
        raise HTTPException(status_code=400, detail="Dates must use YYYY-MM-DD.")
    if start > end or end > date.today():
        raise HTTPException(status_code=400, detail="Choose a valid date range ending today or earlier.")
    def values(value):
        return [v.strip() for v in (value or '').split('|') if v.strip()]
    selected_stages = values(stages)
    if any(s not in STAGES + ['Archived', 'Unlisted', 'Unknown'] for s in selected_stages):
        raise HTTPException(status_code=400, detail="Invalid recruitment stage.")
    if mode not in (None, '', 'live', 'video'):
        raise HTTPException(status_code=400, detail="Method must be live or video.")
    filters = dict(stages=selected_stages, competitions=values(competitions),
                   countries=values(countries), positions=values(positions),
                   clubs=values(clubs), scouts=values(scouts), mode=mode)
    # A short shared source cache avoids repeating the warehouse joins on every
    # filter change. Never cache an error as a valid zero-valued dashboard.
    source_key = 'recruitment_analytics_source_v2'
    source = get_cache(source_key)
    conn = None
    try:
        if source is None:
            conn = get_snowflake_connection()
            cursor = conn.cursor(snowflake.connector.DictCursor)
            source = load_dataset(cursor, read_table, core_table, squad_current_competition_sql)
            set_cache(source_key, source, expiry_minutes=2)
        return aggregate(*source, start.isoformat(), end.isoformat(), filters)
    except Exception:
        logging.exception('Recruitment analytics failed')
        raise HTTPException(status_code=500, detail="Recruitment analytics could not be loaded. Please retry.")
    finally:
        if conn:
            conn.close()


@app.get("/analytics/players")
@offload_read
def get_player_analytics(
    current_user: User = Depends(get_current_user),
    months: Optional[int] = None,
    position: Optional[str] = None,
    positions: Optional[str] = None,
    min_performance_score: Optional[int] = None
):
    """Get player-focused analytics data"""
    # Analytics access restricted to Admin, Senior Manager, and Manager
    if current_user.role not in [ROLE_ADMIN, ROLE_SENIOR_MANAGER, ROLE_MANAGER]:
        raise HTTPException(
            status_code=403, detail="Access denied. Admin, Senior Manager, or Manager role required."
        )

    # Generate cache key based on parameters
    cache_key = f"analytics_players_{months}_{position}_{positions}_{min_performance_score}"

    # Check cache first
    cached_data = get_cache(cache_key)
    if cached_data is not None:
        return cached_data

    conn = None
    try:
        conn = get_snowflake_connection()
        cursor = conn.cursor(snowflake.connector.DictCursor)

        def lower_dict(d):
            return {k.lower(): v for k, v in d.items()} if d else {}

        # Build filter clauses and parameters (using parameterized queries to prevent SQL injection)
        where_clauses = []
        params = []

        if months:
            where_clauses.append("sr.CREATED_AT >= DATEADD(month, %s, CURRENT_DATE())")
            params.append(-months)

        # Multi-position filter (comma-separated). Falls back to the legacy
        # single `position` param. Position params are appended AFTER months so
        # the `[params[0]] if months else []` slices below stay correct.
        position_list = [p.strip() for p in positions.split(",")] if positions else []
        position_list = [p for p in position_list if p]
        if position_list:
            placeholders = ", ".join(["%s"] * len(position_list))
            where_clauses.append(f"sr.POSITION IN ({placeholders})")
            params.extend(position_list)
        elif position:
            where_clauses.append("sr.POSITION = %s")
            params.append(position)

        # Build WHERE clause string
        additional_filters = ""
        if where_clauses:
            additional_filters = "AND " + " AND ".join(where_clauses)

        # Build performance score filter separately (used in some queries but not all)
        score_filter = ""
        score_params = []
        if min_performance_score:
            score_filter = "AND sr.PERFORMANCE_SCORE >= %s"
            score_params = [min_performance_score]

        # 1. Total Player Assessments Count
        cursor.execute(f"""
            SELECT COUNT(*) as total_assessments
            FROM {core_table('scout_reports')} sr
            WHERE REPORT_TYPE = 'Player Assessment'
            {additional_filters}
        """, params)
        total_player_assessments = (cursor.fetchone() or {}).get('TOTAL_ASSESSMENTS', 0)

        # 2. Average Performance Score
        cursor.execute(f"""
            SELECT AVG(PERFORMANCE_SCORE) as avg_perf
            FROM {core_table('scout_reports')} sr
            WHERE PERFORMANCE_SCORE IS NOT NULL
            AND REPORT_TYPE = 'Player Assessment'
            {additional_filters}
        """, params)
        avg_perf_result = (cursor.fetchone() or {}).get('AVG_PERF')
        avg_performance_score = round(float(avg_perf_result), 2) if avg_perf_result else 0

        # 3. Unique Players Assessed
        cursor.execute(f"""
            SELECT COUNT(DISTINCT COALESCE(CAFC_PLAYER_ID, PLAYER_ID)) as unique_players
            FROM {core_table('scout_reports')} sr
            WHERE (CAFC_PLAYER_ID IS NOT NULL OR PLAYER_ID IS NOT NULL)
            AND REPORT_TYPE = 'Player Assessment'
            {additional_filters}
        """, params)
        unique_players_assessed = (cursor.fetchone() or {}).get('UNIQUE_PLAYERS', 0)

        # 4. Performance Score Distribution
        cursor.execute(f"""
            SELECT PERFORMANCE_SCORE, COUNT(*) as count
            FROM {core_table('scout_reports')} sr
            WHERE PERFORMANCE_SCORE IS NOT NULL
            AND REPORT_TYPE = 'Player Assessment'
            {additional_filters}
            GROUP BY PERFORMANCE_SCORE
            ORDER BY PERFORMANCE_SCORE
        """, params)
        performance_distribution = {int(row['PERFORMANCE_SCORE']): row['COUNT'] for row in cursor.fetchall()}

        # 5. Average Attribute Score by Position
        # Note: This query only uses months filter to show ALL positions (not filtered by selected position)
        cursor.execute(f"""
            SELECT sr.POSITION, AVG(sr.ATTRIBUTE_SCORE) as avg_attr_score
            FROM {core_table('scout_reports')} sr
            WHERE sr.POSITION IS NOT NULL
            AND sr.ATTRIBUTE_SCORE IS NOT NULL
            AND sr.ATTRIBUTE_SCORE > 0
            AND sr.REPORT_TYPE = 'Player Assessment'
            {('AND ' + where_clauses[0]) if months else ''}
            GROUP BY sr.POSITION
            ORDER BY avg_attr_score DESC
        """, [params[0]] if months else [])
        avg_attributes_by_position = {row['POSITION']: round(float(row['AVG_ATTR_SCORE']), 2) for row in cursor.fetchall()}

        # 6. Top Players (generic) - with null safety
        top_players_params = params + score_params
        cursor.execute(f"""
            SELECT
                COALESCE(p.PLAYERNAME, 'Unknown Player') as playername,
                COALESCE(AVG(sr.PERFORMANCE_SCORE), 0) as avg_performance_score,
                COALESCE(AVG(sr.ATTRIBUTE_SCORE), 0) as avg_attribute_score,
                COUNT(sr.ID) as report_count,
                COALESCE(sr.POSITION, 'Unknown') as position
            FROM {core_table('scout_reports')} sr
            LEFT JOIN {read_table('players')} p ON (
                (sr.PLAYER_ID = p.PLAYERID AND p.DATA_SOURCE = 'external') OR
                (sr.CAFC_PLAYER_ID = p.CAFC_PLAYER_ID AND p.DATA_SOURCE = 'internal')
            )
            WHERE sr.REPORT_TYPE = 'Player Assessment'
            AND sr.PERFORMANCE_SCORE IS NOT NULL
            {additional_filters}
            {score_filter}
            GROUP BY p.PLAYERNAME, sr.POSITION
            ORDER BY avg_performance_score DESC, report_count DESC
            LIMIT 20
        """, top_players_params)
        top_players = []
        for row in cursor.fetchall():
            top_players.append({
                "player_name": row['PLAYERNAME'] or "Unknown Player",
                "avg_performance_score": round(float(row['AVG_PERFORMANCE_SCORE'] or 0), 2),
                "avg_attribute_score": round(float(row['AVG_ATTRIBUTE_SCORE'] or 0), 2),
                "report_count": row['REPORT_COUNT'] or 0,
                "position": row['POSITION'] or "Unknown"
            })


        # 7. Position Distribution
        cursor.execute(f"""
            SELECT POSITION, COUNT(DISTINCT COALESCE(CAFC_PLAYER_ID, PLAYER_ID)) as player_count
            FROM {core_table('scout_reports')} sr
            WHERE POSITION IS NOT NULL
            AND REPORT_TYPE = 'Player Assessment'
            {('AND ' + where_clauses[0]) if months else ''}
            GROUP BY POSITION
            ORDER BY player_count DESC
        """, [params[0]] if months else [])
        position_distribution = {row['POSITION']: row['PLAYER_COUNT'] for row in cursor.fetchall()}

        # 8. Flag Category Distribution
        cursor.execute(f"""
            SELECT FLAG_CATEGORY, COUNT(*) as count
            FROM {core_table('scout_reports')} sr
            WHERE FLAG_CATEGORY IS NOT NULL
            AND REPORT_TYPE = 'Flag'
            {('AND ' + where_clauses[0]) if months else ''}
            GROUP BY FLAG_CATEGORY
        """, [params[0]] if months else [])
        flag_distribution = {row['FLAG_CATEGORY']: row['COUNT'] for row in cursor.fetchall()}

        # 9. Total All Reports
        cursor.execute(f"""
            SELECT COUNT(*) as total_reports
            FROM {core_table('scout_reports')} sr
            WHERE (REPORT_TYPE = 'Player Assessment' OR REPORT_TYPE = 'Flag')
            {additional_filters}
        """, params)
        total_all_reports = (cursor.fetchone() or {}).get('TOTAL_REPORTS', 0)

        # 10. Total Flag Reports
        cursor.execute(f"""
            SELECT COUNT(*) as total_flags
            FROM {core_table('scout_reports')} sr
            WHERE REPORT_TYPE = 'Flag'
            {additional_filters}
        """, params)
        total_flag_reports = (cursor.fetchone() or {}).get('TOTAL_FLAGS', 0)

        # 11. Monthly Reports Timeline
        cursor.execute(f"""
            SELECT
                TO_CHAR(DATE_TRUNC('MONTH', sr.CREATED_AT), 'YYYY-MM') as month,
                COALESCE(SUM(CASE WHEN sr.REPORT_TYPE = 'Player Assessment' THEN 1 ELSE 0 END), 0) as assessments,
                COALESCE(SUM(CASE WHEN sr.REPORT_TYPE = 'Flag' THEN 1 ELSE 0 END), 0) as flags
            FROM {core_table('scout_reports')} sr
            WHERE (sr.REPORT_TYPE = 'Player Assessment' OR sr.REPORT_TYPE = 'Flag')
            {additional_filters}
            GROUP BY DATE_TRUNC('MONTH', sr.CREATED_AT)
            ORDER BY month ASC
        """, params)

        monthly_reports_timeline = []
        for row in cursor.fetchall():
            assessments = row['ASSESSMENTS'] or 0
            flags = row['FLAGS'] or 0
            monthly_reports_timeline.append({
                "month": row['MONTH'] or '',
                "assessments": assessments,
                "flags": flags,
                "total": assessments + flags
            })

        # 12. Reports by Position (count of reports per position)
        # Note: This query only uses months filter to show distribution across ALL positions
        cursor.execute(f"""
            SELECT
                sr.POSITION,
                SUM(CASE WHEN sr.REPORT_TYPE = 'Player Assessment' THEN 1 ELSE 0 END) as assessments,
                SUM(CASE WHEN sr.REPORT_TYPE = 'Flag' THEN 1 ELSE 0 END) as flags,
                COUNT(*) as total
            FROM {core_table('scout_reports')} sr
            WHERE sr.POSITION IS NOT NULL
            AND (sr.REPORT_TYPE = 'Player Assessment' OR sr.REPORT_TYPE = 'Flag')
            {('AND ' + where_clauses[0]) if months else ''}
            GROUP BY sr.POSITION
            ORDER BY total DESC
        """, [params[0]] if months else [])
        reports_by_position = []
        for row in cursor.fetchall():
            reports_by_position.append({
                "position": row['POSITION'],
                "assessments": row['ASSESSMENTS'],
                "flags": row['FLAGS'],
                "total": row['TOTAL']
            })

        # 13. Top 10 Players by Performance Score (with optional position filter)
        top_players_by_performance = []
        cursor.execute(f"""
            SELECT
                COALESCE(p.PLAYERNAME, 'Unknown Player') as player_name,
                COALESCE(sr.POSITION, 'Unknown') as position,
                COALESCE(AVG(sr.PERFORMANCE_SCORE), 0) as avg_performance_score,
                COUNT(sr.ID) as report_count,
                COALESCE(p.CAFC_PLAYER_ID, p.PLAYERID) as player_id,
                COALESCE(p.DATA_SOURCE, 'external') as data_source
            FROM {core_table('scout_reports')} sr
            LEFT JOIN {read_table('players')} p ON (
                (sr.PLAYER_ID = p.PLAYERID AND p.DATA_SOURCE = 'external') OR
                (sr.CAFC_PLAYER_ID = p.CAFC_PLAYER_ID AND p.DATA_SOURCE = 'internal')
            )
            WHERE sr.REPORT_TYPE = 'Player Assessment'
            AND sr.PERFORMANCE_SCORE IS NOT NULL
            {additional_filters}
            GROUP BY p.PLAYERNAME, sr.POSITION, p.CAFC_PLAYER_ID, p.PLAYERID, p.DATA_SOURCE
            ORDER BY avg_performance_score DESC, report_count DESC
            LIMIT 10
        """, params)
        for row in cursor.fetchall():
            top_players_by_performance.append({
                "player_name": row['PLAYER_NAME'] or "Unknown Player",
                "position": row['POSITION'] or "Unknown",
                "avg_performance_score": round(float(row['AVG_PERFORMANCE_SCORE'] or 0), 2),
                "report_count": row['REPORT_COUNT'] or 0,
                "player_id": row['PLAYER_ID'] or 0,
                "data_source": row['DATA_SOURCE'] or 'external'
            })


        # 14. Top 10 Players by Attribute Score (with optional position filter)
        top_players_by_attributes = []
        cursor.execute(f"""
            SELECT
                COALESCE(p.PLAYERNAME, 'Unknown Player') as player_name,
                COALESCE(sr.POSITION, 'Unknown') as position,
                COALESCE(AVG(sr.ATTRIBUTE_SCORE), 0) as avg_attribute_score,
                COUNT(sr.ID) as report_count,
                COALESCE(p.CAFC_PLAYER_ID, p.PLAYERID) as player_id,
                COALESCE(p.DATA_SOURCE, 'external') as data_source
            FROM {core_table('scout_reports')} sr
            LEFT JOIN {read_table('players')} p ON (
                (sr.PLAYER_ID = p.PLAYERID AND p.DATA_SOURCE = 'external') OR
                (sr.CAFC_PLAYER_ID = p.CAFC_PLAYER_ID AND p.DATA_SOURCE = 'internal')
            )
            WHERE sr.REPORT_TYPE = 'Player Assessment'
            AND sr.ATTRIBUTE_SCORE IS NOT NULL
            AND sr.ATTRIBUTE_SCORE > 0
            {additional_filters}
            GROUP BY p.PLAYERNAME, sr.POSITION, p.CAFC_PLAYER_ID, p.PLAYERID, p.DATA_SOURCE
            ORDER BY avg_attribute_score DESC, report_count DESC
            LIMIT 10
        """, params)
        for row in cursor.fetchall():
            top_players_by_attributes.append({
                "player_name": row['PLAYER_NAME'] or "Unknown Player",
                "position": row['POSITION'] or "Unknown",
                "avg_attribute_score": round(float(row['AVG_ATTRIBUTE_SCORE'] or 0), 2),
                "report_count": row['REPORT_COUNT'] or 0,
                "player_id": row['PLAYER_ID'] or 0,
                "data_source": row['DATA_SOURCE'] or 'external'
            })

        # 15. Positive Flagged Players - Get total count first
        cursor.execute(f"""
            SELECT COUNT(*) as total_count
            FROM (
                SELECT p.PLAYERNAME
                FROM {core_table('scout_reports')} sr
                LEFT JOIN {read_table('players')} p ON (
                    (sr.PLAYER_ID = p.PLAYERID AND p.DATA_SOURCE = 'external') OR
                    (sr.CAFC_PLAYER_ID = p.CAFC_PLAYER_ID AND p.DATA_SOURCE = 'internal')
                )
                WHERE sr.REPORT_TYPE = 'Flag'
                AND sr.FLAG_CATEGORY = 'Positive'
                {additional_filters}
                GROUP BY p.PLAYERNAME, sr.POSITION, p.CAFC_PLAYER_ID, p.PLAYERID, p.DATA_SOURCE
            ) AS unique_players
        """, params)
        total_positive_flagged_count = cursor.fetchone()['TOTAL_COUNT'] or 0

        # Now get the limited results
        cursor.execute(f"""
            SELECT
                COALESCE(p.PLAYERNAME, 'Unknown Player') as player_name,
                COALESCE(sr.POSITION, 'Unknown') as position,
                COUNT(sr.ID) as flag_count,
                MAX(sr.CREATED_AT) as most_recent_flag,
                COALESCE(p.CAFC_PLAYER_ID, p.PLAYERID) as player_id,
                COALESCE(p.DATA_SOURCE, 'external') as data_source
            FROM {core_table('scout_reports')} sr
            LEFT JOIN {read_table('players')} p ON (
                (sr.PLAYER_ID = p.PLAYERID AND p.DATA_SOURCE = 'external') OR
                (sr.CAFC_PLAYER_ID = p.CAFC_PLAYER_ID AND p.DATA_SOURCE = 'internal')
            )
            WHERE sr.REPORT_TYPE = 'Flag'
            AND sr.FLAG_CATEGORY = 'Positive'
            {additional_filters}
            GROUP BY p.PLAYERNAME, sr.POSITION, p.CAFC_PLAYER_ID, p.PLAYERID, p.DATA_SOURCE
            ORDER BY flag_count DESC, most_recent_flag DESC
            LIMIT 25
        """, params)

        positive_flagged_players = []
        for row in cursor.fetchall():
            positive_flagged_players.append({
                "player_name": row['PLAYER_NAME'] or "Unknown Player",
                "position": row['POSITION'] or "Unknown",
                "flag_count": row['FLAG_COUNT'] or 0,
                "most_recent_flag": row['MOST_RECENT_FLAG'].isoformat() if row['MOST_RECENT_FLAG'] else None,
                "player_id": row['PLAYER_ID'] or 0,
                "data_source": row['DATA_SOURCE'] or 'external'
            })

        # 16-18. New summary metrics (Live/Video report counts + Data players).
        # Wrapped defensively so a failure in any of these cannot take down the
        # whole player analytics page; the cards simply fall back to 0.
        total_live_reports = 0
        total_video_reports = 0
        total_data_players = 0
        try:
            # 16. Total Live Reports (respects months + position filters)
            cursor.execute(f"""
                SELECT COUNT(*) as total_live
                FROM {core_table('scout_reports')} sr
                WHERE (sr.REPORT_TYPE = 'Player Assessment' OR sr.REPORT_TYPE = 'Flag')
                AND UPPER(sr.SCOUTING_TYPE) = 'LIVE'
                {additional_filters}
            """, params)
            total_live_reports = (cursor.fetchone() or {}).get('TOTAL_LIVE', 0)

            # 17. Total Video Reports (respects months + position filters)
            cursor.execute(f"""
                SELECT COUNT(*) as total_video
                FROM {core_table('scout_reports')} sr
                WHERE (sr.REPORT_TYPE = 'Player Assessment' OR sr.REPORT_TYPE = 'Flag')
                AND UPPER(sr.SCOUTING_TYPE) = 'VIDEO'
                {additional_filters}
            """, params)
            total_video_reports = (cursor.fetchone() or {}).get('TOTAL_VIDEO', 0)

            # 18. Total Data Players: distinct players flagged via "Flagged by Data"
            #     (PLAYER_STAGE_HISTORY). Months filter applies to CHANGED_AT.
            #     When a position filter is applied, a player only counts if the LIST
            #     they were flagged in matches one of the selected positions (each
            #     dropdown position maps to a list name via POSITION_TO_LIST_NAME).
            data_players_clauses = ["psh.REASON = 'Flagged by Data'"]
            # First-team shortlist only (emerging-talent U21/U18 lists reuse the
            # same position LIST_NAMEs, so scope by category to avoid double counts).
            data_players_clauses.append("pl.LIST_CATEGORY = 'first_team'")
            data_players_params: list = []
            if months:
                data_players_clauses.append("psh.CHANGED_AT >= DATEADD(month, %s, CURRENT_DATE())")
                data_players_params.append(-months)
            if position_list:
                target_lists = list_names_for_positions(position_list)
                if target_lists:
                    dp_ph = ", ".join(["%s"] * len(target_lists))
                    data_players_clauses.append(f"TRIM(pl.LIST_NAME) IN ({dp_ph})")
                    data_players_params.extend(target_lists)
                else:
                    # Selected positions don't map to any list → no matches.
                    data_players_clauses.append("1 = 0")
            data_players_where = " AND ".join(data_players_clauses)
            cursor.execute(f"""
                SELECT COUNT(DISTINCT COALESCE(pli.CAFC_PLAYER_ID, pli.PLAYER_ID)) as data_players
                FROM {core_table('player_stage_history')} psh
                JOIN {core_table('player_list_items')} pli ON psh.LIST_ITEM_ID = pli.ID
                LEFT JOIN {core_table('player_lists')} pl ON pli.LIST_ID = pl.ID
                WHERE {data_players_where}
            """, data_players_params)
            total_data_players = (cursor.fetchone() or {}).get('DATA_PLAYERS', 0)
        except Exception as metrics_error:
            logging.exception(metrics_error)

        result = {
            "total_player_assessments": total_player_assessments,
            "avg_performance_score": avg_performance_score,
            "unique_players_assessed": unique_players_assessed,
            "performance_distribution": performance_distribution,
            "avg_attributes_by_position": avg_attributes_by_position,
            "top_players": top_players,
            "position_distribution": position_distribution,
            "flag_distribution": flag_distribution,
            "total_all_reports": total_all_reports,
            "total_flag_reports": total_flag_reports,
            "total_live_reports": total_live_reports,
            "total_video_reports": total_video_reports,
            "total_data_players": total_data_players,
            "monthly_reports_timeline": monthly_reports_timeline,
            "reports_by_position": reports_by_position,
            "top_players_by_performance": top_players_by_performance,
            "top_players_by_attributes": top_players_by_attributes,
            "positive_flagged_players": positive_flagged_players,
            "total_positive_flagged_count": total_positive_flagged_count,
        }

        # Cache for 10 minutes (player analytics data changes slowly)
        set_cache(cache_key, result, expiry_minutes=10)

        return result

    except Exception as e:
        import traceback
        error_details = traceback.format_exc()
        print(f"ERROR in /analytics/players: {e}")
        print(error_details)
        logging.exception(e)
        raise HTTPException(
            status_code=500, detail=f"Error retrieving player analytics: {e}"
        )
    finally:
        if conn:
            conn.close()


@app.get("/analytics/matches-teams")
@offload_read
def get_match_team_analytics(
    current_user: User = Depends(get_current_user),
    months: Optional[int] = None,
    refresh: bool = False
):
    """Get match and team-focused analytics data"""
    # Analytics access restricted to Admin, Senior Manager, and Manager
    if current_user.role not in [ROLE_ADMIN, ROLE_SENIOR_MANAGER, ROLE_MANAGER]:
        raise HTTPException(
            status_code=403, detail="Access denied. Admin, Senior Manager, or Manager role required."
        )

    # Generate cache key based on parameters
    cache_key = f"analytics_matches_teams_v2_{months}"

    # Check cache first
    cached_data = get_cache(cache_key)
    if cached_data is not None and not refresh:
        return cached_data

    conn = None
    try:
        conn = get_snowflake_connection()
        cursor = conn.cursor(snowflake.connector.DictCursor)

        def lower_dict(d):
            return {k.lower(): v for k, v in d.items()} if d else {}

        # Build date filter
        date_filter = ""
        if months:
            date_filter = f"AND sr.CREATED_AT >= DATEADD(month, -{months}, CURRENT_DATE())"

        # Equi-join on a derived key: the OR form (external ID / internal
        # CAFC_MATCH_ID) can't hash-join and times out against CAFC_DB.
        matches_join = f"""INNER JOIN (
                SELECT mm.*, IFF(mm.DATA_SOURCE = 'external', mm.ID,
                                 IFF(mm.DATA_SOURCE = 'internal', mm.CAFC_MATCH_ID, NULL)) AS JOIN_MATCH_ID
                FROM {read_table('matches')} mm
            ) m ON sr.MATCH_ID = m.JOIN_MATCH_ID"""

        # Warehouse names include new iterations; the static mapping is a fallback.
        cursor.execute(f"""
            SELECT ITERATIONID, MAX(COMPETITIONNAME) AS COMPETITION_NAME
            FROM {read_table('players_base')}
            WHERE ITERATIONID IS NOT NULL AND COMPETITIONNAME IS NOT NULL
            GROUP BY ITERATIONID
        """)
        competition_names = {int(r['ITERATIONID']): r['COMPETITION_NAME'] for r in cursor.fetchall()}
        cursor.execute(f"""
            SELECT MAX(sr.CREATED_AT) AS LATEST_REPORT_AT
            FROM {core_table('scout_reports')} sr
            WHERE sr.MATCH_ID IS NOT NULL {date_filter}
        """)
        latest_report_at = (cursor.fetchone() or {}).get('LATEST_REPORT_AT')

        # 1. Team Coverage Stats - count reports by player's actual team
        cursor.execute(f"""
            SELECT
                COALESCE(p.SQUADNAME, 'Unknown Team') as team_name,
                COUNT(sr.ID) as total_reports,
                COALESCE(SUM(CASE WHEN UPPER(sr.SCOUTING_TYPE) = 'LIVE' THEN 1 ELSE 0 END), 0) as live_reports,
                COALESCE(SUM(CASE WHEN UPPER(sr.SCOUTING_TYPE) = 'VIDEO' THEN 1 ELSE 0 END), 0) as video_reports
            FROM {core_table('scout_reports')} sr
            LEFT JOIN {read_table('players')} p ON (
                (sr.PLAYER_ID = p.PLAYERID AND p.DATA_SOURCE = 'external') OR
                (sr.CAFC_PLAYER_ID = p.CAFC_PLAYER_ID AND p.DATA_SOURCE = 'internal')
            )
            WHERE p.SQUADNAME IS NOT NULL {date_filter}
            GROUP BY p.SQUADNAME
            ORDER BY total_reports DESC
        """)

        team_coverage = []
        for row in cursor.fetchall():
            team_coverage.append({
                "team_name": row['TEAM_NAME'] or "Unknown Team",
                "total_reports": row['TOTAL_REPORTS'] or 0,
                "live_reports": row['LIVE_REPORTS'] or 0,
                "video_reports": row['VIDEO_REPORTS'] or 0
            })

        # 2. Formation Usage
        cursor.execute(f"""
            SELECT
                COALESCE(FORMATION, 'Unknown') as formation,
                COUNT(*) as count
            FROM {core_table('scout_reports')} sr
            WHERE FORMATION IS NOT NULL AND FORMATION != ''
            {date_filter}
            GROUP BY FORMATION
            ORDER BY count DESC
        """)

        formation_stats = []
        for row in cursor.fetchall():
            formation_stats.append({
                "formation": row['FORMATION'] or "Unknown",
                "count": row['COUNT'] or 0
            })

        # 3. Match Timeline (monthly)
        cursor.execute(f"""
            SELECT
                TO_CHAR(DATE_TRUNC('MONTH', sr.CREATED_AT), 'YYYY-MM') as month,
                COALESCE(SUM(CASE WHEN UPPER(sr.SCOUTING_TYPE) = 'LIVE' THEN 1 ELSE 0 END), 0) as live_count,
                COALESCE(SUM(CASE WHEN UPPER(sr.SCOUTING_TYPE) = 'VIDEO' THEN 1 ELSE 0 END), 0) as video_count
            FROM {core_table('scout_reports')} sr
            WHERE sr.MATCH_ID IS NOT NULL
            {date_filter}
            GROUP BY DATE_TRUNC('MONTH', sr.CREATED_AT)
            ORDER BY month ASC
        """)

        timeline_data = cursor.fetchall()
        labels = [row['MONTH'] or '' for row in timeline_data]
        live_data = [row['LIVE_COUNT'] or 0 for row in timeline_data]
        video_data = [row['VIDEO_COUNT'] or 0 for row in timeline_data]

        monthly_reports_timeline = {
            "labels": labels,
            "datasets": [
                {
                    "label": "Live",
                    "data": live_data,
                    "backgroundColor": "rgba(40, 167, 69, 0.6)",
                },
                {
                    "label": "Video",
                    "data": video_data,
                    "backgroundColor": "rgba(23, 162, 184, 0.6)",
                },
            ],
        }

        # 4. Total match-related reports
        cursor.execute(f"""
            SELECT COUNT(*) as total_reports
            FROM {core_table('scout_reports')} sr
            WHERE sr.MATCH_ID IS NOT NULL
            {date_filter}
        """)
        total_reports = (cursor.fetchone() or {}).get('TOTAL_REPORTS', 0)

        # 5. Number of unique competitions/tournaments
        cursor.execute(f"""
            SELECT COUNT(DISTINCT m.ITERATIONID) as unique_competitions
            FROM {core_table('scout_reports')} sr
            {matches_join}
            WHERE m.ITERATIONID IS NOT NULL
            {date_filter}
        """)
        total_unique_competitions = (cursor.fetchone() or {}).get('UNIQUE_COMPETITIONS', 0)

        # 6. Number of unique fixtures watched
        cursor.execute(f"""
            SELECT COUNT(DISTINCT sr.MATCH_ID) as unique_fixtures
            FROM {core_table('scout_reports')} sr
            WHERE sr.MATCH_ID IS NOT NULL
            {date_filter}
        """)
        total_unique_fixtures = (cursor.fetchone() or {}).get('UNIQUE_FIXTURES', 0)

        # 7. Live vs Video breakdown
        cursor.execute(f"""
            SELECT
                SUM(CASE WHEN UPPER(sr.SCOUTING_TYPE) = 'LIVE' THEN 1 ELSE 0 END) as live,
                SUM(CASE WHEN UPPER(sr.SCOUTING_TYPE) = 'VIDEO' THEN 1 ELSE 0 END) as video
            FROM {core_table('scout_reports')} sr
            WHERE sr.MATCH_ID IS NOT NULL
            {date_filter}
        """)
        row = cursor.fetchone()
        live_reports = 0
        video_reports = 0
        if row:
            live_reports = row.get('LIVE') or 0
            video_reports = row.get('VIDEO') or 0

        # 8. Competition/Iteration Coverage
        cursor.execute(f"""
            SELECT
                TO_VARCHAR(m.ITERATIONID) as competition_name,
                COUNT(sr.ID) as report_count,
                COALESCE(SUM(CASE WHEN UPPER(sr.SCOUTING_TYPE) = 'LIVE' THEN 1 ELSE 0 END), 0) as live_reports,
                COALESCE(SUM(CASE WHEN UPPER(sr.SCOUTING_TYPE) = 'VIDEO' THEN 1 ELSE 0 END), 0) as video_reports
            FROM {core_table('scout_reports')} sr
            {matches_join}
            WHERE m.ITERATIONID IS NOT NULL {date_filter}
            GROUP BY m.ITERATIONID
            ORDER BY report_count DESC
        """)

        competition_coverage = []
        for row in cursor.fetchall():
            iteration_id_str = row['COMPETITION_NAME']
            # Try to convert to int and lookup in mapping
            try:
                iteration_id = int(iteration_id_str)
                competition_name = competition_names.get(iteration_id) or ITERATION_MAPPING.get(iteration_id, f"ID {iteration_id}")
            except (ValueError, TypeError):
                competition_name = iteration_id_str or "Unknown Competition"

            competition_coverage.append({
                "competition_name": competition_name,
                "report_count": row['REPORT_COUNT'] or 0,
                "live_reports": row['LIVE_REPORTS'] or 0,
                "video_reports": row['VIDEO_REPORTS'] or 0
            })

        # 9. Team Coverage - detailed per-team, per-scout breakdown with live/video split
        # Include named teams in both external and manually added fixtures.
        # Combine home and away appearances for each team
        cursor.execute(f"""
            WITH match_reports AS (
                SELECT
                    sr.ID as report_id,
                    CONCAT(m.DATA_SOURCE, ':', TO_VARCHAR(IFF(m.DATA_SOURCE = 'external', m.ID, m.CAFC_MATCH_ID))) as match_id,
                    m.HOMESQUADNAME,
                    m.HOMESQUADID,
                    m.AWAYSQUADNAME,
                    m.AWAYSQUADID,
                    m.DATA_SOURCE,
                    sr.SCOUTING_TYPE,
                    COALESCE(TRIM(CONCAT(u.FIRSTNAME, ' ', u.LASTNAME)), u.USERNAME, 'Unknown Scout') as scout_name
                FROM {core_table('scout_reports')} sr
                {matches_join}
                LEFT JOIN {core_table('users')} u ON sr.USER_ID = u.ID
                WHERE 1 = 1
                  {date_filter}
            ),
            team_scout_data AS (
                -- Home team appearances
                SELECT
                    HOMESQUADNAME as team_name,
                    match_id,
                    report_id,
                    SCOUTING_TYPE,
                    scout_name
                FROM match_reports
                WHERE HOMESQUADNAME IS NOT NULL


                UNION ALL

                -- Away team appearances
                SELECT
                    AWAYSQUADNAME as team_name,
                    match_id,
                    report_id,
                    SCOUTING_TYPE,
                    scout_name
                FROM match_reports
                WHERE AWAYSQUADNAME IS NOT NULL

            ),
            team_totals AS (
                SELECT team_name, COUNT(DISTINCT match_id) AS unique_fixtures
                FROM team_scout_data GROUP BY team_name
            )
            SELECT
                ts.team_name,
                ts.scout_name,
                MAX(tt.unique_fixtures) AS unique_fixtures,
                COUNT(DISTINCT match_id) as times_seen,
                COUNT(DISTINCT report_id) as report_count,
                COUNT(DISTINCT CASE WHEN UPPER(SCOUTING_TYPE) = 'LIVE' THEN match_id END) as live_matches,
                COUNT(DISTINCT CASE WHEN UPPER(SCOUTING_TYPE) = 'VIDEO' THEN match_id END) as video_matches
            FROM team_scout_data ts
            JOIN team_totals tt ON tt.team_name = ts.team_name
            GROUP BY ts.team_name, ts.scout_name
            ORDER BY ts.team_name, times_seen DESC
        """)

        # Build nested structure: team -> scout breakdown with live/video split
        team_scout_breakdown = {}
        for row in cursor.fetchall():
            team_name = row['TEAM_NAME'] or "Unknown Team"
            scout_name = row['SCOUT_NAME'] or "Unknown Scout"

            if team_name not in team_scout_breakdown:
                team_scout_breakdown[team_name] = {
                    "team_name": team_name,
                    "unique_fixtures": int(row['UNIQUE_FIXTURES'] or 0),
                    "total_times_covered": 0,
                    "total_reports": 0,
                    "scout_breakdown": {}
                }

            team_scout_breakdown[team_name]["scout_breakdown"][scout_name] = {
                "times_seen": row['TIMES_SEEN'] or 0,
                "report_count": row['REPORT_COUNT'] or 0,
                "live_matches": row['LIVE_MATCHES'] or 0,
                "video_matches": row['VIDEO_MATCHES'] or 0
            }
            team_scout_breakdown[team_name]["total_times_covered"] += row['TIMES_SEEN'] or 0
            team_scout_breakdown[team_name]["total_reports"] += row['REPORT_COUNT'] or 0

        team_report_coverage = list(team_scout_breakdown.values())
        # Sort by total times covered descending
        team_report_coverage.sort(key=lambda x: x["total_times_covered"], reverse=True)

        result = {
            "generated_at": datetime.utcnow().isoformat() + 'Z',
            "latest_report_at": latest_report_at.isoformat() if latest_report_at else None,
            "team_coverage": team_coverage,
            "formation_stats": formation_stats,
            "match_timeline": monthly_reports_timeline,
            "total_reports": total_reports,
            "unique_competitions": total_unique_competitions,
            "unique_fixtures": total_unique_fixtures,
            "live_reports": live_reports,
            "video_reports": video_reports,
            "competition_coverage": competition_coverage,
            "team_report_coverage": team_report_coverage
        }

        # Cache for 10 minutes (match analytics data changes slowly)
        set_cache(cache_key, result, expiry_minutes=10)

        return result

    except Exception as e:
        import traceback
        error_details = traceback.format_exc()
        print(f"ERROR in /analytics/matches-teams: {e}")
        print(error_details)
        logging.exception(e)
        raise HTTPException(
            status_code=500, detail=f"Error retrieving match/team analytics: {e}"
        )
    finally:
        if conn:
            conn.close()


@app.get("/analytics/scouts")
@offload_read
def get_scout_analytics(
    current_user: User = Depends(get_current_user),
    months: Optional[int] = None,
    position: Optional[str] = None
):
    """Get scout-focused analytics data"""
    # Analytics access restricted to Admin, Senior Manager, and Manager
    if current_user.role not in [ROLE_ADMIN, ROLE_SENIOR_MANAGER, ROLE_MANAGER]:
        raise HTTPException(
            status_code=403, detail="Access denied. Admin, Senior Manager, or Manager role required."
        )

    # Generate cache key based on parameters
    cache_key = f"analytics_scouts_{months}_{position}"

    # Check cache first
    cached_data = get_cache(cache_key)
    if cached_data is not None:
        return cached_data

    conn = None
    try:
        conn = get_snowflake_connection()
        cursor = conn.cursor(snowflake.connector.DictCursor)

        def lower_dict(d):
            return {k.lower(): v for k, v in d.items()} if d else {}

        # Build date filter
        date_filter = ""
        if months:
            date_filter = f"AND sr.CREATED_AT >= DATEADD(month, -{months}, CURRENT_DATE())"

        # Build position filter
        position_filter = ""
        if position:
            position_filter = f"AND sr.POSITION = '{position}'"

        # 1. Scout Stats (Enhanced with new metrics)
        cursor.execute(f"""
            SELECT
                COALESCE(TRIM(CONCAT(u.FIRSTNAME, ' ', u.LASTNAME)), u.USERNAME, 'Unknown Scout') as scout_name,
                u.ID as scout_id,
                COUNT(sr.ID) as total_reports,
                COALESCE(AVG(sr.PERFORMANCE_SCORE), 0) as avg_performance_given,
                COALESCE(AVG(sr.ATTRIBUTE_SCORE), 0) as avg_attribute_given,
                COALESCE(SUM(CASE WHEN sr.REPORT_TYPE = 'Player Assessment' THEN 1 ELSE 0 END), 0) as player_assessments,
                COALESCE(SUM(CASE WHEN sr.REPORT_TYPE = 'Flag' THEN 1 ELSE 0 END), 0) as flags,
                COALESCE(SUM(CASE WHEN sr.REPORT_TYPE = 'Clips' THEN 1 ELSE 0 END), 0) as clips,
                COALESCE(SUM(CASE WHEN UPPER(sr.SCOUTING_TYPE) = 'LIVE' THEN 1 ELSE 0 END), 0) as live_reports,
                COALESCE(SUM(CASE WHEN UPPER(sr.SCOUTING_TYPE) = 'VIDEO' THEN 1 ELSE 0 END), 0) as video_reports,
                COUNT(DISTINCT COALESCE(sr.CAFC_PLAYER_ID, sr.PLAYER_ID)) as unique_players_reported_on,
                COUNT(DISTINCT sr.MATCH_ID) as games_fixtures_covered
            FROM {core_table('scout_reports')} sr
            LEFT JOIN {core_table('users')} u ON sr.USER_ID = u.ID
            WHERE sr.USER_ID IS NOT NULL
            {date_filter}
            {position_filter}
            GROUP BY u.FIRSTNAME, u.LASTNAME, u.USERNAME, u.ID
            ORDER BY total_reports DESC
        """)
        scout_stats_raw = cursor.fetchall()

        scout_stats = []
        for row in scout_stats_raw:
            total_reports = row['TOTAL_REPORTS'] or 0
            unique_players = row['UNIQUE_PLAYERS_REPORTED_ON'] or 0
            avg_players_per_report = round(unique_players / total_reports, 2) if total_reports > 0 else 0

            scout_stats.append({
                "scout_name": row['SCOUT_NAME'] or 'Unknown Scout',
                "scout_id": row['SCOUT_ID'] or 0,
                "total_reports": total_reports,
                "avg_performance_given": round(float(row['AVG_PERFORMANCE_GIVEN'] or 0), 2),
                "avg_attribute_given": round(float(row['AVG_ATTRIBUTE_GIVEN'] or 0), 2),
                "player_assessments": row['PLAYER_ASSESSMENTS'] or 0,
                "flags": row['FLAGS'] or 0,
                "clips": row['CLIPS'] or 0,
                "live_reports": row['LIVE_REPORTS'] or 0,
                "video_reports": row['VIDEO_REPORTS'] or 0,
                "unique_players_reported_on": unique_players,
                "games_fixtures_covered": row['GAMES_FIXTURES_COVERED'] or 0,
                "avg_players_per_report": avg_players_per_report
            })


        # 2. Scout Activity Timeline (monthly)
        cursor.execute(f"""
            SELECT
                TO_CHAR(DATE_TRUNC('MONTH', sr.CREATED_AT), 'YYYY-MM') as month,
                COALESCE(TRIM(CONCAT(u.FIRSTNAME, ' ', u.LASTNAME)), u.USERNAME, 'Unknown Scout') as scout_name,
                COUNT(sr.ID) as report_count
            FROM {core_table('scout_reports')} sr
            LEFT JOIN {core_table('users')} u ON sr.USER_ID = u.ID
            WHERE sr.USER_ID IS NOT NULL
            {date_filter}
            {position_filter}
            GROUP BY DATE_TRUNC('MONTH', sr.CREATED_AT), u.FIRSTNAME, u.LASTNAME, u.USERNAME
            ORDER BY month ASC, scout_name
        """)

        timeline_raw = cursor.fetchall()

        # Process timeline data for chart
        timeline_pivot = {}
        for row in timeline_raw:
            month = row['MONTH'] or ''
            scout = row['SCOUT_NAME'] or 'Unknown Scout'
            count = row['REPORT_COUNT'] or 0
            if month not in timeline_pivot:
                timeline_pivot[month] = {}
            timeline_pivot[month][scout] = count

        labels = sorted(timeline_pivot.keys())
        scouts = sorted(list(set(row['SCOUT_NAME'] or 'Unknown Scout' for row in timeline_raw)))

        # Define a color palette
        colors = ['#3498db', '#e74c3c', '#2ecc71', '#9b59b6', '#f1c40f', '#1abc9c', '#34495e', '#d35400', '#c0392b', '#8e44ad']

        datasets = []
        for i, scout in enumerate(scouts):
            dataset = {
                "label": scout,
                "data": [timeline_pivot.get(label, {}).get(scout, 0) for label in labels],
                "backgroundColor": colors[i % len(colors)],
            }
            datasets.append(dataset)

        monthly_reports_timeline = {
            "labels": labels,
            "datasets": datasets
        }

        result = {
            "scout_stats": scout_stats,
            "monthly_reports_timeline": monthly_reports_timeline,
        }

        # Cache for 10 minutes (scout analytics data changes slowly)
        set_cache(cache_key, result, expiry_minutes=10)

        return result

    except Exception as e:
        logging.exception(e)
        raise HTTPException(
            status_code=500, detail=f"Error retrieving scout analytics: {e}"
        )
    finally:
        if conn:
            conn.close()


@app.get("/analytics/stage-movements")
@offload_read
def get_stage_movement_analytics(
    current_user: User = Depends(get_current_user),
    start_date: Optional[str] = None,
    end_date: Optional[str] = None,
    as_of_date: Optional[str] = None,
    lists: Optional[str] = None,
):
    """Get shortlist stage movement analytics for a selected date window.

    - Move metrics (transitions) are counted over the start_date..end_date window.
      Returns from archive count distinct players across all active stages.
    - Stage occupancy (stage_counts) is a point-in-time snapshot of how many
      players sit in each stage as of `as_of_date`.
    - Cumulative presence (stage_ever_counts) counts how many players spent any
      time in each stage over the start_date..end_date window, including players
      who have since moved on or been archived.
    - `lists` is an optional comma-separated list of internal list names (e.g.
      "RB/RWB,CB") that filters all views to players currently on those lists.
    """
    if current_user.role not in [ROLE_ADMIN, ROLE_SENIOR_MANAGER, ROLE_MANAGER]:
        raise HTTPException(
            status_code=403,
            detail="Access denied. Admin, Senior Manager, or Manager role required.",
        )

    try:
        window_start = date.fromisoformat(start_date) if start_date else date(date.today().year, 4, 30)
        window_end = date.fromisoformat(end_date) if end_date else date.today()
        as_of = date.fromisoformat(as_of_date) if as_of_date else date.today()
    except ValueError:
        raise HTTPException(status_code=400, detail="Dates must use YYYY-MM-DD format.")

    if window_end < window_start:
        raise HTTPException(status_code=400, detail="End date must be on or after start date.")

    # Parse and validate the optional multi-list filter
    list_names = [x.strip() for x in lists.split(",")] if lists else []
    list_names = [x for x in list_names if x]

    invalid_lists = [x for x in list_names if x not in STAGE_LIST_NAMES]
    if invalid_lists:
        raise HTTPException(
            status_code=400,
            detail=f"Invalid list name(s): {', '.join(invalid_lists)}. Must be one of: {', '.join(STAGE_LIST_NAMES)}",
        )

    lists_key = ",".join(list_names) if list_names else "all"
    cache_key = (
        f"analytics_stage_movements_{window_start.isoformat()}_{window_end.isoformat()}"
        f"_{as_of.isoformat()}_{lists_key}"
    )
    cached_data = get_cache(cache_key)
    if cached_data is not None:
        return cached_data

    # Build the optional list-name predicate against the LIST a player sits in
    # (player_lists.LIST_NAME). All three queries below join player_list_items +
    # player_lists unconditionally so they can (a) resolve a stable per-player
    # identity and (b) fall back to the list item's CREATED_AT for the stage
    # date when a history row's CHANGED_AT was never recorded.
    position_clause = ""
    position_params: list = []
    if list_names:
        placeholders = ", ".join(["%s"] * len(list_names))
        position_clause = f" AND TRIM(pl.LIST_NAME) IN ({placeholders})"
        position_params = list_names

    # Shared SQL fragments used by all three queries below.
    #   list_join       - always attach the list item + list so we can read
    #                     CREATED_AT and resolve position/identity.
    #   EFFECTIVE_START - date a stage appearance by its recorded change time,
    #                     falling back to when the player was added to the list.
    #                     Legacy bulk-import rows have a NULL CHANGED_AT; without
    #                     this fallback any date filter silently drops them (this
    #                     was undercounting "ever at stage", e.g. Stage 2).
    #   PLAYER_KEY      - one identity per real player so re-imported list entries
    #                     (fresh LIST_ITEM_IDs for the same player) aren't counted
    #                     more than once.
    list_join = (
        f" LEFT JOIN {core_table('player_list_items')} pli ON psh.LIST_ITEM_ID = pli.ID"
        f" LEFT JOIN {core_table('player_lists')} pl ON pli.LIST_ID = pl.ID"
    )
    EFFECTIVE_START = "COALESCE(psh.CHANGED_AT, pli.CREATED_AT)"
    PLAYER_KEY = (
        "COALESCE(CAST(psh.PLAYER_ID AS VARCHAR),"
        " 'C' || CAST(pli.CAFC_PLAYER_ID AS VARCHAR),"
        " 'I' || CAST(psh.LIST_ITEM_ID AS VARCHAR))"
    )
    # Same identity expressed from the live player_list_items row (used for the
    # authoritative "as of today" occupancy snapshot).
    LIVE_PLAYER_KEY = (
        "COALESCE(CAST(pli.PLAYER_ID AS VARCHAR),"
        " 'C' || CAST(pli.CAFC_PLAYER_ID AS VARCHAR),"
        " 'I' || CAST(pli.ID AS VARCHAR))"
    )
    # This analytics view covers the first-team shortlist only. Scope every query
    # to first_team so the emerging-talent (U21/U18) lists — which reuse the same
    # position LIST_NAMEs — never leak into these counts.
    FIRST_TEAM_ONLY = f" AND pl.LIST_CATEGORY = '{FIRST_TEAM_CATEGORY}'"

    conn = None
    try:
        conn = get_snowflake_connection()
        cursor = conn.cursor(snowflake.connector.DictCursor)
        ensure_player_lists_category_column(cursor)

        # 1. Stage MOVE metrics over the selected window. Dated by EFFECTIVE_START
        #    so legacy import rows (NULL CHANGED_AT) still count toward entries.
        active_stage_placeholders = ", ".join(["%s"] * len(ACTIVE_RECRUITMENT_STAGES))
        cursor.execute(
            f"""
            SELECT
                COUNT_IF(psh.OLD_STAGE IS NULL AND psh.NEW_STAGE = 'Stage 1') AS moved_into_stage_1,
                COUNT_IF(psh.OLD_STAGE = 'Stage 1' AND psh.NEW_STAGE = 'Stage 2') AS moved_stage_1_to_2,
                COUNT_IF(psh.OLD_STAGE = 'Stage 2' AND psh.NEW_STAGE = 'Stage 3') AS moved_stage_2_to_3,
                COUNT_IF(psh.OLD_STAGE = 'Stage 3' AND psh.NEW_STAGE = 'Stage 4') AS moved_stage_3_to_4,
                COUNT_IF(psh.OLD_STAGE = 'Stage 1' AND psh.NEW_STAGE = 'Archived') AS archived_from_stage_1,
                COUNT_IF(psh.OLD_STAGE = 'Stage 2' AND psh.NEW_STAGE = 'Archived') AS archived_from_stage_2,
                COUNT_IF(psh.OLD_STAGE = 'Stage 3' AND psh.NEW_STAGE = 'Archived') AS archived_from_stage_3,
                COUNT_IF(psh.OLD_STAGE = 'Stage 4' AND psh.NEW_STAGE = 'Archived') AS archived_from_stage_4,
                COUNT_IF(psh.OLD_STAGE = 'Stage 4' AND psh.NEW_STAGE = 'Stage 5') AS moved_stage_4_to_5,
                COUNT_IF(psh.OLD_STAGE = 'Stage 5' AND psh.NEW_STAGE = 'Archived') AS archived_from_stage_5,
                COUNT(DISTINCT CASE
                    WHEN psh.OLD_STAGE = 'Archived' AND psh.NEW_STAGE IN ({active_stage_placeholders})
                    THEN {PLAYER_KEY}
                END) AS returned_from_archive
            FROM {core_table('player_stage_history')} psh
            {list_join}
            WHERE {EFFECTIVE_START} >= %s
              AND {EFFECTIVE_START} < DATEADD(day, 1, %s::DATE)
              {position_clause}{FIRST_TEAM_ONLY}
            """,
            [*ACTIVE_RECRUITMENT_STAGES, window_start.isoformat(), window_end.isoformat(), *position_params],
        )
        row = cursor.fetchone() or {}

        # 2. Stage OCCUPANCY snapshot as of `as_of` date.
        #    For "today or later" read the authoritative current stage straight
        #    from player_list_items so this matches the Lists/Kanban page exactly.
        #    For a past as_of, reconstruct each item's stage from its most recent
        #    appearance on/before that date (dated by EFFECTIVE_START).
        if as_of >= date.today():
            cursor.execute(
                f"""
                SELECT pli.STAGE AS stage,
                       COUNT(DISTINCT {LIVE_PLAYER_KEY}) AS player_count
                FROM {core_table('player_list_items')} pli
                LEFT JOIN {core_table('player_lists')} pl ON pli.LIST_ID = pl.ID
                WHERE pli.STAGE IS NOT NULL
                  {position_clause}{FIRST_TEAM_ONLY}
                GROUP BY pli.STAGE
                """,
                [*position_params],
            )
        else:
            cursor.execute(
                f"""
                WITH ranked AS (
                    SELECT
                        {PLAYER_KEY} AS player_key,
                        psh.NEW_STAGE,
                        ROW_NUMBER() OVER (
                            PARTITION BY psh.LIST_ITEM_ID
                            ORDER BY {EFFECTIVE_START} DESC, psh.ID DESC
                        ) AS rn
                    FROM {core_table('player_stage_history')} psh
                    {list_join}
                    WHERE {EFFECTIVE_START} < DATEADD(day, 1, %s::DATE)
                      {position_clause}{FIRST_TEAM_ONLY}
                )
                SELECT NEW_STAGE AS stage, COUNT(DISTINCT player_key) AS player_count
                FROM ranked
                WHERE rn = 1
                GROUP BY NEW_STAGE
                """,
                [as_of.isoformat(), *position_params],
            )
        raw_counts = {
            stage_row.get("STAGE"): int(stage_row.get("PLAYER_COUNT") or 0)
            for stage_row in (cursor.fetchall() or [])
        }
        stage_counts = {stage: raw_counts.get(stage, 0) for stage in VALID_RECRUITMENT_STAGES}

        # 3. CUMULATIVE stage presence over the window: distinct players who spent
        #    any time in a stage between window_start and window_end, including
        #    players who have since moved on or been archived. Each appearance
        #    opens an interval from EFFECTIVE_START until the next appearance
        #    (LEAD); an interval counts when it overlaps the window. Dated by
        #    EFFECTIVE_START (so import rows count) and de-duplicated by player.
        cursor.execute(
            f"""
            WITH base AS (
                SELECT
                    psh.LIST_ITEM_ID,
                    {PLAYER_KEY} AS player_key,
                    psh.NEW_STAGE,
                    {EFFECTIVE_START} AS stage_start,
                    psh.ID AS seq
                FROM {core_table('player_stage_history')} psh
                {list_join}
                WHERE 1 = 1
                  {position_clause}{FIRST_TEAM_ONLY}
            ),
            ordered AS (
                SELECT
                    player_key,
                    NEW_STAGE,
                    stage_start,
                    LEAD(stage_start) OVER (
                        PARTITION BY LIST_ITEM_ID
                        ORDER BY stage_start, seq
                    ) AS stage_end
                FROM base
                WHERE stage_start IS NOT NULL
            )
            SELECT NEW_STAGE AS stage, COUNT(DISTINCT player_key) AS player_count
            FROM ordered
            WHERE stage_start < DATEADD(day, 1, %s::DATE)
              AND (stage_end IS NULL OR stage_end > %s::DATE)
            GROUP BY NEW_STAGE
            """,
            [*position_params, window_end.isoformat(), window_start.isoformat()],
        )
        raw_ever_counts = {
            stage_row.get("STAGE"): int(stage_row.get("PLAYER_COUNT") or 0)
            for stage_row in (cursor.fetchall() or [])
        }
        stage_ever_counts = {stage: raw_ever_counts.get(stage, 0) for stage in VALID_RECRUITMENT_STAGES}

        result = {
            "window_start": window_start.isoformat(),
            "window_end": window_end.isoformat(),
            "as_of_date": as_of.isoformat(),
            "lists": list_names,
            "metrics": {
                "moved_into_stage_1": int(row.get("MOVED_INTO_STAGE_1") or 0),
                "moved_stage_1_to_2": int(row.get("MOVED_STAGE_1_TO_2") or 0),
                "moved_stage_2_to_3": int(row.get("MOVED_STAGE_2_TO_3") or 0),
                "moved_stage_3_to_4": int(row.get("MOVED_STAGE_3_TO_4") or 0),
                "archived_from_stage_1": int(row.get("ARCHIVED_FROM_STAGE_1") or 0),
                "archived_from_stage_2": int(row.get("ARCHIVED_FROM_STAGE_2") or 0),
                "archived_from_stage_3": int(row.get("ARCHIVED_FROM_STAGE_3") or 0),
                "moved_stage_4_to_5": int(row.get("MOVED_STAGE_4_TO_5") or 0),
                "archived_from_stage_5": int(row.get("ARCHIVED_FROM_STAGE_5") or 0),
                "archived_from_stage_4": int(row.get("ARCHIVED_FROM_STAGE_4") or 0),
                "returned_from_archive": int(row.get("RETURNED_FROM_ARCHIVE") or 0),
            },
            "stage_counts": stage_counts,
            "stage_ever_counts": stage_ever_counts,
        }

        set_cache(cache_key, result, expiry_minutes=10)
        return result
    except Exception as e:
        logging.exception(e)
        raise HTTPException(
            status_code=500, detail=f"Error retrieving stage movement analytics: {e}"
        )
    finally:
        if conn:
            conn.close()


@app.get("/analytics/players/by-score")
@offload_read
def get_players_by_score(
    current_user: User = Depends(get_current_user),
    min_performance: Optional[float] = None,
    max_performance: Optional[float] = None,
    min_attribute: Optional[float] = None,
    max_attribute: Optional[float] = None,
    months: Optional[int] = None,
    position: Optional[str] = None,
    positions: Optional[str] = None
):
    """Get players filtered by performance and attribute score thresholds"""
    # Analytics access restricted to Admin, Senior Manager, and Manager
    if current_user.role not in [ROLE_ADMIN, ROLE_SENIOR_MANAGER, ROLE_MANAGER]:
        raise HTTPException(
            status_code=403, detail="Access denied. Admin, Senior Manager, or Manager role required."
        )

    conn = None
    try:
        conn = get_snowflake_connection()
        cursor = conn.cursor(snowflake.connector.DictCursor)

        # Build filters
        filters = []
        if months:
            filters.append(f"sr.CREATED_AT >= DATEADD(month, -{months}, CURRENT_DATE())")
        position_list = [p.strip() for p in positions.split(",")] if positions else []
        position_list = [p for p in position_list if p]
        if position_list:
            quoted = ", ".join("'" + p.replace("'", "''") + "'" for p in position_list)
            filters.append(f"sr.POSITION IN ({quoted})")
        elif position:
            filters.append(f"sr.POSITION = '{position}'")

        # Performance score filters
        if min_performance is not None:
            filters.append(f"sr.PERFORMANCE_SCORE >= {min_performance}")
        if max_performance is not None:
            filters.append(f"sr.PERFORMANCE_SCORE <= {max_performance}")

        # Attribute score filters
        if min_attribute is not None:
            filters.append(f"sr.ATTRIBUTE_SCORE >= {min_attribute}")
        if max_attribute is not None:
            filters.append(f"sr.ATTRIBUTE_SCORE <= {max_attribute}")

        where_clause = " AND ".join(filters) if filters else "1=1"

        # Query for players meeting score thresholds
        cursor.execute(f"""
            SELECT
                COALESCE(p.PLAYERNAME, 'Unknown') as player_name,
                sr.POSITION as position,
                AVG(sr.PERFORMANCE_SCORE) as avg_performance_score,
                AVG(sr.ATTRIBUTE_SCORE) as avg_attribute_score,
                COUNT(sr.ID) as report_count,
                MAX(sr.CREATED_AT) as most_recent_report_date,
                MAX(sr.ID) as most_recent_report_id,
                COALESCE(sr.PLAYER_ID, sr.CAFC_PLAYER_ID) as player_id,
                COALESCE(p.DATA_SOURCE, 'unknown') as data_source,
                COALESCE(TRIM(CONCAT(u.FIRSTNAME, ' ', u.LASTNAME)), u.USERNAME, 'Unknown Scout') as latest_scout_name
            FROM {core_table('scout_reports')} sr
            LEFT JOIN {read_table('players')} p ON (
                (sr.PLAYER_ID = p.PLAYERID AND p.DATA_SOURCE = 'external') OR
                (sr.CAFC_PLAYER_ID = p.CAFC_PLAYER_ID AND p.DATA_SOURCE = 'internal')
            )
            LEFT JOIN {core_table('users')} u ON sr.USER_ID = u.ID
            WHERE {where_clause}
            AND sr.REPORT_TYPE = 'Player Assessment'
            GROUP BY COALESCE(p.PLAYERNAME, 'Unknown'), sr.POSITION, COALESCE(sr.PLAYER_ID, sr.CAFC_PLAYER_ID), p.DATA_SOURCE, u.FIRSTNAME, u.LASTNAME, u.USERNAME
            ORDER BY avg_performance_score DESC, avg_attribute_score DESC
        """)

        results = cursor.fetchall()

        players = []
        for row in results:
            players.append({
                "player_name": row['PLAYER_NAME'],
                "position": row['POSITION'] or 'Unknown',
                "avg_performance_score": round(float(row['AVG_PERFORMANCE_SCORE'] or 0), 2),
                "avg_attribute_score": round(float(row['AVG_ATTRIBUTE_SCORE'] or 0), 2),
                "report_count": row['REPORT_COUNT'] or 0,
                "most_recent_report_date": str(row['MOST_RECENT_REPORT_DATE']) if row['MOST_RECENT_REPORT_DATE'] else None,
                "most_recent_report_id": row['MOST_RECENT_REPORT_ID'],
                "player_id": row['PLAYER_ID'],
                "data_source": row['DATA_SOURCE'],
                "latest_scout_name": row['LATEST_SCOUT_NAME']
            })

        return {"players": players}

    except Exception as e:
        logging.exception(e)
        raise HTTPException(
            status_code=500, detail=f"Error retrieving players by score: {e}"
        )
    finally:
        if conn:
            conn.close()


@app.get("/analytics/attributes/by-position")
@offload_read
def get_attributes_by_position(
    current_user: User = Depends(get_current_user),
    position: Optional[str] = None,
    include_archived: bool = False
):
    """Get available attributes for a specific position"""
    # Analytics access restricted to Admin, Senior Manager, and Manager
    if current_user.role not in [ROLE_ADMIN, ROLE_SENIOR_MANAGER, ROLE_MANAGER]:
        raise HTTPException(
            status_code=403, detail="Access denied. Admin, Senior Manager, or Manager role required."
        )

    conn = None
    try:
        conn = get_snowflake_connection()
        cursor = conn.cursor(snowflake.connector.DictCursor)

        if position:
            # Position attributes are the canonical filter options.  Querying the
            # report-score table first requires a DISTINCT join across every
            # historical report for the position; including archived reports made
            # that query large enough for Snowflake to cancel it.  It also meant
            # the choices changed depending on whether archived reports were
            # selected, even though the position's assessment attributes do not.
            position_to_attribute_group = {
                "GK": "GOALKEEPER",
                "RB": "FULL BACK",
                "LB": "FULL BACK",
                "RWB": "WINGBACK",
                "LWB": "WINGBACK",
                "RCB(3)": "WIDE CB",
                "LCB(3)": "WIDE CB",
                "RCB(2)": "CENTRAL CB",
                "LCB(2)": "CENTRAL CB",
                "CCB(3)": "CENTRAL CB",
                "DM": "DEFENSIVE MIDFIELDER",
                "CM": "CENTRAL MIDFIELDER",
                "AM": "ATTACKING MIDFIELDER",
                "RAM": "ATTACKING MIDFIELDER",
                "LAM": "ATTACKING MIDFIELDER",
                "RW": "WINGER",
                "LW": "WINGER",
                "Target Man CF": "TARGET CF",
                "In Behind CF": "IN BEHIND CF",
            }
            attribute_group = position_to_attribute_group.get(position, position)

            logging.info(
                "Fetching configured attributes for position %s (group %s)",
                position,
                attribute_group,
            )
            cursor.execute(f"""
                SELECT
                    ATTRIBUTE_NAME,
                    ATTRIBUTE_GROUP,
                    DISPLAY_ORDER
                FROM {core_table('position_attributes')}
                WHERE POSITION = %s
                ORDER BY DISPLAY_ORDER, ATTRIBUTE_NAME
            """, (attribute_group,))

            attributes = cursor.fetchall()

            # Preserve support for any future position that has reports but has
            # not yet been added to POSITION_ATTRIBUTES. This is deliberately a
            # fallback: configured positions never need the expensive score join.
            if not attributes:
                logging.info(
                    "No configured attributes for position %s; falling back to report data",
                    position,
                )
                archived_filter = "" if include_archived else "AND sr.IS_ARCHIVED = FALSE"
                cursor.execute(f"""
                    SELECT DISTINCT sras.ATTRIBUTE_NAME
                    FROM {core_table('scout_reports')} sr
                    JOIN {core_table('scout_report_attribute_scores')} sras
                        ON sras.SCOUT_REPORT_ID = sr.ID
                    WHERE sr.POSITION = %s
                    AND sr.REPORT_TYPE = 'Player Assessment'
                    {archived_filter}
                    ORDER BY sras.ATTRIBUTE_NAME
                """, (position,))
                attributes = cursor.fetchall()
        else:
            # Get all unique attributes from scout reports
            logging.info("Fetching all unique attributes from scout reports")
            cursor.execute(f"""
                SELECT DISTINCT
                    ATTRIBUTE_NAME
                FROM {core_table('scout_report_attribute_scores')}
                ORDER BY ATTRIBUTE_NAME
            """)
            attributes = cursor.fetchall()

        logging.info(f"Found {len(attributes)} attributes for position: {position}")

        return {
            "position": position,
            "attributes": attributes,
            "count": len(attributes)
        }

    except Exception as e:
        logging.exception(e)
        raise HTTPException(
            status_code=500, detail=f"Error retrieving attributes: {e}"
        )
    finally:
        if conn:
            conn.close()


@app.get("/analytics/players/by-attributes")
@offload_read
def get_players_by_attributes(
    current_user: User = Depends(get_current_user),
    position: Optional[str] = None,
    attributes: Optional[str] = None,
    min_scores: Optional[str] = None,
    max_scores: Optional[str] = None,
    months: Optional[int] = None,
    include_archived: bool = False
):
    """Get individual scout reports filtered by position and specific attribute scores"""
    # Analytics access restricted to Admin, Senior Manager, and Manager
    if current_user.role not in [ROLE_ADMIN, ROLE_SENIOR_MANAGER, ROLE_MANAGER]:
        raise HTTPException(
            status_code=403, detail="Access denied. Admin, Senior Manager, or Manager role required."
        )

    conn = None
    try:
        conn = get_snowflake_connection()
        cursor = conn.cursor(snowflake.connector.DictCursor)

        # Parse comma-separated parameters
        logging.info(f"Request params - position: {position}, attributes: {attributes}, min_scores: {min_scores}, max_scores: {max_scores}, months: {months}")

        attribute_list = attributes.split(',') if attributes else []
        min_score_list = [float(s) for s in min_scores.split(',')] if min_scores else []
        max_score_list = [float(s) for s in max_scores.split(',')] if max_scores else []

        logging.info(f"Parsed - attribute_list: {attribute_list}, min_score_list: {min_score_list}, max_score_list: {max_score_list}")

        # Build base query
        archived_filter = "" if include_archived else "AND sr.IS_ARCHIVED = FALSE"
        query = f"""
            SELECT
                sr.ID as report_id,
                COALESCE(p.PLAYERNAME, 'Unknown') as player_name,
                COALESCE(p.PLAYERID, sr.PLAYER_ID) as player_id,
                COALESCE(p.CAFC_PLAYER_ID, sr.CAFC_PLAYER_ID) as cafc_player_id,
                sr.POSITION as position,
                sr.PERFORMANCE_SCORE as performance_score,
                sr.ATTRIBUTE_SCORE as attribute_score,
                sr.CREATED_AT as report_date,
                CONCAT(u.FIRSTNAME, ' ', u.LASTNAME) as scout_name,
                sr.REPORT_TYPE as report_type,
                sr.SCOUTING_TYPE as scouting_type,
                sr.PURPOSE as purpose,
                sr.IS_ARCHIVED as is_archived,
                DATEDIFF(YEAR, p.BIRTHDATE, CURRENT_DATE()) as age,
                DATE(m.SCHEDULEDDATE) as fixture_date,
                CONCAT(m.HOMESQUADNAME, ' vs ', m.AWAYSQUADNAME) as fixture
            FROM {core_table('scout_reports')} sr
            LEFT JOIN {read_table('players')} p ON (
                (sr.PLAYER_ID = p.PLAYERID AND p.DATA_SOURCE = 'external') OR
                (sr.CAFC_PLAYER_ID = p.CAFC_PLAYER_ID AND p.DATA_SOURCE = 'internal')
            )
            LEFT JOIN {core_table('users')} u ON sr.USER_ID = u.ID
            LEFT JOIN {read_table('matches')} m ON sr.MATCH_ID = m.ID
            WHERE sr.REPORT_TYPE = 'Player Assessment'
            {archived_filter}
        """

        params = []

        # Add position filter
        if position:
            query += " AND sr.POSITION = %s"
            params.append(position)

        # Add time filter
        if months:
            query += " AND sr.CREATED_AT >= DATEADD(month, %s, CURRENT_DATE())"
            params.append(-months)

        # Add attribute score filters if attributes are specified
        if attribute_list:
            # We need to filter reports that have all specified attributes within score ranges
            for i, attr in enumerate(attribute_list):
                min_score = min_score_list[i] if i < len(min_score_list) else None
                max_score = max_score_list[i] if i < len(max_score_list) else None

                subquery = f"""
                    EXISTS (
                        SELECT 1
                        FROM {core_table('scout_report_attribute_scores')} sras
                        WHERE sras.SCOUT_REPORT_ID = sr.ID
                        AND sras.ATTRIBUTE_NAME = %s
                """
                params.append(attr)

                if min_score is not None:
                    subquery += " AND sras.ATTRIBUTE_SCORE >= %s"
                    params.append(min_score)

                if max_score is not None:
                    subquery += " AND sras.ATTRIBUTE_SCORE <= %s"
                    params.append(max_score)

                subquery += ")"
                query += f" AND {subquery}"

        query += " ORDER BY sr.CREATED_AT DESC LIMIT 100"

        logging.info(f"Executing query with {len(params)} parameters")
        logging.info(f"Query: {query[:500]}...")  # Log first 500 chars
        logging.info(f"Params: {params}")

        try:
            cursor.execute(query, params)
            reports = cursor.fetchall()
            logging.info(f"Found {len(reports)} reports")
        except Exception as query_error:
            logging.error(f"Failed to execute main query: {query_error}")
            logging.error(f"Query was: {query}")
            logging.error(f"Params were: {params}")
            raise

        # For each report, fetch the specific attribute scores
        result = []
        for report in reports:
            report_dict = dict(report)

            # Fetch attribute scores for this report
            if attribute_list:
                try:
                    placeholders = ','.join(['%s'] * len(attribute_list))
                    query_params = [report['REPORT_ID']] + attribute_list
                    attr_query = f"""
                        SELECT
                            ATTRIBUTE_NAME,
                            ATTRIBUTE_SCORE
                        FROM {core_table('scout_report_attribute_scores')}
                        WHERE SCOUT_REPORT_ID = %s
                        AND ATTRIBUTE_NAME IN ({placeholders})
                        ORDER BY ATTRIBUTE_NAME
                    """
                    logging.debug(f"Executing attribute query for report {report['REPORT_ID']} with {len(attribute_list)} attributes")
                    cursor.execute(attr_query, query_params)
                except Exception as attr_error:
                    logging.error(f"Failed to fetch attributes for report {report.get('REPORT_ID', 'UNKNOWN')}: {attr_error}")
                    logging.error(f"Attribute list: {attribute_list}")
                    raise

                attr_scores = cursor.fetchall()
                report_dict['attribute_scores'] = {
                    attr['ATTRIBUTE_NAME']: attr['ATTRIBUTE_SCORE']
                    for attr in attr_scores
                }

                # Calculate average of selected attributes
                if attr_scores:
                    avg_score = sum(attr['ATTRIBUTE_SCORE'] for attr in attr_scores) / len(attr_scores)
                    report_dict['selected_attributes_avg'] = round(avg_score, 2)
                else:
                    report_dict['selected_attributes_avg'] = None
            else:
                report_dict['attribute_scores'] = {}
                report_dict['selected_attributes_avg'] = None

            result.append(report_dict)

        return {
            "total_reports": len(result),
            "reports": result,
            "filters": {
                "position": position,
                "attributes": attribute_list,
                "min_scores": min_score_list,
                "max_scores": max_score_list,
                "months": months,
                "include_archived": include_archived
            }
        }

    except Exception as e:
        error_msg = str(e)
        logging.exception(f"Error in get_players_by_attributes: {error_msg}")
        logging.error(f"Failed query params - position: {position}, attributes: {attributes}")
        raise HTTPException(
            status_code=500, detail=f"Error retrieving players by attributes: {error_msg}"
        )
    finally:
        if conn:
            conn.close()


# --- AI Chatbot Endpoints ---


def get_sql_generator_service() -> SQLGeneratorService:
    """Get or create SQL generator service instance"""
    global sql_generator_service
    if sql_generator_service is None:
        conn = get_snowflake_connection()
        sql_generator_service = SQLGeneratorService(conn)
    return sql_generator_service


@app.get("/chatbot/health", response_model=ChatbotHealthCheck)
async def check_chatbot_health(current_user: User = Depends(get_current_user)):
    """Check health status of AI chatbot components"""
    if not current_user or current_user.role not in ["manager", "admin"]:
        raise HTTPException(
            status_code=403, detail="Access denied. Manager or admin role required."
        )

    try:
        # Check Ollama availability
        ollama_available = await ollama_service.check_ollama_health()

        # Check if models are available
        models = await ollama_service.list_available_models()
        model_loaded = len(models) > 0 and any(
            "llama" in model.lower() for model in models
        )

        # Check database connectivity
        database_accessible = True
        try:
            conn = get_snowflake_connection()
            cursor = conn.cursor()
            cursor.execute("SELECT 1")
            conn.close()
        except Exception:
            database_accessible = False

        # Determine overall status
        if ollama_available and model_loaded and database_accessible:
            status = "All systems operational"
        elif not ollama_available:
            status = "Ollama service unavailable - please ensure Ollama is running"
        elif not model_loaded:
            status = (
                "No compatible AI models found - please install llama3.1:8b or similar"
            )
        elif not database_accessible:
            status = "Database connection issues"
        else:
            status = "Partial functionality available"

        return ChatbotHealthCheck(
            ollama_available=ollama_available,
            ai_model_loaded=model_loaded,
            database_accessible=database_accessible,
            status=status,
        )

    except Exception as e:
        logging.exception(e)
        raise HTTPException(status_code=500, detail=f"Health check failed: {str(e)}")


@app.post("/chatbot/query", response_model=ChatbotResponse)
async def process_chatbot_query(
    query_data: ChatbotQuery, current_user: User = Depends(get_current_user)
):
    """Process natural language query using AI chatbot"""
    if not current_user or current_user.role not in ["manager", "admin"]:
        raise HTTPException(
            status_code=403, detail="Access denied. Manager or admin role required."
        )

    try:
        # Get SQL generator service
        service = get_sql_generator_service()

        # Process the query
        result = await service.process_natural_language_query(
            user_query=query_data.query,
            conversation_history=query_data.conversation_history,
            user_role=current_user.role,
        )

        return ChatbotResponse(
            success=result["success"],
            response=result.get("query_summary"),
            sql_query=result.get("sql_query"),
            results=result.get("results"),
            row_count=result.get("row_count"),
            execution_time=result.get("execution_time"),
            columns=result.get("columns"),
            error=result.get("error"),
            suggestion=result.get("suggestion"),
            timestamp=result.get("timestamp", datetime.now().isoformat()),
        )

    except Exception as e:
        logging.exception(e)
        return ChatbotResponse(
            success=False,
            error="Query processing failed",
            suggestion="Please try rephrasing your question or check if Ollama is running",
            timestamp=datetime.now().isoformat(),
        )


@app.get("/chatbot/suggestions")
async def get_suggested_queries(current_user: User = Depends(get_current_user)):
    """Get list of suggested queries for users"""
    if not current_user or current_user.role not in ["manager", "admin"]:
        raise HTTPException(
            status_code=403, detail="Access denied. Manager or admin role required."
        )

    try:
        service = get_sql_generator_service()
        suggestions = await service.get_suggested_queries()
        return {"suggestions": suggestions}

    except Exception as e:
        logging.exception(e)
        raise HTTPException(status_code=500, detail="Failed to get suggestions")


@app.get("/chatbot/schema")
@offload_read
def get_schema_summary(current_user: User = Depends(get_current_user)):
    """Get summary of available data for chatbot queries"""
    if not current_user or current_user.role not in ["manager", "admin"]:
        raise HTTPException(
            status_code=403, detail="Access denied. Manager or admin role required."
        )

    try:
        service = get_sql_generator_service()
        summary = service.get_schema_summary()
        return {"summary": summary}

    except Exception as e:
        logging.exception(e)
        raise HTTPException(status_code=500, detail="Failed to get schema information")


@app.post("/feedback")
async def submit_feedback(
    feedback: FeedbackSubmission, current_user: User = Depends(get_current_user)
):
    """
    Submit user feedback, bug reports, or feature requests
    Sends notification to Discord webhook
    """
    try:
        # Get Discord webhook URL from environment
        discord_webhook_url = os.getenv("DISCORD_WEBHOOK_URL")

        # Determine emoji based on feedback type
        type_emoji = {
            "bug": "🐛",
            "feature": "💡",
            "feedback": "💬"
        }
        emoji = type_emoji.get(feedback.type, "📝")

        # Determine priority color for Discord embed
        priority_colors = {
            "low": 3066993,     # Green
            "medium": 16776960,  # Yellow
            "high": 15158332     # Red
        }
        embed_color = priority_colors.get(feedback.priority, 9807270)  # Default gray

        # Determine priority emoji
        priority_emoji = {
            "low": "🟢",
            "medium": "🟡",
            "high": "🔴"
        }
        priority_icon = priority_emoji.get(feedback.priority, "⚪")

        # Create Discord embed
        discord_payload = {
            "username": "Recruitment Platform Feedback",
            "avatar_url": "https://cdn-icons-png.flaticon.com/512/1077/1077063.png",
            "embeds": [{
                "title": f"{emoji} [{feedback.type.upper()}] {feedback.title}",
                "description": feedback.description,
                "color": embed_color,
                "fields": [
                    {
                        "name": "Priority",
                        "value": f"{priority_icon} {feedback.priority.title()}",
                        "inline": True
                    },
                    {
                        "name": "Submitted by",
                        "value": current_user.username,
                        "inline": True
                    },
                    {
                        "name": "Type",
                        "value": f"{emoji} {feedback.type.title()}",
                        "inline": True
                    }
                ],
                "timestamp": datetime.now().isoformat(),
                "footer": {
                    "text": "Charlton Athletic Recruitment Platform"
                }
            }]
        }

        # Send to Discord if webhook URL is configured
        if discord_webhook_url:
            try:
                response = requests.post(discord_webhook_url, json=discord_payload, timeout=10)
                response.raise_for_status()
                logging.info(f"Feedback sent to Discord successfully from {current_user.username}")
            except Exception as discord_error:
                # Log Discord error but don't fail the request
                logging.error(f"Failed to send feedback to Discord: {str(discord_error)}")
                # Continue execution - feedback was received even if Discord failed
        else:
            # Log that Discord webhook is not configured
            logging.warning("Discord webhook not configured - feedback received but not sent to Discord")
            logging.info(f"Feedback received: [{feedback.type}] {feedback.title} from {current_user.username}")

        return {
            "success": True,
            "message": "Feedback submitted successfully",
            "timestamp": datetime.now().isoformat()
        }

    except Exception as e:
        logging.exception(f"Error processing feedback: {str(e)}")
        raise HTTPException(
            status_code=500,
            detail="Failed to submit feedback. Please try again later."
        )


# ==============================================# PLAYER LISTS ENDPOINTS
# ==============================================

# Pydantic models for player lists
class PlayerListCreate(BaseModel):
    list_name: str
    description: Optional[str] = None
    # Which shortlist this list belongs to: 'first_team' (default),
    # 'emerging_talent_u21' or 'emerging_talent_u18'.
    list_category: Optional[str] = "first_team"


class PlayerListUpdate(BaseModel):
    list_name: Optional[str] = None
    description: Optional[str] = None


class PlayerListAddPlayer(BaseModel):
    player_id: Optional[int] = None  # For external players
    cafc_player_id: Optional[int] = None  # For internal players
    notes: Optional[str] = None
    stage: Optional[str] = "Stage 1"  # Default to Stage 1
    reason: str  # Required for Stage 1 entry
    description: Optional[str] = None  # Optional description for stage change


class PlayerListReorder(BaseModel):
    item_orders: List[dict]  # List of {item_id: int, display_order: int}


class PlayerStageUpdate(BaseModel):
    stage: str  # New stage value (Stage 1-5, Archived)
    reason: Optional[str] = None  # Required for Stage 1 and Archived
    description: Optional[str] = None  # Optional description for stage change


class PlayerListMove(BaseModel):
    destination_list_id: int


class BulkStageUpdateItem(BaseModel):
    item_id: Optional[int] = None
    # Optional canonical player identifier. When supplied the backend will
    # resolve the current item_id for this player+list, which protects against
    # stale item_ids (e.g. when a player was removed and re-added).
    player_id: Optional[int] = None
    cafc_player_id: Optional[int] = None
    stage: str
    reason: Optional[str] = None
    description: Optional[str] = None


class BulkStageUpdateRequest(BaseModel):
    updates: List[BulkStageUpdateItem]


class PlayerListFlagUpdate(BaseModel):
    # Only the fields provided are updated; omit a field to leave it unchanged.
    is_favorite: Optional[bool] = None
    is_decision: Optional[bool] = None


# Valid list categories. 'first_team' is the original (and default) shortlist;
# the two emerging-talent shortlists are independent sets of the same position
# lists, toggled between U21 and U18 in the UI.
FIRST_TEAM_CATEGORY = "first_team"
EMERGING_TALENT_CATEGORIES = ["emerging_talent_u21", "emerging_talent_u18"]
VALID_LIST_CATEGORIES = [FIRST_TEAM_CATEGORY, *EMERGING_TALENT_CATEGORIES]


def ensure_player_lists_category_column(cursor):
    """Ensure player_lists.LIST_CATEGORY exists (cheap no-op when present).

    NOTE: player_lists is owned by ACCOUNTADMIN and the application role only has
    DML (no MODIFY), so in deployed environments the column CANNOT be added by the
    app. It must be created once by an admin migration — see
    backend/migrations/add_list_category_to_player_lists.sql (or run
    tools/seed_emerging_talent_lists.py with SNOWFLAKE_SEED_ROLE set to a role
    that has MODIFY, e.g. ACCOUNTADMIN).

    This helper short-circuits when the column already exists, and otherwise makes
    a best-effort attempt (which succeeds only if the connected role happens to
    have the privilege). The column defaults to 'first_team'; Snowflake's DEFAULT
    only applies to new inserts, so we also backfill existing rows.
    """
    try:
        cursor.execute(
            "SELECT 1 FROM INFORMATION_SCHEMA.COLUMNS "
            "WHERE TABLE_SCHEMA = CURRENT_SCHEMA() AND TABLE_NAME = 'PLAYER_LISTS' "
            "AND COLUMN_NAME = 'LIST_CATEGORY' LIMIT 1"
        )
        if cursor.fetchone():
            return  # column present — nothing to do
    except Exception as e:
        logging.debug(f"LIST_CATEGORY existence check failed: {e}")
    try:
        # Bare names: runtime DDL must hit a real table, so this relies on the
        # CAFC_DB.CORE connection default post-cutover (the moved PLAYER_LISTS
        # already carries LIST_CATEGORY, so the check above short-circuits).
        cursor.execute(
            "ALTER TABLE player_lists ADD COLUMN LIST_CATEGORY VARCHAR(50) DEFAULT 'first_team'"
        )
        cursor.execute(
            "UPDATE player_lists SET LIST_CATEGORY = 'first_team' WHERE LIST_CATEGORY IS NULL"
        )
        logging.info(
            "Added LIST_CATEGORY column to player_lists and backfilled existing rows to 'first_team'"
        )
    except Exception as e:
        logging.warning(
            "LIST_CATEGORY column is missing and the app role cannot add it; "
            f"run the admin migration. ({e})"
        )


@app.post("/player-lists")
async def create_player_list(
    list_data: PlayerListCreate, current_user: User = Depends(get_current_user)
):
    """Create a new player list (admin/manager only)"""
    if current_user.role not in [ROLE_ADMIN, ROLE_SENIOR_MANAGER]:
        raise HTTPException(
            status_code=403, detail="Only admins and senior managers can create lists"
        )

    list_category = list_data.list_category or FIRST_TEAM_CATEGORY
    if list_category not in VALID_LIST_CATEGORIES:
        raise HTTPException(
            status_code=400,
            detail=f"Invalid list_category. Must be one of {VALID_LIST_CATEGORIES}.",
        )

    conn = None
    try:
        conn = get_snowflake_connection()
        cursor = conn.cursor()

        # Create tables if they don't exist
        try:
            cursor.execute(
                """
                CREATE TABLE IF NOT EXISTS player_lists (
                    ID INTEGER AUTOINCREMENT,
                    LIST_NAME VARCHAR(500),
                    DESCRIPTION VARCHAR(2000),
                    USER_ID INTEGER,
                    CREATED_AT TIMESTAMP DEFAULT CURRENT_TIMESTAMP,
                    UPDATED_AT TIMESTAMP DEFAULT CURRENT_TIMESTAMP,
                    PRIMARY KEY (ID)
                )
            """
            )

            cursor.execute(
                """
                CREATE TABLE IF NOT EXISTS player_list_items (
                    ID INTEGER AUTOINCREMENT,
                    LIST_ID INTEGER,
                    PLAYER_ID INTEGER,
                    CAFC_PLAYER_ID INTEGER,
                    DISPLAY_ORDER INTEGER DEFAULT 0,
                    NOTES VARCHAR(2000),
                    ADDED_BY INTEGER,
                    CREATED_AT TIMESTAMP DEFAULT CURRENT_TIMESTAMP,
                    PRIMARY KEY (ID)
                )
            """
            )

            # Create indexes for performance optimization
            cursor.execute("CREATE INDEX IF NOT EXISTS idx_pli_list_id ON player_list_items(LIST_ID)")
            cursor.execute("CREATE INDEX IF NOT EXISTS idx_pli_player_id ON player_list_items(PLAYER_ID)")
            cursor.execute("CREATE INDEX IF NOT EXISTS idx_pli_cafc_player_id ON player_list_items(CAFC_PLAYER_ID)")
            cursor.execute("CREATE INDEX IF NOT EXISTS idx_sr_scouting_type ON scout_reports(SCOUTING_TYPE)")
        except Exception as e:
            logging.warning(f"Tables/indexes may already exist: {e}")

        # Add STAGE column if it doesn't exist (migration)
        try:
            cursor.execute(
                """
                ALTER TABLE player_list_items
                ADD COLUMN STAGE VARCHAR(100) DEFAULT 'Stage 1'
                """
            )
            logging.info("Added STAGE column to player_list_items table")
        except Exception as e:
            logging.debug(f"STAGE column may already exist: {e}")

        # Add LIST_CATEGORY column if it doesn't exist (migration)
        ensure_player_lists_category_column(cursor)

        # Insert new list
        cursor.execute(
            f"""
            INSERT INTO {core_table('player_lists')} (LIST_NAME, DESCRIPTION, USER_ID, LIST_CATEGORY)
            VALUES (%s, %s, %s, %s)
        """,
            (list_data.list_name, list_data.description, current_user.id, list_category),
        )

        # Get the ID of the newly created list (Snowflake-compatible approach)
        cursor.execute(
            f"""
            SELECT ID FROM {core_table('player_lists')}
            WHERE USER_ID = %s AND LIST_NAME = %s
            ORDER BY CREATED_AT DESC LIMIT 1
        """,
            (current_user.id, list_data.list_name),
        )
        list_id = cursor.fetchone()[0]

        conn.commit()

        # Invalidate cache after creating list (all category variants)
        invalidate_cache_by_prefix(["player_lists_all"])

        return {
            "message": "List created successfully",
            "list_id": list_id,
            "list_name": list_data.list_name,
        }

    except Exception as e:
        if conn:
            conn.rollback()
        logging.exception(e)
        raise HTTPException(status_code=500, detail=f"Error creating list: {e}")
    finally:
        if conn:
            conn.close()


@app.get("/player-lists")
@offload_read
def get_all_player_lists(
    category: str = "first_team",
    current_user: User = Depends(get_current_user),
):
    """Get all player lists for a category (admin/manager only)"""
    if current_user.role not in [ROLE_ADMIN, ROLE_SENIOR_MANAGER]:
        raise HTTPException(
            status_code=403, detail="Only admins and senior managers can view lists"
        )

    # Check cache first (per category)
    cache_key = f"player_lists_all_{category}"
    cached_data = get_cache(cache_key)
    if cached_data:
        return cached_data

    conn = None
    try:
        conn = get_snowflake_connection()
        cursor = conn.cursor()
        ensure_player_lists_category_column(cursor)

        # Get all lists with player counts and creator info
        # If table doesn't exist, return empty list
        try:
            cursor.execute(
                f"""
                SELECT
                    pl.ID,
                    pl.LIST_NAME,
                    pl.DESCRIPTION,
                    pl.USER_ID,
                    pl.CREATED_AT,
                    pl.UPDATED_AT,
                    u.USERNAME,
                    u.FIRSTNAME,
                    u.LASTNAME,
                    COUNT(DISTINCT pli.ID) as PLAYER_COUNT,
                    AVG(CASE WHEN sr.PERFORMANCE_SCORE > 0 THEN sr.PERFORMANCE_SCORE ELSE NULL END) as AVG_SCORE
                FROM {core_table('player_lists')} pl
                LEFT JOIN {core_table('users')} u ON pl.USER_ID = u.ID
                LEFT JOIN {core_table('player_list_items')} pli ON pl.ID = pli.LIST_ID
                LEFT JOIN {core_table('scout_reports')} sr ON (
                    (pli.PLAYER_ID IS NOT NULL AND sr.PLAYER_ID = pli.PLAYER_ID) OR
                    (pli.CAFC_PLAYER_ID IS NOT NULL AND sr.CAFC_PLAYER_ID = pli.CAFC_PLAYER_ID)
                )
                WHERE pl.LIST_CATEGORY = %s
                GROUP BY pl.ID, pl.LIST_NAME, pl.DESCRIPTION, pl.USER_ID,
                         pl.CREATED_AT, pl.UPDATED_AT, u.USERNAME, u.FIRSTNAME, u.LASTNAME
                ORDER BY pl.UPDATED_AT DESC
            """,
                [category],
            )

            lists = []
            for row in cursor.fetchall():
                lists.append(
                    {
                        "id": row[0],
                        "list_name": row[1],
                        "description": row[2],
                        "user_id": row[3],
                        "created_at": row[4].isoformat() if row[4] else None,
                        "updated_at": row[5].isoformat() if row[5] else None,
                        "created_by_username": row[6],
                        "created_by_firstname": row[7],
                        "created_by_lastname": row[8],
                        "player_count": row[9],
                        "avg_performance_score": round(row[10], 1) if row[10] else None,
                    }
                )

            result = {"lists": lists, "total": len(lists)}
            # Cache for 5 minutes
            set_cache(cache_key, result, expiry_minutes=5)
            return result

        except Exception as query_error:
            # If table doesn't exist, return empty list
            error_msg = str(query_error).lower()
            if "does not exist" in error_msg or "object does not exist" in error_msg:
                logging.info("Player lists tables don't exist yet. Returning empty list.")
                return {"lists": [], "total": 0}
            else:
                # Re-raise if it's a different error
                raise

    except Exception as e:
        logging.exception(e)
        raise HTTPException(status_code=500, detail=f"Error fetching lists: {e}")
    finally:
        if conn:
            conn.close()


def score_in_range(value, low: Optional[float], high: Optional[float]) -> bool:
    """A player with no score never matches an active range."""
    if low is None and high is None:
        return True
    if value is None:
        return False
    value = float(value)
    return (low is None or value >= low) and (high is None or value <= high)


@app.get("/player-lists/all-with-details")
@offload_read
def get_all_lists_with_details(
    player_name: Optional[str] = None,
    position: Optional[str] = None,
    club: Optional[str] = None,
    competition: Optional[str] = None,
    min_age: Optional[int] = None,
    max_age: Optional[int] = None,
    min_score: Optional[float] = None,  # Average performance score, to one decimal place
    max_score: Optional[float] = None,
    performance_scores: Optional[str] = None,  # Comma-separated whole scores: "5,9" (matches the rounded average)
    min_data_score: Optional[float] = None,  # Data score as shown in the table: a whole number
    max_data_score: Optional[float] = None,
    min_style_score: Optional[float] = None,  # CAFC Style (IMPECT, 0-100) as shown in the table: a whole number
    max_style_score: Optional[float] = None,
    min_physical_score: Optional[float] = None,  # Physical score (CH scale, 100 = Championship average) as shown: a whole number
    max_physical_score: Optional[float] = None,
    min_reports: Optional[int] = None,
    max_reports: Optional[int] = None,
    stages: Optional[str] = None,  # Comma-separated: "Stage 1,Stage 2"
    archived_reasons: Optional[str] = None,  # Comma-separated reasons for latest archive event
    initial_reasons: Optional[str] = None,  # Comma-separated reasons for original add-to-list event
    recency_months: Optional[int] = None,
    added_from: Optional[date] = None,  # Date added to the list, inclusive: "YYYY-MM-DD"
    added_to: Optional[date] = None,
    include_archived: bool = False,  # Include archived reports in counts
    include_flags: bool = False,  # Include flag reports in counts (default: exclude)
    category: str = "first_team",  # Which shortlist: first_team / emerging_talent_u21 / emerging_talent_u18
    intel_only: bool = False,
    intel_date_from: Optional[date] = None,
    intel_date_to: Optional[date] = None,
    intel_deal_types: Optional[str] = None,
    intel_reference_ratings: Optional[str] = None,
    intel_player_recommendations: Optional[str] = None,
    intel_salary_min: Optional[Decimal] = None,
    intel_salary_max: Optional[Decimal] = None,
    intel_fee_min: Optional[Decimal] = None,
    intel_fee_max: Optional[Decimal] = None,
    current_user: User = Depends(get_current_user)
):
    """
    Get all player lists with complete player details in a single optimized query.
    This reduces round trips from N+1 to 1 query.
    Supports advanced filtering by player attributes, stages, and report recency.
    (admin/manager only)
    """
    if current_user.role not in [ROLE_ADMIN, ROLE_SENIOR_MANAGER]:
        raise HTTPException(
            status_code=403, detail="Only admins and senior managers can view lists"
        )

    selected_deal_types = {part.strip().lower() for part in (intel_deal_types or "").split(",") if part.strip()}
    if selected_deal_types - INTEL_DEAL_TYPES:
        raise HTTPException(status_code=422, detail="Invalid intel deal type")
    selected_reference_ratings = {
        part.strip().casefold() for part in (intel_reference_ratings or "").split(",") if part.strip()
    }
    if selected_reference_ratings - {rating.casefold() for rating in ALLOWED_REFERENCE_RATING}:
        raise HTTPException(status_code=422, detail="Invalid reference rating")
    selected_player_recommendations = {
        part.strip().casefold() for part in (intel_player_recommendations or "").split(",") if part.strip()
    }
    if selected_player_recommendations - PLAYER_INFORMATION_RECOMMENDATIONS:
        raise HTTPException(status_code=422, detail="Invalid Player Information recommendation")
    form_filters_active = bool(selected_reference_ratings or selected_player_recommendations)
    for label, low, high in (
        ("Intel date", intel_date_from, intel_date_to),
        ("Intel salary", intel_salary_min, intel_salary_max),
        ("Intel fee", intel_fee_min, intel_fee_max),
    ):
        if label != "Intel date":
            for value in (low, high):
                if value is not None:
                    amount = Decimal(value)
                    if (
                        not amount.is_finite()
                        or not 0 <= amount <= Decimal("999999999999.99")
                        or amount.as_tuple().exponent < -2
                    ):
                        raise HTTPException(status_code=422, detail=f"{label} must be a non-negative GBP amount with up to two decimal places")
        if low is not None and high is not None and low > high:
            raise HTTPException(status_code=422, detail=f"{label} minimum cannot exceed maximum")

    intel_filter_active = intel_only or bool(selected_deal_types) or any(
        value is not None for value in (
            intel_date_from, intel_date_to, intel_salary_min, intel_salary_max, intel_fee_min, intel_fee_max
        )
    )

    conn = None
    try:
        conn = get_snowflake_connection()
        cursor = conn.cursor()
        ensure_player_lists_category_column(cursor)

        # First, get all lists for this category
        cursor.execute(
            f"""
            SELECT
                pl.ID,
                pl.LIST_NAME,
                pl.DESCRIPTION,
                pl.USER_ID,
                pl.CREATED_AT,
                pl.UPDATED_AT,
                u.USERNAME,
                u.FIRSTNAME,
                u.LASTNAME
            FROM {core_table('player_lists')} pl
            LEFT JOIN {core_table('users')} u ON pl.USER_ID = u.ID
            WHERE pl.LIST_CATEGORY = %s
            ORDER BY
                CASE
                    WHEN pl.LIST_NAME LIKE '%%GK%%' THEN 1
                    WHEN pl.LIST_NAME LIKE '%%RB/RWB%%' THEN 2
                    WHEN pl.LIST_NAME LIKE '%%LB/LWB%%' THEN 3
                    WHEN pl.LIST_NAME LIKE '%%CB%%' THEN 4
                    WHEN pl.LIST_NAME LIKE '%%DM/CM%%' THEN 5
                    WHEN pl.LIST_NAME LIKE '%%AM%%' THEN 6
                    WHEN pl.LIST_NAME LIKE '%%W%%' AND pl.LIST_NAME NOT LIKE '%%RWB%%' AND pl.LIST_NAME NOT LIKE '%%LWB%%' THEN 7
                    WHEN pl.LIST_NAME LIKE '%%CF%%' THEN 8
                    ELSE 9
                END,
                pl.LIST_NAME
            """,
            [category],
        )

        lists_data = {}
        for row in cursor.fetchall():
            list_id = row[0]
            lists_data[list_id] = {
                "id": list_id,
                "list_name": row[1],
                "description": row[2],
                "user_id": row[3],
                "created_at": row[4].isoformat() if row[4] else None,
                "updated_at": row[5].isoformat() if row[5] else None,
                "created_by_username": row[6],
                "created_by_firstname": row[7],
                "created_by_lastname": row[8],
                "players": [],
                "player_count": 0,
                "avg_performance_score": None,
            }

        if not lists_data:
            return {"lists": [], "total": 0}

        # Build filter conditions with parameterized queries to prevent SQL injection
        filter_conditions = []
        filter_params = []
        squad_league_join = ""
        exact_age_expr = """
            COALESCE(
                IFF(
                    p.BIRTHDATE IS NULL,
                    NULL,
                    DATEDIFF(YEAR, p.BIRTHDATE, CURRENT_DATE())
                    - IFF(TO_CHAR(CURRENT_DATE(), 'MMDD') < TO_CHAR(p.BIRTHDATE, 'MMDD'), 1, 0)
                ),
                IFF(
                    ip.BIRTHDATE IS NULL,
                    NULL,
                    DATEDIFF(YEAR, ip.BIRTHDATE, CURRENT_DATE())
                    - IFF(TO_CHAR(CURRENT_DATE(), 'MMDD') < TO_CHAR(ip.BIRTHDATE, 'MMDD'), 1, 0)
                )
            )
        """

        # Stage filter
        if stages:
            stage_list = [s.strip() for s in stages.split(",")]
            stage_placeholders = " OR ".join(["pli.STAGE = %s"] * len(stage_list))
            filter_conditions.append(f"({stage_placeholders})")
            filter_params.extend(stage_list)

        # Archived reason filter (latest archive event's reason).
        # Snowflake can't evaluate a correlated subquery with ORDER BY/LIMIT
        # inside an IN predicate, so use a non-correlated derived table instead.
        if archived_reasons:
            reason_list = [r.strip() for r in archived_reasons.split(",") if r.strip()]
            if reason_list:
                placeholders = ", ".join(["%s"] * len(reason_list))
                filter_conditions.append(f"""
                    pli.ID IN (
                        SELECT LIST_ITEM_ID FROM (
                            SELECT LIST_ITEM_ID, REASON,
                                   ROW_NUMBER() OVER (PARTITION BY LIST_ITEM_ID ORDER BY CHANGED_AT DESC) AS rn
                            FROM {core_table('player_stage_history')}
                            WHERE NEW_STAGE = 'Archived'
                        )
                        WHERE rn = 1 AND REASON IN ({placeholders})
                    )
                """)
                filter_params.extend(reason_list)

        # Initial join reason filter (original add-to-list event's reason)
        if initial_reasons:
            reason_list = [r.strip() for r in initial_reasons.split(",") if r.strip()]
            if reason_list:
                placeholders = ", ".join(["%s"] * len(reason_list))
                filter_conditions.append(f"""
                    pli.ID IN (
                        SELECT LIST_ITEM_ID FROM (
                            SELECT LIST_ITEM_ID, REASON,
                                   ROW_NUMBER() OVER (PARTITION BY LIST_ITEM_ID ORDER BY CHANGED_AT ASC) AS rn
                            FROM {core_table('player_stage_history')}
                            WHERE OLD_STAGE IS NULL
                        )
                        WHERE rn = 1 AND REASON IN ({placeholders})
                    )
                """)
                filter_params.extend(reason_list)

        # Position filter (with accent-insensitive collation)
        if position:
            filter_conditions.append("(TRANSLATE(NORMALIZE_TEXT_UDF(COALESCE(p.POSITION, ip.POSITION)), 'łđøħı', 'ldohi') ILIKE %s)")
            filter_params.append(f"%{search_text(position)}%")

        # Club filter
        if club:
            filter_conditions.append("(TRANSLATE(NORMALIZE_TEXT_UDF(COALESCE(p.SQUADNAME, ip.SQUADNAME)), 'łđøħı', 'ldohi') ILIKE %s)")
            filter_params.append(f"%{search_text(club)}%")

        # Competition filter (supports comma-separated multi-select from UI)
        if competition:
            competition_list = [c.strip() for c in competition.split(",") if c.strip()]
            if competition_list:
                # players.COMPETITIONNAME comes from an arbitrary iteration (often a
                # cup or a loan spell), so resolve the competition from the player's
                # current squad instead: squad_league_join gives each squad its
                # league in its latest season. Fall back to players.COMPETITIONNAME
                # when the squad has no league data.
                competition_placeholders = " OR ".join(
                    ["NORMALIZE_TEXT_UDF(COALESCE(sl.COMPETITION_NAME, p.COMPETITIONNAME, ip.COMPETITIONNAME)) = NORMALIZE_TEXT_UDF(%s)"]
                    * len(competition_list)
                )
                filter_conditions.append(f"({competition_placeholders})")
                filter_params.extend(competition_list)
                squad_league_join = f"""
            LEFT JOIN {squad_current_competition_sql()} sl
              ON NORMALIZE_TEXT_UDF(sl.SQUAD_NAME) = NORMALIZE_TEXT_UDF(COALESCE(p.SQUADNAME, ip.SQUADNAME))
"""

        # Age filter
        if min_age is not None:
            filter_conditions.append(f"({exact_age_expr} >= %s)")
            filter_params.append(min_age)
        if max_age is not None:
            filter_conditions.append(f"({exact_age_expr} <= %s)")
            filter_params.append(max_age)

        # Player name filter (with accent-insensitive collation)
        if player_name:
            filter_conditions.append("(TRANSLATE(NORMALIZE_TEXT_UDF(COALESCE(p.PLAYERNAME, ip.PLAYERNAME)), 'łđøħı', 'ldohi') ILIKE %s)")
            filter_params.append(f"%{search_text(player_name)}%")

        where_clause = ""
        if filter_conditions:
            where_clause = "WHERE " + " AND ".join(filter_conditions)

        # Get all players for all lists in one query
        cursor.execute(
            f"""
            SELECT
                pli.LIST_ID,
                pli.ID as ITEM_ID,
                pli.PLAYER_ID,
                pli.CAFC_PLAYER_ID,
                pli.DISPLAY_ORDER,
                pli.NOTES,
                pli.ADDED_BY,
                pli.CREATED_AT,
                pli.STAGE,
                COALESCE(p.PLAYERNAME, ip.PLAYERNAME) as PLAYER_NAME,
                COALESCE(p.FIRSTNAME, ip.FIRSTNAME) as FIRSTNAME,
                COALESCE(p.LASTNAME, ip.LASTNAME) as LASTNAME,
                COALESCE(p.POSITION, ip.POSITION) as POSITION,
                COALESCE(p.SQUADNAME, ip.SQUADNAME) as SQUADNAME,
                {exact_age_expr} as AGE,
                u.USERNAME as ADDED_BY_USERNAME,
                p.DATA_SOURCE,
                COALESCE(pli.PLAYER_ID, p.PLAYERID, ip.PLAYERID, club_identity.external_player_id) AS CLUB_MOVE_PLAYER_ID,
                COALESCE(pli.CAFC_PLAYER_ID, p.CAFC_PLAYER_ID) AS INTEL_CANONICAL_PLAYER_ID
            FROM {core_table('player_list_items')} pli
            LEFT JOIN {read_table('players')} p ON pli.PLAYER_ID = p.PLAYERID
            LEFT JOIN {read_table('players')} ip ON pli.CAFC_PLAYER_ID = ip.CAFC_PLAYER_ID
            LEFT JOIN (
                SELECT cafc_player_id, MIN(TRY_TO_NUMBER(source_player_id)) AS external_player_id
                FROM {core_table('core_player_id_resolutions')}
                WHERE source_system = 'IMPECT'
                GROUP BY cafc_player_id
                HAVING COUNT(DISTINCT source_player_id) = 1
            ) club_identity ON club_identity.cafc_player_id = pli.CAFC_PLAYER_ID
            {squad_league_join}
            LEFT JOIN {core_table('users')} u ON pli.ADDED_BY = u.ID
            {where_clause}
            ORDER BY pli.LIST_ID, pli.DISPLAY_ORDER, pli.CREATED_AT DESC
            """,
            filter_params if filter_params else None
        )

        # Collect all player IDs for stats query
        all_player_ids = set()
        all_cafc_ids = set()
        player_rows = []
        # Map individual IDs to complete keys for recommendation matching
        player_id_to_key = {}  # Maps external ID to (player_id, cafc_player_id)
        cafc_id_to_key = {}    # Maps internal ID to (player_id, cafc_player_id)
        player_name_to_key = {}  # Fallback for imported logs keyed only by player name

        for row in cursor.fetchall():
            player_rows.append(row)
            player_id = row[2]  # PLAYER_ID
            cafc_player_id = row[3]  # CAFC_PLAYER_ID
            key = (player_id, cafc_player_id)
            player_name = str(row[9] or "").strip().casefold()
            if player_name:
                player_name_to_key[player_name] = key

            if player_id:
                all_player_ids.add(player_id)
                player_id_to_key[player_id] = key
            if cafc_player_id:
                all_cafc_ids.add(cafc_player_id)
                cafc_id_to_key[cafc_player_id] = key

        if intel_filter_active or form_filters_active:
            intel_cafc_ids = {row[18] for row in player_rows if row[18] is not None}
            if player_rows and (all_player_ids or intel_cafc_ids):
                conditions = []
                params = []
                if all_player_ids:
                    placeholders = ", ".join(["%s"] * len(all_player_ids))
                    conditions.append(f"(pi.PLAYER_ID IN ({placeholders}) AND COALESCE(LOWER(pi.DATA_SOURCE), 'external') = 'external')")
                    params.extend(sorted(all_player_ids))
                if intel_cafc_ids:
                    placeholders = ", ".join(["%s"] * len(intel_cafc_ids))
                    conditions.append(f"(pi.PLAYER_ID IN ({placeholders}) AND LOWER(pi.DATA_SOURCE) = 'internal')")
                    params.extend(sorted(intel_cafc_ids))
                    conditions.append(f"r.CAFC_PLAYER_ID IN ({placeholders})")
                    params.extend(sorted(intel_cafc_ids))
                external_matches = set()
                internal_matches = set()

                def add_intel_match(player_id, source, resolved_cafc_id):
                    if source == "internal":
                        internal_matches.add(player_id)
                    else:
                        external_matches.add(player_id)
                        if resolved_cafc_id is not None:
                            internal_matches.add(resolved_cafc_id)

                intel_reports_from = f"""
                    FROM {core_table('player_information')} pi
                    LEFT JOIN {core_table('core_player_id_resolutions')} r
                      ON r.SOURCE_SYSTEM = 'IMPECT' AND r.SOURCE_PLAYER_ID = pi.PLAYER_ID::varchar
                      AND COALESCE(LOWER(pi.DATA_SOURCE), 'external') = 'external'
                    WHERE ({" OR ".join(conditions)})
                """
                # Form-specific choices are independent player qualifiers.
                # Deal, wage and fee criteria can still come from a linked Agent Rec.
                form_match_sets = []
                for selected, type_condition, value_expr in (
                    (selected_reference_ratings, "LOWER(TRIM(pi.INTEL_TYPE)) = 'reference_form'",
                     "LOWER(TRIM(pi.REFERENCE_RATING))"),
                    (selected_player_recommendations,
                     "COALESCE(NULLIF(LOWER(TRIM(pi.INTEL_TYPE)), ''), 'player_information') = 'player_information'",
                     "LOWER(TRIM(pi.ACTION_REQUIRED))"),
                ):
                    if not selected:
                        continue
                    placeholders = ", ".join(["%s"] * len(selected))
                    date_conditions = []
                    form_params = [*params, *sorted(selected)]
                    for operator, bound in ((">=", intel_date_from), ("<=", intel_date_to)):
                        if bound is not None:
                            date_conditions.append(f"AND CAST(pi.DATE_OF_INFORMATION AS DATE) {operator} %s")
                            form_params.append(bound)
                    cursor.execute(
                        f"""
                        SELECT DISTINCT pi.PLAYER_ID, LOWER(pi.DATA_SOURCE), r.CAFC_PLAYER_ID
                        {intel_reports_from}
                          AND {type_condition}
                          AND {value_expr} IN ({placeholders})
                          {" ".join(date_conditions)}
                        """,
                        form_params,
                    )
                    for report_id, source, resolved_cafc_id in cursor.fetchall():
                        add_intel_match(report_id, source, resolved_cafc_id)
                    form_match_sets.append((external_matches, internal_matches))
                    external_matches, internal_matches = set(), set()

                # A matching form already satisfies intel presence and date.
                # Keep the existing date and financial rules for other intel.
                match_other_intel = intel_filter_active and (
                    not form_filters_active or selected_deal_types or any(
                        value is not None for value in (intel_salary_min, intel_salary_max, intel_fee_min, intel_fee_max)
                    )
                )
                if match_other_intel:
                    cursor.execute(
                        f"""
                        SELECT pi.PLAYER_ID, LOWER(pi.DATA_SOURCE), r.CAFC_PLAYER_ID,
                               CAST(pi.DATE_OF_INFORMATION AS DATE), pi.POTENTIAL_DEAL_TYPE, pi.TRANSFER_FEE,
                               pi.EXPECTED_WAGES_MIN, pi.EXPECTED_WAGES_MAX, pi.EXPECTED_WAGES,
                               pi.CURRENT_WAGES_MIN, pi.CURRENT_WAGES_MAX, pi.CURRENT_WAGES
                        {intel_reports_from}
                        """,
                        params,
                    )
                    criteria = dict(
                        date_from=intel_date_from, date_to=intel_date_to, deal_types=selected_deal_types,
                        salary_min=intel_salary_min, salary_max=intel_salary_max,
                        fee_min=intel_fee_min, fee_max=intel_fee_max,
                    )
                    for report_id, source, resolved_cafc_id, *values in cursor.fetchall():
                        if intel_matches(*values, **criteria):
                            add_intel_match(report_id, source, resolved_cafc_id)

                    # Do not infer links from names. Match the recommendation's saved
                    # player link and resolve external aliases to the same CAFC player.
                    rec_ids: List[Union[str, int]] = [f"external_{player_id}" for player_id in sorted(all_player_ids)]
                    rec_ids.extend(f"internal_{player_id}" for player_id in sorted(intel_cafc_ids))
                    rec_placeholders = ", ".join(["%s"] * len(rec_ids))
                    rec_where = f"LOWER(TRIM(pr.LINKED_UNIVERSAL_ID)) IN ({rec_placeholders})"
                    if intel_cafc_ids:
                        canonical_placeholders = ", ".join(["%s"] * len(intel_cafc_ids))
                        rec_where += f" OR r.CAFC_PLAYER_ID IN ({canonical_placeholders})"
                        rec_ids.extend(sorted(intel_cafc_ids))
                    cursor.execute(
                        f"""
                        SELECT TRY_TO_NUMBER(SPLIT_PART(TRIM(pr.LINKED_UNIVERSAL_ID), '_', 2)),
                               LOWER(SPLIT_PART(TRIM(pr.LINKED_UNIVERSAL_ID), '_', 1)), r.CAFC_PLAYER_ID,
                               COALESCE(TRY_TO_DATE(pr.DATE::VARCHAR), CAST(pr.CREATED_AT AS DATE)),
                               pr.POTENTIAL_DEAL_TYPE, pr.TRANSFER_FEE, pr.TRANSFER_FEE_CURRENCY,
                               pr.TRANSFER_FEE_MIN, pr.TRANSFER_FEE_MAX, pr.TRANSFER_FEE_AMOUNT,
                               pr.EXPECTED_WAGES_CURRENCY, pr.EXPECTED_WAGES_MIN, pr.EXPECTED_WAGES_MAX,
                               COALESCE(pr.EXPECTED_WAGES_AMOUNT, TRY_TO_DECIMAL(pr.EXPECTED_WAGES::VARCHAR, 38, 2)),
                               pr.CURRENT_WAGES_CURRENCY, pr.CURRENT_WAGES_MIN, pr.CURRENT_WAGES_MAX,
                               COALESCE(pr.CURRENT_WAGES_AMOUNT, TRY_TO_DECIMAL(pr.CURRENT_WAGES::VARCHAR, 38, 2))
                        FROM {core_table('player_recommendations')} pr
                        LEFT JOIN {core_table('core_player_id_resolutions')} r
                          ON r.SOURCE_SYSTEM = 'IMPECT'
                          AND LOWER(TRIM(pr.LINKED_UNIVERSAL_ID)) = CONCAT('external_', r.SOURCE_PLAYER_ID)
                        WHERE {rec_where}
                        """,
                        rec_ids,
                    )
                    for player_id, source, resolved_cafc_id, *values in cursor.fetchall():
                        if player_id is not None and agent_rec_matches(*values, **criteria):
                            add_intel_match(player_id, source, resolved_cafc_id)

                player_rows = [
                    row for row in player_rows
                    if all(
                        row[2] in external or row[18] in canonical for external, canonical in form_match_sets
                    ) and (
                        not match_other_intel or row[2] in external_matches or row[18] in internal_matches
                    )
                ]
                all_player_ids = {row[2] for row in player_rows if row[2] is not None}
                all_cafc_ids = {row[3] for row in player_rows if row[3] is not None}
            else:
                player_rows = []

        # Get stats for all players in one query
        stats_lookup = {}
        if all_player_ids or all_cafc_ids:
            external_ids_str = ",".join(str(pid) for pid in all_player_ids) if all_player_ids else "NULL"
            internal_ids_str = ",".join(str(cid) for cid in all_cafc_ids) if all_cafc_ids else "NULL"

            archived_filter = "" if include_archived else "AND sr.IS_ARCHIVED = FALSE"
            flag_filter = "" if include_flags else "AND sr.REPORT_TYPE != 'Flag'"

            cursor.execute(
                f"""
                SELECT
                    sr.PLAYER_ID,
                    sr.CAFC_PLAYER_ID,
                    COUNT(*) as report_count,
                    AVG(CASE WHEN sr.PERFORMANCE_SCORE > 0 THEN sr.PERFORMANCE_SCORE ELSE NULL END) as avg_performance_score,
                    COUNT(CASE WHEN UPPER(sr.SCOUTING_TYPE) = 'LIVE' THEN 1 END) as live_reports,
                    COUNT(CASE WHEN UPPER(sr.SCOUTING_TYPE) = 'VIDEO' THEN 1 END) as video_reports,
                    MAX(sr.CREATED_AT) as last_report_date
                FROM {core_table('scout_reports')} sr
                WHERE (sr.PLAYER_ID IN ({external_ids_str}) OR sr.CAFC_PLAYER_ID IN ({internal_ids_str}))
                {archived_filter}
                {flag_filter}
                GROUP BY sr.PLAYER_ID, sr.CAFC_PLAYER_ID
                """
            )

            for stats_row in cursor.fetchall():
                key = (stats_row[0], stats_row[1])
                stats_lookup[key] = {
                    "report_count": stats_row[2],
                    "avg_performance_score": round(stats_row[3], 1) if stats_row[3] else None,
                    "live_reports": stats_row[4],
                    "video_reports": stats_row[5],
                    "last_report_date": stats_row[6],
                }

        intel_stats_lookup = {}  # agent recommendation counts, keyed by list (player_id, cafc_player_id)
        intel_count_by_player_id = {}
        intel_count_by_cafc_id = {}
        if all_player_ids or all_cafc_ids:
            intel_conditions = []
            intel_params = []

            if all_player_ids:
                external_ids = list(all_player_ids)
                placeholders = ", ".join(["%s"] * len(external_ids))
                intel_conditions.append(f"pi.PLAYER_ID IN ({placeholders})")
                intel_params.extend(external_ids)

            if all_cafc_ids:
                internal_ids = list(all_cafc_ids)
                placeholders = ", ".join(["%s"] * len(internal_ids))
                intel_conditions.append(f"r.cafc_player_id IN ({placeholders})")
                intel_params.extend(internal_ids)

            if intel_conditions:
                # Count intel reports from player_information table, joined to the
                # identity-resolution view for CAFC_PLAYER_ID (CORE.PLAYER_INFORMATION
                # has no such column of its own).
                cursor.execute(
                    f"""
                    SELECT
                        pi.PLAYER_ID,
                        r.cafc_player_id AS CAFC_PLAYER_ID,
                        COUNT(DISTINCT pi.ID) as intel_reports_count,
                        GROUPING(pi.PLAYER_ID) AS counted_by_cafc_id
                    FROM {core_table('player_information')} pi
                    LEFT JOIN {core_table('core_player_id_resolutions')} r
                      ON r.source_system = 'IMPECT' AND r.source_player_id = pi.PLAYER_ID::varchar
                    WHERE {" OR ".join(intel_conditions)}
                    GROUP BY GROUPING SETS ((pi.PLAYER_ID), (r.cafc_player_id))
                    """,
                    intel_params,
                )

                # Count by each ID on its own rather than by the (PLAYER_ID,
                # CAFC_PLAYER_ID) pair: the resolution join fills in a
                # cafc_player_id for most intel rows, but list items are usually
                # keyed by PLAYER_ID alone (CAFC_PLAYER_ID NULL), so an exact pair
                # match silently dropped nearly every internal intel count.
                # DISTINCT keeps a report counted once even if its IMPECT ID
                # resolves to more than one CAFC ID.
                for intel_row in cursor.fetchall():
                    intel_pid, intel_cafc_id, intel_count, counted_by_cafc_id = intel_row[0], intel_row[1], intel_row[2] or 0, intel_row[3]
                    if counted_by_cafc_id:
                        if intel_cafc_id is not None:
                            intel_count_by_cafc_id[intel_cafc_id] = intel_count
                    elif intel_pid is not None:
                        intel_count_by_player_id[intel_pid] = intel_count

                # Add counts from agent recommendations
                # Query player_recommendations directly using LINKED_UNIVERSAL_ID (backfilled)
                try:
                    if all_player_ids or all_cafc_ids:
                        # Build universal_id strings for all players
                        universal_ids = []
                        if all_player_ids:
                            universal_ids.extend([f"external_{pid}" for pid in all_player_ids])
                        if all_cafc_ids:
                            universal_ids.extend([f"internal_{cid}" for cid in all_cafc_ids])

                        if universal_ids:
                            placeholders = ", ".join(["%s"] * len(universal_ids))
                            cursor.execute(
                                f"""
                                SELECT LINKED_UNIVERSAL_ID, COUNT(*) as rec_count
                                FROM {core_table('player_recommendations')}
                                WHERE LINKED_UNIVERSAL_ID IN ({placeholders})
                                GROUP BY LINKED_UNIVERSAL_ID
                                """,
                                universal_ids,
                            )

                            for rec_row in cursor.fetchall():
                                linked_universal_id = rec_row[0]
                                count = rec_row[1] or 0

                                # Parse universal_id to get the player key
                                if linked_universal_id and linked_universal_id.startswith("external_"):
                                    player_id = int(linked_universal_id.replace("external_", ""))
                                    if player_id in player_id_to_key:
                                        key = player_id_to_key[player_id]
                                        intel_stats_lookup[key] = intel_stats_lookup.get(key, 0) + count
                                elif linked_universal_id and linked_universal_id.startswith("internal_"):
                                    cafc_player_id = int(linked_universal_id.replace("internal_", ""))
                                    if cafc_player_id in cafc_id_to_key:
                                        key = cafc_id_to_key[cafc_player_id]
                                        intel_stats_lookup[key] = intel_stats_lookup.get(key, 0) + count
                except Exception as e:
                    # Don't let recommendation counting errors break the whole list
                    logging.warning(f"Could not count agent recommendations: {e}")
                    import traceback
                    print(f"DEBUG: Exception in recommendation counting: {traceback.format_exc()}")

        # Squad changes are optional enrichment: older deployments may not have
        # SQUAD_CHANGE_LOG, or may use a different column naming convention. A
        # schema mismatch must never prevent the lists page from loading.
        squad_change_lookup = {}
        squad_change_name_lookup = {}
        if all_player_ids or all_cafc_ids:
            try:
                cursor.execute("SHOW TABLES LIKE 'SQUAD_CHANGE_LOG' IN SCHEMA")
                if cursor.fetchone():
                    cursor.execute("DESCRIBE TABLE squad_change_log")
                    squad_change_columns = {str(row[0]).upper(): str(row[0]) for row in cursor.fetchall()}
                else:
                    squad_change_columns = {}

                def squad_change_column(*candidates):
                    return next((squad_change_columns[name] for name in candidates if name in squad_change_columns), None)

                external_id_column = squad_change_column("PLAYER_ID", "PLAYERID", "EXTERNAL_PLAYER_ID")
                internal_id_column = squad_change_column("CAFC_PLAYER_ID", "INTERNAL_PLAYER_ID")
                player_name_column = squad_change_column("PLAYER_NAME", "PLAYERNAME", "NAME")
                old_squad_column = squad_change_column("OLD_SQUAD", "OLD_SQUADNAME", "OLD_SQUAD_NAME", "PREVIOUS_SQUAD", "FROM_SQUAD")
                new_squad_column = squad_change_column("NEW_SQUAD", "NEW_SQUADNAME", "NEW_SQUAD_NAME", "CURRENT_SQUAD", "TO_SQUAD")
                changed_at_column = squad_change_column("DETECTED_AT", "CHANGED_AT", "CHANGE_DATE", "CHANGED_DATE", "SQUAD_CHANGE_DATE", "SQUAD_CHANGE_TIMESTAMP", "TRANSFER_DATE", "CREATED_AT")

                if old_squad_column and new_squad_column and changed_at_column and (external_id_column or internal_id_column or player_name_column):
                    squad_conditions = []
                    squad_params = []
                    if external_id_column and all_player_ids:
                        external_ids = ", ".join(str(player_id) for player_id in all_player_ids)
                        squad_conditions.append(f"scl.{external_id_column} IN ({external_ids})")
                    if internal_id_column and all_cafc_ids:
                        internal_ids = ", ".join(str(player_id) for player_id in all_cafc_ids)
                        squad_conditions.append(f"scl.{internal_id_column} IN ({internal_ids})")
                    if player_name_column and player_name_to_key:
                        name_placeholders = ", ".join(["%s"] * len(player_name_to_key))
                        squad_conditions.append(f"UPPER(TRIM(scl.{player_name_column})) IN ({name_placeholders})")
                        squad_params.extend(name.upper() for name in player_name_to_key)

                    if squad_conditions:
                        external_select = f"scl.{external_id_column}" if external_id_column else "NULL"
                        internal_select = f"scl.{internal_id_column}" if internal_id_column else "NULL"
                        name_select = f"scl.{player_name_column}" if player_name_column else "NULL"
                        cursor.execute(
                            f"""
                            SELECT {external_select}, {internal_select}, {name_select},
                                   scl.{old_squad_column}, scl.{new_squad_column}, scl.{changed_at_column}
                            FROM squad_change_log scl
                            WHERE ({' OR '.join(squad_conditions)})
                              AND scl.{changed_at_column} >= DATEADD(day, -7, CURRENT_TIMESTAMP())
                            QUALIFY ROW_NUMBER() OVER (
                                PARTITION BY {external_select}, {internal_select}, {name_select}
                                ORDER BY scl.{changed_at_column} DESC
                            ) = 1
                            """,
                            squad_params,
                        )
                        for change_row in cursor.fetchall():
                            change_key = (change_row[0], change_row[1])
                            change_data = {
                                "old_squad": change_row[3],
                                "new_squad": change_row[4],
                                "changed_at": change_row[5].isoformat() if change_row[5] else None,
                            }
                            if change_row[0] is not None or change_row[1] is not None:
                                squad_change_lookup[change_key] = change_data
                            if change_row[2]:
                                squad_change_name_lookup[str(change_row[2]).strip().casefold()] = change_data
                elif squad_change_columns:
                    logging.warning("SQUAD_CHANGE_LOG has no supported player/squad/date column combination")
            except Exception as squad_change_error:
                logging.warning(f"Could not enrich lists with recent squad changes: {squad_change_error}")

        # GBE / ESC pills from FMDB, one batched read for every row; never fails the list.
        eligibility_lookup = {}
        if fmdb_eligibility.enabled:
            try:
                eligibility_lookup = fmdb_eligibility.for_players(
                    cursor,
                    {fmdb_eligibility.row_key(row[3], row[2] if row[16] == "external" else None) for row in player_rows},
                )
            except Exception as eligibility_error:
                logging.warning(f"Could not enrich lists with GBE/ESC eligibility: {eligibility_error}")

        score_set = None
        if performance_scores:
            score_set = {
                int(x) for x in performance_scores.split(",") if x.strip().isdigit()
            }

        recency_cutoff = None
        if recency_months is not None:
            today = date.today()
            month_index = today.year * 12 + (today.month - 1) - recency_months
            year, month = divmod(month_index, 12)
            month += 1
            day = min(today.day, calendar.monthrange(year, month)[1])
            recency_cutoff = datetime(year, month, day)

        # Build player data and attach to lists
        for row in player_rows:
            list_id = row[0]
            if list_id not in lists_data:
                continue

            player_id = row[2]
            cafc_player_id = row[3]
            data_source = row[16]

            # Get stats
            stats = stats_lookup.get((player_id, cafc_player_id), {
                "report_count": 0,
                "avg_performance_score": None,
                "live_reports": 0,
                "video_reports": 0,
                "last_report_date": None,
            })
            # Internal intel: match on PLAYER_ID when the list item has one
            # (covers every resolved CAFC ID too), else on CAFC_PLAYER_ID.
            if player_id is not None:
                internal_intel_count = intel_count_by_player_id.get(player_id, 0)
            else:
                internal_intel_count = intel_count_by_cafc_id.get(cafc_player_id, 0)
            intel_reports_count = internal_intel_count + intel_stats_lookup.get((player_id, cafc_player_id), 0)

            # Apply filters based on stats
            # Performance score filter
            if not score_in_range(stats["avg_performance_score"], min_score, max_score):
                continue
            # Specific scores (can be non-contiguous, e.g. 5 and 9): a player
            # matches when their average rounds to one of the selected scores
            if score_set is not None:
                avg = stats["avg_performance_score"]
                if avg is None or int(float(avg) + 0.5) not in score_set:
                    continue

            # Data score filter: compares the whole number shown in the table
            data_score = data_scores.list_score(row[17])
            if not score_in_range(
                math.floor(data_score["value"] + 0.5) if data_score else None,
                min_data_score,
                max_data_score,
            ):
                continue
            # CAFC Style filter: the same whole number, from the style score the data score carries
            style = data_score.get("cafc") if data_score else None
            if not score_in_range(
                math.floor(style["value"] + 0.5) if style else None,
                min_style_score,
                max_style_score,
            ):
                continue
            # Physical filter: the same whole number, from the physical score the data score carries; a player with
            # too few full games has no score, so he drops out once a bound is set
            physical = data_score.get("physical") if data_score else None
            if not score_in_range(
                math.floor(physical["value"] + 0.5) if physical and physical["value"] is not None else None,
                min_physical_score,
                max_physical_score,
            ):
                continue

            # Report count filter
            if min_reports is not None and stats["report_count"] < min_reports:
                continue
            if max_reports is not None and stats["report_count"] > max_reports:
                continue

            # Recency filter (calendar months back from today)
            if recency_months is not None:
                last_report = stats["last_report_date"]
                if last_report is None:
                    continue
                if last_report.tzinfo is not None:
                    last_report = last_report.replace(tzinfo=None)
                if last_report < recency_cutoff:
                    continue

            # Date added to the list (inclusive on both ends)
            if added_from is not None or added_to is not None:
                added_on = row[7].date() if isinstance(row[7], datetime) else row[7]
                if added_on is None:
                    continue
                if added_from is not None and added_on < added_from:
                    continue
                if added_to is not None and added_on > added_to:
                    continue

            # Determine universal_id
            if data_source == "internal" or (cafc_player_id and not player_id):
                universal_id = f"internal_{cafc_player_id}"
            else:
                universal_id = f"external_{player_id}"

            player_obj = {
                "item_id": row[1],
                "player_id": player_id,
                "cafc_player_id": cafc_player_id,
                "universal_id": universal_id,
                "display_order": row[4],
                "notes": row[5],
                "added_by": row[6],
                "created_at": row[7].isoformat() if row[7] else None,
                "stage": row[8] or "Stage 1",
                "player_name": row[9],
                "first_name": row[10],
                "last_name": row[11],
                "position": row[12],
                "squad_name": row[13],
                "age": row[14],
                "added_by_username": row[15],
                "report_count": stats["report_count"],
                "avg_performance_score": stats["avg_performance_score"],
                "live_reports": stats["live_reports"],
                "video_reports": stats["video_reports"],
                "last_report_date": stats["last_report_date"].isoformat() if stats["last_report_date"] else None,
                "intel_reports_count": intel_reports_count,
                "club_move": get_club_move(row[17], category),
                "data_score": data_score,
                "eligibility": eligibility_lookup.get(
                    fmdb_eligibility.row_key(cafc_player_id, player_id if data_source == "external" else None)),
                "recent_squad_change": squad_change_lookup.get((player_id, cafc_player_id))
                or squad_change_name_lookup.get(str(row[9] or "").strip().casefold()),
            }

            lists_data[list_id]["players"].append(player_obj)

        # Calculate aggregates for each list
        for list_id, list_obj in lists_data.items():
            list_obj["player_count"] = len(list_obj["players"])

            scores = [p["avg_performance_score"] for p in list_obj["players"] if p["avg_performance_score"]]
            if scores:
                list_obj["avg_performance_score"] = round(sum(scores) / len(scores), 1)

        result = {"lists": list(lists_data.values()), "total": len(lists_data)}
        return result

    except Exception as e:
        logging.exception(e)
        raise HTTPException(status_code=500, detail=f"Error fetching lists with details: {e}")
    finally:
        if conn:
            conn.close()


@app.get("/player-lists/flags")
@offload_read
def get_player_list_flags(current_user: User = Depends(get_current_user)):
    """Get shared favorite/decision markers for players on internal lists.

    These are shared across every user with list access (not per-account), so
    everyone sees the same favorites/decisions. Requires the PLAYER_LIST_FLAGS
    table (see migrations/create_player_list_flags_table.sql).
    """
    if current_user.role not in [ROLE_ADMIN, ROLE_SENIOR_MANAGER]:
        raise HTTPException(
            status_code=403, detail="Only admins and senior managers can view lists"
        )

    conn = None
    try:
        conn = get_snowflake_connection()
        cursor = conn.cursor()
        cursor.execute(
            f"""
            SELECT f.UNIVERSAL_ID, f.IS_FAVORITE, f.IS_DECISION,
                   f.FAVORITED_AT,
                   NULLIF(TRIM(CONCAT(COALESCE(u.FIRSTNAME, ''), ' ', COALESCE(u.LASTNAME, ''))), '') AS FAVORITED_BY_NAME
            FROM {core_table('player_list_flags')} f
            LEFT JOIN {core_table('users')} u ON f.FAVORITED_BY = u.ID
            WHERE f.IS_FAVORITE = TRUE OR f.IS_DECISION = TRUE
            """
        )
        favorites = []
        decisions = []
        favorite_details = {}
        for universal_id, is_favorite, is_decision, favorited_at, favorited_by in cursor.fetchall():
            if is_favorite:
                favorites.append(universal_id)
                favorite_details[universal_id] = {
                    "favorited_at": favorited_at.isoformat() if favorited_at else None,
                    "favorited_by": favorited_by,
                }
            if is_decision:
                decisions.append(universal_id)
        return {"favorites": favorites, "decisions": decisions, "favorite_details": favorite_details}
    except Exception as e:
        logging.exception(e)
        raise HTTPException(status_code=500, detail=f"Error fetching list flags: {e}")
    finally:
        if conn:
            conn.close()


@app.put("/player-lists/flags/{universal_id}")
async def update_player_list_flag(
    universal_id: str,
    payload: PlayerListFlagUpdate,
    current_user: User = Depends(get_current_user),
):
    """Set the shared favorite/decision marker for a player.

    Shared across every user with list access — a favorite/decision set by one
    admin/senior manager is visible to all of them, unlike the previous
    per-account (localStorage) behaviour.
    """
    if current_user.role not in [ROLE_ADMIN, ROLE_SENIOR_MANAGER]:
        raise HTTPException(
            status_code=403, detail="Only admins and senior managers can update lists"
        )

    if payload.is_favorite is None and payload.is_decision is None:
        raise HTTPException(status_code=400, detail="No flag provided to update")

    conn = None
    try:
        conn = get_snowflake_connection()
        cursor = conn.cursor()

        # Ensure a row exists for this player (no-op if already present)
        cursor.execute(
            f"""
            MERGE INTO {core_table('player_list_flags')} target
            USING (SELECT %s AS UNIVERSAL_ID) source
            ON target.UNIVERSAL_ID = source.UNIVERSAL_ID
            WHEN NOT MATCHED THEN INSERT (UNIVERSAL_ID, IS_FAVORITE, IS_DECISION)
            VALUES (source.UNIVERSAL_ID, FALSE, FALSE)
            """,
            (universal_id,),
        )

        set_clauses = ["UPDATED_AT = CURRENT_TIMESTAMP"]
        params: List[Any] = []
        if payload.is_favorite is not None:
            set_clauses.extend(["IS_FAVORITE = %s", "FAVORITED_BY = %s", "FAVORITED_AT = %s"])
            params.extend([
                payload.is_favorite,
                current_user.id if payload.is_favorite else None,
                datetime.now() if payload.is_favorite else None,
            ])
        if payload.is_decision is not None:
            set_clauses.extend(["IS_DECISION = %s", "DECISION_BY = %s", "DECISION_AT = %s"])
            params.extend([
                payload.is_decision,
                current_user.id if payload.is_decision else None,
                datetime.now() if payload.is_decision else None,
            ])

        params.append(universal_id)
        cursor.execute(
            f"UPDATE {core_table('player_list_flags')} SET {', '.join(set_clauses)} WHERE UNIVERSAL_ID = %s",
            params,
        )
        conn.commit()

        cursor.execute(
            f"""SELECT f.IS_FAVORITE, f.IS_DECISION, f.FAVORITED_AT,
                   NULLIF(TRIM(CONCAT(COALESCE(u.FIRSTNAME, ''), ' ', COALESCE(u.LASTNAME, ''))), '') AS FAVORITED_BY_NAME
            FROM {core_table('player_list_flags')} f
            LEFT JOIN {core_table('users')} u ON f.FAVORITED_BY = u.ID
            WHERE f.UNIVERSAL_ID = %s""",
            (universal_id,),
        )
        row = cursor.fetchone()
        return {
            "universal_id": universal_id,
            "is_favorite": bool(row[0]) if row else False,
            "is_decision": bool(row[1]) if row else False,
            "favorite_details": {
                "favorited_at": row[2].isoformat() if row and row[2] else None,
                "favorited_by": row[3] if row else None,
            } if row and row[0] else None,
        }
    except HTTPException:
        raise
    except Exception as e:
        if conn:
            conn.rollback()
        logging.exception(e)
        raise HTTPException(status_code=500, detail=f"Error updating list flag: {e}")
    finally:
        if conn:
            conn.close()


@app.get("/player-lists/{list_id}")
@offload_read
def get_player_list_detail(
    list_id: int,
    include_archived: bool = False,
    include_flags: bool = False,  # Include flag reports in counts (default: exclude)
    current_user: User = Depends(get_current_user)
):
    """Get a specific player list with enriched player data"""
    if current_user.role not in [ROLE_ADMIN, ROLE_SENIOR_MANAGER]:
        raise HTTPException(
            status_code=403, detail="Only admins and senior managers can view lists"
        )

    conn = None
    try:
        conn = get_snowflake_connection()
        cursor = conn.cursor()

        ensure_player_lists_category_column(cursor)

        # Add STAGE column if it doesn't exist (migration)
        try:
            cursor.execute("DESCRIBE TABLE player_list_items")
            columns = cursor.fetchall()
            column_names = [col[0] for col in columns]
            if "STAGE" not in column_names:
                cursor.execute(
                    """
                    ALTER TABLE player_list_items
                    ADD COLUMN STAGE VARCHAR(100) DEFAULT 'Stage 1'
                    """
                )
                conn.commit()
                logging.info("Added STAGE column to player_list_items table")
        except Exception as e:
            logging.debug(f"STAGE column may already exist: {e}")

        # Get list metadata
        cursor.execute(
            f"""
            SELECT ID, LIST_NAME, DESCRIPTION, USER_ID, CREATED_AT, UPDATED_AT, LIST_CATEGORY
            FROM {core_table('player_lists')}
            WHERE ID = %s
        """,
            (list_id,),
        )

        list_row = cursor.fetchone()
        if not list_row:
            raise HTTPException(status_code=404, detail="List not found")

        list_data = {
            "id": list_row[0],
            "list_name": list_row[1],
            "description": list_row[2],
            "user_id": list_row[3],
            "created_at": list_row[4].isoformat() if list_row[4] else None,
            "updated_at": list_row[5].isoformat() if list_row[5] else None,
        }

        # OPTIMIZED: Get all player stats in ONE query instead of N queries
        # First, get all players in the list
        cursor.execute(
            f"""
            SELECT
                pli.ID,
                pli.PLAYER_ID,
                pli.CAFC_PLAYER_ID,
                pli.DISPLAY_ORDER,
                pli.NOTES,
                pli.ADDED_BY,
                pli.CREATED_AT,
                p.PLAYERNAME,
                p.FIRSTNAME,
                p.LASTNAME,
                p.POSITION,
                p.SQUADNAME,
                p.BIRTHDATE,
                u.USERNAME,
                pli.STAGE,
                COALESCE(pli.PLAYER_ID, p.PLAYERID, club_identity.external_player_id) AS CLUB_MOVE_PLAYER_ID
            FROM {core_table('player_list_items')} pli
            LEFT JOIN {read_table('players')} p ON (
                pli.PLAYER_ID = p.PLAYERID OR
                pli.CAFC_PLAYER_ID = p.CAFC_PLAYER_ID
            )
            LEFT JOIN (
                SELECT cafc_player_id, MIN(TRY_TO_NUMBER(source_player_id)) AS external_player_id
                FROM {core_table('core_player_id_resolutions')}
                WHERE source_system = 'IMPECT'
                GROUP BY cafc_player_id
                HAVING COUNT(DISTINCT source_player_id) = 1
            ) club_identity ON club_identity.cafc_player_id = pli.CAFC_PLAYER_ID
            LEFT JOIN {core_table('users')} u ON pli.ADDED_BY = u.ID
            WHERE pli.LIST_ID = %s
            ORDER BY pli.DISPLAY_ORDER ASC, pli.CREATED_AT DESC
        """,
            (list_id,),
        )

        player_rows = cursor.fetchall()

        # OPTIMIZED: Fetch stats for ALL players in a single query
        # Build a stats lookup dictionary
        stats_lookup = {}
        if player_rows:
            # Get all external player IDs and internal player IDs
            external_ids = [row[1] for row in player_rows if row[1]]
            internal_ids = [row[2] for row in player_rows if row[2]]

            if external_ids or internal_ids:
                # Build dynamic query to get stats for all players at once
                conditions = []
                params = []

                if external_ids:
                    placeholders = ', '.join(['%s'] * len(external_ids))
                    conditions.append(f"sr.PLAYER_ID IN ({placeholders})")
                    params.extend(external_ids)

                if internal_ids:
                    placeholders = ', '.join(['%s'] * len(internal_ids))
                    conditions.append(f"sr.CAFC_PLAYER_ID IN ({placeholders})")
                    params.extend(internal_ids)

                where_clause = ' OR '.join(conditions)
                archived_filter = "" if include_archived else "AND sr.IS_ARCHIVED = FALSE"
                flag_filter = "" if include_flags else "AND sr.REPORT_TYPE != 'Flag'"

                cursor.execute(
                    f"""
                    SELECT
                        sr.PLAYER_ID,
                        sr.CAFC_PLAYER_ID,
                        COUNT(*) as report_count,
                        AVG(sr.PERFORMANCE_SCORE) as avg_performance_score,
                        COUNT(CASE WHEN UPPER(sr.SCOUTING_TYPE) = 'LIVE' THEN 1 END) as live_reports,
                        COUNT(CASE WHEN UPPER(sr.SCOUTING_TYPE) = 'VIDEO' THEN 1 END) as video_reports
                    FROM {core_table('scout_reports')} sr
                    WHERE ({where_clause})
                      AND sr.PERFORMANCE_SCORE IS NOT NULL
                      AND sr.PERFORMANCE_SCORE > 0
                      {archived_filter}
                      {flag_filter}
                    GROUP BY sr.PLAYER_ID, sr.CAFC_PLAYER_ID
                """,
                    params,
                )

                # Build lookup dictionary: key is (player_id, cafc_player_id)
                for stats_row in cursor.fetchall():
                    key = (stats_row[0], stats_row[1])
                    stats_lookup[key] = {
                        'report_count': stats_row[2] or 0,
                        'avg_score': round(stats_row[3], 1) if stats_row[3] else None,
                        'live_reports': stats_row[4] or 0,
                        'video_reports': stats_row[5] or 0
                    }

        # Now process all players using the pre-fetched stats
        players = []
        for row in player_rows:
            player_id = row[1]
            cafc_player_id = row[2]

            # Calculate age from birthdate
            age = None
            if row[12]:
                birthdate = row[12]
                today = datetime.today()
                age = (
                    today.year
                    - birthdate.year
                    - ((today.month, today.day) < (birthdate.month, birthdate.day))
                )

            # OPTIMIZED: Look up stats from pre-fetched dictionary
            stats_key = (player_id, cafc_player_id)
            stats = stats_lookup.get(stats_key, {
                'report_count': 0,
                'avg_score': None,
                'live_reports': 0,
                'video_reports': 0
            })

            # Build universal ID
            if cafc_player_id:
                universal_id = f"internal_{cafc_player_id}"
            else:
                universal_id = f"external_{player_id}"

            players.append(
                {
                    "item_id": row[0],
                    "player_id": player_id,
                    "cafc_player_id": cafc_player_id,
                    "universal_id": universal_id,
                    "display_order": row[3],
                    "notes": row[4],
                    "added_by": row[5],
                    "created_at": row[6].isoformat() if row[6] else None,
                    "player_name": row[7],
                    "first_name": row[8],
                    "last_name": row[9],
                    "position": row[10],
                    "squad_name": row[11],
                    "age": age,
                    "added_by_username": row[13],
                    "stage": row[14] or "Stage 1",
                    "club_move": get_club_move(row[15], list_row[6] or "first_team"),
                    "report_count": stats['report_count'],
                    "avg_performance_score": stats['avg_score'],
                    "live_reports": stats['live_reports'],
                    "video_reports": stats['video_reports'],
                }
            )

        list_data["players"] = players

        return list_data

    except HTTPException:
        raise
    except Exception as e:
        logging.exception(e)
        raise HTTPException(status_code=500, detail=f"Error fetching list: {e}")
    finally:
        if conn:
            conn.close()


@app.put("/player-lists/{list_id}")
async def update_player_list(
    list_id: int,
    list_data: PlayerListUpdate,
    current_user: User = Depends(get_current_user),
):
    """Update a player list (admin/manager only)"""
    if current_user.role not in [ROLE_ADMIN, ROLE_SENIOR_MANAGER]:
        raise HTTPException(
            status_code=403, detail="Only admins and senior managers can update lists"
        )

    conn = None
    try:
        conn = get_snowflake_connection()
        cursor = conn.cursor()

        # Check if list exists
        cursor.execute(f"SELECT ID FROM {core_table('player_lists')} WHERE ID = %s", (list_id,))
        if not cursor.fetchone():
            raise HTTPException(status_code=404, detail="List not found")

        # Build update query dynamically
        update_fields = []
        params = []

        if list_data.list_name is not None:
            update_fields.append("LIST_NAME = %s")
            params.append(list_data.list_name)

        if list_data.description is not None:
            update_fields.append("DESCRIPTION = %s")
            params.append(list_data.description)

        if not update_fields:
            return {"message": "No fields to update"}

        update_fields.append("UPDATED_AT = %s")
        params.append(datetime.utcnow())

        params.append(list_id)

        cursor.execute(
            f"""
            UPDATE {core_table('player_lists')}
            SET {', '.join(update_fields)}
            WHERE ID = %s
        """,
            params,
        )

        conn.commit()

        # Invalidate cache after updating list
        invalidate_cache("player_lists_all")

        return {"message": "List updated successfully"}

    except HTTPException:
        raise
    except Exception as e:
        if conn:
            conn.rollback()
        logging.exception(e)
        raise HTTPException(status_code=500, detail=f"Error updating list: {e}")
    finally:
        if conn:
            conn.close()


@app.delete("/player-lists/{list_id}")
async def delete_player_list(
    list_id: int, current_user: User = Depends(get_current_user)
):
    """Delete a player list (admin/manager only)"""
    if current_user.role not in [ROLE_ADMIN, ROLE_SENIOR_MANAGER]:
        raise HTTPException(
            status_code=403, detail="Only admins and senior managers can delete lists"
        )

    conn = None
    try:
        conn = get_snowflake_connection()
        cursor = conn.cursor()

        # Check if list exists
        cursor.execute(f"SELECT ID FROM {core_table('player_lists')} WHERE ID = %s", (list_id,))
        if not cursor.fetchone():
            raise HTTPException(status_code=404, detail="List not found")

        # Delete all items in the list first
        cursor.execute(f"DELETE FROM {core_table('player_list_items')} WHERE LIST_ID = %s", (list_id,))

        # Delete the list
        cursor.execute(f"DELETE FROM {core_table('player_lists')} WHERE ID = %s", (list_id,))

        conn.commit()

        # Invalidate cache after deleting list
        invalidate_cache("player_lists_all")

        return {"message": "List deleted successfully"}

    except HTTPException:
        raise
    except Exception as e:
        if conn:
            conn.rollback()
        logging.exception(e)
        raise HTTPException(status_code=500, detail=f"Error deleting list: {e}")
    finally:
        if conn:
            conn.close()


@app.post("/player-lists/{list_id}/players")
async def add_player_to_list(
    list_id: int,
    player_data: PlayerListAddPlayer,
    current_user: User = Depends(get_current_user),
):
    """Add a player to a list (admin/manager only)"""
    if current_user.role not in [ROLE_ADMIN, ROLE_SENIOR_MANAGER]:
        raise HTTPException(
            status_code=403, detail="Only admins and senior managers can add players to lists"
        )

    if not player_data.player_id and not player_data.cafc_player_id:
        raise HTTPException(
            status_code=400, detail="Either player_id or cafc_player_id is required"
        )

    # Validate reason for Stage 1 entry
    if player_data.reason not in STAGE_1_REASONS:
        raise HTTPException(
            status_code=400,
            detail=f"Invalid reason. Must be one of: {', '.join(STAGE_1_REASONS)}"
        )

    # Auto-advance to Stage 2 for Live/Video Scouting reasons
    if player_data.reason in STAGE_2_AUTO_ADVANCE_REASONS:
        player_data.stage = "Stage 2"

    conn = None
    try:
        conn = get_snowflake_connection()
        cursor = conn.cursor()

        ensure_player_stage_history_table(cursor)

        # Check if list exists
        cursor.execute(f"SELECT ID FROM {core_table('player_lists')} WHERE ID = %s", (list_id,))
        if not cursor.fetchone():
            raise HTTPException(status_code=404, detail="List not found")

        # Check if player already in list
        if player_data.player_id:
            cursor.execute(
                f"""
                SELECT ID FROM {core_table('player_list_items')}
                WHERE LIST_ID = %s AND PLAYER_ID = %s
            """,
                (list_id, player_data.player_id),
            )
        else:
            cursor.execute(
                f"""
                SELECT ID FROM {core_table('player_list_items')}
                WHERE LIST_ID = %s AND CAFC_PLAYER_ID = %s
            """,
                (list_id, player_data.cafc_player_id),
            )

        if cursor.fetchone():
            raise HTTPException(
                status_code=400, detail="Player already in this list"
            )

        # Get max display order
        cursor.execute(
            f"""
            SELECT COALESCE(MAX(DISPLAY_ORDER), 0)
            FROM {core_table('player_list_items')}
            WHERE LIST_ID = %s
        """,
            (list_id,),
        )
        max_order = cursor.fetchone()[0]

        # Add player to list
        cursor.execute(
            f"""
            INSERT INTO {core_table('player_list_items')}
            (LIST_ID, PLAYER_ID, CAFC_PLAYER_ID, DISPLAY_ORDER, NOTES, ADDED_BY, STAGE)
            VALUES (%s, %s, %s, %s, %s, %s, %s)
        """,
            (
                list_id,
                player_data.player_id,
                player_data.cafc_player_id,
                max_order + 1,
                player_data.notes,
                current_user.id,
                player_data.stage or "Stage 1",
            ),
        )
        record_list_item_canonical_key(cursor, list_id, player_data.player_id, player_data.cafc_player_id)

        # Get the ID of the newly created list item
        cursor.execute(
            f"""
            SELECT ID FROM {core_table('player_list_items')}
            WHERE LIST_ID = %s
            ORDER BY CREATED_AT DESC LIMIT 1
        """,
            (list_id,),
        )
        list_item_id = cursor.fetchone()[0]

        # Insert stage history record for initial addition
        insert_player_stage_history_record(
            cursor=cursor,
            list_item_id=list_item_id,
            list_id=list_id,
            player_id=player_data.player_id or player_data.cafc_player_id,
            old_stage=None,
            new_stage=player_data.stage or "Stage 1",
            reason=player_data.reason,
            description=player_data.description,
            changed_by=current_user.id,
        )

        # Update list timestamp
        cursor.execute(
            f"""
            UPDATE {core_table('player_lists')}
            SET UPDATED_AT = %s
            WHERE ID = %s
        """,
            (datetime.utcnow(), list_id),
        )

        conn.commit()

        # Invalidate cache after adding player
        invalidate_cache("player_lists_all")

        return {"message": "Player added to list successfully"}

    except HTTPException:
        raise
    except Exception as e:
        if conn:
            conn.rollback()
        logging.exception(e)
        raise HTTPException(status_code=500, detail=f"Error adding player: {e}")
    finally:
        if conn:
            conn.close()


@app.delete("/player-lists/{list_id}/players/{item_id}")
async def remove_player_from_list(
    list_id: int, item_id: int, current_user: User = Depends(get_current_user)
):
    """Remove a player from a list (admin/senior manager only)"""
    if current_user.role not in [ROLE_ADMIN, ROLE_SENIOR_MANAGER]:
        raise HTTPException(
            status_code=403,
            detail="Only admins and senior managers can remove players from lists",
        )

    conn = None
    try:
        conn = get_snowflake_connection()
        cursor = conn.cursor()

        # Check if item exists
        cursor.execute(
            f"""
            SELECT ID FROM {core_table('player_list_items')}
            WHERE ID = %s AND LIST_ID = %s
        """,
            (item_id, list_id),
        )
        if not cursor.fetchone():
            raise HTTPException(status_code=404, detail="Player not found in list")

        # Delete the item
        cursor.execute(f"DELETE FROM {core_table('player_list_items')} WHERE ID = %s", (item_id,))

        # Update list timestamp
        cursor.execute(
            f"""
            UPDATE {core_table('player_lists')}
            SET UPDATED_AT = %s
            WHERE ID = %s
        """,
            (datetime.utcnow(), list_id),
        )

        conn.commit()

        # Invalidate cache after removing player
        invalidate_cache("player_lists_all")

        return {"message": "Player removed from list successfully"}

    except HTTPException:
        raise
    except Exception as e:
        if conn:
            conn.rollback()
        logging.exception(e)
        raise HTTPException(status_code=500, detail=f"Error removing player: {e}")
    finally:
        if conn:
            conn.close()


@app.post("/player-lists/{list_id}/players/{item_id}/move")
async def move_player_between_lists(
    list_id: int,
    item_id: int,
    move_data: PlayerListMove,
    current_user: User = Depends(get_current_user),
):
    """Move one player membership to another list in the same shortlist."""
    if current_user.role not in [ROLE_ADMIN, ROLE_SENIOR_MANAGER]:
        raise HTTPException(
            status_code=403,
            detail="Only admins and senior managers can move players between lists",
        )
    if move_data.destination_list_id == list_id:
        raise HTTPException(status_code=400, detail="Choose a different destination list")

    conn = None
    try:
        conn = get_snowflake_connection()
        cursor = conn.cursor()
        ensure_player_stage_history_table(cursor)
        ensure_player_lists_category_column(cursor)

        cursor.execute(
            f"""
            SELECT pli.PLAYER_ID, pli.CAFC_PLAYER_ID, pli.STAGE, pli.NOTES, pl.LIST_NAME,
                   COALESCE(pl.LIST_CATEGORY, 'first_team')
            FROM {core_table('player_list_items')} pli
            JOIN {core_table('player_lists')} pl ON pl.ID = pli.LIST_ID
            WHERE pli.ID = %s AND pli.LIST_ID = %s
            """,
            (item_id, list_id),
        )
        source = cursor.fetchone()
        if not source:
            raise HTTPException(status_code=404, detail="Player not found in source list")

        player_id, cafc_player_id, stage, notes, source_name, source_category = source
        cursor.execute(
            f"""
            SELECT LIST_NAME, COALESCE(LIST_CATEGORY, 'first_team')
            FROM {core_table('player_lists')} WHERE ID = %s
            """,
            (move_data.destination_list_id,),
        )
        destination = cursor.fetchone()
        if not destination:
            raise HTTPException(status_code=404, detail="Destination list not found")
        destination_name, destination_category = destination
        if destination_category != source_category:
            raise HTTPException(
                status_code=400,
                detail="Players can only be moved between lists in the same shortlist",
            )

        cursor.execute(
            f"""
            SELECT ID FROM {core_table('player_list_items')}
            WHERE LIST_ID = %s
              AND ((PLAYER_ID IS NOT NULL AND PLAYER_ID = %s)
                   OR (CAFC_PLAYER_ID IS NOT NULL AND CAFC_PLAYER_ID = %s))
            """,
            (move_data.destination_list_id, player_id, cafc_player_id),
        )
        if cursor.fetchone():
            raise HTTPException(status_code=409, detail="Player is already in the destination list")

        cursor.execute(
            f"SELECT COALESCE(MAX(DISPLAY_ORDER), 0) FROM {core_table('player_list_items')} WHERE LIST_ID = %s",
            (move_data.destination_list_id,),
        )
        destination_order = cursor.fetchone()[0]
        cursor.execute(
            f"""
            INSERT INTO {core_table('player_list_items')}
                (LIST_ID, PLAYER_ID, CAFC_PLAYER_ID, DISPLAY_ORDER, NOTES, ADDED_BY, STAGE, CREATED_AT)
            VALUES (%s, %s, %s, %s, %s, %s, %s, %s)
            """,
            (
                move_data.destination_list_id,
                player_id,
                cafc_player_id,
                destination_order + 1,
                notes,
                current_user.id,
                stage,
                datetime.utcnow(),
            ),
        )
        record_list_item_canonical_key(cursor, move_data.destination_list_id, player_id, cafc_player_id)
        # Snowflake does not provide a portable last-insert-id API, so resolve the
        # newly inserted membership using its unique player/list combination.
        cursor.execute(
            f"""
            SELECT ID FROM {core_table('player_list_items')}
            WHERE LIST_ID = %s
              AND ((PLAYER_ID IS NOT NULL AND PLAYER_ID = %s)
                   OR (CAFC_PLAYER_ID IS NOT NULL AND CAFC_PLAYER_ID = %s))
            ORDER BY CREATED_AT DESC, ID DESC LIMIT 1
            """,
            (move_data.destination_list_id, player_id, cafc_player_id),
        )
        destination_item_id = cursor.fetchone()[0]
        insert_player_stage_history_record(
            cursor=cursor,
            list_item_id=destination_item_id,
            list_id=move_data.destination_list_id,
            player_id=player_id or cafc_player_id,
            old_stage=None,
            new_stage=stage,
            reason="Moved between lists",
            description=f"Moved from {source_name} to {destination_name}",
            changed_by=current_user.id,
        )
        cursor.execute(f"DELETE FROM {core_table('player_list_items')} WHERE ID = %s AND LIST_ID = %s", (item_id, list_id))
        timestamp = datetime.utcnow()
        cursor.execute(f"UPDATE {core_table('player_lists')} SET UPDATED_AT = %s WHERE ID IN (%s, %s)", (timestamp, list_id, move_data.destination_list_id))
        conn.commit()
        invalidate_cache("player_lists_all")
        return {
            "message": "Player moved successfully",
            "source_list_id": list_id,
            "destination_list_id": move_data.destination_list_id,
            "destination_item_id": destination_item_id,
            "stage": stage,
        }
    except HTTPException:
        raise
    except Exception as e:
        if conn:
            conn.rollback()
        logging.exception(e)
        raise HTTPException(status_code=500, detail=f"Error moving player between lists: {e}")
    finally:
        if conn:
            conn.close()


@app.put("/player-lists/{list_id}/reorder")
async def reorder_players_in_list(
    list_id: int,
    reorder_data: PlayerListReorder,
    current_user: User = Depends(get_current_user),
):
    """Reorder players in a list (admin/manager only)"""
    if current_user.role not in [ROLE_ADMIN, ROLE_SENIOR_MANAGER]:
        raise HTTPException(
            status_code=403, detail="Only admins and senior managers can reorder players"
        )

    conn = None
    try:
        conn = get_snowflake_connection()
        cursor = conn.cursor()

        # Check if list exists
        cursor.execute(f"SELECT ID FROM {core_table('player_lists')} WHERE ID = %s", (list_id,))
        if not cursor.fetchone():
            raise HTTPException(status_code=404, detail="List not found")

        # Update display orders
        for item in reorder_data.item_orders:
            cursor.execute(
                f"""
                UPDATE {core_table('player_list_items')}
                SET DISPLAY_ORDER = %s
                WHERE ID = %s AND LIST_ID = %s
            """,
                (item["display_order"], item["item_id"], list_id),
            )

        # Update list timestamp
        cursor.execute(
            f"""
            UPDATE {core_table('player_lists')}
            SET UPDATED_AT = %s
            WHERE ID = %s
        """,
            (datetime.utcnow(), list_id),
        )

        conn.commit()

        # Invalidate cache after reordering
        invalidate_cache("player_lists_all")

        return {"message": "Players reordered successfully"}

    except HTTPException:
        raise
    except Exception as e:
        if conn:
            conn.rollback()
        logging.exception(e)
        raise HTTPException(status_code=500, detail=f"Error reordering players: {e}")
    finally:
        if conn:
            conn.close()


@app.put("/player-lists/{list_id}/players/{item_id}/stage")
async def update_player_stage(
    list_id: int,
    item_id: int,
    stage_data: PlayerStageUpdate,
    current_user: User = Depends(get_current_user),
):
    """Update a player's stage in a list (admin/manager only)"""
    if current_user.role not in [ROLE_ADMIN, ROLE_SENIOR_MANAGER]:
        raise HTTPException(
            status_code=403, detail="Only admins and senior managers can update player stages"
        )

    # Validate stage value
    valid_stages = VALID_RECRUITMENT_STAGES
    if stage_data.stage not in valid_stages:
        raise HTTPException(
            status_code=400, detail=f"Stage must be one of: {', '.join(valid_stages)}"
        )

    # Validate reason for Stage 1 and Archived
    if stage_data.stage == "Stage 1":
        if not stage_data.reason:
            raise HTTPException(
                status_code=400, detail="Reason is required when moving to Stage 1"
            )
        if stage_data.reason not in STAGE_1_REASONS:
            raise HTTPException(
                status_code=400,
                detail=f"Invalid reason for Stage 1. Must be one of: {', '.join(STAGE_1_REASONS)}"
            )
        # Auto-advance to Stage 2 for Live/Video Scouting reasons
        if stage_data.reason in STAGE_2_AUTO_ADVANCE_REASONS:
            stage_data.stage = "Stage 2"
    elif stage_data.stage == "Archived":
        if not stage_data.reason:
            raise HTTPException(
                status_code=400, detail="Reason is required when archiving a player"
            )
        if stage_data.reason not in ARCHIVED_REASONS:
            raise HTTPException(
                status_code=400,
                detail=f"Invalid reason for Archived. Must be one of: {', '.join(ARCHIVED_REASONS)}"
            )

    conn = None
    try:
        conn = get_snowflake_connection()
        cursor = conn.cursor()

        # Check if item exists and get current stage and player_id
        cursor.execute(
            f"""
            SELECT STAGE, PLAYER_ID, CAFC_PLAYER_ID FROM {core_table('player_list_items')}
            WHERE ID = %s AND LIST_ID = %s
        """,
            (item_id, list_id),
        )
        result = cursor.fetchone()
        if not result:
            raise HTTPException(status_code=404, detail="Player not found in list")

        old_stage = result[0]
        player_id = result[1] or result[2]

        # Update the stage
        cursor.execute(
            f"""
            UPDATE {core_table('player_list_items')}
            SET STAGE = %s
            WHERE ID = %s AND LIST_ID = %s
        """,
            (stage_data.stage, item_id, list_id),
        )

        if old_stage != stage_data.stage:
            insert_player_stage_history_record(
                cursor=cursor,
                list_item_id=item_id,
                list_id=list_id,
                player_id=player_id,
                old_stage=old_stage,
                new_stage=stage_data.stage,
                reason=stage_data.reason,
                description=stage_data.description,
                changed_by=current_user.id,
            )

        # Update list timestamp
        cursor.execute(
            f"""
            UPDATE {core_table('player_lists')}
            SET UPDATED_AT = %s
            WHERE ID = %s
        """,
            (datetime.utcnow(), list_id),
        )

        conn.commit()

        # Invalidate cache after updating stage
        invalidate_cache_by_prefix(["player_lists_all", "analytics_stage_movements_"])

        return {"message": "Player stage updated successfully", "stage": stage_data.stage}

    except HTTPException:
        raise
    except Exception as e:
        if conn:
            conn.rollback()
        logging.exception(e)
        raise HTTPException(status_code=500, detail=f"Error updating player stage: {e}")
    finally:
        if conn:
            conn.close()


@app.put("/player-lists/{list_id}/players/stage/bulk")
async def bulk_update_player_stages(
    list_id: int,
    bulk_data: BulkStageUpdateRequest,
    current_user: User = Depends(get_current_user),
):
    """Bulk update player stages in a list (admin/manager only)"""
    if current_user.role not in [ROLE_ADMIN, ROLE_SENIOR_MANAGER]:
        raise HTTPException(
            status_code=403, detail="Only admins and senior managers can update player stages"
        )

    if not bulk_data.updates:
        raise HTTPException(status_code=400, detail="No stage updates provided")

    valid_stages = VALID_RECRUITMENT_STAGES
    start_time = datetime.utcnow()
    failures = []
    updated_count = 0

    conn = None
    try:
        conn = get_snowflake_connection()
        cursor = conn.cursor()

        # Check if list exists once
        cursor.execute(f"SELECT ID FROM {core_table('player_lists')} WHERE ID = %s", (list_id,))
        if not cursor.fetchone():
            raise HTTPException(status_code=404, detail="List not found")

        resolved_by_player_lookup = 0

        for update in bulk_data.updates:
            requested_item_id = update.item_id
            requested_player_id = update.player_id
            requested_cafc_player_id = update.cafc_player_id
            target_stage = update.stage
            reason = update.reason
            description = update.description

            def fail(reason_text: str, level: str = "warning") -> None:
                failures.append({
                    "item_id": requested_item_id,
                    "player_id": requested_player_id,
                    "cafc_player_id": requested_cafc_player_id,
                    "reason": reason_text,
                })
                log_fn = getattr(logging, level, logging.warning)
                log_fn(
                    "bulk_update_player_stages item rejected: list_id=%s user_id=%s "
                    "item_id=%s player_id=%s cafc_player_id=%s target_stage=%s reason=%s",
                    list_id,
                    current_user.id,
                    requested_item_id,
                    requested_player_id,
                    requested_cafc_player_id,
                    target_stage,
                    reason_text,
                )

            # Validate stage value
            if target_stage not in valid_stages:
                fail(f"Stage must be one of: {', '.join(valid_stages)}")
                continue

            # Validate reason rules and preserve current single-update behavior
            if target_stage == "Stage 1":
                if not reason:
                    fail("Reason is required when moving to Stage 1")
                    continue
                if reason not in STAGE_1_REASONS:
                    fail(f"Invalid reason for Stage 1. Must be one of: {', '.join(STAGE_1_REASONS)}")
                    continue
                if reason in STAGE_2_AUTO_ADVANCE_REASONS:
                    target_stage = "Stage 2"
            elif target_stage == "Archived":
                if not reason:
                    fail("Reason is required when archiving a player")
                    continue
                if reason not in ARCHIVED_REASONS:
                    fail(f"Invalid reason for Archived. Must be one of: {', '.join(ARCHIVED_REASONS)}")
                    continue

            # Resolve the list item. Prefer the canonical player identifier when supplied
            # so we recover from stale item_ids (player removed and re-added => new item_id).
            item_row = None
            if requested_player_id is not None or requested_cafc_player_id is not None:
                cursor.execute(
                    f"""
                    SELECT ID, STAGE, PLAYER_ID, CAFC_PLAYER_ID FROM {core_table('player_list_items')}
                    WHERE LIST_ID = %s
                      AND (
                            (%s IS NOT NULL AND PLAYER_ID = %s)
                         OR (%s IS NOT NULL AND CAFC_PLAYER_ID = %s)
                      )
                    ORDER BY ID DESC
                    LIMIT 1
                """,
                    (
                        list_id,
                        requested_player_id, requested_player_id,
                        requested_cafc_player_id, requested_cafc_player_id,
                    ),
                )
                item_row = cursor.fetchone()
                if item_row and item_row[0] != requested_item_id:
                    resolved_by_player_lookup += 1
                    logging.info(
                        "bulk_update_player_stages resolved stale item_id: list_id=%s "
                        "requested_item_id=%s resolved_item_id=%s player_id=%s cafc_player_id=%s",
                        list_id,
                        requested_item_id,
                        item_row[0],
                        requested_player_id,
                        requested_cafc_player_id,
                    )

            # Fall back to item_id lookup if player lookup yielded nothing (or wasn't given).
            if item_row is None and requested_item_id is not None:
                cursor.execute(
                    f"""
                    SELECT ID, STAGE, PLAYER_ID, CAFC_PLAYER_ID FROM {core_table('player_list_items')}
                    WHERE ID = %s AND LIST_ID = %s
                """,
                    (requested_item_id, list_id),
                )
                item_row = cursor.fetchone()

            if not item_row:
                fail("Player not found in list")
                continue

            resolved_item_id = item_row[0]
            old_stage = item_row[1]
            player_id = item_row[2] or item_row[3]

            # Update stage
            cursor.execute(
                f"""
                UPDATE {core_table('player_list_items')}
                SET STAGE = %s
                WHERE ID = %s AND LIST_ID = %s
            """,
                (target_stage, resolved_item_id, list_id),
            )

            if old_stage != target_stage:
                insert_player_stage_history_record(
                    cursor=cursor,
                    list_item_id=resolved_item_id,
                    list_id=list_id,
                    player_id=player_id,
                    old_stage=old_stage,
                    new_stage=target_stage,
                    reason=reason,
                    description=description,
                    changed_by=current_user.id,
                )

            updated_count += 1

        # Update list timestamp once for batch
        cursor.execute(
            f"""
            UPDATE {core_table('player_lists')}
            SET UPDATED_AT = %s
            WHERE ID = %s
        """,
            (datetime.utcnow(), list_id),
        )

        conn.commit()

        # Invalidate cache once for batch
        invalidate_cache_by_prefix(["player_lists_all", "analytics_stage_movements_"])

        requested_count = len(bulk_data.updates)
        failed_count = len(failures)
        duration_ms = int((datetime.utcnow() - start_time).total_seconds() * 1000)
        metric_log = logging.warning if failed_count > 0 else logging.info
        metric_log(
            "[METRIC] bulk_update_player_stages list_id=%s user_id=%s requested=%s "
            "updated=%s failed=%s resolved_by_player_lookup=%s duration_ms=%s",
            list_id,
            current_user.id,
            requested_count,
            updated_count,
            failed_count,
            resolved_by_player_lookup,
            duration_ms,
        )

        return {
            "requested": requested_count,
            "updated": updated_count,
            "failed": failed_count,
            "failures": failures,
        }
    except HTTPException:
        raise
    except Exception as e:
        if conn:
            conn.rollback()
        logging.exception(
            "bulk_update_player_stages crashed: list_id=%s user_id=%s requested=%s error=%s",
            list_id,
            current_user.id,
            len(bulk_data.updates),
            e,
        )
        raise HTTPException(status_code=500, detail=f"Error bulk updating player stages: {e}")
    finally:
        if conn:
            conn.close()


@app.get("/stage-change-reasons")
@offload_read
def get_stage_change_reasons(
    stage: str,
    current_user: User = Depends(get_current_user)
):
    """Get valid reasons for a stage change"""
    if current_user.role not in [ROLE_ADMIN, ROLE_SENIOR_MANAGER]:
        raise HTTPException(
            status_code=403, detail="Only admins and senior managers can access stage reasons"
        )

    if stage == "stage1":
        return {"reasons": STAGE_1_REASONS}
    elif stage == "archived":
        return {"reasons": ARCHIVED_REASONS}
    else:
        raise HTTPException(
            status_code=400, detail="Invalid stage. Must be 'stage1' or 'archived'"
        )


class StageHistoryUpdateRequest(BaseModel):
    reason: str
    description: Optional[str] = None


@app.put("/player-lists/{list_id}/players/{item_id}/stage-history/{history_id}")
async def update_stage_history_reason(
    list_id: int,
    item_id: int,
    history_id: int,
    update_data: StageHistoryUpdateRequest,
    current_user: User = Depends(get_current_user),
):
    """Update the reason and description on an existing stage history record"""
    if current_user.role not in [ROLE_ADMIN, ROLE_SENIOR_MANAGER]:
        raise HTTPException(
            status_code=403, detail="Only admins and senior managers can edit stage history"
        )

    conn = None
    try:
        conn = get_snowflake_connection()
        cursor = conn.cursor()

        # Resolve the player for the current list item so history follows the player even
        # if they were removed and re-added to the same list under a new item ID.
        cursor.execute(
            f"""
            SELECT COALESCE(PLAYER_ID, CAFC_PLAYER_ID)
            FROM {core_table('player_list_items')}
            WHERE ID = %s AND LIST_ID = %s
        """,
            (item_id, list_id),
        )
        item_row = cursor.fetchone()
        if not item_row or not item_row[0]:
            raise HTTPException(status_code=404, detail="Player not found in list")

        player_id = item_row[0]

        # Fetch the history record to validate it belongs to this player/list and get the stage
        cursor.execute(
            f"""
            SELECT ID, NEW_STAGE
            FROM {core_table('player_stage_history')}
            WHERE ID = %s AND LIST_ID = %s AND PLAYER_ID = %s
        """,
            (history_id, list_id, player_id),
        )
        record = cursor.fetchone()
        if not record:
            raise HTTPException(status_code=404, detail="Stage history record not found")

        new_stage = record[1]

        # Validate the reason against the correct list for the recorded stage
        if new_stage == "Stage 1":
            valid_reasons = STAGE_1_REASONS
        elif new_stage == "Stage 2" and update_data.reason in STAGE_2_AUTO_ADVANCE_REASONS:
            valid_reasons = STAGE_2_AUTO_ADVANCE_REASONS
        elif new_stage == "Archived":
            valid_reasons = ARCHIVED_REASONS
        else:
            # Stage 2–5 records that were auto-advanced — allow Stage 1 reasons
            valid_reasons = STAGE_1_REASONS

        if update_data.reason not in valid_reasons:
            raise HTTPException(
                status_code=400,
                detail=f"Invalid reason for {new_stage}. Must be one of: {', '.join(valid_reasons)}"
            )

        # Update the history record
        cursor.execute(
            f"""
            UPDATE {core_table('player_stage_history')}
            SET REASON = %s, DESCRIPTION = %s
            WHERE ID = %s
        """,
            (update_data.reason, update_data.description, history_id),
        )

        conn.commit()
        return {"message": "Stage history record updated successfully"}

    except HTTPException:
        raise
    except Exception as e:
        if conn:
            conn.rollback()
        logging.exception(e)
        raise HTTPException(status_code=500, detail=f"Error updating stage history: {e}")
    finally:
        if conn:
            conn.close()


@app.get("/player-lists/{list_id}/players/{item_id}/stage-history")
@offload_read
def get_player_stage_history(
    list_id: int,
    item_id: int,
    current_user: User = Depends(get_current_user)
):
    """Get stage change history for a player in a list"""
    if current_user.role not in [ROLE_ADMIN, ROLE_SENIOR_MANAGER]:
        raise HTTPException(
            status_code=403, detail="Only admins and senior managers can view stage history"
        )

    conn = None
    try:
        conn = get_snowflake_connection()
        cursor = conn.cursor()

        # Resolve the player for the current list item so history follows the player even
        # if they were removed and re-added to the same list under a new item ID.
        cursor.execute(
            f"""
            SELECT COALESCE(PLAYER_ID, CAFC_PLAYER_ID)
            FROM {core_table('player_list_items')}
            WHERE ID = %s AND LIST_ID = %s
        """,
            (item_id, list_id),
        )
        item_row = cursor.fetchone()
        if not item_row or not item_row[0]:
            raise HTTPException(status_code=404, detail="Player not found in list")
        player_id = item_row[0]

        # Get stage history with user names
        cursor.execute(
            f"""
            SELECT
                psh.ID,
                psh.OLD_STAGE,
                psh.NEW_STAGE,
                psh.REASON,
                psh.DESCRIPTION,
                psh.CHANGED_BY,
                psh.CHANGED_AT,
                COALESCE(
                    CONCAT(u.FIRSTNAME, ' ', u.LASTNAME),
                    u.USERNAME
                ) as CHANGED_BY_NAME
            FROM {core_table('player_stage_history')} psh
            LEFT JOIN {core_table('users')} u ON psh.CHANGED_BY = u.ID
            WHERE psh.LIST_ID = %s AND psh.PLAYER_ID = %s
            ORDER BY psh.CHANGED_AT DESC NULLS LAST, psh.ID DESC
        """,
            (list_id, player_id),
        )

        history_records = []
        for row in cursor.fetchall():
            history_records.append({
                "id": row[0],
                "oldStage": row[1],
                "newStage": row[2],
                "reason": row[3],
                "description": row[4],
                "changedBy": row[5],
                "changedAt": row[6].isoformat() if row[6] else None,
                "changedByName": row[7]
            })

        return {"history": history_records}

    except HTTPException:
        raise
    except Exception as e:
        logging.exception(e)
        raise HTTPException(status_code=500, detail=f"Error fetching stage history: {e}")
    finally:
        if conn:
            conn.close()


@app.get("/players/{universal_id}/lists")
@offload_read
def get_player_list_memberships(
    universal_id: str, current_user: User = Depends(get_current_user)
):
    """Get all lists that a specific player belongs to (admin/manager only)"""
    if current_user.role not in [ROLE_ADMIN, ROLE_SENIOR_MANAGER, ROLE_MANAGER]:
        raise HTTPException(
            status_code=403, detail="Only admins, senior managers, and managers can view player lists"
        )

    conn = None
    try:
        conn = get_snowflake_connection()
        cursor = conn.cursor()

        # Use universal ID lookup to handle both legacy and universal ID formats
        player_data, data_source = find_player_by_universal_or_legacy_id(universal_id, cursor)

        if not player_data:
            raise HTTPException(status_code=404, detail="Player not found")

        # Extract player_id and cafc_player_id from found player data
        player_id = player_data[0]  # PLAYERID
        cafc_player_id = player_data[1]  # CAFC_PLAYER_ID

        # Get all lists this player belongs to with stage information
        query = f"""
            SELECT
                pl.ID,
                pl.LIST_NAME,
                pl.DESCRIPTION,
                pli.ID as ITEM_ID,
                pli.STAGE,
                pli.CREATED_AT as ADDED_AT
            FROM {core_table('player_list_items')} pli
            JOIN {core_table('player_lists')} pl ON pli.LIST_ID = pl.ID
            WHERE
                (pli.PLAYER_ID = %s OR pli.CAFC_PLAYER_ID = %s)
            ORDER BY pl.LIST_NAME ASC
        """

        cursor.execute(query, (player_id, cafc_player_id))

        memberships = []
        for row in cursor.fetchall():
            memberships.append({
                "list_id": row[0],
                "list_name": row[1],
                "description": row[2],
                "item_id": row[3],
                "stage": row[4],
                "added_at": row[5].isoformat() if row[5] else None,
            })

        return {"player_id": universal_id, "lists": memberships, "total": len(memberships)}

    except HTTPException:
        raise
    except Exception as e:
        logging.exception(e)
        raise HTTPException(status_code=500, detail=f"Error fetching player lists: {e}")
    finally:
        if conn:
            conn.close()


@app.post("/players/list-memberships/batch")
async def get_batch_player_list_memberships(
    universal_ids: list[str],
    category: str = "first_team",
    current_user: User = Depends(get_current_user),
):
    """
    Get list memberships for multiple players in a single batch query.
    This eliminates N+1 queries when displaying multi-list badges.

    Args:
        universal_ids: List of universal player IDs (internal_ or external_ prefixed)

    Returns:
        Dictionary mapping each universal_id to its list memberships
    """
    if current_user.role not in [ROLE_ADMIN, ROLE_SENIOR_MANAGER]:
        raise HTTPException(
            status_code=403, detail="Only admins and senior managers can view player lists"
        )

    if not universal_ids:
        return {}

    conn = None
    try:
        conn = get_snowflake_connection()
        cursor = conn.cursor()

        # Parse all universal_ids into player_ids and cafc_player_ids
        player_ids = []
        cafc_player_ids = []
        id_mapping = {}  # Maps (type, id) to universal_id for reconstruction

        for universal_id in universal_ids:
            if universal_id.startswith("internal_"):
                cafc_id = int(universal_id.replace("internal_", ""))
                cafc_player_ids.append(cafc_id)
                id_mapping[("cafc", cafc_id)] = universal_id
            elif universal_id.startswith("external_"):
                player_id = int(universal_id.replace("external_", ""))
                player_ids.append(player_id)
                id_mapping[("external", player_id)] = universal_id

        # Build dynamic query with IN clauses
        conditions = []
        params = []

        if player_ids:
            placeholders = ",".join(["%s"] * len(player_ids))
            conditions.append(f"pli.PLAYER_ID IN ({placeholders})")
            params.extend(player_ids)

        if cafc_player_ids:
            placeholders = ",".join(["%s"] * len(cafc_player_ids))
            conditions.append(f"pli.CAFC_PLAYER_ID IN ({placeholders})")
            params.extend(cafc_player_ids)

        if not conditions:
            return {}

        ensure_player_lists_category_column(cursor)

        # Get all memberships in a single query, scoped to the requested shortlist
        # category so first-team and emerging-talent (U21/U18) badges don't bleed
        # across views.
        query = f"""
            SELECT
                pl.ID,
                pl.LIST_NAME,
                pl.DESCRIPTION,
                pli.ID as ITEM_ID,
                pli.STAGE,
                pli.CREATED_AT as ADDED_AT,
                pli.PLAYER_ID,
                pli.CAFC_PLAYER_ID
            FROM {core_table('player_list_items')} pli
            JOIN {core_table('player_lists')} pl ON pli.LIST_ID = pl.ID
            WHERE ({" OR ".join(conditions)})
              AND pl.LIST_CATEGORY = %s
            ORDER BY pl.LIST_NAME ASC
        """

        cursor.execute(query, [*params, category])

        # Group results by universal_id
        results = {}
        for universal_id in universal_ids:
            results[universal_id] = []

        for row in cursor.fetchall():
            list_id, list_name, description, item_id, stage, added_at, player_id, cafc_player_id = row

            # Determine which universal_id this row belongs to
            if player_id and ("external", player_id) in id_mapping:
                universal_id = id_mapping[("external", player_id)]
            elif cafc_player_id and ("cafc", cafc_player_id) in id_mapping:
                universal_id = id_mapping[("cafc", cafc_player_id)]
            else:
                continue  # Skip if no matching universal_id (shouldn't happen)

            results[universal_id].append({
                "list_id": list_id,
                "list_name": list_name,
                "description": description,
                "item_id": item_id,
                "stage": stage,
                "added_at": added_at.isoformat() if added_at else None,
            })

        return results

    except HTTPException:
        raise
    except Exception as e:
        logging.exception(e)
        raise HTTPException(status_code=500, detail=f"Error fetching batch player lists: {e}")
    finally:
        if conn:
            conn.close()


class BulkAddPlayersRequest(BaseModel):
    """Request model for bulk adding players to a list"""
    players: list[dict]  # List of {universal_id, reason, description?, stage?} dicts


@app.post("/player-lists/{list_id}/players/bulk")
async def bulk_add_players_to_list(
    list_id: int,
    bulk_request: BulkAddPlayersRequest,
    current_user: User = Depends(get_current_user),
):
    """Bulk add multiple players to a list, each with their own reason (admin/manager only)"""
    if current_user.role not in [ROLE_ADMIN, ROLE_SENIOR_MANAGER]:
        raise HTTPException(
            status_code=403, detail="Only admins and senior managers can add players to lists"
        )

    if not bulk_request.players:
        raise HTTPException(status_code=400, detail="No players provided")

    conn = None
    try:
        conn = get_snowflake_connection()
        cursor = conn.cursor()

        ensure_player_stage_history_table(cursor)

        # Verify list exists
        cursor.execute(f"SELECT ID FROM {core_table('player_lists')} WHERE ID = %s", (list_id,))
        if not cursor.fetchone():
            raise HTTPException(status_code=404, detail="List not found")

        added_count = 0
        skipped_count = 0
        errors = []

        for player_data in bulk_request.players:
            universal_id = player_data.get("universal_id")
            reason = player_data.get("reason")
            description = player_data.get("description")
            stage = player_data.get("stage", "Stage 1")

            if not universal_id:
                errors.append({"universal_id": universal_id, "error": "Missing universal_id for a player"})
                continue

            if reason not in STAGE_1_REASONS:
                errors.append({
                    "universal_id": universal_id,
                    "error": f"Invalid reason. Must be one of: {', '.join(STAGE_1_REASONS)}",
                })
                continue

            # Auto-advance to Stage 2 for Live/Video Scouting reasons
            if reason in STAGE_2_AUTO_ADVANCE_REASONS:
                stage = "Stage 2"

            # Parse universal_id
            player_id = None
            cafc_player_id = None

            if universal_id.startswith("internal_"):
                cafc_player_id = int(universal_id.replace("internal_", ""))
            elif universal_id.startswith("external_"):
                player_id = int(universal_id.replace("external_", ""))
            else:
                errors.append({"universal_id": universal_id, "error": f"Invalid universal_id format: {universal_id}"})
                continue

            # Check if player already in list
            cursor.execute(
                f"""
                SELECT ID FROM {core_table('player_list_items')}
                WHERE LIST_ID = %s AND (PLAYER_ID = %s OR CAFC_PLAYER_ID = %s)
                """,
                (list_id, player_id, cafc_player_id),
            )

            if cursor.fetchone():
                skipped_count += 1
                continue

            # Get max display order
            cursor.execute(
                f"SELECT COALESCE(MAX(DISPLAY_ORDER), 0) FROM {core_table('player_list_items')} WHERE LIST_ID = %s",
                (list_id,),
            )
            max_order = cursor.fetchone()[0]

            # Add player to list
            cursor.execute(
                f"""
                INSERT INTO {core_table('player_list_items')}
                (LIST_ID, PLAYER_ID, CAFC_PLAYER_ID, DISPLAY_ORDER, ADDED_BY, STAGE, CREATED_AT)
                VALUES (%s, %s, %s, %s, %s, %s, %s)
                """,
                (list_id, player_id, cafc_player_id, max_order + 1, current_user.id, stage, datetime.utcnow()),
            )
            record_list_item_canonical_key(cursor, list_id, player_id, cafc_player_id)

            cursor.execute(
                f"""
                SELECT ID FROM {core_table('player_list_items')}
                WHERE LIST_ID = %s
                ORDER BY CREATED_AT DESC LIMIT 1
                """,
                (list_id,),
            )
            list_item_id = cursor.fetchone()[0]

            insert_player_stage_history_record(
                cursor=cursor,
                list_item_id=list_item_id,
                list_id=list_id,
                player_id=player_id or cafc_player_id,
                old_stage=None,
                new_stage=stage,
                reason=reason,
                description=description,
                changed_by=current_user.id,
            )

            added_count += 1

        # Update list timestamp
        cursor.execute(
            f"UPDATE {core_table('player_lists')} SET UPDATED_AT = %s WHERE ID = %s",
            (datetime.utcnow(), list_id),
        )

        conn.commit()

        # Invalidate cache
        invalidate_cache("player_lists_all")

        return {
            "message": f"Bulk add completed",
            "added": added_count,
            "skipped": skipped_count,
            "errors": errors,
        }

    except HTTPException:
        raise
    except Exception as e:
        if conn:
            conn.rollback()
        logging.exception(e)
        raise HTTPException(status_code=500, detail=f"Error bulk adding players: {e}")
    finally:
        if conn:
            conn.close()


class BulkRemovePlayersRequest(BaseModel):
    """Request model for bulk removing players from a list"""
    item_ids: list[int]


@app.post("/player-lists/{list_id}/players/bulk-remove")
async def bulk_remove_players_from_list(
    list_id: int,
    bulk_request: BulkRemovePlayersRequest,
    current_user: User = Depends(get_current_user),
):
    """Bulk remove multiple players from a list (admin/manager only)"""
    if current_user.role not in [ROLE_ADMIN, ROLE_SENIOR_MANAGER]:
        raise HTTPException(
            status_code=403, detail="Only admins and senior managers can remove players from lists"
        )

    if not bulk_request.item_ids:
        raise HTTPException(status_code=400, detail="No item IDs provided")

    conn = None
    try:
        conn = get_snowflake_connection()
        cursor = conn.cursor()

        # Verify list exists
        cursor.execute(f"SELECT ID FROM {core_table('player_lists')} WHERE ID = %s", (list_id,))
        if not cursor.fetchone():
            raise HTTPException(status_code=404, detail="List not found")

        # Build DELETE query for multiple IDs
        placeholders = ", ".join(["%s"] * len(bulk_request.item_ids))
        query = f"""
            DELETE FROM {core_table('player_list_items')}
            WHERE LIST_ID = %s AND ID IN ({placeholders})
        """

        params = [list_id] + bulk_request.item_ids
        cursor.execute(query, params)

        removed_count = cursor.rowcount

        # Update list timestamp
        cursor.execute(
            f"UPDATE {core_table('player_lists')} SET UPDATED_AT = %s WHERE ID = %s",
            (datetime.utcnow(), list_id),
        )

        conn.commit()

        # Invalidate cache
        invalidate_cache("player_lists_all")

        return {
            "message": f"Successfully removed {removed_count} players from list",
            "removed": removed_count,
        }

    except HTTPException:
        raise
    except Exception as e:
        if conn:
            conn.rollback()
        logging.exception(e)
        raise HTTPException(status_code=500, detail=f"Error bulk removing players: {e}")
    finally:
        if conn:
            conn.close()


# Register lifecycle API after authentication/schema helpers are defined.
import sys as _lifecycle_sys
from email_lifecycle import register_routes as _register_email_routes

_register_email_routes(_lifecycle_sys.modules[__name__])


if __name__ == "__main__":
    import uvicorn

    uvicorn.run(app, host="0.0.0.0", port=8000)
