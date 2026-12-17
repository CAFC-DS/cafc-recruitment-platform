/* eslint-disable jsx-a11y/no-redundant-roles -- Preserve table semantics with the mobile block and grid layout. */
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
  if (gap === 0) return "0 " + unit;
  if (abs < 0.1) return "<0.1 " + unit + (gap < 0 ? " below" : " above");
  const magnitude = metric.unit !== "m" || abs < 10 ? oneDecimal.format(abs) : whole.format(abs);
  return (gap < 0 ? "−" : "+") + magnitude + " " + unit;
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

const scaleAt = (score: number) => (Math.max(80, Math.min(130, score)) - 80) * 2;
const MetricTrack: React.FC<{ score: number; average: number; target: number; hit: boolean }> = ({ score, average, target, hit }) => {
  const player = scaleAt(score);
  const reference = scaleAt(average);
  return (
    <div className="pd-track" aria-hidden="true">
      <span className="pd-threshold pd-average" style={{ left: reference + "%" }} />
      <span className="pd-threshold pd-target" style={{ left: scaleAt(target) + "%" }} />
      <span className={"pd-extent" + (hit ? " pd-hit" : "")} style={{
        left: Math.min(player, reference) + "%", width: Math.abs(player - reference) + "%",
      }} />
      <span className={"pd-marker" + (hit ? " pd-hit" : "")} style={{ left: player + "%" }} />
    </div>
  );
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

const MetricCell: React.FC<{ label: string; className?: string; children: React.ReactNode }> = ({ label, className, children }) =>
  <td role="cell" className={className}>
    <span className="pd-mobile-label" aria-hidden="true">{label}</span>
    {children}
  </td>;

const PhysicalDataTab: React.FC<{ playerId: string }> = ({ playerId }) => {
  const [state, setState] = useState<State>({ playerId, status: "loading" });
  const [attempt, setAttempt] = useState(0);
  const [selection, setSelection] = useState(0);
  const [expandedMetric, setExpandedMetric] = useState<string | null>(null);
  const rowSelectId = useId();
  const titleId = useId();
  const tableTitleId = useId();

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
              <h3 id={tableTitleId}>Metric breakdown</h3>
              <p>{mentions.join(" · ")}. Expand a metric to see how it contributes to the score.</p>
            </div>
            {row.matches < 5 && <span className="pd-sample">Early read · fewer than 5 appearances</span>}
          </div>
          <div className="pd-table-wrap" role="region" aria-labelledby={tableTitleId}>
            <table className="pd-table" role="table" aria-labelledby={tableTitleId}>
              <thead role="rowgroup">
                <tr role="row">
                  <th role="columnheader" scope="col">Metric</th>
                  <th role="columnheader" scope="col">Player per 90</th>
                  <th role="columnheader" scope="col">CH average</th>
                  <th role="columnheader" scope="col">Charlton target (+1z)</th>
                  <th role="columnheader" scope="col">Gap to target</th>
                  <th role="columnheader" scope="col" className="pd-chart-col">
                    <span className="pd-sr-only">Metric score relative to benchmarks</span>
                    <div className="pd-axis" aria-hidden="true">
                      <span style={{ left: scaleAt(average) + "%" }}>{average}</span>
                      <span style={{ left: scaleAt(target) + "%" }}>{target}</span>
                    </div>
                  </th>
                  <th role="columnheader" scope="col">Status</th>
                </tr>
              </thead>
              {row.metrics.map((metric, index) => {
                const isOpen = expandedMetric === metric.key;
                const detailId = tableTitleId + "-metric-" + index;
                const toggleId = detailId + "-toggle";
                return <tbody role="rowgroup" className="pd-metric-group" key={metric.key}>
                  <tr role="row" className={isOpen ? "pd-metric-row is-open" : "pd-metric-row"}>
                    <th role="rowheader" scope="row">
                      <button type="button" id={toggleId} className="pd-metric-toggle" aria-expanded={isOpen}
                        aria-controls={detailId} onClick={() => setExpandedMetric(isOpen ? null : metric.key)}>
                        <svg width="13" height="13" viewBox="0 0 16 16" fill="none" aria-hidden="true">
                          <path d="m6 3.5 4.5 4.5L6 12.5" stroke="currentColor" strokeWidth="1.5" strokeLinecap="round" strokeLinejoin="round" />
                        </svg>
                        <span>{metric.label}<small>{rateUnit(metric)} per 90</small></span>
                      </button>
                    </th>
                    <MetricCell label="Player per 90" className="pd-player">{fmtRate(metric, metric.value)}</MetricCell>
                    <MetricCell label="CH average">{fmtRate(metric, metric.mean)}</MetricCell>
                    <MetricCell label="Charlton target">{fmtRate(metric, metric.target)}</MetricCell>
                    <MetricCell label="Gap to target">{formatGap(metric)}</MetricCell>
                    <td role="cell" className="pd-track-cell">
                      <span className="pd-sr-only">{oneDecimal.format(metric.score)}; Championship average {average}; Charlton target {target}</span>
                      <MetricTrack score={metric.score} average={average} target={target} hit={metric.target_met} />
                    </td>
                    <td role="cell" className={"pd-status" + (metric.target_met ? " pd-positive" : " pd-subtle")}>
                      {metric.target_met ? "Met target" : "Below target"}
                    </td>
                  </tr>
                  <tr role="row" className="pd-metric-detail" hidden={!isOpen}>
                    <td role="cell" colSpan={7}>
                      <div id={detailId} role="group" aria-labelledby={toggleId}>
                        <MetricDetail metric={metric} average={average} />
                      </div>
                    </td>
                  </tr>
                </tbody>;
              })}
            </table>
          </div>
          <p className="pd-note">
            All values and gaps use per 90 filtered minutes for the selected position. The comparison bars use the score scale.
            {row.min_filtered_minutes !== null && " The shortest appearance in this dataset was " + whole.format(row.min_filtered_minutes) + " filtered minutes."}
          </p>
        </>}
      </>}
    </section>
  );
};

export default PhysicalDataTab;
