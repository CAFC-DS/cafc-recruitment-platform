import React, { useEffect, useId, useState } from "react";
import axiosInstance from "../../axiosInstance";
import "./PhysicalDataTab.css";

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

const RangeLegend: React.FC = () => <ul className="pd-range-legend" aria-label="Benchmark bands">
  <li><span className="pd-range-low" aria-hidden="true" />Below −1z</li>
  <li><span className="pd-range-typical" aria-hidden="true" />Typical range</li>
  <li><span className="pd-range-green" aria-hidden="true" />At or above target</li>
  <li><span className="pd-range-key-dot" aria-hidden="true" />Player</li>
</ul>;

const RangeAxis: React.FC<{ axis: BenchmarkAxis }> = ({ axis }) => <div className={"pd-range-axis" + (axis.max - axis.min > 80 ? " pd-axis-tight" : "")} aria-hidden="true">
  <div className="pd-axis-inner">
    <span className="pd-axis-bound pd-axis-min">{axis.min}</span>
    <span className="pd-axis-bound pd-axis-max">{axis.max}</span>
    <span className="pd-axis-ref pd-axis-lower" style={{ left: scaleAt(axis, axis.lower) + "%" }}><b>{axis.lower}</b><small>−1z</small></span>
    <span className="pd-axis-ref pd-axis-mean" style={{ left: scaleAt(axis, axis.average) + "%" }}><b>{axis.average}</b><small>CH avg</small></span>
    <span className="pd-axis-ref pd-axis-target" style={{ left: scaleAt(axis, axis.target) + "%" }}><b>{axis.target}</b><small>CAFC target</small></span>
  </div>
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

const ScoreSummary: React.FC<{ row: BenchmarkRow; average: number; target: number }> = ({ row, average, target }) => (
  <dl className="pd-summary">
    <div>
      <dt>Physical Score</dt>
      <dd className={"pd-score" + (row.score >= target ? " pd-positive" : "")}>{oneDecimal.format(row.score)}</dd>
      <dd className="pd-subtle">{average} = Championship average · {target} = Charlton target</dd>
    </div>
    <div>
      <dt>Individual targets met</dt>
      <dd className="pd-score">{row.targets_met}<span> / {row.metrics.length}</span></dd>
      <dd className="pd-subtle">Compared with each positional green target</dd>
    </div>
  </dl>
);

const MetricDetail: React.FC<{ metric: PhysicalMetric; average: number }> = ({ metric, average }) => {
  const lower = 2 * metric.mean - metric.target;
  const contribution = (metric.score - average) * metric.weight / 100;
  return <div className="pd-detail-inner">
    <dl className="pd-detail-grid">
      <div><dt>Lower benchmark (−1z)</dt><dd>{fmtRate(metric, lower)} <small>{rateUnit(metric)}</small></dd></div>
      <div><dt>CH average</dt><dd>{fmtRate(metric, metric.mean)} <small>{rateUnit(metric)}</small></dd></div>
      <div><dt>Charlton target (+1z)</dt><dd>{fmtRate(metric, metric.target)} <small>{rateUnit(metric)}</small></dd></div>
      <div><dt>Model weight</dt><dd>{whole.format(metric.weight)}%</dd></div>
      <div><dt>Impact on Physical Score</dt><dd>{signedPoints(contribution)} <small>pts</small></dd></div>
    </dl>
    <p>Metric score {oneDecimal.format(metric.score)} minus {average}, multiplied by its {whole.format(metric.weight)}% weight.</p>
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
    row.date_to && "Dataset through " + (showDate(row.date_to) || row.date_to),
  ].filter(Boolean) : [];

  return (
    <section className="pd-tab" aria-labelledby={titleId} aria-busy={loading}>
      <header className="pd-header">
        <div>
          <h2 id={titleId}>Physical data</h2>
          <p>Compare a player's match output with the Championship average and Charlton's targets for their position.</p>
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
      {loading && <p className="pd-state" role="status">Loading physical data…</p>}
      {failed && <div className="pd-state">
        <p role="alert">Physical data could not be loaded.</p>
        <button type="button" onClick={() => setAttempt((value) => value + 1)}>Try again</button>
      </div>}
      {data && <>
        {row && <ScoreSummary row={row} average={average} target={target} />}
        {!row && <div className="pd-state" role="status">{reasons[data.benchmark.reason || "no_verified_match"]}
          {data.benchmark.reason === "source_unavailable" && <button type="button" onClick={() => setAttempt((value) => value + 1)}>Try again</button>}
        </div>}
        {row && <>
          <div className="pd-breakdown-head">
            <div>
              <h3 id={chartTitleId}>Physical benchmark ranges</h3>
              <p>{mentions.join(" · ")}. Select a metric for its exact benchmarks and score contribution.</p>
            </div>
            {row.matches < 5 && <span className="pd-sample">Early read · fewer than 5 appearances</span>}
          </div>
          <div className="pd-range-chart" role="region" aria-labelledby={chartTitleId}>
            <RangeLegend />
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
                      <span className="pd-player">{fmtRate(metric, metric.value)} <small>{rateUnit(metric)} per 90</small></span>
                      <span className={"pd-range-gap" + (metric.target_met ? " pd-positive" : " pd-subtle")}>{formatGap(metric)}</span>
                    </div>
                  </div>
                  <div id={detailId} role="group" aria-labelledby={toggleId} className="pd-metric-detail" hidden={!isOpen}>
                    <MetricDetail metric={metric} average={average} />
                  </div>
                </li>;
              })}
            </ul>
          </div>
          <p className="pd-note">
            The shaded bands are position benchmarks, not player distributions. The bars use a common score scale; the readings and gaps are per 90 filtered minutes.
            {row.min_filtered_minutes !== null && " The shortest appearance in this dataset was " + whole.format(row.min_filtered_minutes) + " filtered minutes."}
          </p>
        </>}
      </>}
    </section>
  );
};

export default PhysicalDataTab;
