"""GBE and ESC eligibility pills, and the GBE points breakdown, from FMDB player records. Data only: no manual flags.

Rules approved 17 Dec 2026 (work-os items/gbe-esc-pill.md). GBE, the first rule that matches wins:
  1. No GBE Needed: FMDB gbe.exemptionReason is set, or a first or second nationality is British or Irish.
  2. GBE Pass: 15+ points, or gbe.qualified (FMDB AUTO_PASS can carry as few as 10 points).
  3. GBE Borderline: 12-14 points, or fewer while his competition is GBE Band 1-3.
  4. GBE Unlikely: everything else with GBE data.
  No pill when FMDB has no GBE data. Our rules decide the pill; when FMDB's own gbe.status maps to a different pill,
  the pill carries FMDB's verdict so the page can show a warning mark.
ESC applies to youth players only. No pill when the player needs no GBE, FMDB has no ESC status, or FMDB marks ESC
NOT_APPLICABLE (born before its youth cut-off; the user's call, 18 Dec):
  ESC Pass: meets at least one applicable criterion.
  ESC Borderline: partly meets an applicable criterion, or is under 23 in a Band 1-5 league.
  ESC Unlikely: the rest.
Pill names and the rule text in their hovers were set by the user on 20 Dec (GBE_RULES, ESC_RULES).

Two sources. FMDB_SCHEMA names the FMDB raw schema in CAFC_DB and reads it live; FMDB_LINKS_TABLE (dev only) names a
table of FMDB_ID / CAFC_PLAYER_ID links to read instead of CORE.PLAYER_IDENTITIES, which has no FMDB rows until the FMDB
linker is applied. Without FMDB_SCHEMA the backend serves a static snapshot built by tools/build_fmdb_snapshot.py, from
the private bucket named by FMDB_SNAPSHOT_BUCKET (with FMDB_SNAPSHOT_ENDPOINT, _REGION, _ACCESS_KEY_ID,
_SECRET_ACCESS_KEY; object FMDB_SNAPSHOT_KEY, default fmdb_eligibility.ndjson.gz; checked for a new upload every 30
minutes), or from the local file FMDB_SNAPSHOT_FILE (development; default data/fmdb_eligibility.ndjson.gz if present).
The snapshot is licensed player data: it never goes in git (the repo is public). With none of these, no pills and no
queries.
"""
from __future__ import annotations

import gzip
import json
import logging
import os
import re
import threading
import time
import zlib
from datetime import date

logger = logging.getLogger(__name__)

UK_IRELAND = frozenset({"England", "Scotland", "Wales", "Northern Ireland", "Republic of Ireland", "Ireland"})
PASS_POINTS, BORDERLINE_POINTS, MAX_POINTS = 15, 12, 60
GBE_LABELS = {"exempt": "No GBE Needed", "pass": "GBE Pass", "borderline": "GBE Borderline", "unlikely": "GBE Unlikely"}
ESC_LABELS = {"pass": "ESC Pass", "possible": "ESC Borderline", "unlikely": "ESC Unlikely"}
# The rule behind each pill, as the user worded it, for hovers and legends. Settled status has no data yet.
GBE_RULES = {"exempt": "Has UK passport or has settled status", "pass": "FMDB 15+",
             "borderline": "FMDB 12+, or under 12 but in a Band 1-3 league", "unlikely": "FMDB 0-11"}
ESC_RULES = {"pass": "Already passes 1 or more of the ESC criteria",
             "possible": "Ticks part of the criteria but not fully, or in a Band 1-5 league and under 23",
             "unlikely": "Meets none of the ESC criteria"}
# FMDB's own verdict, and the pill it would give, for the disagreement mark.
FMDB_GBE = {"AUTO_PASS": ("Auto pass", "pass"), "PASS": ("Pass", "pass"), "PANEL": ("Panel", "borderline"),
            "FAIL": ("Fail", "unlikely"), "EXEMPT": ("Exempt", "exempt")}
FMDB_ESC = {"ELIGIBLE": "Eligible", "NOT_ELIGIBLE": "Not eligible", "NOT_APPLICABLE": "Not applicable",
            "EXEMPT": "Exempt"}
EXEMPTIONS = {"nationality": "British or Irish nationality", "residency": "UK residency"}
ESC_SHORT = {
    "youthInternationalTop50": "1 youth international (top-50 nation)",
    "youthInternationalOutsideTop50": "5 youth internationals (outside top 50)",
    "continentalYouthCompetition": "1 continental youth match",
    "domesticYouthCompetition": "5 domestic youth matches",
    "seniorInternationalTop50": "1 senior international (top-50 nation)",
    "seniorInternationalOutsideTop50": "5 senior internationals (outside top 50)",
    "continentalCompetition": "1 continental club match",
    "domesticSeniorCompetition": "5 domestic senior matches",
}
SNAPSHOT_FILE = os.path.join(os.path.dirname(os.path.dirname(os.path.abspath(__file__))), "data",
                             "fmdb_eligibility.ndjson.gz")
_IDENT = re.compile(r"^[A-Z][A-Z0-9_]*(\.[A-Z][A-Z0-9_]*){0,2}$")


def _int(v):
    return int(v) if isinstance(v, (int, float)) and not isinstance(v, bool) else None


def _age(dob, today: date):
    try:
        born = date.fromisoformat(str(dob)[:10])
    except (TypeError, ValueError):
        return None
    return today.year - born.year - ((today.month, today.day) < (born.month, born.day))


def _band_text(band, competition):
    if band is None:
        return None
    where = competition or "no competition"
    return f"{where} · Band {band}" if band < 6 else f"{where} · Band 6 (unbanded)"


def _accuracy(gbe):
    acc = gbe.get("accuracy") or {}
    level, pct = acc.get("level"), _int(acc.get("percentage"))
    if not level:
        return None
    return f"{level.capitalize()}{f' ({pct}%)' if pct is not None else ''}"


def gbe_pill(rec: dict) -> dict | None:
    """rec: gbe (FMDB gbe object), country, second_country, band (clubsCompetitionGBEBand), competition."""
    gbe = rec.get("gbe") or {}
    status = gbe.get("status")
    if not status:
        return None
    detail = (gbe.get("detail") or {}).get("status") or {}
    points = _int(detail.get("totalPoints"))
    band = _int(rec.get("band"))
    nations = [n for n in (rec.get("country"), rec.get("second_country")) if n in UK_IRELAND]
    reason = gbe.get("exemptionReason")
    lines = []
    if reason or nations:
        key = "exempt"
        if reason:
            lines.append(f"FMDB exemption: {EXEMPTIONS.get(reason, reason)}")
        if nations:
            lines.append(f"Nationality: {', '.join(nations)}")
    else:
        if points is not None and points >= PASS_POINTS:
            key = "pass"
        elif gbe.get("qualified") is True:
            key = "pass"
            lines.append("FMDB marks him qualified")
        elif (points is not None and points >= BORDERLINE_POINTS) or (band is not None and 1 <= band <= 3):
            key = "borderline"
        else:
            key = "unlikely"
        if points is not None:
            lines.insert(0, f"{points} of {MAX_POINTS} points (15 to pass)")
    league = _band_text(band, rec.get("competition"))
    if league:
        lines.append(league)
    fmdb_label, fmdb_key = FMDB_GBE.get(status, (status.replace("_", " ").capitalize(), None))
    accuracy = _accuracy(gbe)
    if accuracy:
        lines.append(f"FMDB accuracy: {accuracy}")
    return {
        "key": key, "label": GBE_LABELS[key], "rule": GBE_RULES[key], "points": points, "band": band, "lines": lines,
        "fmdb_status": status, "fmdb_label": fmdb_label, "period": detail.get("period"),
        "disagrees": fmdb_key is not None and fmdb_key != key,
    }


def esc_pill(rec: dict, gbe: dict | None, today: date | None = None) -> dict | None:
    if gbe is None or gbe["key"] == "exempt":
        return None
    esc = rec.get("esc") or {}
    status = esc.get("status")
    if not status or status == "NOT_APPLICABLE":
        return None
    today = today or date.today()
    criteria = [c for c in esc.get("criteria") or [] if isinstance(c, dict) and c.get("applies")]
    met = [c for c in criteria if c.get("met")]
    applies = status in ("ELIGIBLE", "NOT_ELIGIBLE")
    partial = [c for c in criteria if applies and not c.get("met")
               and 0 < (_int(c.get("matches")) or 0) < (_int(c.get("requiredMatches")) or 0)]
    age, band = _age(rec.get("dob"), today), _int(rec.get("band"))
    young_banded = age is not None and age < 23 and band is not None and 1 <= band <= 5
    short = lambda c: ESC_SHORT.get(c.get("key"), c.get("label") or c.get("key"))
    lines = []
    if met:
        key = "pass"
        lines += [f"Meets: {short(c)}" for c in met]
    elif partial or young_banded:
        key = "possible"
        lines += [f"Partly: {short(c)}, {_int(c.get('matches'))} of {_int(c.get('requiredMatches'))}" for c in partial]
        if young_banded:
            lines.append(f"Under 23 ({age}) in a Band {band} league")
    else:
        key = "unlikely"
        if not applies and esc.get("reason"):
            lines.append(esc["reason"])
        elif applies:
            lines.append("No ESC criterion met or part-met in the last 24 months")
    lines.append(f"FMDB ESC status: {FMDB_ESC.get(status, status)}")
    return {"key": key, "label": ESC_LABELS[key], "rule": ESC_RULES[key], "lines": lines, "fmdb_status": status}


def _pct(v):
    n = _int(v)
    return f"{n}%" if n is not None else "–"


def _minutes(sec):
    played, avail = _int(sec.get("totalMinutesPlayed")), _int(sec.get("totalAvailableMinutes"))
    if not avail:
        return "No minutes available to him"
    return f"{played or 0:,} of {avail:,} minutes ({_pct(sec.get('percentageOfAvailableMinutes'))})"


def _ordinal(n):
    if n is None:
        return "–"
    suffix = "th" if 10 <= n % 100 <= 20 else {1: "st", 2: "nd", 3: "rd"}.get(n % 10, "th")
    return f"{n}{suffix}"


def gbe_sections(gbe: dict) -> list[dict]:
    """FMDB's GBE breakdown, section by section: a line per criterion with its points, and a total per section."""
    detail = gbe.get("detail") or {}
    out = []

    def line(label, value, points=None, max_points=None, note=None):
        return {"label": label, "value": value, "points": _int(points), "max": _int(max_points), "note": note}

    s = detail.get("internationalAppearances")
    if isinstance(s, dict):
        apps, fixtures = _int(s.get("appearances")) or 0, _int(s.get("totalCompetitiveFixtures")) or 0
        out.append({"key": "international", "label": "International appearances", "points": _int(s.get("pointsAwarded")),
                    "max": _int(s.get("maxPoints")), "lines": [
                        line("Competitive internationals", f"{apps} of {fixtures} ({_pct(s.get('competitivePercentage'))})",
                             s.get("pointsAwarded"), s.get("maxPoints")),
                        line("FIFA ranking of his nation", str(_int(s.get("fifaRanking")) or "–")),
                    ]})
    for key, label in (("domesticMinutes", "Domestic minutes"), ("continentalMinutes", "Continental minutes")):
        s = detail.get(key)
        if isinstance(s, dict):
            out.append({"key": "domestic" if key.startswith("dom") else "continental", "label": label,
                        "points": _int(s.get("pointsAwarded")), "max": _int(s.get("maxPoints")), "lines": [
                            line("Minutes played", _minutes(s), s.get("pointsAwarded"), s.get("maxPoints"),
                                 f"{_int(s.get('totalAppearances')) or 0} appearances"),
                            line("Competition band", s.get("band") or "–"),
                        ]})
    s = detail.get("currentClub")
    if isinstance(s, dict):
        league = s.get("league") or {}
        out.append({"key": "current_club", "label": "Current club league", "points": _int(s.get("pointsAwarded")),
                    "max": _int(s.get("maxPoints")), "lines": [
                        line("League quality", f"{league.get('name') or '–'} ({league.get('band') or 'no band'})",
                             s.get("pointsAwarded"), s.get("maxPoints")),
                    ]})
    s = detail.get("lastClub")
    if isinstance(s, dict):
        league, pos, prog = s.get("league") or {}, s.get("leaguePosition") or {}, s.get("continentalProgression") or {}
        out.append({"key": "last_club", "label": "Last club's season", "points": _int(s.get("pointsAwarded")),
                    "max": _int(s.get("maxPoints")), "lines": [
                        line("League position", f"{_ordinal(_int(pos.get('position')))} in {league.get('name') or '–'} "
                             f"({league.get('band') or 'no band'})", pos.get("pointsAwarded"), pos.get("maxPoints")),
                        line("Continental progression", prog.get("competition") or "No continental competition",
                             prog.get("pointsAwarded"), prog.get("maxPoints")),
                    ]})
    return out


def summarise(rec: dict, today: date | None = None, detail: bool = False) -> dict:
    gbe = gbe_pill(rec)
    out = {"fmdb_id": rec.get("fmdb_id"), "gbe": gbe, "esc": esc_pill(rec, gbe, today)}
    if detail:
        raw = rec.get("gbe") or {}
        status = (raw.get("detail") or {}).get("status") or {}
        sections = gbe_sections(raw) if gbe and gbe["key"] != "exempt" else []
        section_total = sum(s["points"] or 0 for s in sections)
        out["breakdown"] = {
            "name": rec.get("name"), "club": ((raw.get("detail") or {}).get("player") or {}).get("currentClub"),
            "total": _int(status.get("totalPoints")), "max": _int(status.get("maxPoints")) or MAX_POINTS,
            "pass_mark": PASS_POINTS, "period": status.get("period"), "accuracy": _accuracy(raw),
            "reason": status.get("reason"), "sections": sections,
            # FMDB's total stands; flag the (so far unseen) case where its sections don't add up to it.
            "sections_match_total": not sections or section_total == _int(status.get("totalPoints")),
        }
    return out


def _json(v):
    if v is None or isinstance(v, (dict, list)):
        return v
    try:
        return json.loads(v)
    except (TypeError, ValueError):
        return None


def relabel(out):
    """Name each pill from its key with today's labels and rules, so an older snapshot shows current names."""
    for part, labels, rules in (("gbe", GBE_LABELS, GBE_RULES), ("esc", ESC_LABELS, ESC_RULES)):
        pill = out.get(part)
        if pill and pill.get("key") in labels:
            pill["label"], pill["rule"] = labels[pill["key"]], rules[pill["key"]]
    return out


class FmdbSnapshot:
    """The static snapshot: one line per player. Each player's summary stays zlib-compressed in memory against a
    dictionary drawn from the first records (they repeat the same labels), and is unpacked only when asked for.
    `source` is a local path, or a bucket reader with etag() and fetch() (a new upload replaces the copy in memory)."""
    DICT_RECORDS = 40
    CHECK_SECONDS = 30 * 60

    def __init__(self, source):
        self.source = source
        self.meta = {}
        self._loaded = False
        self._tag = None
        self._next_check = 0.0
        self._lock = threading.Lock()

    def _load(self):
        with self._lock:
            if self._loaded:
                return
            try:
                self._read()
            except Exception as e:  # serve nothing rather than fail the page; retry at the next check
                logger.error("FMDB snapshot: load failed: %s: %s", type(e).__name__, e)
                self._rows, self._index, self._zdict = [], {}, b""
            self._loaded = True
            self._next_check = time.monotonic() + self.CHECK_SECONDS

    def _read(self):
        if isinstance(self.source, str):
            opened, tag = gzip.open(self.source, "rt", encoding="utf-8"), None
        else:
            tag = self.source.etag()
            if tag is not None and tag == self._tag:
                return
            opened = gzip.open(self.source.fetch(), "rt", encoding="utf-8")
        rows, index = [], {"cafc": {}, "impect": {}}
        with opened as f:
            meta = json.loads(f.readline())
            first = [line for _, line in zip(range(self.DICT_RECORDS), f)]
            zdict = "".join(line.split("\t", 2)[2] for line in first).encode()[-32768:]

            def add(line):
                cid, impect, body = line.rstrip("\n").split("\t", 2)
                packer = zlib.compressobj(6, zdict=zdict)
                index["cafc"][int(cid)] = len(rows)
                for i in filter(None, impect.split(",")):
                    index["impect"][int(i)] = len(rows)
                rows.append(packer.compress(body.encode()) + packer.flush())

            for line in first:
                add(line)
            for line in f:
                add(line)
        self.meta, self._zdict, self._rows, self._index, self._tag = meta, zdict, rows, index, tag
        # print, because production only logs errors: this line confirms the read worked.
        print(f"FMDB snapshot: loaded {meta.get('built_at')} ({len(rows)} players)", flush=True)

    def _refresh(self):
        with self._lock:
            try:
                self._read()
            except Exception as e:  # keep the copy in memory
                logger.error("FMDB snapshot: refresh failed: %s: %s", type(e).__name__, e)

    def get(self, key):
        if not self._loaded:
            self._load()
        if not isinstance(self.source, str) and time.monotonic() >= self._next_check:
            self._next_check = time.monotonic() + self.CHECK_SECONDS
            threading.Thread(target=self._refresh, name="fmdb-snapshot-refresh", daemon=True).start()
        n = self._index.get(key[0], {}).get(key[1])
        if n is None:
            return None
        unpacker = zlib.decompressobj(zdict=self._zdict)
        return relabel(json.loads(unpacker.decompress(self._rows[n]) + unpacker.flush()))


class BucketObject:
    """The snapshot object in a private S3-compatible bucket (a Railway bucket)."""

    def __init__(self, env=os.environ):
        self.env = env
        self.key = env.get("FMDB_SNAPSHOT_KEY") or "fmdb_eligibility.ndjson.gz"

    def _client(self):
        import boto3
        from botocore.config import Config
        return boto3.client(
            "s3", endpoint_url=self.env.get("FMDB_SNAPSHOT_ENDPOINT"), region_name=self.env.get("FMDB_SNAPSHOT_REGION"),
            aws_access_key_id=self.env.get("FMDB_SNAPSHOT_ACCESS_KEY_ID"),
            aws_secret_access_key=self.env.get("FMDB_SNAPSHOT_SECRET_ACCESS_KEY"),
            config=Config(connect_timeout=5, read_timeout=60, retries={"max_attempts": 2}),
        )

    def etag(self):
        return self._client().head_object(Bucket=self.env["FMDB_SNAPSHOT_BUCKET"], Key=self.key).get("ETag")

    def fetch(self):
        import io
        body = self._client().get_object(Bucket=self.env["FMDB_SNAPSHOT_BUCKET"], Key=self.key)["Body"].read()
        return io.BytesIO(body)


class FmdbEligibility:
    """Reads FMDB records for CAFC players (or their IMPECT ids), one query per request, with a short cache for list pages."""
    TTL_SECONDS = 30 * 60

    def __init__(self, schema=None, links_table=None, identities_table="CAFC_DB.CORE.PLAYER_IDENTITIES",
                 snapshot_file=None):
        schema = (schema if schema is not None else os.getenv("FMDB_SCHEMA") or "").strip().upper()
        links = (links_table if links_table is not None else os.getenv("FMDB_LINKS_TABLE") or "").strip().upper()
        for name in (schema, links, identities_table.upper()):
            if name and not _IDENT.match(name):
                raise ValueError(f"{name!r} is not a plain Snowflake name")
        self.players = f"CAFC_DB.{schema}.PLAYERS" if schema else None
        self.links_sql = (f"SELECT CAFC_PLAYER_ID, FMDB_ID FROM {links}" if links else
                          f"SELECT CAFC_PLAYER_ID, SOURCE_PLAYER_ID AS FMDB_ID FROM {identities_table} "
                          "WHERE SOURCE_SYSTEM = 'FMDB'")
        self.identities = identities_table.upper()
        source = None
        if snapshot_file is None:
            if os.getenv("FMDB_SNAPSHOT", "").lower() == "off":
                snapshot_file = ""
            elif os.getenv("FMDB_SNAPSHOT_BUCKET"):
                source = BucketObject()
            else:
                snapshot_file = os.getenv("FMDB_SNAPSHOT_FILE") or SNAPSHOT_FILE
        if source is None and snapshot_file and os.path.exists(snapshot_file):
            source = snapshot_file
        # The live schema wins; the snapshot serves when there is none.
        self.snapshot = FmdbSnapshot(source) if not schema and source is not None else None
        if self.snapshot is not None and os.getenv("FMDB_SNAPSHOT_PRELOAD", "1") != "0":
            threading.Thread(target=self.snapshot._load, name="fmdb-snapshot", daemon=True).start()
        self._cache: dict[tuple, tuple[float, dict | None]] = {}
        self._lock = threading.Lock()

    @property
    def enabled(self):
        return self.players is not None or self.snapshot is not None

    def _query(self, cursor, keys, detail):
        """keys: ("cafc", CAFC_PLAYER_ID) or ("impect", IMPECT id), as list rows hold one or the other. An IMPECT id
        counts only when it resolves to exactly one CAFC player."""
        gbe = "p.RECORD:gbe" if detail else (
            "OBJECT_INSERT(OBJECT_DELETE(p.RECORD:gbe, 'detail'), 'detail', "
            "OBJECT_CONSTRUCT('status', p.RECORD:gbe:detail:status))")
        cursor.execute(
            f"""
            WITH want AS (
                SELECT VALUE[0]::VARCHAR AS K, VALUE[1]::NUMBER AS I FROM TABLE(FLATTEN(INPUT => PARSE_JSON(%s)))
            ), ids AS (
                SELECT K, I, I AS CAFC_PLAYER_ID FROM want WHERE K = 'cafc'
                UNION ALL
                SELECT w.K, w.I, MIN(r.CAFC_PLAYER_ID) FROM want w
                JOIN {self.identities} r ON r.SOURCE_SYSTEM = 'IMPECT' AND r.SOURCE_PLAYER_ID = TO_VARCHAR(w.I)
                WHERE w.K = 'impect' GROUP BY w.K, w.I HAVING COUNT(DISTINCT r.CAFC_PLAYER_ID) = 1
            ), l AS (
                SELECT CAFC_PLAYER_ID, FMDB_ID FROM ({self.links_sql})
                WHERE CAFC_PLAYER_ID IN (SELECT CAFC_PLAYER_ID FROM ids)
                QUALIFY COUNT(*) OVER (PARTITION BY CAFC_PLAYER_ID) = 1
            ), latest AS (
                SELECT p.* FROM {self.players} p WHERE p.FMDB_ID IN (SELECT FMDB_ID FROM l)
                QUALIFY ROW_NUMBER() OVER (PARTITION BY p.FMDB_ID ORDER BY p.LOADED_AT DESC) = 1
            )
            SELECT ids.K, ids.I, p.FMDB_ID, COALESCE(p.RECORD:commonName, p.RECORD:name)::VARCHAR, {gbe},
                   p.RECORD:esc, p.RECORD:country:name::VARCHAR, p.RECORD:secondCountry:name::VARCHAR,
                   p.RECORD:clubsCompetitionGBEBand, p.RECORD:clubCompetition:name::VARCHAR,
                   p.RECORD:dateOfBirth::VARCHAR
            FROM ids JOIN l ON l.CAFC_PLAYER_ID = ids.CAFC_PLAYER_ID JOIN latest p ON p.FMDB_ID = l.FMDB_ID
            """,
            (json.dumps(sorted([k, int(i)] for k, i in keys)),),
        )
        out = {}
        for kind, key_id, fid, name, gbe_v, esc_v, country, second, band, comp, dob in cursor.fetchall():
            rec = {"fmdb_id": str(fid), "name": name, "gbe": _json(gbe_v), "esc": _json(esc_v), "country": country,
                   "second_country": second, "band": _int(_json(band)) if band is not None else None,
                   "competition": comp, "dob": dob}
            out[(kind, int(key_id))] = summarise(rec, detail=detail)
        return out

    def for_player(self, cursor, cafc_id):
        """The pills and GBE breakdown for one CAFC player, or None when FMDB has no linked record."""
        if not self.enabled or cafc_id is None:
            return None
        if self.players is None:
            out = self.snapshot.get(("cafc", int(cafc_id)))
            if out:
                out["as_of"] = self.snapshot.meta.get("built_at")
            return out
        return self._query(cursor, [("cafc", int(cafc_id))], detail=True).get(("cafc", int(cafc_id)))

    @staticmethod
    def row_key(cafc_id, impect_id):
        """A list row's lookup key: its CAFC id, else its IMPECT id (external rows often carry only that)."""
        if cafc_id is not None:
            return ("cafc", int(cafc_id))
        if impect_id is not None:
            return ("impect", int(impect_id))
        return None

    def for_players(self, cursor, keys):
        """{row_key: pills} for list rows; rows with no linked FMDB record are left out."""
        if not self.enabled:
            return {}
        keys = {k for k in keys if k is not None}
        if self.players is None:
            found = {k: self.snapshot.get(k) for k in keys}
            return {k: {**v, "breakdown": None} for k, v in found.items() if v}
        now = time.monotonic()
        with self._lock:
            hits = {k: v for k, (exp, v) in ((k, self._cache[k]) for k in keys if k in self._cache) if exp > now}
        missing = keys - hits.keys()
        if missing:
            fresh = self._query(cursor, missing, detail=False)
            with self._lock:
                for k in missing:
                    self._cache[k] = (now + self.TTL_SECONDS, fresh.get(k))
            hits.update({k: fresh.get(k) for k in missing})
        return {k: v for k, v in hits.items() if v is not None}


fmdb_eligibility = FmdbEligibility()
