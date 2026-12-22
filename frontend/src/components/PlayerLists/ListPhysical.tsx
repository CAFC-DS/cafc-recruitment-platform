import React, { useId } from "react";
import { OverlayTrigger, Tooltip } from "react-bootstrap";
import {
  DataScoreBox, PHYSICAL_SCALE_NOTE, physicalMissing, physicalSource, type PhysicalScore,
} from "../player/PlayerDataScore";
import "../player/PlayerDataScore.css";

const fmt0 = (v: number | null) => (v == null ? "—" : String(Math.round(v)));

const explain = (physical: PhysicalScore): string[] => [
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
        {physical.caution && <span className="physical-caution-mark" aria-hidden="true">⚠</span>}
      </span>
    </OverlayTrigger>
  );
};

export default ListPhysical;
