"""CAFC Style tab: real scout-bundle schema, role alignment and optional GI."""
import base64
import gzip
import json
import sys
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parents[1]))
from services.data_scores import DataScores, KEEP, parse_page


def blob(name, obj):
    data = base64.b64encode(gzip.compress(json.dumps(obj).encode())).decode()
    return f'<script type="application/octet-stream" id="d-{name}">{data}</script>'


def fixture(metrics=True, align=True):
    cols = ("id",) + KEEP + ("cafcCore", "cafcFull", "cafcFullStatus", "cafcAttr", "cafcMet", "cafcGroup")
    role = {"role": "wide", "label": "Wide", "brief": "Hold width.",
            "attributes": [{"slug": "direct", "label": "Direct", "weight": .6}]}
    role2 = {"role": "inside", "label": "Inside", "attributes": [{"slug": "direct", "label": "Direct"}]}
    specs = [
        {"role": "inside", "attributes": [{"slug": "direct", "metrics": [{"key": "inside_m", "label": "Inside metric"}]}]},
        {"role": "wide", "attributes": [{"slug": "direct", "metrics": [{"key": "takeons", "label": "Take-ons"},
                                                                       {"key": "runs", "label": "Runs", "source": "SkillCorner GI"}]}]},
    ]
    def row(pid, season, status):
        return {"id": pid, "season": season, "t": 2026 if season == "25/26" else 2025,
                "min": 1300, "club": "Test FC", "league": "Championship", "ch": 106,
                "cafcCore": [68, 43], "cafcFull": [72, 50], "cafcFullStatus": status,
                "cafcAttr": [[["Direct", 66, 70, True]], [["Direct", 43, 50, False]]],
                "cafcMet": [[1, 1], [0, 1]], "cafcGroup": "Championship regulars"}

    rows = [row(8, "25/26", "ok"), row(7, "25/26", "ok"), row(7, "24/25", "partial")]
    html = blob("meta", {"columns": cols, "positions": {"winger": {"label": "Winger"}}, "cafc": {"winger": [role, role2]}})
    html += blob("winger", [[r.get(k) for r in rows] for k in cols])
    if metrics:
        cells = [[1, 11, 2, 22, 3, 33], [4, 44, 5, 55, 6, 66], [7, 77, 8, 88, 9, 99]]
        html += blob("cafc_metrics_winger", {"roles": specs, "rows": cells if align else cells[:1]})
    return parse_page(html)


def test_style_reads_season_role_and_metric_data_by_keys():
    index = fixture()
    scores = DataScores(env={})
    scores.current = lambda: ({"built_at": "2026-12-13"}, index)
    result = scores.style_for_player(7)
    assert result["available"] and result["run"]["built_at"] == "2026-12-13"
    older = result["rows"][1]
    row = result["rows"][0]
    assert (row["season"], row["club"], row["min"], row["group"]) == ("25/26", "Test FC", 1300, "Championship regulars")
    wide, inside = row["roles"]
    assert (wide["key"], wide["value"], wide["gi"], wide["met"], wide["total"]) == ("wide", 68, 72, 1, 1)
    assert inside["attributes"][0]["metrics"][0]["percentile"] == 44
    attr = wide["attributes"][0]
    assert (attr["weight"], attr["met"], attr["full"]) == (.6, True, 70)
    assert [(m["key"], m["value"], m["percentile"], m["gi"]) for m in attr["metrics"]] == [
        ("takeons", 5, 55, False), ("runs", 6, 66, True)]
    o = older["roles"][0]
    assert o["gi"] is None and o["attributes"][0]["full"] is None
    assert [m["key"] for m in o["attributes"][0]["metrics"]] == ["takeons"]
    assert not scores.style_for_player(999)["available"]


def test_optional_or_wrong_length_metric_sidecar_preserves_attribute_data():
    for index in (fixture(metrics=False), fixture(align=False)):
        row = index.style_details.for_player(index, 7, 3)[0]
        assert row["roles"][0]["attributes"][0]["value"] == 66
        assert row["roles"][0]["attributes"][0]["metrics"] == []
