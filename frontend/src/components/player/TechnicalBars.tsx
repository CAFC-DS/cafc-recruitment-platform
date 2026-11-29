import React from "react";
import { useTheme } from "../../contexts/ThemeContext";
import { getDataScoreBandStyle } from "../../utils/colorUtils";
import { shortLabel, useWidth, type TechnicalRow } from "./TechnicalDataSection";

/** The technical tab's Bars view, after Traits' metric chart: every metric behind a category as one bar going up or
 * down from 100 (the Championship average at the position), grouped by category under its name. The category score
 * sits over its group in the platform's band-coloured score box, and a dashed orange line marks his own league's
 * average for the category. Clicking a group picks that category out, shared with the radar and the table. A category
 * without metrics (an older page) is drawn as a single bar. */

export interface BarItem { key: string; label: string; value: number | null }
export interface BarGroup { key: string; label: string; score: number | null; band: number | null; own: number | null; bars: BarItem[] }

export const barGroups = (row: TechnicalRow): BarGroup[] => row.categories.map((c) => ({
  key: c.key, label: c.label, score: c.ch, band: c.band ?? null, own: c.own?.mean ?? null,
  bars: c.metrics?.length
    ? c.metrics.map((m) => ({ key: m.key, label: shortLabel(m.label), value: m.ch }))
    : [{ key: c.key, label: c.label, value: c.ch }],
}));

/** A scale centred on 100 that holds every bar and average, in steps of 4, never narrower than 90-110. */
export const barScale = (groups: BarGroup[]): [number, number] => {
  const values = groups.flatMap((g) => [g.score, g.own, ...g.bars.map((b) => b.value)]).filter((v): v is number => v != null);
  const reach = Math.max(10, ...values.map((v) => Math.abs(v - 100) + 2));
  const half = Math.min(30, Math.ceil(reach / 4) * 4);
  return [100 - half, 100 + half];
};

const H = 360, TOP = 52, BOTTOM = 92, LEFT = 38, GROUP_GAP = 26;

const TechnicalBars: React.FC<{ row: TechnicalRow; ownLabel: string | null; open: number | null; onOpen: (i: number) => void }> = ({ row, ownLabel, open, onOpen }) => {
  const { theme } = useTheme();
  const [svgRef, width] = useWidth(720);
  const groups = barGroups(row);
  const [lo, hi] = barScale(groups);
  const W = Math.max(320, width);
  const y = (v: number) => TOP + ((hi - Math.max(lo, Math.min(hi, v))) / (hi - lo)) * (H - TOP - BOTTOM);
  const n = groups.reduce((a, g) => a + g.bars.length, 0);
  const slot = (W - LEFT - 8 - GROUP_GAP * (groups.length - 1)) / Math.max(1, n);
  const barW = Math.min(34, slot * 0.62);
  const step = (hi - lo) / 6;
  const ticks = [1, 2, 4, 5].map((k) => Math.round(lo + step * k));
  let x = LEFT + 8;

  return (
    <svg ref={svgRef} className={`tb-chart${open !== null ? " has-pick" : ""}`} width="100%" height={H} viewBox={`0 0 ${W} ${H}`}
      role="group" aria-label={`Metrics against the Championship average, grouped by category${ownLabel ? `, with the ${ownLabel} average` : ""}`}>
      {ticks.map((t) => (
        <g key={t}>
          <line className="tb-grid" x1={LEFT} x2={W} y1={y(t)} y2={y(t)} />
          <text className="tb-tick" x={LEFT - 8} y={y(t) + 4} textAnchor="end">{t}</text>
        </g>
      ))}
      {groups.map((g, i) => {
        const x0 = x;
        const x1 = x0 + slot * g.bars.length;
        x = x1 + GROUP_GAP;
        const mid = (x0 + x1) / 2;
        const picked = open === i;
        const style = getDataScoreBandStyle(g.band, theme.isDark);
        const boxFill = (style.backgroundColor as string | undefined) ?? "var(--color-surface, #fff)";
        const boxInk = (style.color as string | undefined) ?? "var(--color-text)";
        const outlined = !style.backgroundColor;
        const scoreY = g.score == null ? null : y(g.score);
        return (
          <g key={g.key} className={`tb-group${picked ? " is-pick" : ""}`} data-open={i} role="button" tabIndex={0} aria-pressed={picked}
            aria-label={`${g.label}${g.score == null ? "" : ` ${Math.round(g.score)}`}`}
            onClick={() => onOpen(i)} onKeyDown={(e) => { if (e.key === "Enter" || e.key === " ") { e.preventDefault(); onOpen(i); } }}>
            <rect className="tb-hit" x={x0 - GROUP_GAP / 2 + 2} y={6} width={x1 - x0 + GROUP_GAP - 4} height={H - 8} rx={8} />
            <text className="tb-name" x={mid} y={22} textAnchor="middle">{g.label}</text>
            {g.bars.map((b, k) => {
              const cx = x0 + slot * (k + 0.5);
              const ly = y(lo) + 16;
              return (
                <g key={b.key}>
                  {b.value != null && (
                    <>
                      <rect className={`tb-bar ${b.value >= 100 ? "is-up" : "is-down"}`} x={cx - barW / 2} y={Math.min(y(100), y(b.value))}
                        width={barW} height={Math.max(2, Math.abs(y(b.value) - y(100)))} rx={3} />
                      <text className="tb-val" x={cx} y={b.value >= 100 ? y(b.value) - 6 : y(b.value) + 15} textAnchor="middle">{Math.round(b.value)}</text>
                    </>
                  )}
                  <text className="tb-label" x={cx + 4} y={ly} textAnchor="end" transform={`rotate(-38 ${cx + 4} ${ly})`}>{b.label}</text>
                </g>
              );
            })}
            {g.own != null && <line className="tb-own" x1={x0 + 2} x2={x1 - 2} y1={y(g.own)} y2={y(g.own)} />}
            {scoreY != null && (
              <g className={`tb-score${outlined ? " is-outlined" : ""}`}>
                <rect x={mid - 22} y={scoreY - 13} width={44} height={26} rx={5} fill={boxFill} />
                <text x={mid} y={scoreY + 5} textAnchor="middle" fill={boxInk}>{Math.round(g.score!)}</text>
              </g>
            )}
          </g>
        );
      })}
      <line className="tb-base" x1={LEFT - 4} x2={W} y1={y(100)} y2={y(100)} />
      <text className="tb-base-label" x={LEFT - 8} y={y(100) + 4} textAnchor="end">100</text>
    </svg>
  );
};

export default TechnicalBars;
