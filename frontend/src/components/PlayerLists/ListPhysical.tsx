import React, { useId } from "react";
import { OverlayTrigger, Tooltip } from "react-bootstrap";
import {
  DataScoreBox, PHYSICAL_PROVISIONAL_NOTE, PHYSICAL_SCALE_NOTE, physicalMissing, physicalPrevious, physicalSource,
  type PhysicalScore,
} from "../player/PlayerDataScore";
import "../player/PlayerDataScore.css";

const fmt0 = (v: number | null) => (v == null ? "—" : String(Math.round(v)));

const explain = (physical: PhysicalScore): string[] => [
  ...(physical.provisional ? [PHYSICAL_PROVISIONAL_NOTE] : []),
  `Likely ${fmt0(physical.low)}–${fmt0(physical.high)}`,
  physical.parts.map((part) => `${part.label} ${fmt0(part.value)}`).join(" · "),
  `${physical.position} · ${physicalSource(physical)}`,
  PHYSICAL_SCALE_NOTE,
];

/**
 * A row's physical score beside its data score: the CH band colours (same scale), the detail on hover.
 * physical is null when the player has no physical data: a dash, or nothing with hideEmpty. With too few full games
 * there is no score either: the dash's hover says why. label: a small "Phys" tag, for cells with no column header.
 */
const ListPhysical: React.FC<{ physical?: PhysicalScore | null; size?: "sm" | "md"; hideEmpty?: boolean; label?: boolean }> = ({
  physical, size = "md", hideEmpty = false, label = false,
}) => {
  const id = useId();
  if (physical && physical.value == null && physical.previous) {
    // An earlier season's score, labelled with its season and kept apart: lists still sort and filter on this season.
    const prev = physical.previous;
    return (
      <span className="d-inline-flex align-items-center gap-1 flex-shrink-0 physical-previous" tabIndex={0}
            title={`${physicalPrevious(physical)}. ${physicalMissing(physical)}`} aria-label={`${prev.season} physical score ${Math.round(prev.value)}`}>
        {label && <small className="cafc-style-label">Phys</small>}
        <DataScoreBox value={prev.value} band={prev.band} size={size} />
        <small className="text-muted">{prev.season}</small>
      </span>
    );
  }
  if (!physical || physical.value == null) {
    if (hideEmpty) return null;
    return <span className="text-muted" title={physical ? physicalMissing(physical) : "No physical score"}>—</span>;
  }
  return (
    <OverlayTrigger
      placement="top"
      trigger={["hover", "focus"]}
      overlay={
        <Tooltip id={`list-physical-${id}`}>
          <strong>Physical {physical.value.toFixed(1)}{physical.band_name ? ` · ${physical.band_name}` : ""}</strong>
          {explain(physical).map((line) => <div key={line}>{line}</div>)}
          {physical.caution && <div className="physical-caution-tip">⚠ {physical.caution}</div>}
        </Tooltip>
      }
    >
      <span className="d-inline-flex align-items-center gap-1 flex-shrink-0" tabIndex={0} aria-label={`Physical score ${Math.round(physical.value)}`}>
        {label && <small className="cafc-style-label">Phys</small>}
        <DataScoreBox value={physical.value} band={physical.band} size={size} />
        {physical.provisional && <small className="text-muted" title="Fewer than 3 full games: scored from games of 60–89 minutes">short games</small>}
        {physical.caution && <span className="physical-caution-mark" aria-hidden="true">⚠</span>}
      </span>
    </OverlayTrigger>
  );
};

export default ListPhysical;
