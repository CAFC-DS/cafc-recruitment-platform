"""Build the static FMDB eligibility snapshot the backend serves when FMDB_SCHEMA is not set.

Reads FMDB player records and FMDB-to-CAFC links, applies the pill rules (services.fmdb_eligibility.summarise,
with the GBE breakdown) and writes data/fmdb_eligibility.ndjson.gz: a header line {"built_at", "source", "players"},
then one line per player: CAFC id, tab, comma-separated IMPECT ids, tab, the summary as JSON.

IMPECT ids are included because external list rows carry only those; an IMPECT id is kept only when it names exactly
one CAFC player. Rebuild and redeploy to refresh: the pills show FMDB as of built_at.

Usage (a role that can read the FMDB schema, the links table and CAFC_DB.CORE):
    python tools/build_fmdb_snapshot.py --schema FMDB_RAW_DEV_HUMARJI \
        --links CAFC_DB.FMDB_RAW_STAGING_DEV_HUMARJI.DEV_FMDB_CAFC_LINKS
--upload then puts the file in the private bucket the backend reads (FMDB_SNAPSHOT_BUCKET, _ENDPOINT, _REGION,
_ACCESS_KEY_ID, _SECRET_ACCESS_KEY: the bucket's own read-write credentials); the backend picks it up within 30 minutes.
The file is licensed player data: never commit it (the repo is public).
Without --links the links come from CORE.PLAYER_IDENTITIES (SOURCE_SYSTEM = 'FMDB').
Connection: SNOWFLAKE_ACCOUNT, SNOWFLAKE_USER, SNOWFLAKE_PRIVATE_KEY_PATH, SNOWFLAKE_ROLE, SNOWFLAKE_WAREHOUSE.
"""
import argparse
import gzip
import json
import os
import sys
from datetime import date, datetime, timezone

sys.path.insert(0, os.path.dirname(os.path.dirname(os.path.abspath(__file__))))
from services.fmdb_eligibility import BucketObject, FmdbEligibility, _int, _json, summarise  # noqa: E402

from services.fmdb_eligibility import SNAPSHOT_FILE as OUT  # noqa: E402


def connect():
    import snowflake.connector
    from cryptography.hazmat.primitives import serialization
    with open(os.path.expanduser(os.environ["SNOWFLAKE_PRIVATE_KEY_PATH"]), "rb") as f:
        key = serialization.load_pem_private_key(f.read(), password=None)
    der = key.private_bytes(serialization.Encoding.DER, serialization.PrivateFormat.PKCS8,
                            serialization.NoEncryption())
    return snowflake.connector.connect(
        account=os.environ["SNOWFLAKE_ACCOUNT"], user=os.environ["SNOWFLAKE_USER"], private_key=der,
        role=os.environ.get("SNOWFLAKE_ROLE"), warehouse=os.environ.get("SNOWFLAKE_WAREHOUSE"), database="CAFC_DB")


def main(argv=None):
    ap = argparse.ArgumentParser(description=__doc__.split("\n\n")[0])
    ap.add_argument("--schema", required=True, help="FMDB raw schema in CAFC_DB, e.g. FMDB_RAW")
    ap.add_argument("--links", default="", help="dev links table (FMDB_ID, CAFC_PLAYER_ID); default PLAYER_IDENTITIES")
    ap.add_argument("--out", default=OUT)
    ap.add_argument("--upload", action="store_true", help="upload to the FMDB_SNAPSHOT_BUCKET bucket")
    a = ap.parse_args(argv)
    reader = FmdbEligibility(schema=a.schema, links_table=a.links)  # validates the names
    cur = connect().cursor()
    cur.execute(f"""
        WITH l AS (
            SELECT CAFC_PLAYER_ID, FMDB_ID FROM ({reader.links_sql})
            QUALIFY COUNT(*) OVER (PARTITION BY CAFC_PLAYER_ID) = 1
        ), latest AS (
            SELECT p.* FROM {reader.players} p WHERE p.FMDB_ID IN (SELECT FMDB_ID FROM l)
            QUALIFY ROW_NUMBER() OVER (PARTITION BY p.FMDB_ID ORDER BY p.LOADED_AT DESC) = 1
        )
        SELECT l.CAFC_PLAYER_ID, p.FMDB_ID, COALESCE(p.RECORD:commonName, p.RECORD:name)::VARCHAR, p.RECORD:gbe,
               p.RECORD:esc, p.RECORD:country:name::VARCHAR, p.RECORD:secondCountry:name::VARCHAR,
               p.RECORD:clubsCompetitionGBEBand, p.RECORD:clubCompetition:name::VARCHAR, p.RECORD:dateOfBirth::VARCHAR
        FROM l JOIN latest p ON p.FMDB_ID = l.FMDB_ID
    """)
    today = date.today()
    records = {}
    for cid, fid, name, gbe, esc, country, second, band, comp, dob in cur.fetchall():
        rec = {"fmdb_id": str(fid), "name": name, "gbe": _json(gbe), "esc": _json(esc), "country": country,
               "second_country": second, "band": _int(_json(band)) if band is not None else None,
               "competition": comp, "dob": dob}
        out = summarise(rec, today, detail=True)
        if out["gbe"] or out["esc"]:
            records[int(cid)] = out
    cur.execute(f"""
        SELECT TRY_TO_NUMBER(SOURCE_PLAYER_ID), MIN(CAFC_PLAYER_ID) FROM {reader.identities}
        WHERE SOURCE_SYSTEM = 'IMPECT' AND TRY_TO_NUMBER(SOURCE_PLAYER_ID) IS NOT NULL
        GROUP BY 1 HAVING COUNT(DISTINCT CAFC_PLAYER_ID) = 1
    """)
    impect = {}
    for i, c in cur.fetchall():
        if int(c) in records:
            impect.setdefault(int(c), []).append(int(i))
    header = {"built_at": datetime.now(timezone.utc).isoformat(timespec="seconds"),
              "source": f"CAFC_DB.{a.schema.upper()}" + (f" via {a.links.upper()}" if a.links else ""),
              "players": len(records)}
    with gzip.open(a.out, "wt", encoding="utf-8", compresslevel=9) as f:
        f.write(json.dumps(header) + "\n")
        for cid in sorted(records):
            ids = ",".join(str(i) for i in sorted(impect.get(cid, [])))
            f.write(f"{cid}\t{ids}\t{json.dumps(records[cid], separators=(',', ':'), ensure_ascii=False)}\n")
    print(f"{len(records)} players ({sum(map(len, impect.values()))} IMPECT ids) -> {a.out} "
          f"({os.path.getsize(a.out) / 1e6:.1f} MB)")
    if a.upload:
        target = BucketObject()
        target._client().upload_file(a.out, os.environ["FMDB_SNAPSHOT_BUCKET"], target.key)
        print(f"uploaded to {os.environ['FMDB_SNAPSHOT_BUCKET']}/{target.key}")

if __name__ == "__main__":
    main()
