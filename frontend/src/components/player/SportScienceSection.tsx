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
/** The bars run from 20% short of the CAFC bar to 20% above it, with the bar in the middle (as Technical's 80–120). */
const pos = (pct: number) => ((Math.max(-20, Math.min(20, pct)) + 20) / 40) * 100;
const gapOf = (m: PhysicalMetricReading) =>
  m.value == null || m.bar == null || m.bar <= 0 ? null : { diff: m.value - m.bar, ratio: m.value / m.bar };
type Gap = NonNullable<ReturnType<typeof gapOf>>;
const pctText = (g: Gap) => { const p = Math.round((g.ratio - 1) * 100); return `${p >= 0 ? "+" : "−"}${Math.abs(p)}%`; };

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
      ? p.metrics.map((m) => ({ key: m.key, label: shortLabel(m.label), value: m.z == null ? null : 100 + 10 * m.z,
          title: `${m.label}: ${fmt(m.value, m.label)} per full game; position average ${fmt(m.average, m.label)}` }))
      : [{ key: p.key, label: p.label, value: p.value }],
  }));
  const toggle = (i: number) => setOpen((o) => (o === i ? null : i));
  const gaps = parts.flatMap((p) => (p.metrics || []).map((m) => ({ m, g: gapOf(m) }))).filter((x): x is { m: PhysicalMetricReading; g: Gap } => x.g != null);
  const ends = gaps.length < 2 ? null : (() => {
    const best = gaps.reduce((a, b) => (b.g.ratio > a.g.ratio ? b : a)), worst = gaps.reduce((a, b) => (b.g.ratio < a.g.ratio ? b : a));
    return { best: { label: shortLabel(best.m.label), text: pctText(best.g) }, worst: { label: shortLabel(worst.m.label), text: pctText(worst.g) } };
  })();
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
            <div className={`tb ss-tb${open !== null ? " has-pick" : ""}`} aria-label="Metrics against the CAFC bar">
              {ends && <p className="tb-lead">Furthest above the bar: <b>{ends.best.label} ({ends.best.text})</b>. Furthest short: <b>{ends.worst.label} ({ends.worst.text})</b>.</p>}
              <div className="tb-row tb-axis" aria-hidden="true">
                <span />
                <span className="tb-scale">
                  {[-20, -10, 0, 10, 20].map((v) => <span key={v} className={v === 0 ? "is-mid" : undefined} style={{ left: `${pos(v)}%` }}>{v === 0 ? "CAFC bar" : `${v > 0 ? "+" : "−"}${Math.abs(v)}%`}</span>)}
                </span>
                <span />
              </div>
              {parts.map((part, pi) => {
                const picked = open === pi;
                return (
                  <div key={part.key} className={`tb-group${picked ? " is-pick" : ""}`} data-open={pi} style={{ ["--tb-c" as string]: PART_COLOURS[pi % PART_COLOURS.length] }}
                    role="button" tabIndex={0} aria-pressed={picked} aria-label={`${part.label}${part.value == null ? "" : ` ${Math.round(part.value)}`}`}
                    onClick={() => toggle(pi)} onKeyDown={(e) => { if (e.key === "Enter" || e.key === " ") { e.preventDefault(); toggle(pi); } }}>
                    <div className="tb-head">
                      <i aria-hidden="true" />
                      <b>{part.label}</b>
                      <DataScoreBox value={part.value} band={part.value == null ? null : bandOf(part.value)} size="sm" />
                    </div>
                    {(part.metrics || []).map((m) => {
                      const g = gapOf(m);
                      const pct = g == null ? null : (g.ratio - 1) * 100;
                      const up = g != null && g.diff >= 0;
                      const left = pct == null ? 50 : Math.min(pos(pct), 50);
                      const width = pct == null ? 0 : Math.max(0.6, Math.abs(pos(pct) - 50));
                      return (
                        <div key={m.key} className="tb-row ss-tb-row" title={`${m.label}: ${fmt(m.value, m.label)} per full game. CAFC bar ${fmt(m.bar, m.label)}, position average ${fmt(m.average, m.label)}.`}>
                          <span className="tb-name">{shortLabel(m.label)}<small>{fmt(m.value, m.label)} per game · bar {fmt(m.bar, m.label)}</small></span>
                          <span className="tb-track">
                            {pct != null && <i className={up ? "is-up" : "is-down"} style={{ left: `${left}%`, width: `${width}%` }} />}
                          </span>
                          <span className={`ss-tb-val${up ? " is-up" : g ? " is-down" : ""}`}>
                            {g == null ? "—" : <><b>{pctText(g)}</b><small>{g.diff >= 0 ? "+" : "−"}{fmt(Math.abs(g.diff), m.label)}{unit(m.label)} {up ? "above" : "short"}</small></>}
                          </span>
                        </div>
                      );
                    })}
                  </div>
                );
              })}
              <p className="td-foot">Each bar is one metric per full game against the CAFC bar (the centre line): right is above the bar, left is short. The scale runs to 20% either side.
                {physical.provisional && ` ${PHYSICAL_PROVISIONAL_NOTE}`}</p>
            </div>
          )}
        </>}
      </div>
      {physical.value != null && (
        <div className="td-ov-chart">
          <PolarPizza groups={groups} open={open} onOpen={toggle}
            label={`Physical scores: ${parts.map((p) => `${p.label} ${p.value == null ? "none" : Math.round(p.value)}`).join(", ")}`} />
          <PizzaKey groups={groups} open={open} onOpen={toggle} />
        </div>
      )}
    </section>
  );
};

export default SportScienceSection;
