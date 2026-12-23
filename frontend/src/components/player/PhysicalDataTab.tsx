import React, { useEffect, useId, useState } from "react";
import axiosInstance from "../../axiosInstance";
import "./PhysicalDataTab.css";
import SportScienceSection from "./SportScienceSection";

interface PhysicalMetric {
  key: string;
  label: string;
  unit: string;
  weight: number;
  value: number;
  score: number;
  mean: number;
  target: number;
  target_met: boolean;
}

interface BenchmarkRow {
  club: string;
  pos: string;
  matches: number;
  score: number;
  targets_met: number;
  date_from: string | null;
  date_to: string | null;
  min_filtered_minutes: number | null;
  metrics: PhysicalMetric[];
}

export interface PhysicalDataResponse {
  scale: { championship_average: number; charlton_target: number };
  benchmark: {
    available: boolean;
    reason: "not_configured" | "no_verified_match" | "source_unavailable" | null;
    rows: BenchmarkRow[];
  };
}

type State =
  | { playerId: string; status: "loading" | "error" }
  | { playerId: string; status: "loaded"; data: PhysicalDataResponse };

const oneDecimal = new Intl.NumberFormat("en-GB", { minimumFractionDigits: 1, maximumFractionDigits: 1 });
const whole = new Intl.NumberFormat("en-GB", { maximumFractionDigits: 0 });
const reasons: Record<NonNullable<PhysicalDataResponse["benchmark"]["reason"]>, string> = {
  not_configured: "The seven-metric score has not been connected to this environment yet.",
  no_verified_match: "No verified tracking match for this player in the benchmark dataset.",
  source_unavailable: "The benchmark dataset could not be read. Try again shortly.",
};

const fmtRate = (metric: PhysicalMetric, value: number) =>
  metric.unit === "m" ? whole.format(value) : oneDecimal.format(value);
const rateUnit = (metric: PhysicalMetric) => metric.unit === "m" ? "m" : "count";
const formatGap = (metric: PhysicalMetric) => {
  const gap = metric.value - metric.target;
  const unit = rateUnit(metric);
  const abs = Math.abs(gap);
  if (gap === 0) return "At target";
  const magnitude = abs < 0.1 ? "<0.1" : (metric.unit !== "m" || abs < 10 ? oneDecimal.format(abs) : whole.format(abs));
  return magnitude + " " + unit + (gap < 0 ? " below target" : " above target");
};
const signedPoints = (value: number) => {
  if (Math.abs(value) < 0.05) return "0.0";
  return (value < 0 ? "−" : "+") + oneDecimal.format(Math.abs(value));
};
const showDate = (raw: string | null) => {
  if (!raw || !/^\d{4}-\d{2}-\d{2}$/.test(raw)) return null;
  const date = new Date(raw + "T00:00:00Z");
  return Number.isNaN(date.getTime()) ? null : new Intl.DateTimeFormat("en-GB", {
    day: "numeric", month: "short", year: "numeric", timeZone: "UTC",
  }).format(date);
};

interface BenchmarkAxis { min: number; max: number; lower: number; average: number; target: number; }

const benchmarkAxis = (scores: number[], average: number, target: number): BenchmarkAxis => {
  const lower = 2 * average - target;
  const values = scores.filter(Number.isFinite);
  return {
    min: Math.min(80, Math.floor((Math.min(lower - 5, ...values) - 2) / 5) * 5),
    max: Math.max(130, Math.ceil((Math.max(target + 5, ...values) + 2) / 5) * 5),
    lower, average, target,
  };
};
const scaleAt = (axis: BenchmarkAxis, score: number) => (score - axis.min) / (axis.max - axis.min) * 100;

const RangeAxis: React.FC<{ axis: BenchmarkAxis }> = ({ axis }) => <div className={"pd-range-axis" + (axis.max - axis.min > 80 ? " pd-axis-tight" : "")} aria-hidden="true">
  <div className="pd-axis-inner">
    <span className="pd-axis-bound pd-axis-min">{axis.min}</span>
    <span className="pd-axis-bound pd-axis-max">{axis.max}</span>
    <span className="pd-axis-ref pd-axis-lower" style={{ left: scaleAt(axis, axis.lower) + "%" }}><b>{axis.lower}</b><small>−1z</small></span>
    <span className="pd-axis-ref pd-axis-mean" style={{ left: scaleAt(axis, axis.average) + "%" }}><b>{axis.average}</b><small>CH avg</small></span>
    <span className="pd-axis-ref pd-axis-target" style={{ left: scaleAt(axis, axis.target) + "%" }}><b>{axis.target}</b><small>CAFC target</small></span>
  </div>
  <span className="pd-axis-player">Player / per 90</span>
</div>;

const MetricTrack: React.FC<{ score: number; axis: BenchmarkAxis }> = ({ score, axis }) => {
  const low = scaleAt(axis, axis.lower), avg = scaleAt(axis, axis.average), green = scaleAt(axis, axis.target);
  return <div className="pd-track" aria-hidden="true">
    <span className="pd-track-band pd-range-low" style={{ width: low + "%" }} />
    <span className="pd-track-band pd-range-typical" style={{ left: low + "%", width: (green - low) + "%" }} />
    <span className="pd-track-band pd-range-green" style={{ left: green + "%", width: (100 - green) + "%" }} />
    <span className="pd-threshold pd-lower" style={{ left: low + "%" }} />
    <span className="pd-threshold pd-average" style={{ left: avg + "%" }} />
    <span className="pd-threshold pd-target" style={{ left: green + "%" }} />
    <span className="pd-marker" style={{ left: scaleAt(axis, score) + "%" }} />
  </div>;
};

const ScoreSummary: React.FC<{ row: BenchmarkRow; target: number; context: string }> = ({ row, target, context }) => (
  <div className="pd-summary">
    <div className="pd-summary-line">
      <span className={"pd-score" + (row.score >= target ? " pd-positive" : "")}>{oneDecimal.format(row.score)}</span>
      <span className="pd-score-label">Physical Score</span>
      <span className="pd-summary-target"><b>{row.targets_met}/{row.metrics.length}</b> targets met</span>
    </div>
    <p className="pd-summary-context">{context}{row.matches < 5 && <span className="pd-sample">Early read</span>}</p>
  </div>
);

const MetricDetail: React.FC<{ metric: PhysicalMetric; average: number }> = ({ metric, average }) => {
  const lower = 2 * metric.mean - metric.target;
  const contribution = (metric.score - average) * metric.weight / 100;
  return <div className="pd-detail-inner">
    <dl className="pd-detail-grid">
      <div><dt>Player per 90</dt><dd>{oneDecimal.format(metric.value)} <small>{rateUnit(metric)}</small></dd></div>
      <div><dt>Lower benchmark (−1z)</dt><dd>{oneDecimal.format(lower)} <small>{rateUnit(metric)}</small></dd></div>
      <div><dt>CH average</dt><dd>{oneDecimal.format(metric.mean)} <small>{rateUnit(metric)}</small></dd></div>
      <div><dt>Charlton target (+1z)</dt><dd>{oneDecimal.format(metric.target)} <small>{rateUnit(metric)}</small></dd></div>
      <div><dt>Model weight</dt><dd>{whole.format(metric.weight)}%</dd></div>
      <div><dt>Impact on Physical Score</dt><dd>{signedPoints(contribution)} <small>pts</small></dd></div>
    </dl>
    <p><b>{formatGap(metric)}</b> per 90. Metric score {oneDecimal.format(metric.score)} minus {average}, multiplied by its {whole.format(metric.weight)}% weight.</p>
  </div>;
};

const PhysicalDataTab: React.FC<{ playerId: string }> = ({ playerId }) => {
  const [state, setState] = useState<State>({ playerId, status: "loading" });
  const [attempt, setAttempt] = useState(0);
  const [selection, setSelection] = useState(0);
  const [expandedMetric, setExpandedMetric] = useState<string | null>(null);
  const rowSelectId = useId();
  const titleId = useId();
  const chartTitleId = useId();

  useEffect(() => {
    const ctrl = new AbortController();
    setState({ playerId, status: "loading" });
    setSelection(0);
    setExpandedMetric(null);
    axiosInstance.get<PhysicalDataResponse>("/players/" + encodeURIComponent(playerId) + "/physical-data", {
      signal: ctrl.signal,
    }).then(({ data }) => {
      if (!ctrl.signal.aborted) setState({ playerId, status: "loaded", data });
    }).catch(() => {
      if (!ctrl.signal.aborted) setState({ playerId, status: "error" });
    });
    return () => ctrl.abort();
  }, [attempt, playerId]);

  const loading = state.playerId !== playerId || state.status === "loading";
  const failed = state.playerId === playerId && state.status === "error";
  const data = state.playerId === playerId && state.status === "loaded" ? state.data : null;
  const rows = data?.benchmark.rows || [];
  const row = rows[selection] || rows[0];
  const average = data?.scale.championship_average ?? 100;
  const target = data?.scale.charlton_target ?? 110;
  const axis = benchmarkAxis(row?.metrics.map((metric) => metric.score) || [], average, target);
  const mentions = row ? [
    row.club, row.pos, row.matches + (row.matches === 1 ? " appearance" : " appearances"),
  ].filter(Boolean) : [];

  return (
    <section className="pd-tab" aria-labelledby={titleId} aria-busy={loading}>
      <header className="pd-header">
        <div>
          <h2 id={titleId}>Physical data</h2>
        </div>
        {rows.length > 1 && <div className="pd-selection">
          <label htmlFor={rowSelectId}>Tracked sample</label>
          <select id={rowSelectId} value={selection} onChange={(event) => {
            setSelection(Number(event.target.value));
            setExpandedMetric(null);
          }}>
            {rows.map((option, i) => <option key={i} value={i}>{option.pos} · {option.club} · {option.matches} apps</option>)}
          </select>
        </div>}
      </header>
      <SportScienceSection playerId={playerId} />
      {!(data && !row && data.benchmark.reason === "not_configured") && <>
      <h3 className="pd-sub">Seven-metric benchmark</h3>
      {loading && <p className="pd-state" role="status">Loading physical data…</p>}
      {failed && <div className="pd-state">
        <p role="alert">Physical data could not be loaded.</p>
        <button type="button" onClick={() => setAttempt((value) => value + 1)}>Try again</button>
      </div>}
      {data && <>
        {row && <ScoreSummary row={row} target={target} context={mentions.join(" · ")} />}
        {!row && <div className="pd-state" role="status">{reasons[data.benchmark.reason || "no_verified_match"]}
          {data.benchmark.reason === "source_unavailable" && <button type="button" onClick={() => setAttempt((value) => value + 1)}>Try again</button>}
        </div>}
        {row && <>
          <div className="pd-range-chart" role="region" aria-labelledby={chartTitleId}>
            <h3 id={chartTitleId} className="pd-sr-only">Physical benchmark ranges</h3>
            <RangeAxis axis={axis} />
            <ul className="pd-range-list" aria-label="Physical metric comparison bars">
              {row.metrics.map((metric, index) => {
                const isOpen = expandedMetric === metric.key;
                const detailId = chartTitleId + "-metric-" + index;
                const toggleId = detailId + "-toggle";
                return <li className="pd-range-item" key={metric.key}>
                  <div className={"pd-range-row" + (isOpen ? " is-open" : "")}>
                    <button type="button" id={toggleId} className="pd-metric-toggle" aria-expanded={isOpen}
                      aria-controls={detailId} onClick={() => setExpandedMetric(isOpen ? null : metric.key)}>
                      <svg width="13" height="13" viewBox="0 0 16 16" fill="none" aria-hidden="true">
                        <path d="m6 3.5 4.5 4.5L6 12.5" stroke="currentColor" strokeWidth="1.5" strokeLinecap="round" strokeLinejoin="round" />
                      </svg>
                      <span>{metric.label}</span>
                    </button>
                    <div className="pd-track-cell">
                      <span className="pd-sr-only">Score {oneDecimal.format(metric.score)}. Lower benchmark {axis.lower}; Championship average {average}; Charlton target {target}.</span>
                      <MetricTrack score={metric.score} axis={axis} />
                    </div>
                    <div className="pd-range-reading">
                      <span className="pd-player">{fmtRate(metric, metric.value)} <small>{metric.unit === "m" ? "m" : ""}</small></span>
                    </div>
                  </div>
                  <div id={detailId} role="group" aria-labelledby={toggleId} className="pd-metric-detail" hidden={!isOpen}>
                    <MetricDetail metric={metric} average={average} />
                  </div>
                </li>;
              })}
            </ul>
          </div>
          <details className="pd-method">
            <summary>How to read this</summary>
            <p>The dot is the player's score. Shading shows the lower, typical, and target benchmark bands for this position, not a distribution of other players.</p>
            <p>{average} is the Championship average. {target} is Charlton's target. Select a metric to see the raw benchmarks and how it contributes.</p>
            <p>Readings are per 90 filtered minutes.
              {row.date_to && " Dataset through " + (showDate(row.date_to) || row.date_to) + "."}
              {row.min_filtered_minutes !== null && " The shortest appearance included was " + whole.format(row.min_filtered_minutes) + " filtered minutes."}
              {row.matches < 5 && " Fewer than five appearances is an early read."}
            </p>
          </details>
        </>}
      </>}
      </>}
    </section>
  );
};

export default PhysicalDataTab;
