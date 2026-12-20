import React, { useId } from "react";
import { OverlayTrigger, Tooltip } from "react-bootstrap";
import { TriangleAlert } from "lucide-react";
import type { EscPill, GbePill } from "./types";
import { ESC_PILLS, GBE_PILLS } from "./labels";
import "./EligibilityPills.css";

type Size = "sm" | "md";

/** One pill; the hover gives the reason. With `warning`, a mark says FMDB's own verdict differs. */
const Pill: React.FC<{ kind: "gbe" | "esc"; pillKey: string; label: string; rule?: string; lines: string[]; warning?: string | null; size: Size }> = ({ kind, pillKey, label, rule, lines, warning, size }) => {
  const id = useId();
  return (
    <OverlayTrigger
      placement="bottom"
      trigger={["hover", "focus"]}
      overlay={
        <Tooltip id={`elig-${kind}-${id}`} className="elig-tooltip">
          <strong>{label}</strong>
          {rule && <div className="elig-tip-rule">{rule}</div>}
          {lines.map((line) => <div key={line}>{line}</div>)}
          {warning && <div className="elig-tip-warn">{warning}</div>}
        </Tooltip>
      }
    >
      <span className={`elig-pill elig-${kind} elig-${pillKey} elig-pill-${size}`} tabIndex={0}
        aria-label={`${label}${warning ? `. ${warning}` : ""}`} data-testid={`elig-${kind}`}>
        {label}
        {warning && <TriangleAlert className="elig-warn" size={size === "sm" ? 11 : 13} aria-hidden="true" data-testid="elig-warning" />}
      </span>
    </OverlayTrigger>
  );
};

export const gbeWarning = (gbe: GbePill) =>
  gbe.disagrees
    ? `FMDB's own verdict: ${gbe.fmdb_label}${gbe.points != null ? ` (${gbe.points} points)` : ""}. The pill follows our rules.`
    : null;

/** The GBE and ESC pills side by side. Renders nothing when FMDB has neither, or a dash with `emptyDash`. */
const EligibilityPills: React.FC<{ gbe?: GbePill | null; esc?: EscPill | null; size?: Size; emptyDash?: boolean }> = ({ gbe, esc, size = "md", emptyDash = false }) => {
  if (!gbe && !esc) {
    return emptyDash ? <span className="text-muted" title="No FMDB record linked">—</span> : null;
  }
  return (
    <span className="elig-pills">
      {gbe && <Pill kind="gbe" pillKey={gbe.key} {...(GBE_PILLS[gbe.key] ?? { label: gbe.label })} lines={gbe.lines} warning={gbeWarning(gbe)} size={size} />}
      {esc && <Pill kind="esc" pillKey={esc.key} {...(ESC_PILLS[esc.key] ?? { label: esc.label })} lines={esc.lines} size={size} />}
    </span>
  );
};

export default EligibilityPills;
