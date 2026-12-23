import React, { useCallback, useEffect, useLayoutEffect, useMemo, useRef, useState } from "react";
import axiosInstance from "../../axiosInstance";
import { DataScoreBox } from "./PlayerDataScore";
import TechnicalBars, { categoryColour, extremes } from "./TechnicalBars";
import PolarPizza, { PizzaKey, type PizzaGroup } from "./PolarPizza";
import TechnicalDataExtras, { RoleFit, SimilarPlayer, TechnicalOutlook, TechnicalScores } from "./TechnicalDataExtras";
import "./TechnicalDataSection.css";

/** Technical data tab: the categories behind a player's Data Score and the metrics behind each category, all on the
 * Championship scale (100 = Championship average at the position, 10 = one standard deviation), each set against
 * boxes for his own league's regulars and the Championship's. Data comes from the data-scoring app's weekly page via
 * GET /players/{id}/technical-data (admin and senior manager). */

/** 10th, 25th, 50th, 75th and 90th percentile of a reading among a league's regulars. */
export type Box = [number, number, number, number, number];
/** A league's regulars on one category or metric: their box, their average, and the share of them this player beats
 * (null when he has no reading). The whole entry is null when the league has too few regulars. */
export interface Reference { q: Box; mean: number; beats: number | null }

/** One metric behind a category (data-scoring build_metric_breakdown.py). ch is its reading on the category's
 * Championship scale, so the category score is the average of its metrics' ch; value is the real figure. */
export interface TechnicalMetric {
  key: string;
  label: string;
  percent: boolean;
  lower_better: boolean;
  ch: number | null;
  value: number | null;
  own?: Reference | null;
  champ?: Reference | null;
  champ_value?: number | null;
}

export interface TechnicalCategory {
  key: string;
  label: string;
  ch: number | null;
  band: number | null;
  band_name: string | null;
  metrics: TechnicalMetric[] | null;
  own?: Reference | null;
  champ?: Reference | null;
}

/** Which regulars a box is drawn from. season is one season or a span ("2025–2026"): a league-season with under
 * min_regulars is combined with the seasons before it (up to pool_seasons). in_progress names this season when it was
 * set aside as still under way; missing means even pool_seasons seasons fell short, so there is no box. */
export interface ReferenceGroup {
  league?: string;
  season: string;
  seasons?: string[];
  n: number;
  pooled?: boolean;
  same_season?: boolean;
  in_progress?: string | null;
  missing?: boolean;
}

export interface TechnicalReference {
  own: (ReferenceGroup & { league: string }) | null;
  champ: ReferenceGroup | null;
  min_regulars?: number;
  pool_seasons?: number;
}

export interface TechnicalRow {
  season: string;
  league: string;
  club: string;
  position: string;
  position_key: string;
  min: number | null;
  t: number | null;
  ch: number | null;
  band?: number | null;
  band_name: string | null;
  categories: TechnicalCategory[];
  reference?: TechnicalReference;
  has_metrics: boolean;
  scores?: TechnicalScores;
  outlook?: TechnicalOutlook;
  role_fit?: RoleFit | null;
  similar?: SimilarPlayer[];
}

export interface TechnicalDataResponse {
  available: boolean;
  message: string | null;
  run: { run_id: string; built_at: string | null } | null;
  rows: TechnicalRow[];
}

const SMALL_SAMPLE = 900;
// The category table's two views: the box plots against both leagues, or every metric as a bar from 100 (Traits-style).
// The choice is remembered per browser.
type CategoryView = "distribution" | "bars";
const VIEW_KEY = "technicalCategoryView";
const readView = (): CategoryView => { try { return localStorage.getItem(VIEW_KEY) === "distribution" ? "distribution" : "bars"; } catch { return "bars"; } };
const LO = 70, HI = 130; // the strips' fixed axis; the scout app's ruler is 80-125
// The scout app's CH bands (dashboard/scout/scout.js BANDS), the same cut-offs the backend uses.
const BANDS: [number, string][] = [[116, "Elite"], [108, "Strong starter"], [103, "Starter"], [98, "Average"], [92, "Squad level"], [-Infinity, "Below Championship level"]];
export const bandOf = (v: number | null | undefined) => (v == null ? null : 5 - BANDS.findIndex(([cut]) => Math.floor(v + 0.5) >= cut));

const clamp = (v: number, lo: number, hi: number) => Math.max(lo, Math.min(hi, v));
const round = (v: number | null | undefined) => (v == null ? "—" : String(Math.round(v)));
const seasonLabel = (s: string) => s.split("–").map((x) => (/^\d{2}\/\d{2}$/.test(x) ? `20${x}` : x)).join("–");

/** A real figure, formatted as the scout app shows it (dashboard/scout/scout.js showMetricValue). */
const formatNumber = (m: Pick<TechnicalMetric, "key" | "percent">, v: number | null | undefined) => {
  if (v == null) return null;
  if (m.percent) return `${Math.round(v * 100)}%`;
  if (m.key === "r_pass_over_expected") return `${v >= 0 ? "+" : "−"}${Math.abs(v * 100).toFixed(1)} pts`;
  return v.toFixed(Math.abs(v) >= 100 ? 0 : Math.abs(v) >= 10 ? 1 : 2);
};
export const formatValue = (m: TechnicalMetric) => formatNumber(m, m.value);

/** Labels carry their unit ("Shots per 90", "Interceptions per 1,000 opponent touches"); the unit moves to the line
 * underneath so the name stays short. */
export const shortLabel = (label: string) =>
  label.replace(/ per 90$/, "").replace(/ per 1,000 [a-z ]+$/, "").replace(/ \(share\)$/, "");
const unitOf = (label: string) => {
  const per = label.match(/ (per 90|per 1,000 [a-z ]+)$/);
  return per ? per[1] : null;
};

/** One sentence for the top of the panel: where he is above and below the Championship, and, for a category below
 * it, whether he is still ahead of his own league there. */
export const verdict = (row: TechnicalRow) => {
  const scored = row.categories.filter((c) => c.ch != null) as (TechnicalCategory & { ch: number })[];
  if (!scored.length) return null;
  const by = [...scored].sort((a, b) => b.ch - a.ch);
  const top = by.filter((c) => c.ch >= 103).slice(0, 2);
  const low = by.filter((c) => c.ch < 98).reverse().slice(0, 2);
  const list = (cs: typeof scored) => cs.map((c, i) => (
    <React.Fragment key={c.key}>{i > 0 && " and "}<b>{c.label.toLowerCase()}</b> ({Math.round(c.ch)})</React.Fragment>
  ));
  const ahead = low.filter((c) => c.own && c.ch > c.own.mean);
  const own = row.reference?.own;
  return (
    <>
      {top.length ? <>Above Championship level in {list(top)}.</> : <>No category clearly above Championship level.</>}
      {low.length > 0 && <> Below it in {list(low)}{!own || !ahead.length ? "."
        : ahead.length === low.length ? <>, though still above most {own.league} {row.position.toLowerCase()}s there.</>
          : <>; still above most {own.league} {row.position.toLowerCase()}s in {list(ahead)}.</>}</>}
    </>
  );
};

/** Splits a metric name over at most two lines of about `max` characters, breaking between words. */
export const wrapLabel = (label: string, max: number): string[] => {
  if (label.length <= max) return [label];
  const words = label.split(" ");
  let best = [label];
  for (let k = 1; k < words.length; k++) {
    const lines = [words.slice(0, k).join(" "), words.slice(k).join(" ")];
    if (Math.max(...lines.map((l) => l.length)) < Math.max(...best.map((l) => l.length))) best = lines;
  }
  return best;
};

const refTip = (who: string, r: Reference) =>
  `${who}: average ${Math.round(r.mean)}, median ${Math.round(r.q[2])}, middle half ${Math.round(r.q[1])}–${Math.round(r.q[3])}, ` +
  `10th–90th percentile ${Math.round(r.q[0])}–${Math.round(r.q[4])}${r.beats == null ? "" : `; he beats ${r.beats}%`}`;

/** His league's box above the Championship's on one axis, each with its average (diamond), and the player's mark across
 * both. Drawn at a fixed aspect ratio so the diamonds and labels keep their shape. */
/** The element's width in CSS pixels, so a chart can draw at 1 unit = 1 pixel (fixed text size at any width). */
export const useWidth = (fallback: number): [React.RefObject<SVGSVGElement | null>, number] => {
  const ref = useRef<SVGSVGElement>(null);
  const [width, setWidth] = useState(fallback);
  useLayoutEffect(() => {
    const el = ref.current;
    if (!el || typeof ResizeObserver === "undefined") return;
    const update = () => { const w = el.getBoundingClientRect().width; if (w > 0) setWidth(Math.round(w)); };
    update();
    const observer = new ResizeObserver(update);
    observer.observe(el);
    return () => observer.disconnect();
  }, []);
  return [ref, width];
};

export const BoxStrip: React.FC<{ value: number | null; own: Reference | null | undefined; champ: Reference | null | undefined; ownLabel: string | null; label: string }> = ({ value, own, champ, ownLabel, label }) => {
  const [svgRef, W] = useWidth(600);
  const two = !!own && !!champ;
  const H = two ? 52 : 32;
  const X = (v: number) => ((clamp(v, LO, HI) - LO) / (HI - LO)) * W;
  const lanes: [Reference, number, "own" | "champ"][] = [];
  if (own) lanes.push([own, two ? 15 : 16, "own"]);
  if (champ) lanes.push([champ, two ? 37 : 16, "champ"]);
  const mid = two ? 26 : 16;
  const tips = [own && ownLabel ? refTip(ownLabel, own) : null, champ ? refTip("Championship", champ) : null].filter(Boolean);
  return (
    <svg ref={svgRef} className="td-strip" viewBox={`0 0 ${W} ${H}`} height={H} role="img"
      aria-label={`${label}: ${round(value)}${tips.length ? `. ${tips.join(". ")}` : ""}`}>
      <title>{[`${label}: ${round(value)}`, ...tips].join("\n")}</title>
      {[80, 90, 110, 120].map((t) => <line key={t} x1={X(t)} x2={X(t)} y1={4} y2={H - 4} className="td-s-grid" />)}
      <line x1={X(100)} x2={X(100)} y1={4} y2={H - 4} className="td-s-average" />
      {lanes.map(([r, y, kind]) => {
        const q = r.q, mx = X(r.mean);
        return (
          <g key={kind} className={`td-s-${kind}`}>
            <line x1={X(q[0])} x2={X(q[4])} y1={y} y2={y} className="td-s-whisker" />
            <rect x={X(q[1])} y={y - 7} width={Math.max(2, X(q[3]) - X(q[1]))} height={14} rx={2} className="td-s-box" />
            <line x1={X(q[2])} x2={X(q[2])} y1={y - 7} y2={y + 7} className="td-s-median" />
            <path d={`M${mx} ${y - 5.5} L${mx + 5.5} ${y} L${mx} ${y + 5.5} L${mx - 5.5} ${y} Z`} className="td-s-mean" />
          </g>
        );
      })}
      {value != null && (
        <g className="td-s-player">
          <line x1={X(value)} x2={X(value)} y1={3} y2={H - 3} />
          <circle cx={X(value)} cy={mid} r={5} />
        </g>
      )}
    </svg>
  );
};

/** "League Two" -> "L2", "Eredivisie" -> "Eredivisie": a short name for the league's average label. */
export const leagueTag = (league: string | null) => {
  if (!league) return "League";
  const m = league.match(/^League (One|Two)$/);
  if (m) return m[1] === "One" ? "L1" : "L2";
  return league.length > 14 ? `${league.slice(0, 13)}…` : league;
};

/** His gap to one group's average, with the average and the share of the group he beats underneath. */
const VsCell: React.FC<{ value: number | null; r: Reference | null | undefined }> = ({ value, r }) => {
  if (!r) return <span className="td-vs" />;
  const gap = value == null ? null : Math.round(value - r.mean);
  return (
    <span className="td-vs">
      <b className={gap != null && gap < 0 ? "is-below" : ""}>{gap == null ? "—" : `${gap > 0 ? "+" : gap < 0 ? "−" : "±"}${Math.abs(gap)}`}</b>
      <small>avg {Math.round(r.mean)}{r.beats != null && ` · beats ${r.beats}%`}</small>
    </span>
  );
};

const Chevron: React.FC = () => (
  <svg className="td-chev" width="12" height="12" viewBox="0 0 12 12" aria-hidden="true">
    <path d="M4 2.5 7.5 6 4 9.5" fill="none" stroke="currentColor" strokeWidth="1.6" strokeLinecap="round" strokeLinejoin="round" />
  </svg>
);

const Axis: React.FC = () => (
  <div className="td-axis" aria-hidden="true">
    {[70, 80, 90, 100, 110, 120, 130].map((t) => (
      <span key={t} className={t === 100 ? "is-mid" : ""} style={{ left: `${((t - LO) / (HI - LO)) * 100}%` }}>{t}</span>
    ))}
  </div>
);

/** Plain-language notes for any box that is not simply "this league, this season": seasons combined because one had
 * too few regulars, a season set aside as still under way, or no box at all. Nothing when everything is standard. */
export const referenceNotes = (ref: TechnicalReference, position: string) => {
  const min = ref.min_regulars ?? 20;
  const pos = `${position.toLowerCase()}s`;
  const out: string[] = [];
  const say = (g: ReferenceGroup | null, name: string) => {
    if (!g) return;
    const span = seasonLabel(g.season);
    if (g.missing) {
      out.push(`No ${name} box: only ${g.n} ${pos} played 900+ minutes over ${span}, and a box needs ${min}.`);
    } else if (g.pooled) {
      const list = (g.seasons ?? []).map(seasonLabel);
      const joined = list.length > 1 ? `${list.slice(0, -1).join(", ")} and ${list[list.length - 1]}` : span;
      out.push(`${name} box combines ${joined}: no single season had ${min} ${pos} with 900+ minutes (${g.n} across them).`);
    }
    if (g.in_progress) {
      out.push(`${name} box uses ${span}: ${seasonLabel(g.in_progress)} is still under way and has too few regulars so far.`);
    }
  };
  say(ref.own, ref.own?.league ?? "League");
  say(ref.champ, "Championship");
  return out;
};

const TechnicalDataView: React.FC<{ playerId: string }> = ({ playerId }) => {
  const [data, setData] = useState<TechnicalDataResponse | null>(null);
  const [failed, setFailed] = useState(false);
  const [attempt, setAttempt] = useState(0);
  const [selected, setSelected] = useState(0);
  const [open, setOpen] = useState<number | null>(null);
  const [view, setView] = useState<CategoryView>(readView);
  const chooseView = (v: CategoryView) => { setView(v); try { localStorage.setItem(VIEW_KEY, v); } catch { /* storage blocked: keep it for this visit */ } };

  useEffect(() => {
    const controller = new AbortController();
    setData(null);
    setFailed(false);
    axiosInstance.get<TechnicalDataResponse>(`/players/${encodeURIComponent(playerId)}/technical-data`, { signal: controller.signal })
      .then(({ data: response }) => { if (!controller.signal.aborted) { setData(response); setSelected(0); setOpen(null); } })
      .catch(() => { if (!controller.signal.aborted) setFailed(true); });
    return () => controller.abort();
  }, [playerId, attempt]);

  const row = data?.available ? data.rows[selected] : undefined;
  const toggle = useCallback((i: number) => setOpen((o) => (o === i ? null : i)), []);
  const options = useMemo(() => {
    const rows = data?.rows ?? [];
    const seasons = rows.map((r) => r.season);
    return rows.map((r, i) => {
      const repeated = seasons.filter((s) => s === r.season).length > 1;
      return { i, label: `${seasonLabel(r.season)} · ${r.club}${repeated ? ` (${r.position})` : ""}` };
    });
  }, [data]);

  if (failed) {
    return (
      <div className="td-shell td-state" role="alert">
        <p>Technical data could not be loaded.</p>
        <button type="button" className="td-retry" onClick={() => setAttempt((a) => a + 1)}>Try again</button>
      </div>
    );
  }
  if (!data) return <div className="td-shell td-state" role="status">Loading technical data…</div>;
  if (!data.available || !row) return <div className="td-shell td-state"><p>{data.message || "No technical data for this player."}</p></div>;

  const ref = row.reference ?? { own: null, champ: null };
  const ownRef = ref.own && !ref.own.missing ? ref.own : null;
  const champRef = ref.champ && !ref.champ.missing ? ref.champ : null;
  const ownLabel = ownRef?.league ?? null;
  const notes = referenceNotes(ref, row.position);
  const said = verdict(row);
  const pizzaGroups: PizzaGroup[] = row.categories.map((c, i) => ({
    key: c.key, label: c.label, colour: categoryColour(i), score: c.ch, usable: !!c.metrics?.length,
    slices: c.metrics?.length
      ? c.metrics.map((m) => ({ key: m.key, label: shortLabel(m.label), value: m.ch, title: `${m.label}: ${formatValue(m) ?? "—"} · score ${round(m.ch)}` }))
      : [{ key: c.key, label: c.label, value: c.ch }],
  }));

  return (
    <div className="td-shell">
    <div className="td-match td-match-reading">
      <section className="td-overview" aria-label="Technical summary">
        <div className="td-ov-main">
          <div className="td-ov-head">
            <div>
              <h2>Technical data</h2>
              <p>{row.position} · {row.club} · {row.league}</p>
              <p className="td-mins">
                {row.min == null ? "—" : row.min.toLocaleString()} minutes in {seasonLabel(row.season)}
                {row.min != null && row.min < SMALL_SAMPLE && <span className="td-warn" title={`Under ${SMALL_SAMPLE} minutes, so read these scores with care.`}> · small sample</span>}
              </p>
            </div>
            {options.length > 1 && (
              <label className="td-season">
                <span>Season and position</span>
                <select value={selected} onChange={(e) => { setSelected(Number(e.target.value)); setOpen(null); }}>
                  {options.map((o) => <option key={o.i} value={o.i}>{o.label}</option>)}
                </select>
              </label>
            )}
          </div>
          <dl className="td-scores">
            <div className="td-score-main" title={`CH index for ${seasonLabel(row.season)}${row.scores?.ch_lo != null && row.scores?.ch_hi != null ? `, likely ${round(row.scores.ch_lo)}–${round(row.scores.ch_hi)}` : ""}`}>
              <dt>CH index</dt>
              <dd><DataScoreBox value={row.ch} band={row.band ?? bandOf(row.ch)} /></dd>
              <span className="td-band-line">{row.band_name === "Below Championship level" ? "Below CH level" : row.band_name ?? ""}
                {row.scores?.ch_lo != null && row.scores?.ch_hi != null && <small> · likely {round(row.scores.ch_lo)}–{round(row.scores.ch_hi)}</small>}</span>
            </div>
            <div title={`All his seasons, weighted by how reliable each is and adjusted for age${row.scores?.career_seasons ? ` (${row.scores.career_seasons} seasons)` : ""}`}>
              <dt>Career</dt><dd><DataScoreBox value={row.scores?.career ?? null} band={bandOf(row.scores?.career)} size="sm" /></dd>
              <span className="td-band-line">{row.scores?.career_seasons ? `${row.scores.career_seasons} seasons` : "\u00a0"}</span>
            </div>
            <div title={`Expected CH index next season in an average Championship team${row.scores?.forecast_lo != null && row.scores?.forecast_hi != null ? `, likely ${round(row.scores.forecast_lo)}–${round(row.scores.forecast_hi)}` : ""}`}>
              <dt>Forecast</dt><dd><DataScoreBox value={row.scores?.forecast ?? null} band={bandOf(row.scores?.forecast)} size="sm" /></dd>
              <span className="td-band-line">{row.scores?.forecast_lo != null && row.scores?.forecast_hi != null ? `${round(row.scores.forecast_lo)}–${round(row.scores.forecast_hi)}` : "\u00a0"}</span>
            </div>
            <div title="CH index this season if he played in an average team in his league">
              <dt>Avg team</dt><dd><DataScoreBox value={row.scores?.team ?? null} band={bandOf(row.scores?.team)} size="sm" /></dd>
              <span className="td-band-line">in his league</span>
            </div>
          </dl>
          {said && <p className="td-verdict">{said}</p>}
          <div className="td-catlist" role="list" aria-label="Categories">
            {row.categories.map((c, i) => {
              const usable = !!c.metrics?.length;
              const v = c.ch;
              const left = v == null ? 50 : clamp(50 + (v - 100) * 2.5, 0, 100);
              return (
                <div key={c.key} role="listitem" className={`td-catrow${open === i ? " is-open" : ""}${open !== null && open !== i ? " is-dim" : ""}${usable ? " is-usable" : ""}`}
                  onClick={usable ? () => toggle(i) : undefined} style={{ ["--cc" as string]: categoryColour(i) }}>
                  <i className="td-catdot" aria-hidden="true" />
                  <span className="td-catname"><b>{c.label}</b><small>{c.band_name ?? "No score"}</small></span>
                  <span className="td-catbar" aria-hidden="true">
                    <span className="td-catmid" />
                    {v != null && <span className="td-catfill" style={v >= 100 ? { left: "50%", width: `${left - 50}%` } : { left: `${left}%`, width: `${50 - left}%` }} />}
                  </span>
                  <DataScoreBox value={c.ch} band={c.band ?? bandOf(c.ch)} size="sm" />
                </div>
              );
            })}
            <p className="td-catfoot">Bars run from 100, the Championship average at the position: right is above it, left below. Click a category to pick it out.</p>
          </div>
        </div>
        <div className="td-ov-chart">
          <PolarPizza groups={pizzaGroups} open={open} onOpen={toggle}
            label={`Metric Championship scores: ${row.categories.map((c) => `${c.label} ${round(c.ch)}`).join(", ")}`} />
          <PizzaKey groups={pizzaGroups} open={open} onOpen={toggle} />
        </div>
      </section>

      <div className="td-list">
        <div className="td-read-heading"><h3>Metric detail</h3><p>Every metric against the Championship at 100. Use Bars to scan them or Distribution to compare with the regulars in his league and the Championship.</p></div>
        {notes.length > 0 && (
          <div className="td-notes" role="note">
            <svg width="14" height="14" viewBox="0 0 14 14" aria-hidden="true"><circle cx="7" cy="7" r="6.25" fill="none" stroke="currentColor" strokeWidth="1.5" /><path d="M7 6.2v3.8M7 4.1v.1" stroke="currentColor" strokeWidth="1.6" strokeLinecap="round" /></svg>
            <ul>{notes.map((n) => <li key={n}>{n}</li>)}</ul>
          </div>
        )}
        <div className="td-view-bar">
          <div className="td-view" role="group" aria-label="Show categories as">
            <button type="button" aria-pressed={view === "distribution"} onClick={() => chooseView("distribution")}>
              <svg width="16" height="12" viewBox="0 0 16 12" aria-hidden="true"><path d="M1 6h3M12 6h3" stroke="currentColor" strokeWidth="1.5" /><rect x="4" y="2.5" width="8" height="7" rx="1" fill="none" stroke="currentColor" strokeWidth="1.5" /><path d="M8 2.5v7" stroke="currentColor" strokeWidth="1.5" /></svg>
              Distribution
            </button>
            <button type="button" aria-pressed={view === "bars"} onClick={() => chooseView("bars")}>
              <svg width="16" height="12" viewBox="0 0 16 12" aria-hidden="true"><path d="M8 0v12" stroke="currentColor" strokeWidth="1.3" /><rect x="8" y="1.5" width="6.5" height="3" rx=".6" fill="currentColor" /><rect x="3" y="7.5" width="5" height="3" rx=".6" fill="currentColor" /></svg>
              Bars
            </button>
          </div>
        </div>
        {view === "bars" ? (
          <div className="td-bars">
            <TechnicalBars row={row} open={open} onOpen={toggle} />
            <p className="td-foot">
              Each bar is one metric against the Championship average for {row.position.toLowerCase()}s (the line at 100): right is better than average, left is worse.
              {ownLabel && ` The ${ownLabel} comparison is in the Distribution view.`}
              {!row.has_metrics && " The metrics behind each category arrive with the next weekly data refresh, so each category shows as one bar for now."}
            </p>
          </div>
        ) : (<>
        <div className="td-cols">
          <span>Category</span>
          <span className="td-num">Score</span>
          <Axis />
          <span className="td-vs-head">{ownRef && <><span><i className="td-k-own" />vs {leagueTag(ownRef.league)}</span><small>{seasonLabel(ownRef.season)} · {ownRef.n}</small></>}</span>
          <span className="td-vs-head">{champRef && <><span><i className="td-k-champ" />vs Championship</span><small>{seasonLabel(champRef.season)} · {champRef.n}</small></>}</span>
          <span />
        </div>
        {row.categories.map((c, i) => {
          const usable = !!c.metrics?.length;
          const isOpen = open === i && usable;
          return (
            <div key={c.key} className={`td-cat${isOpen ? " is-open" : ""}${open !== null && !isOpen ? " is-dim" : ""}`}>
              <div className={`td-row${usable ? " is-usable" : ""}`} data-open={i}
                role={usable ? "button" : undefined} tabIndex={usable ? 0 : undefined} aria-expanded={usable ? isOpen : undefined}
                onClick={usable ? () => toggle(i) : undefined}
                onKeyDown={usable ? (e) => { if (e.key === "Enter" || e.key === " ") { e.preventDefault(); toggle(i); } } : undefined}>
                <div className="td-name"><b>{c.label}</b><small>{c.band_name ?? "No score"}</small></div>
                <span className="td-num"><DataScoreBox value={c.ch} band={c.band ?? bandOf(c.ch)} /></span>
                <BoxStrip value={c.ch} own={c.own} champ={c.champ} ownLabel={ownLabel} label={c.label} />
                <VsCell value={c.ch} r={c.own} />
                <VsCell value={c.ch} r={c.champ} />
                {usable ? <Chevron /> : <span />}
              </div>
              {isOpen && (
                <div className="td-metrics">
                  {c.metrics!.map((m) => {
                    const unit = unitOf(m.label);
                    const champValue = formatNumber(m, m.champ_value);
                    return (
                      <div key={m.key} className="td-row td-metric">
                        <div className="td-name">
                          {shortLabel(m.label)}
                          <small>
                            {formatValue(m) ?? "—"}{champValue && <> · CH median {champValue}</>}
                            {unit && ` · ${unit}`}{m.lower_better && " · lower is better"}
                          </small>
                        </div>
                        <span className="td-num"><DataScoreBox value={m.ch} band={bandOf(m.ch)} size="sm" /></span>
                        <BoxStrip value={m.ch} own={m.own} champ={m.champ} ownLabel={ownLabel} label={m.label} />
                        <VsCell value={m.ch} r={m.own} />
                        <VsCell value={m.ch} r={m.champ} />
                        <span />
                      </div>
                    );
                  })}
                </div>
              )}
            </div>
          );
        })}
        <p className="td-foot">
          Box: middle half of the position's regulars (900+ minutes), line: 10th–90th percentile, diamond: average
          {ownRef && ` · ${ownRef.league} ${seasonLabel(ownRef.season)} (${ownRef.n} regulars)`}
          {champRef && ` · Championship ${seasonLabel(champRef.season)} (${champRef.n} regulars)`}. 100 is the Championship average; 10 points is one standard deviation.
          {!row.has_metrics && " The metrics behind each category arrive with the next weekly data refresh."}
        </p>
        </>)}
      </div>
    </div>
    <TechnicalDataExtras rows={data.rows} row={row} />
    </div>
  );
};

export default function TechnicalDataSection({playerId}: {playerId: string}) {
  return <TechnicalDataView key={playerId} playerId={playerId} />;
}
