import React, { useId } from "react";
import { OverlayTrigger, Tooltip } from "react-bootstrap";
import type { CafcStyle } from "../player/PlayerDataScore";
import { useTheme } from "../../contexts/ThemeContext";
import { cafcStyleFit, getCafcStyleStyle } from "../../utils/colorUtils";
import "../player/PlayerDataScore.css";

const signed = (delta: number) => (delta === 0 ? "no change" : `${delta > 0 ? "+" : "−"}${Math.abs(delta).toFixed(1)}`);

/** Which way game intelligence moves the score, as a bare arrow for narrow cells; the tooltip gives the value. */
export const giDirection = (cafc: CafcStyle) =>
  !cafc.gi ? null : cafc.gi.delta > 0 ? "up" : cafc.gi.delta < 0 ? "down" : "level";

const explain = (cafc: CafcStyle): string[] => [
  `${cafc.position}${cafc.roles > 1 ? ` · ${cafc.role} (best of ${cafc.roles} roles)` : ""}`,
  `${cafc.season}${cafc.min != null ? ` · ${cafc.min} min` : ""}`,
  cafc.gi ? `With SkillCorner GI: ${cafc.gi.value.toFixed(1)} (${signed(cafc.gi.delta)})` : "No GI score",
  "Style fit to the Charlton brief, 0–100; 60+ fits the brief. Not a quality score.",
];

/**
 * label: a small "Style" tag, for cells where it sits beside the data score with no column header to tell them apart.
 * A row's CAFC Style score beside its data score: the profile's blue 0–100 box and GI arrow, the detail on hover.
 * cafc is null when the player has no CAFC Style score: a dash, or nothing with hideEmpty.
 */
const ListCafcStyle: React.FC<{ cafc?: CafcStyle | null; size?: "sm" | "md"; hideEmpty?: boolean; label?: boolean }> = ({ cafc, size = "md", hideEmpty = false, label = false }) => {
  const id = useId();
  const { theme } = useTheme();
  if (!cafc) {
    return hideEmpty ? null : <span className="text-muted" title="No CAFC Style Score">—</span>;
  }
  const dir = giDirection(cafc);
  return (
    <OverlayTrigger
      placement="top"
      trigger={["hover", "focus"]}
      overlay={
        <Tooltip id={`list-cafc-style-${id}`}>
          <strong>CAFC Style Score {cafc.value.toFixed(1)} · {cafcStyleFit(cafc.value)}</strong>
          {explain(cafc).map((line) => <div key={line}>{line}</div>)}
        </Tooltip>
      }
    >
      <span className="d-inline-flex align-items-center gap-1 flex-shrink-0" tabIndex={0} aria-label={`CAFC Style Score ${Math.round(cafc.value)}`}>
        {label && <small className="cafc-style-label">Style</small>}
        <span className={`data-score-box data-score-box-${size}`} style={getCafcStyleStyle(cafc.value, theme.isDark)}>
          {Math.round(cafc.value)}
        </span>
        {dir && <span className={`cafc-gi cafc-gi-${dir}`}>{dir === "up" ? "▲" : dir === "down" ? "▼" : "="}</span>}
      </span>
    </OverlayTrigger>
  );
};

export default ListCafcStyle;
