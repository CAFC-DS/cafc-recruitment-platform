import React from "react";
import { DataScoreBox } from "./PlayerDataScore";
import { bandOf, shortLabel, type TechnicalRow } from "./TechnicalDataSection";

/** The technical tab's Bars view: every metric behind a category as a sideways bar from 100 (the Championship average
 * at the position), right for above and left for below, grouped under its category with the category's score box.
 * Bars take the category's colour, the same colours as the breakdown pizza, full above 100 and lighter below. Names are
 * level and every score is printed, so the chart reads without hovering. Clicking a category picks it out, shared with
 * the pizza and the table. A category without metrics (an older page) shows as one bar of its own score. */

/** One colour per category, in category order; shared with the breakdown pizza. */
export const CATEGORY_COLOURS = ["#3fa595", "#5b8fd6", "#9a78d6", "#c9913a", "#c25d93"];
export const categoryColour = (i: number) => CATEGORY_COLOURS[i % CATEGORY_COLOURS.length];

export interface BarItem { key: string; label: string; value: number | null }
export interface BarGroup { key: string; label: string; score: number | null; band: number | null; bars: BarItem[] }

export const barGroups = (row: TechnicalRow): BarGroup[] => row.categories.map((c) => ({
  key: c.key, label: c.label, score: c.ch, band: c.band ?? null,
  bars: c.metrics?.length
    ? c.metrics.map((m) => ({ key: m.key, label: shortLabel(m.label), value: m.ch }))
    : [{ key: c.key, label: "Category score", value: c.ch }],
}));

/** His highest and lowest metric (category when the page has no metrics), with the category each belongs to. */
export const extremes = (row: TechnicalRow) => {
  const items = barGroups(row).flatMap((g) => g.bars.filter((b) => b.value != null).map((b) => ({
    label: b.label === "Category score" ? g.label : b.label, value: b.value as number, category: g.label })));
  if (items.length < 2) return null;
  const best = items.reduce((a, b) => (b.value > a.value ? b : a));
  const worst = items.reduce((a, b) => (b.value < a.value ? b : a));
  return { best, worst };
};

const LO = 80, HI = 120; // the bars' fixed axis: 100 in the middle, two standard deviations either side
const pos = (v: number) => ((Math.max(LO, Math.min(HI, v)) - LO) / (HI - LO)) * 100;

const TechnicalBars: React.FC<{ row: TechnicalRow; open: number | null; onOpen: (i: number) => void }> = ({ row, open, onOpen }) => {
  const groups = barGroups(row);
  const ends = extremes(row);
  return (
    <div className={`tb${open !== null ? " has-pick" : ""}`}>
      {ends && (
        <p className="tb-lead">
          Best: <b>{ends.best.label} ({Math.round(ends.best.value)})</b>. Furthest behind: <b>{ends.worst.label} ({Math.round(ends.worst.value)})</b>
          {ends.worst.label !== ends.worst.category && <>, in {ends.worst.category.toLowerCase()}</>}.
        </p>
      )}
      <div className="tb-row tb-axis" aria-hidden="true">
        <span />
        <span className="tb-scale">
          {[80, 90, 100, 110, 120].map((v) => <span key={v} className={v === 100 ? "is-mid" : undefined} style={{ left: `${pos(v)}%` }}>{v}</span>)}
        </span>
        <span />
      </div>
      {groups.map((g, i) => {
        const picked = open === i;
        return (
          <div key={g.key} className={`tb-group${picked ? " is-pick" : ""}`} data-open={i} style={{ ["--tb-c" as string]: categoryColour(i) }}
            role="button" tabIndex={0} aria-pressed={picked} aria-label={`${g.label}${g.score == null ? "" : ` ${Math.round(g.score)}`}`}
            onClick={() => onOpen(i)} onKeyDown={(e) => { if (e.key === "Enter" || e.key === " ") { e.preventDefault(); onOpen(i); } }}>
            <div className="tb-head">
              <i aria-hidden="true" />
              <b>{g.label}</b>
              <DataScoreBox value={g.score} band={g.band ?? bandOf(g.score)} size="sm" />
            </div>
            {g.bars.map((b) => {
              const up = b.value != null && b.value >= 100;
              const left = b.value == null ? 50 : Math.min(pos(b.value), 50);
              const width = b.value == null ? 0 : Math.max(0.6, Math.abs(pos(b.value) - 50));
              return (
                <div key={b.key} className="tb-row">
                  <span className="tb-name">{b.label}</span>
                  <span className="tb-track">
                    {b.value != null && <i className={up ? "is-up" : "is-down"} style={{ left: `${left}%`, width: `${width}%` }} />}
                  </span>
                  <span className={`tb-val${b.value != null && !up ? " is-down" : ""}`}>{b.value == null ? "—" : Math.round(b.value)}</span>
                </div>
              );
            })}
          </div>
        );
      })}
    </div>
  );
};

export default TechnicalBars;
