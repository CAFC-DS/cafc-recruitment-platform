import React, { useEffect, useState } from "react";
import PolarPizza, { PizzaKey, type PizzaGroup } from "./PolarPizza";
import "./TechnicalDataSection.css";
import axiosInstance from "../../axiosInstance";
import { bandOf, DataScoreBox, PHYSICAL_PROVISIONAL_NOTE, PHYSICAL_SCALE_NOTE, physicalMissing, physicalSource } from "./PlayerDataScore";
import type { PhysicalScore } from "./PlayerDataScore";
import "./SportScienceSection.css";

export interface PhysicalMetricReading {
  key: string;
  label: string;
  value: number | null;
  average: number | null;
  bar: number | null;
  z: number | null;
  rag: "red" | "amber" | "green" | string | null;
}
type PartWithMetrics = PhysicalScore["parts"][number] & { metrics?: PhysicalMetricReading[] };

const fmt = (v: number | null, label: string) => v == null ? "—"
  : (label.includes("(m)") ? Math.round(v).toLocaleString("en-GB") : v.toFixed(1));
const shortLabel = (label: string) => label.replace(/ \(m\)$/, "");
const unit = (label: string) => (label.includes("(m)") ? " m" : "");
/** The bar track runs from 70% to 120% of the CAFC bar, so the bar itself sits at 60% of the width. */
const LO = 0.7, HI = 1.2;
const pos = (ratio: number) => Math.max(0, Math.min(100, ((ratio - LO) / (HI - LO)) * 100));
const gapOf = (m: PhysicalMetricReading) =>
  m.value == null || m.bar == null || m.bar <= 0 ? null : { diff: m.value - m.bar, ratio: m.value / m.bar };
type Gap = NonNullable<ReturnType<typeof gapOf>>;
const pctOf = (g: Gap) => Math.round((g.ratio - 1) * 100);
const pctText = (g: Gap) => `${pctOf(g) >= 0 ? "+" : "−"}${Math.abs(pctOf(g))}%`;
/** Green at or above the CAFC bar, amber within 5% of it, red further short: the same rule for the rows and the radar. */
const toneOf = (g: Gap | null) => (g == null ? "none" : g.diff >= 0 ? "over" : pctOf(g) >= -5 ? "near" : "short");
const TONE_COLOURS: Record<string, string> = { over: "#3d8f63", near: "#d9a441", short: "#cf5c52", none: "#c8cdd4" };
/** The radar measures each metric as a % of the CAFC bar, so the bold ring is the bar itself. */
const BAR_SCALE = { lo: 60, hi: 130, rings: [80, 100, 120], mid: 100 };

/** The head of sport science's physical score on the Physical tab: the score, its three parts, and the six metrics
 * behind them, each against the position average and the CAFC bar with the scout app's red/amber/green. */
// Part colours stay clear of the green/amber/red used for the gap to the CAFC bar.
const PART_COLOURS = ["#2c5d8f", "#7b5ea7", "#1f8a8a"];

const SportScienceSection: React.FC<{ playerId: string }> = ({ playerId }) => {
  const [open, setOpen] = useState<number | null>(null);
  const [physical, setPhysical] = useState<PhysicalScore | null | undefined>(undefined);
  useEffect(() => {
    const ctrl = new AbortController();
    setPhysical(undefined);
    axiosInstance.get<{ physical: PhysicalScore | null }>(`/players/${playerId}/data-scores`, { signal: ctrl.signal })
      .then(({ data }) => { if (!ctrl.signal.aborted) setPhysical(data?.physical ?? null); })
      .catch(() => { if (!ctrl.signal.aborted) setPhysical(null); });
    return () => ctrl.abort();
  }, [playerId]);

  if (physical === undefined) return <section className="ss" aria-busy="true"><p className="ss-state" role="status">Loading the physical score…</p></section>;
  if (physical === null) return null;
  const parts = physical.parts as PartWithMetrics[];
  const hasMetrics = parts.some((p) => p.metrics?.length);
  const groups: PizzaGroup[] = parts.map((p, i) => ({
    key: p.key, label: p.label, colour: PART_COLOURS[i % PART_COLOURS.length], score: p.value, usable: true,
    slices: p.metrics?.length
      ? p.metrics.map((m) => {
          const g = gapOf(m), t = toneOf(g);
          return { key: m.key, label: shortLabel(m.label), value: g == null ? null : g.ratio * 100,
            colour: TONE_COLOURS[t], badge: g == null ? undefined : pctText(g),
            title: `${m.label}: ${fmt(m.value, m.label)} per full game; CAFC bar ${fmt(m.bar, m.label)}; position average ${fmt(m.average, m.label)}` };
        })
      : [{ key: p.key, label: p.label, value: p.value }],
  }));
  const toggle = (i: number) => setOpen((o) => (o === i ? null : i));
  const range = (lo: number | null, hi: number | null) => lo == null || hi == null ? "" : `${Math.round(lo)}–${Math.round(hi)}`;
  return (
    <section className="td-overview ss" aria-label="Sport science physical score">
      <div className="td-ov-main">
        <div className="td-ov-head">
          <div>
            <h2>Sport science profile</h2>
            <p>{physical.position} · {physicalSource(physical)}{physical.provisional ? " · short games" : ""}</p>
          </div>
        </div>
        {physical.value == null ? <p className="ss-state">{physicalMissing(physical)}</p> : <>
          <dl className="td-scores">
            <div className="td-score-main" title={`${physical.value.toFixed(1)}. ${PHYSICAL_SCALE_NOTE}`}>
              <dt>Physical score</dt>
              <dd><DataScoreBox value={physical.value} band={physical.band} /></dd>
              <span className="td-band-line">{physical.band_name}<small> · {range(physical.low, physical.high)}</small></span>
            </div>
            {parts.map((part) => (
              <div key={part.key} title={`${part.label}, ${range(part.low, part.high)}`}>
                <dt>{part.label === "High-intensity running" ? "High intensity" : part.label === "Explosive actions" ? "Explosive" : part.label}</dt>
                <dd><DataScoreBox value={part.value} band={part.value == null ? null : bandOf(part.value)} size="sm" /></dd>
                <span className="td-band-line">{range(part.low, part.high) || "\u00a0"}</span>
              </div>
            ))}
          </dl>
          {!hasMetrics && (
            <div className="td-catlist" role="list" aria-label="Parts">
              {parts.map((part, pi) => {
                const z = part.value == null ? null : (part.value - 100) / 10;
                const left = z == null ? 50 : Math.max(0, Math.min(100, 50 + z * 20));
                return (
                  <div key={part.key} role="listitem" onClick={() => toggle(pi)}
                    className={`td-catrow is-usable ss-row${open === pi ? " is-open" : ""}${open !== null && open !== pi ? " is-dim" : ""}`}
                    style={{ ["--cc" as string]: PART_COLOURS[pi % PART_COLOURS.length] }}>
                    <i className="td-catdot" aria-hidden="true" />
                    <span className="td-catname"><b>{part.label}</b><small>{range(part.low, part.high)}</small></span>
                    <span className="td-catbar" aria-hidden="true">
                      <span className="td-catmid" />
                      {z != null && <span className="td-catfill" style={left >= 50 ? { left: "50%", width: `${left - 50}%` } : { left: `${left}%`, width: `${50 - left}%` }} />}
                    </span>
                    <DataScoreBox value={part.value} band={part.value == null ? null : bandOf(part.value)} size="sm" />
                  </div>
                );
              })}
              <p className="td-catfoot">Bars run from 100, the average at his position: right is above it, left below. 10 points is one SD.</p>
            </div>
          )}
          {hasMetrics && (
            <div className="td-catlist ss-gap" role="list" aria-label="Metrics against the CAFC bar">
              <div className="ss-gap-head" aria-hidden="true"><span>Per full game</span><span className="ss-gap-scale"><em style={{ left: `${pos(1)}%` }}>CAFC bar</em></span><span>vs bar</span></div>
              {parts.flatMap((part, pi) => [
                <div key={`${part.key}-h`} className={`ss-part-h${open !== null && open !== pi ? " is-dim" : ""}`} onClick={() => toggle(pi)}
                  style={{ ["--cc" as string]: PART_COLOURS[pi % PART_COLOURS.length] }}>
                  <b>{part.label}</b><span>{part.value == null ? "—" : Math.round(part.value)}</span>
                </div>,
                ...(part.metrics || []).map((m) => {
                const g = gapOf(m);
                const pct = g == null ? 0 : pctOf(g);
                const tone = toneOf(g);
                return (
                  <div key={m.key} role="listitem" onClick={() => toggle(pi)}
                    className={`td-catrow is-usable ss-row ss-${tone}${open === pi ? " is-open" : ""}${open !== null && open !== pi ? " is-dim" : ""}`}
                    style={{ ["--cc" as string]: PART_COLOURS[pi % PART_COLOURS.length] }}
                    title={g == null ? undefined : `${m.label}: ${fmt(m.value, m.label)} per full game. CAFC bar ${fmt(m.bar, m.label)}, position average ${fmt(m.average, m.label)}.`}>
                    <span className="td-catname"><b>{shortLabel(m.label)}</b><small>{fmt(m.value, m.label)} · bar {fmt(m.bar, m.label)}</small></span>
                    <span className="ss-track" aria-hidden="true">
                      {g != null && <span className="ss-fill" style={{ width: `${pos(g.ratio)}%` }} />}
                      {m.average != null && m.bar ? <span className="ss-avg" style={{ left: `${pos(m.average / m.bar)}%` }} /> : null}
                      <span className="ss-bar" style={{ left: `${pos(1)}%` }} />
                    </span>
                    <span className="ss-delta" aria-label={g == null ? "No reading" : undefined}>{g == null ? "—" : <>
                      <b>{g.diff >= 0 ? "+" : "−"}{fmt(Math.abs(g.diff), m.label)}{unit(m.label)}</b>
                      <small>{g.diff >= 0 ? "above" : "short"} · {pct >= 0 ? "+" : "−"}{Math.abs(pct)}%</small>
                    </>}</span>
                  </div>
                );
              })])}
              <p className="td-catfoot ss-key">
                <span><i className="ss-k ss-k-over" />At or above the CAFC bar</span>
                <span><i className="ss-k ss-k-near" />Within 5% of it</span>
                <span><i className="ss-k ss-k-short" />More than 5% short</span>
                <span><i className="ss-k ss-k-avg" />Position average</span>
                {physical.provisional && <span>{PHYSICAL_PROVISIONAL_NOTE}</span>}
              </p>
            </div>
          )}
        </>}
      </div>
      {physical.value != null && (
        <div className="td-ov-chart">
          <PolarPizza groups={groups} open={open} onOpen={toggle} {...(hasMetrics ? { scale: BAR_SCALE, groupRing: true } : {})}
            label={`Physical scores: ${parts.map((p) => `${p.label} ${p.value == null ? "none" : Math.round(p.value)}`).join(", ")}`} />
          <PizzaKey groups={groups} open={open} onOpen={toggle} />
          {hasMetrics && <p className="ss-pizza-note">Slice length and colour show each metric against the CAFC bar (the bold ring). The outer ring marks the part.</p>}
        </div>
      )}
    </section>
  );
};

export default SportScienceSection;
