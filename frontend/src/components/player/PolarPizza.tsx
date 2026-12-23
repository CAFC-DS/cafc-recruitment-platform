import React from "react";
import "./PolarPizza.css";

/** Polar-area pizza from the player radar cards: one slice per metric, grouped by category in the category's colour
 * with a gap between groups. A slice's length is its Championship score (60 at the hub, 140 at the rim); the white
 * rings mark 80, 100 and 120. The score sits in a small badge at the end of each slice and the metric's name sits
 * outside the rim, level, so nothing needs hovering to read. Clicking a slice picks out its group. */

export interface PizzaSlice { key: string; label: string; value: number | null; title?: string;
  /** Fill for this slice instead of its group colour (e.g. a status colour); its badge then shows `badge`. */
  colour?: string; badge?: string }
export interface PizzaGroup { key: string; label: string; colour: string; score: number | null; slices: PizzaSlice[]; usable?: boolean }


/** Splits a name over lines of about `max` characters, breaking between words. */
export const wrapWords = (text: string, max: number): string[] => {
  const lines = [""];
  text.split(" ").forEach((w) => {
    const cur = lines[lines.length - 1];
    if (cur && `${cur} ${w}`.length > max) lines.push(w);
    else lines[lines.length - 1] = `${cur} ${w}`.trim();
  });
  return lines;
};

const PolarPizza: React.FC<{
  groups: PizzaGroup[];
  open?: number | null;
  onOpen?: (i: number) => void;
  label: string;
  /** The value at the hub and at the rim, and the rings to draw: the Championship scale (60–140) by default. */
  scale?: { lo: number; hi: number; rings: number[]; mid?: number };
  /** Draw each group's colour as a thin ring outside the rim, for when slices carry their own colours. */
  groupRing?: boolean;
}> = ({ groups, open = null, onOpen, label, scale, groupRing = false }) => {
  const LO = scale?.lo ?? 60, HI = scale?.hi ?? 140, RINGS: number[] = scale?.rings ?? [80, 100, 120], MID = scale?.mid ?? 100;
  const W = 620, H = 640, cx = 310, cy = 320, R0 = 26, R = 222, GAP = 0.05, PAD = 0.008;
  const all = groups.flatMap((g, gi) => g.slices.map((s) => ({ ...s, gi })));
  const n = Math.max(1, all.length);
  const step = (2 * Math.PI - groups.length * GAP) / n;
  const rr = (v: number | null) => R0 + Math.max(0.02, Math.min(1, ((v ?? LO) - LO) / (HI - LO))) * (R - R0);
  const pt = (a: number, r: number) => [cx + r * Math.cos(a), cy + r * Math.sin(a)];
  const wedge = (a0: number, a1: number, r0: number, r1: number) => {
    const [x0, y0] = pt(a0, r0), [x1, y1] = pt(a0, r1), [x2, y2] = pt(a1, r1), [x3, y3] = pt(a1, r0);
    const big = a1 - a0 > Math.PI ? 1 : 0;
    return `M${x0.toFixed(1)},${y0.toFixed(1)}L${x1.toFixed(1)},${y1.toFixed(1)}A${r1},${r1} 0 ${big} 1 ${x2.toFixed(1)},${y2.toFixed(1)}`
      + `L${x3.toFixed(1)},${y3.toFixed(1)}A${r0},${r0} 0 ${big} 0 ${x0.toFixed(1)},${y0.toFixed(1)}Z`;
  };
  let a = -Math.PI / 2, last = -1;
  const seg = all.map((s) => {
    if (s.gi !== last) { a += last === -1 ? GAP / 2 : GAP; last = s.gi; }
    const out: [number, number] = [a, a + step];
    a += step;
    return out;
  });
  return (
    <svg className={`pp${groupRing ? " has-group-ring" : ""}`} viewBox={groupRing ? `-44 24 ${W + 88} ${H - 48}` : `-14 34 ${W + 28} ${H - 68}`} role="img" aria-label={label}>
      {all.map((s, i) => <path key={`bg-${s.key}-${i}`} d={wedge(seg[i][0] + PAD, seg[i][1] - PAD, R0, R)} className="pp-bg" />)}
      {RINGS.map((v) => <circle key={`r${v}`} cx={cx} cy={cy} r={rr(v)} className={`pp-ring${v === MID ? " is-hundred" : ""}`} />)}
      {all.map((s, i) => {
        const g = groups[s.gi];
        const usable = g.usable !== false && !!onOpen;
        const dim = open !== null && open !== s.gi;
        return (
          <path key={`v-${s.key}-${i}`} d={wedge(seg[i][0] + PAD, seg[i][1] - PAD, R0, rr(s.value))}
            className={`pp-slice${dim ? " is-dim" : ""}${usable ? " is-usable" : ""}`} data-open={s.gi} style={{ fill: s.colour ?? g.colour }}
            onClick={usable ? () => onOpen!(s.gi) : undefined}>
            <title>{s.title ?? `${s.label}: ${s.value == null ? "no score" : Math.round(s.value)}`}</title>
          </path>
        );
      })}
      {RINGS.map((v) => <circle key={`o${v}`} cx={cx} cy={cy} r={rr(v)} className={`pp-ring-over${v === MID ? " is-hundred" : ""}`} />)}
      {groupRing && groups.map((g, gi) => {
        const idx = all.map((s, i) => (s.gi === gi ? i : -1)).filter((i) => i >= 0);
        if (!idx.length) return null;
        const dim = open !== null && open !== gi;
        return <path key={`gr-${g.key}`} d={wedge(seg[idx[0]][0] + PAD, seg[idx[idx.length - 1]][1] - PAD, R + 5, R + 13)}
          className={`pp-group-ring${dim ? " is-dim" : ""}`} style={{ fill: g.colour }}><title>{g.label}</title></path>;
      })}
      <circle cx={cx} cy={cy} r={R0 - 3} className="pp-hub" />
      {all.map((s, i) => {
        if (s.value == null) return null;
        const mid = (seg[i][0] + seg[i][1]) / 2, [x, y] = pt(mid, Math.max(rr(s.value), R0 + 22));
        const colour = s.colour ?? groups[s.gi].colour;
        const dim = open !== null && open !== s.gi;
        return (
          <g key={`b-${s.key}-${i}`} className={`pp-badge${dim ? " is-dim" : ""}`}>
            <rect x={x - (s.badge ? 21 : 15)} y={y - 10} width={s.badge ? 42 : 30} height={20} rx={4} style={{ stroke: colour }} />
            <text x={x} y={y + 4.5} textAnchor="middle" style={{ fill: colour }}>{s.badge ?? Math.round(s.value)}</text>
          </g>
        );
      })}
      {all.map((s, i) => {
        const mid = (seg[i][0] + seg[i][1]) / 2, c = Math.cos(mid), sn = Math.sin(mid), [x, y] = pt(mid, R + (groupRing ? 24 : 16));
        const anchor = Math.abs(c) < 0.25 ? "middle" : c > 0 ? "start" : "end";
        const lines = wrapWords(s.label, 13), lh = 15;
        const dy = sn < -0.4 ? -(lines.length - 1) * lh : sn > 0.4 ? 11 : -((lines.length - 1) * lh) / 2 + 4;
        const dim = open !== null && open !== s.gi;
        return (
          <text key={`l-${s.key}-${i}`} x={x} y={y + dy} textAnchor={anchor} className={`pp-label${dim ? " is-dim" : ""}`}>
            {lines.map((ln, k) => <tspan key={k} x={x} dy={k ? lh : 0}>{ln}</tspan>)}
          </text>
        );
      })}
    </svg>
  );
};

/** The pizza's key: one entry per group, with its colour and score; clicking one picks the group out. */
export const PizzaKey: React.FC<{ groups: PizzaGroup[]; open?: number | null; onOpen?: (i: number) => void }> = ({ groups, open = null, onOpen }) => (
  <div className={`pp-key${open !== null ? " has-pick" : ""}`}>
    {groups.map((g, i) => (
      <button key={g.key} type="button" className={`pp-k${open === i ? " is-pick" : ""}`} aria-pressed={open === i}
        disabled={!onOpen || g.usable === false} onClick={() => onOpen?.(i)} style={{ ["--pc" as string]: g.colour }}>
        <i aria-hidden="true" />{g.label}<b>{g.score == null ? "–" : Math.round(g.score)}</b>
      </button>
    ))}
  </div>
);

export default PolarPizza;
