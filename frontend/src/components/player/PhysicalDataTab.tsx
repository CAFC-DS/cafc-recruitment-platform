import React, { useEffect, useId, useState } from "react";
import axiosInstance from "../../axiosInstance";
import "./PhysicalDataTab.css";

interface LegacyPhysicalScore {
  score: number;
  position: string | null;
  season: string | null;
  league: string | null;
  matches: number | null;
}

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
  legacy: LegacyPhysicalScore | null;
  metrics: PhysicalMetric[];
}

export interface PhysicalDataResponse {
  scale: { championship_average: number; charlton_target: number };
  benchmark: {
    available: boolean;
    reason: "not_configured" | "no_verified_match" | "source_unavailable" | null;
    rows: BenchmarkRow[];
  };
  skillcorner: LegacyPhysicalScore[];
}

type State =
  | { playerId: string; status: "loading" | "error" }
  | { playerId: string; status: "loaded"; data: PhysicalDataResponse };

const oneDecimal = new Intl.NumberFormat("en-GB", { minimumFractionDigits: 1, maximumFractionDigits: 1 });
const whole = new Intl.NumberFormat("en-GB", { maximumFractionDigits: 0 });
const legacyPosition: Record<string, string> = {
  cb: "Centre-back", fbwb: "Full-back / wing-back", dm: "Defensive midfield", cm: "Central midfield",
  am: "Attacking midfield", winger: "Winger", striker: "Striker", gk: "Goalkeeper",
};

const reasons: Record<NonNullable<PhysicalDataResponse["benchmark"]["reason"]>, string> = {
  not_configured: "The seven-metric score has not been connected to this environment yet.",
  no_verified_match: "No verified tracking match for this player in the benchmark dataset.",
  source_unavailable: "The benchmark dataset could not be read. Try again shortly.",
};

const fmtRate = (metric: PhysicalMetric, value: number) =>
  metric.unit === "m" ? whole.format(value) : oneDecimal.format(value);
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

const ScoreSummary: React.FC<{ row?: BenchmarkRow; prior?: LegacyPhysicalScore; average: number; target: number }> = ({ row, prior, average, target }) => {
  const oldContext = prior && [
    prior.position && (legacyPosition[prior.position] || prior.position), prior.season, prior.league,
    prior.matches && prior.matches + (prior.matches === 1 ? " match" : " matches"),
  ].filter(Boolean).join(" · ");
  const anchoredChange = row?.legacy && prior ? row.score - prior.score : null;
  return (
    <dl className="pd-summary">
      <div>
        <dt>Seven-metric Physical Score</dt>
        <dd className={"pd-score" + (row && row.score >= target ? " pd-positive" : "")}>{row ? oneDecimal.format(row.score) : "Not available"}</dd>
        <dd className="pd-subtle">{average} = Championship average · {target} = Charlton target</dd>
      </div>
      <div>
        <dt>Previous Physical Score</dt>
        <dd className="pd-score">{prior ? oneDecimal.format(prior.score) : "Not available"}</dd>
        <dd className="pd-subtle">{oldContext ? "SkillCorner · " + oldContext : "SkillCorner model"}</dd>
      </div>
      {row && <div>
        <dt>Individual targets met</dt>
        <dd className="pd-score">{row.targets_met}<span> / {row.metrics.length}</span></dd>
        <dd className="pd-subtle">{anchoredChange === null ? "Compared with each positional green target" :
          (anchoredChange >= 0 ? "+" : "−") + oneDecimal.format(Math.abs(anchoredChange)) + " points under the new model"}</dd>
      </div>}
    </dl>
  );
};

const PhysicalDataTab: React.FC<{ playerId: string }> = ({ playerId }) => {
  const [state, setState] = useState<State>({ playerId, status: "loading" });
  const [attempt, setAttempt] = useState(0);
  const [selection, setSelection] = useState(0);
  const rowSelectId = useId();
  const titleId = useId();
  const tableTitleId = useId();

  useEffect(() => {
    const ctrl = new AbortController();
    setState({ playerId, status: "loading" });
    setSelection(0);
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
  const prior = row?.legacy || data?.skillcorner[0];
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
          <select id={rowSelectId} value={selection} onChange={(event) => setSelection(Number(event.target.value))}>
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
        <ScoreSummary row={row} prior={prior} average={average} target={target} />
        {!row && <div className="pd-state" role="status">{reasons[data.benchmark.reason || "no_verified_match"]}
          {data.benchmark.reason === "source_unavailable" && <button type="button" onClick={() => setAttempt((value) => value + 1)}>Try again</button>}
        </div>}
        {row && <>
          <div className="pd-breakdown-head">
            <div>
              <h3 id={tableTitleId}>Metric breakdown</h3>
              <p>{mentions.join(" · ")}</p>
            </div>
            {row.matches < 5 && <span className="pd-sample">Early read · fewer than 5 appearances</span>}
          </div>
          <div className="pd-table-wrap" role="region" aria-labelledby={tableTitleId} tabIndex={0}>
            <table className="pd-table">
              <thead>
                <tr><th scope="col">Metric</th><th scope="col">Weight</th><th scope="col">Player</th>
                  <th scope="col">CH average</th><th scope="col">CAFC target</th><th scope="col">Score</th>
                  <th scope="col"><span className="pd-sr-only">Position relative to reference</span><div className="pd-axis" aria-hidden="true">
                    <span>{average}</span><span>{target}</span>
                  </div></th><th scope="col">Target</th></tr>
              </thead>
              <tbody>{row.metrics.map((metric) => <tr key={metric.key}>
                <th scope="row">{metric.label}<small>{metric.unit === "m" ? "m" : "count"} per 90</small></th>
                <td>{whole.format(metric.weight)}%</td>
                <td className="pd-player">{fmtRate(metric, metric.value)}</td>
                <td>{fmtRate(metric, metric.mean)}</td>
                <td>{fmtRate(metric, metric.target)}</td>
                <td>{oneDecimal.format(metric.score)}</td>
                <td><MetricTrack score={metric.score} average={average} target={target} hit={metric.target_met} /></td>
                <td className={metric.target_met ? "pd-positive" : "pd-subtle"}>{metric.target_met ? "Met" : "Below"}</td>
              </tr>)}</tbody>
            </table>
          </div>
          <p className="pd-note">
            Each metric is per 90 filtered minutes against the selected position's benchmark.
            {row.min_filtered_minutes !== null && " This dataset uses appearances of at least " + row.min_filtered_minutes + " filtered minutes."}
            {" "}The previous SkillCorner model used different measurements and may cover a different period; a change is not a change in the player's physical output.
          </p>
        </>}
      </>}
    </section>
  );
};

export default PhysicalDataTab;
