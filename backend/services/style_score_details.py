"""Read the CAFC Style Score drill-down already emitted in the private scout bundle."""
import gzip
import json
import logging
import math
from base64 import b64decode

logger = logging.getLogger(__name__)
STYLE_COLUMNS = ("cafcAttr", "cafcMet", "cafcGroup")


def _at(seq, i):
    return seq[i] if isinstance(seq, (list, tuple)) and i < len(seq) else None


def _number(v, decimals=1):
    return round(v, decimals) if isinstance(v, (int, float)) and not isinstance(v, bool) and math.isfinite(v) else None


class StyleScoreDetails:
    """Per-position bundles align by row, not by player across differing seasons/leagues."""
    def __init__(self):
        self.spec = {}
        self.pools = {}
        self.rows = {}
        self.pool_start = {}
        self.pool_count = {}

    def add_pool(self, key, start, count, blob):
        self.pool_start[key], self.pool_count[key] = start, count
        if blob:
            self.pools[key] = blob

    def add_row(self, i, values):
        extras = [values.get(k) for k in STYLE_COLUMNS]
        if any(extras):
            # Keep one compact value rather than persistent nested Python objects for every scored row.
            self.rows[i] = json.dumps(extras, separators=(",", ":"), ensure_ascii=False)

    def _load_pool(self, key):
        if key not in self.pools:
            return None
        try:
            parsed = json.loads(gzip.decompress(b64decode(self.pools[key])))
            if len(parsed["rows"]) != self.pool_count[key]:
                raise ValueError("misaligned style metric rows")
            order, offset = {}, 0
            for role in parsed["roles"]:
                for a in role["attributes"]:
                    order[(role["role"], a["slug"])] = [(m, offset + 2 * j) for j, m in enumerate(a["metrics"])]
                    offset += 2 * len(a["metrics"])
            return parsed["rows"], order, offset
        except (KeyError, TypeError, ValueError, OSError, EOFError) as exc:
            logger.warning("Cannot read style metric detail for %s: %s", key, exc)
            return None

    def for_player(self, index, player_id, role_limit):
        pools = {}
        output = []
        for i in index.row_numbers(player_id):
            position_key = index.words[index.position_key[i]]
            role_specs = self.spec.get(position_key) or []
            cores = index.cafc_core[i * role_limit:(i + 1) * role_limit]
            if not any(_number(v) is not None for v in cores):
                continue
            fulls = index.cafc_full[i * role_limit:(i + 1) * role_limit]
            status = index.words[index.cafc_status[i]] or None
            attrs, counts, group = json.loads(self.rows[i]) if i in self.rows else [None, None, None]
            if position_key not in pools:
                pools[position_key] = self._load_pool(position_key)
            pool = pools[position_key]
            metrics, order = None, {}
            if pool is not None:
                cells, order, span = pool
                cell = _at(cells, i - self.pool_start[position_key])
                if isinstance(cell, list) and len(cell) == span:
                    metrics = cell
            roles = []
            for j, r in enumerate(role_specs[:role_limit]):
                core = _number(cores[j])
                if core is None:
                    continue
                role = r.get("role") or str(j)
                threshold = _number(r.get("met_threshold")) or 60
                gi = _number(fulls[j]) if status == "ok" else None
                details = []
                for k, spec in enumerate(r.get("attributes") or []):
                    key = spec.get("slug") or str(k)
                    readings = _at(_at(attrs, j), k)
                    items = []
                    for m, at in order.get((role, key), []) if metrics is not None else []:
                        gi_metric = m.get("source") == "SkillCorner GI" or bool(m.get("full_only"))
                        value, pct = _number(metrics[at], 3), _number(metrics[at + 1])
                        if gi_metric and (gi is None or value is None):
                            continue
                        items.append({"key": m["key"], "label": m.get("label") or m["key"],
                                      "value": value, "percentile": pct, "percent": bool(m.get("percent")),
                                      "lower_better": bool(m.get("lower_better")), "gi": gi_metric})
                    met = _at(readings, 3)
                    details.append({"key": key, "label": _at(readings, 0) or spec.get("label") or key,
                                    "value": _number(_at(readings, 1)), "full": _number(_at(readings, 2)) if gi is not None else None,
                                    "met": met if isinstance(met, bool) else None, "note": spec.get("note"),
                                    "weight": _number(spec.get("weight"), 3), "metrics": items})
                count = _at(counts, j)
                roles.append({"key": role, "label": r.get("label") or role, "value": core, "gi": gi,
                              "brief": r.get("brief"), "threshold": threshold, "met": _at(count, 0), "total": _at(count, 1),
                              "scout_only": r.get("scout_only") or [], "attributes": details})
            if not roles:
                continue
            output.append(dict({k: index.words[index.text[k][i]] for k in ("season", "club", "league", "position")},
                               min=_number(index.numbers["min"][i], 0), t=_number(index.numbers["t"][i], 3),
                               group=group, gi_status=status, roles=roles))
        output.sort(key=lambda row: (-(row["t"] or 0), -(row["min"] or 0)))
        for row in output:
            row.pop("t")
        return output
