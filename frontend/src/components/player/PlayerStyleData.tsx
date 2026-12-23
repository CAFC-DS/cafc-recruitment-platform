import React, { useEffect, useId, useState } from "react";
import axiosInstance from "../../axiosInstance";
import "./PlayerStyleData.css";
import "./TechnicalDataSection.css";
import PolarPizza, { type PizzaGroup } from "./PolarPizza";
import { useTheme } from "../../contexts/ThemeContext";
import { getCafcStyleStyle } from "../../utils/colorUtils";

type Metric = { key: string; label: string; value: number | null; percentile: number | null; percent: boolean; gi: boolean; lower_better: boolean };
type Attribute = { key: string; label: string; value: number | null; full: number | null; met: boolean | null; note: string | null; weight: number | null; metrics: Metric[] };
type Role = { key: string; label: string; value: number | null; gi: number | null; brief: string | null; threshold: number; met: number | null; total: number | null; scout_only: string[]; attributes: Attribute[] };
type StyleRow = { season: string; club: string; league: string; position: string; min: number | null; group: string | null; gi_status: string | null; roles: Role[] };
type StyleResponse = { available: boolean; message: string | null; run: { built_at: string | null } | null; rows: StyleRow[] };
const score = (n: number | null) => n == null ? "—" : n.toLocaleString("en-GB", { maximumFractionDigits: 1 });
const reading = (m: Metric) => m.value == null ? "—" : m.percent ? `${Math.round(100 * m.value)}%` : m.value.toLocaleString("en-GB", {maximumFractionDigits: Math.abs(m.value) >= 100 ? 0 : Math.abs(m.value) >= 10 ? 1 : 2});
const shortName = (label: string) => label.split(/[:(,]/)[0].replace(/\s*\/.*$/, "").trim();
const detail = (label: string) => label.slice(shortName(label).length).replace(/^[\s:/(,]+|\)$/g, "").trim();
const best = (r: StyleRow) => r.roles.reduce((a, b, i) => b.value != null && (r.roles[a].value == null || b.value > r.roles[a].value!) ? i : a, 0);

function StyleView({ playerId }: { playerId: string }) {
  const [state, setState] = useState<StyleResponse | "error" | null>(null);
  const [attempt, setAttempt] = useState(0);
  const [rowIdx, setRowIdx] = useState(0);
  const [roleIdx, setRoleIdx] = useState(0);
  const detailId = useId();
  const { theme } = useTheme();
  useEffect(() => {
    const c = new AbortController();
    axiosInstance.get<StyleResponse>(`/players/${encodeURIComponent(playerId)}/style-data`, { signal: c.signal })
      .then(({data}) => {
        if (c.signal.aborted) return;
        if (!data.available && data.message === "Data scores are unavailable right now.") { setState("error"); return; }
        const first = data.rows[0];
        setRowIdx(0);
        setRoleIdx(first?.roles.length ? best(first) : 0);
        setState(data);
      })
      .catch(() => { if (!c.signal.aborted) setState("error"); });
    return () => c.abort();
  }, [playerId, attempt]);
  if (state === "error") return <div className="td-shell td-state" role="alert"><p>Style data could not load.</p><button type="button" className="td-retry" onClick={() => { setState(null); setAttempt(n => n + 1); }}>Try again</button></div>;
  if (!state) return <div className="td-shell td-state" role="status">Loading style data…</div>;
  const row = state.rows[rowIdx];
  const role = row?.roles[roleIdx];
  if (!state.available || !row || !role) return <div className="td-shell td-state">{state.message || "No CAFC Style Score for this player."}</div>;
  const attrScored = role.attributes.filter(a => a.value != null).length;
    const groups: PizzaGroup[] = role.attributes.map((a) => ({
    key: a.key, label: shortName(a.label), score: a.value, colour: a.met ? "#2F8F5B" : a.met === false ? "#9aa1ad" : "#d5d9df",
    slices: [{ key: a.key, label: shortName(a.label), value: a.value, title: `${a.label}: ${score(a.value)} (${role.threshold} or better to meet it)` }],
  }));
  const missed = role.attributes.filter(a => a.met === false);
  const context = [row.position, row.club, row.league, row.season, row.min != null ? `${row.min.toLocaleString("en-GB")} min` : null].filter(Boolean).join(" · ");
  return <section className="psd td-overview" aria-labelledby={`${detailId}-title`}>
   <div className="td-ov-main">
    <header className="psd-header td-ov-head">
      <div><h2 id={`${detailId}-title`}>CAFC Style Score</h2><p>{context}</p></div>
      {state.rows.length > 1 && <label className="psd-season"><span>Season</span><select value={rowIdx} onChange={e => { const next = Number(e.target.value); setRowIdx(next); setRoleIdx(best(state.rows[next])); }}>
        {state.rows.map((season, i) => <option key={i} value={i}>{season.season} · {season.position}{season.club ? ` · ${season.club}` : ""}</option>)}
      </select></label>}
    </header>
    {row.roles.length > 1 && <div className="psd-role-options" role="group" aria-label="Charlton role">
      {row.roles.map((r,i) => <button type="button" key={r.key} aria-pressed={roleIdx === i} onClick={() => setRoleIdx(i)}>{r.label} <b>{score(r.value)}</b>{i === best(row) && <small>Best fit</small>}</button>)}
    </div>}
    <dl className="td-scores psd-scores" key={role.key}>
      <div className="td-score-main" title="How closely his game matches this Charlton role, 0 to 100. Style, not quality."><dt>Style fit · {role.label}</dt><dd><b className="psd-box" style={role.value == null ? undefined : getCafcStyleStyle(role.value, theme.isDark)}>{role.value == null ? "—" : Math.round(role.value)}</b><small>/ 100</small></dd></div>
      <div title={`An attribute is met at ${score(role.threshold)} or better`}><dt>Attributes met</dt><dd className="psd-num">{role.met != null && role.total != null ? <>{role.met}<small> of {role.total}</small></> : "—"}</dd></div>
      <div title={role.gi != null ? "The same role scored with SkillCorner game intelligence: an alternate score, not a bonus" : row.gi_status === "partial" ? "Under 450 SkillCorner GI minutes" : "No SkillCorner GI score in this sample"}><dt>With SkillCorner GI</dt><dd>{role.gi != null ? <b className="psd-box psd-box-sm" style={getCafcStyleStyle(role.gi, theme.isDark)}>{Math.round(role.gi)}</b> : <span className="psd-num psd-none">—</span>}</dd></div>
    </dl>
    <p className="psd-verdict">{role.brief && <>{role.brief}. </>}{role.met != null && role.total != null && (missed.length === 0
      ? <>Meets <b>all {role.total}</b> attributes.</>
      : <>Meets <b>{role.met} of {role.total}</b>; short on {missed.map((a, i) => <React.Fragment key={a.key}>{i ? (i === missed.length - 1 ? " and " : ", ") : ""}<b>{shortName(a.label).toLowerCase()}</b> ({a.value == null ? "—" : Math.round(a.value)})</React.Fragment>)}.</>)}</p>
    {attrScored ? <div className="td-catlist psd-attrs" key={`${rowIdx}:${roleIdx}`}>
      {role.attributes.map(a => <details key={a.key} className="psd-attribute">
        <summary className="td-catrow is-usable" style={{ ["--cc" as string]: a.met ? "#2F8F5B" : a.met === false ? "#9aa1ad" : "#d5d9df" }}>
          <i className="td-catdot" aria-hidden="true" />
          <span className="td-catname"><b title={a.label}>{shortName(a.label)}</b><small>{[a.label !== shortName(a.label) ? detail(a.label) : null, a.note, a.weight != null && a.weight !== 1 ? `weight ×${a.weight}` : null].filter(Boolean).join(" · ")}</small></span>
          <span className="psd-track" aria-hidden="true"><i style={{ width: `${Math.max(0, Math.min(100, a.value ?? 0))}%` }}/><em style={{ left: `${role.threshold}%` }}/></span>
          <b className="psd-val" style={a.value == null ? undefined : getCafcStyleStyle(a.value, theme.isDark)} aria-label={`${score(a.value)}, ${a.met === true ? "met" : a.met === false ? "not met" : "no score"}`}>{a.value == null ? "—" : Math.round(a.value)}</b>
          <svg className="psd-chev" width="14" height="14" viewBox="0 0 16 16" aria-hidden="true"><path d="m6 3 5 5-5 5" fill="none" stroke="currentColor" strokeWidth="1.5"/></svg>
        </summary>
        <div className="psd-metrics">
          {a.full != null && role.gi != null && a.full !== a.value && <p>Attribute with GI: <b>{score(a.full)}</b></p>}
          {a.metrics.length ? <table><thead><tr><th scope="col">Metric</th><th scope="col">Value</th><th scope="col">Percentile</th></tr></thead><tbody>
            {a.metrics.map((m,i) => <tr key={`${m.key}:${i}`}><td>{m.label}{m.gi && <small>SkillCorner GI only</small>}{m.lower_better && <small>Lower is better</small>}</td><td>{reading(m)}</td><td>{score(m.percentile)}</td></tr>)}
          </tbody></table> : <p>Metric detail is not included in this scoring snapshot.</p>}
        </div>
      </details>)}
      <p className="td-catfoot">Each attribute is 0–100 against {row.group ? row.group.replace(/\s*\(.*\)$/, "") : "the comparison group"}; the tick marks {score(role.threshold)}, the level to meet it. Click a row for its metrics.</p>
    </div> : <p className="psd-metrics">This snapshot has role scores but no attribute breakdown.</p>}
    {role.scout_only.length > 0 && <p className="psd-foot"><b>Scout only, not scored:</b> {role.scout_only.join(", ")}.</p>}
    {state.run?.built_at && <p className="psd-foot">Scoring snapshot: {state.run.built_at.slice(0,10)}</p>}
   </div>
   {attrScored > 0 && <div className="td-ov-chart psd-chart">
     <PolarPizza groups={groups} label={`Attribute scores for ${role.label}: ${role.attributes.map((a) => `${a.label} ${score(a.value)}`).join(", ")}`}
       scale={{ lo: 0, hi: 100, rings: [20, 40, role.threshold, 80], mid: role.threshold }} />
     <div className="pp-key psd-key"><span className="pp-k" style={{ ["--pc" as string]: "#2F8F5B" }}><i aria-hidden="true" />Met ({role.threshold}+)</span><span className="pp-k" style={{ ["--pc" as string]: "#9aa1ad" }}><i aria-hidden="true" />Not met</span></div>
   </div>}
  </section>;
}

// Remount on profile navigation so the previous player's scores never flash while loading.
export default function PlayerStyleData({playerId}: {playerId: string}) {
  return <StyleView key={playerId} playerId={playerId} />;
}
