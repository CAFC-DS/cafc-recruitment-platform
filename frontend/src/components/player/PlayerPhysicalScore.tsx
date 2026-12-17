import { useEffect, useId, useState } from "react";
import { OverlayTrigger, Popover } from "react-bootstrap";
import axiosInstance from "../../axiosInstance";
import { physicalBenchmarkRows, type PhysicalDataResponse } from "./physicalData";
import "./PlayerPhysicalScore.css";

const points = new Intl.NumberFormat("en-GB", { minimumFractionDigits: 1, maximumFractionDigits: 1 });

export default function PlayerPhysicalScore({ playerId, onOpen }: { playerId: string; onOpen: () => void }) {
  const [result, setResult] = useState<{ playerId: string; data: PhysicalDataResponse } | null>(null);
  const helpId = useId();

  useEffect(() => {
    const controller = new AbortController();
    axiosInstance.get<PhysicalDataResponse>(`/players/${encodeURIComponent(playerId)}/physical-data`, {
      signal: controller.signal,
    }).then(({ data }) => {
      if (!controller.signal.aborted) setResult({ playerId, data });
    }).catch(() => {
      // Optional header row. Keep the other scores visible on errors and for uncovered players.
      if (!controller.signal.aborted) setResult(null);
    });
    return () => controller.abort();
  }, [playerId]);

  const data = result?.playerId === playerId ? result.data : null;
  const row = physicalBenchmarkRows(data)[0];
  if (!row) return null;
  const average = data?.scale?.championship_average ?? 100;
  const target = data?.scale?.charlton_target ?? 110;
  const reachesTarget = row.score >= target;
  const formatted = points.format(row.score);
  const context = [row.pos, row.matches + (row.matches === 1 ? " app" : " apps")].filter(Boolean).join(" · ");
  const info = (
    <Popover id={helpId} className="data-score-popover">
      <Popover.Body>
        <div className="data-score-popover-note">
          Seven tracking metrics weighted against the positional benchmark.
          {" "}{average} is Championship average; {target} is the Charlton target.
          {" "}Select the score to see the metric breakdown.
        </div>
      </Popover.Body>
    </Popover>
  );
  return (
    <div className="info-row">
      <span className="info-label">CAFC Physical Score</span>
      <div className="score-stack">
        <div className="score-main profile-score-line">
          <button type="button" className="data-score-box data-score-box-md cafc-physical-score-button"
            data-at-target={reachesTarget} onClick={onOpen}
            aria-label={`CAFC Physical Score ${formatted}. Open Physical Data`}>
            {formatted}
          </button>
          <div className="profile-score-details" role="group" aria-label="Physical score details" tabIndex={0}>
            <span className="data-score-context">{context}</span>
          </div>
          <OverlayTrigger placement="bottom" trigger={["hover", "focus"]} overlay={info}>
            <span className="info-icon" tabIndex={0} aria-label="Physical score benchmark">ⓘ</span>
          </OverlayTrigger>
        </div>
      </div>
    </div>
  );
}
