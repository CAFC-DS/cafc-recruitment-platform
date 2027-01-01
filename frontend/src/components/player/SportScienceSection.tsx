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
  /** Its reading on the part's scale: a part's score is the average of these. Absent on older scout data. */
  score?: number | null;
}
/** Shown under one of the parts but not in its score (starred). */
export interface PhysicalExtra {
  key: string;
  /** The part it is shown under. */
  part: string;
  label: string;
  unit: string;
  lower_better: boolean;
  value: number;
  average: number | null;
  /** Spread between Championship players at the position. Absent on an older API. */
  sd?: number | null;
}
type PartWithMetrics = PhysicalScore["parts"][number] & { metrics?: PhysicalMetricReading[] };

const fmt = (v: number | null, label: string) => v == null ? "—"
  : (label.includes("(m)") ? Math.round(v).toLocaleString("en-GB") : v.toFixed(1));
const shortLabel = (label: string) => label.replace(/ \(m\)$/, "");
const unit = (label: string) => (label.includes("(m)") ? " m" : "");
/** Every bar starts at 0, and the Championship average and the CAFC bar sit at the same two places in every row. One
 * curve per row does that: 0 stays at the start, the average lands on AVERAGE_AT and the bar on BAR_AT. So the order
 * and both lines are exact, but lengths are not in proportion: the numbers beside each bar carry the size of the gap. */
const AVERAGE_AT = 45, BAR_AT = 62; // % of the track
/** Where a value sits, in % of the track. ratio: value / average. barRatio: CAFC bar / average. */
const place = (ratio: number, barRatio: number) =>
  AVERAGE_AT * Math.pow(Math.max(0, ratio), Math.log(BAR_AT / AVERAGE_AT) / Math.log(barRatio));
const usable = (m: PhysicalMetricReading) => m.value != null && m.average != null && m.bar != null && m.average > 0 && m.bar > m.average;
const placeOf = (m: PhysicalMetricReading) => place(m.value! / m.average!, m.bar! / m.average!);
/** How far a value is from a line, as "+2%" and "+217 m". */
const Gap: React.FC<{ value: number; line: number; label: string; against: string }> = ({ value, line, label, against }) => {
  const up = value >= line, sign = up ? "+" : "−";
  return (
    <span className={`ssb-gap ${up ? "is-up" : "is-down"}`} title={`${up ? "Above" : "Below"} the ${against}`}>
      <b>{sign}{Math.abs(Math.round((value / line - 1) * 100))}%</b>
      <small>{sign}{fmt(Math.abs(value - line), label)}{unit(label)}</small>
    </span>
  );
};

/** One starred metric, on the same average line. It has no CAFC bar, so one SD between Championship players stands in
 * for it in the scale. A time reads the other way round: a quicker player gets a longer bar, past the average. */
const placeExtra = (m: PhysicalExtra) => {
  const { average: avg, sd, value } = m;
  if (avg == null || !(avg > 0) || !sd || !(value > 0) || (m.lower_better && sd >= avg)) return null;
  return m.lower_better ? place(avg / value, avg / (avg - sd)) : place(value / avg, (avg + sd) / avg);
};
const ExtraRow: React.FC<{ m: PhysicalExtra; shrink: number }> = ({ m, shrink }) => {
  const dp = m.unit === "s" ? 2 : 1, show = (v: number) => v.toFixed(dp);
  const has = m.average != null && m.average > 0, at = placeExtra(m);
  const gap = has ? (Number(show(m.value)) - Number(show(m.average!))) * (m.lower_better ? -1 : 1) : 0; // above 0 is better
  const pct = has ? Math.abs(Math.round((gap / m.average!) * 100)) : 0;
  return (
    <div className="ssb-row ssb-metric ssb-extra"
      title={`${m.label}: ${show(m.value)} ${m.unit}.${has ? ` Championship average ${show(m.average!)} ${m.unit}.` : ""} Not part of the physical score.`}>
      <span className="ssb-name">{m.label} *<small>{has ? `Avg ${show(m.average!)}` : "No average yet"}</small></span>
      <span className="ssb-track">
        {at != null && <><i style={{ width: `${at * shrink}%` }} /><em className="ssb-avg" style={{ left: `${AVERAGE_AT * shrink}%` }} /></>}
      </span>
      <span className="ssb-val">{show(m.value)}<small>{m.unit === "s" ? "seconds" : m.unit}</small></span>
      {!has ? <span className="ssb-gap">—</span> : Math.abs(gap) < 1e-9 ? <span className="ssb-gap"><b>Same</b></span>
        : <span className={`ssb-gap ${gap > 0 ? "is-up" : "is-down"}`}><b>{gap > 0 ? "+" : "−"}{pct}%</b><small>{m.unit === "s" ? (gap > 0 ? "quicker" : "slower") : `${gap > 0 ? "+" : "−"}${show(Math.abs(gap))} ${m.unit}`}</small></span>}
      <span className="ssb-gap" title="No CAFC bar has been set for this metric">—</span>
    </div>
  );
};

/** The head of sport science's physical score on the Physical tab: the score, its three parts, and the six metrics
 * behind them, each a bar from 0 with lines for the Championship average at the position and the CAFC bar. */
// Part colours stay clear of the green/red used for the gaps to the lines.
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
  const extras = (physical as PhysicalScore & { extras?: PhysicalExtra[] }).extras || [];
  const hasMetrics = parts.some((p) => p.metrics?.length);
  const groups: PizzaGroup[] = parts.map((p, i) => ({
    key: p.key, label: p.label, colour: PART_COLOURS[i % PART_COLOURS.length], score: p.value, usable: true,
    slices: p.metrics?.length
      ? p.metrics.map((m) => ({ key: m.key, label: shortLabel(m.label), value: m.score ?? (m.z == null ? null : 100 + 10 * m.z),
          title: `${m.label}: ${fmt(m.value, m.label)} per full game; Championship average ${fmt(m.average, m.label)}` }))
      : [{ key: p.key, label: p.label, value: p.value }],
  }));
  const toggle = (i: number) => setOpen((o) => (o === i ? null : i));
  const read = parts.flatMap((p) => p.metrics || []).filter(usable);
  // Room for a metric past the end of the track: then every row, lines included, is drawn a little smaller.
  const shrink = 100 / Math.max(100, ...read.map((m) => placeOf(m) * 1.02), ...extras.map((m) => (placeExtra(m) ?? 0) * 1.02));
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
            <div className={`tb ssb${open !== null ? " has-pick" : ""}`} role="group" aria-label="Metrics against the Championship average and the CAFC bar">
              {read.length > 0 && (
                <p className="tb-lead">
                  Above the Championship average on <b>{read.filter((m) => m.value! >= m.average!).length} of {read.length}</b>.
                  {" "}Meets the CAFC bar on <b>{read.filter((m) => m.value! >= m.bar!).length} of {read.length}</b>.
                </p>
              )}
              <div className="ssb-row ssb-axis" aria-hidden="true">
                <span>Per full game</span><span>0</span><span>Player</span><span>vs average</span><span>vs CAFC bar</span>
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
                      const ok = usable(m);
                      const named = ok && m === read[0]; // the lines are named once, on the first row
                      return (
                        <div key={m.key} className={`ssb-row ssb-metric${named ? " is-named" : ""}`}
                          title={`${m.label}: ${fmt(m.value, m.label)} per full game. Championship average ${fmt(m.average, m.label)}, CAFC bar ${fmt(m.bar, m.label)}.`}>
                          <span className="ssb-name">{shortLabel(m.label)}<small>Avg {fmt(m.average, m.label)} · Bar {fmt(m.bar, m.label)}</small></span>
                          <span className="ssb-track">
                            {ok && <>
                              <i style={{ width: `${placeOf(m) * shrink}%` }} />
                              <em className="ssb-avg" style={{ left: `${AVERAGE_AT * shrink}%` }}>{named && <span>Championship average</span>}</em>
                              <em className="ssb-bar" style={{ left: `${BAR_AT * shrink}%` }}>{named && <span>CAFC bar</span>}</em>
                            </>}
                          </span>
                          <span className="ssb-val">{fmt(m.value, m.label)}<small>{unit(m.label) ? "metres" : "per game"}</small></span>
                          {ok ? <>
                            <Gap value={m.value!} line={m.average!} label={m.label} against="Championship average" />
                            <Gap value={m.value!} line={m.bar!} label={m.label} against="CAFC bar" />
                          </> : <><span className="ssb-gap">—</span><span className="ssb-gap">—</span></>}
                        </div>
                      );
                    })}
                    {extras.filter((m) => m.part === part.key).map((m) => <ExtraRow key={m.key} m={m} shrink={shrink} />)}
                  </div>
                );
              })}
              <p className="td-foot">Every bar starts at 0. Each row has its own scale, stretched so the Championship average for the position (dashed) and the CAFC bar (red) line up. Read the gaps from the numbers: bar lengths are not in exact proportion.
                {extras.length > 0 && ` * Shown for information: not part of the physical score, and no CAFC bar is set, so their scale uses the usual spread between players. Averages from games of 60 minutes or more.${extras.some((m) => m.lower_better) ? " HSR is high-speed running; a quicker time gives a longer bar." : ""}`}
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
