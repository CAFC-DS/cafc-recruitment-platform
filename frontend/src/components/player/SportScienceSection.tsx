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

const RAG_WORDS: Record<string, string> = { green: "At or above the CAFC bar", amber: "Around the position average", red: "Below the position average" };
const fmt = (v: number | null, label: string) => v == null ? "—"
  : (label.includes("(m)") ? Math.round(v).toLocaleString("en-GB") : v.toFixed(1));
const shortLabel = (label: string) => label.replace(/ \(m\)$/, "");

/** The head of sport science's physical score on the Physical tab: the score, its three parts, and the six metrics
 * behind them, each against the position average and the CAFC bar with the scout app's red/amber/green. */
const PART_COLOURS = ["#2c5d8f", "#df7a4c", "#3d8f63"];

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
            <div className="td-catlist" role="list" aria-label="Metrics">
              {parts.flatMap((part, pi) => (part.metrics || []).map((m) => {
                const left = m.z == null ? 50 : Math.max(0, Math.min(100, 50 + m.z * 20));
                return (
                  <div key={m.key} role="listitem" onClick={() => toggle(pi)}
                    className={`td-catrow is-usable ss-row${open === pi ? " is-open" : ""}${open !== null && open !== pi ? " is-dim" : ""}`}
                    style={{ ["--cc" as string]: PART_COLOURS[pi % PART_COLOURS.length] }} title={m.rag ? RAG_WORDS[m.rag] : undefined}>
                    <i className="td-catdot" aria-hidden="true" />
                    <span className="td-catname"><b>{shortLabel(m.label)}</b><small>avg {fmt(m.average, m.label)}{m.bar != null ? ` · bar ${fmt(m.bar, m.label)}` : ""}</small></span>
                    <span className="td-catbar" aria-hidden="true">
                      <span className="td-catmid" />
                      {m.z != null && <span className="td-catfill" style={left >= 50 ? { left: "50%", width: `${left - 50}%` } : { left: `${left}%`, width: `${50 - left}%` }} />}
                    </span>
                    <span className="ss-val"><i className={`ss-rag ss-rag-${m.rag ?? "none"}`} aria-label={m.rag ? RAG_WORDS[m.rag] : "No reading"} />{fmt(m.value, m.label)}</span>
                  </div>
                );
              }))}
              <p className="td-catfoot">Per full game. Bars run from the position average: right is above it, left below.{" "}
                <i className="ss-rag ss-rag-green" /> at or above the CAFC bar · <i className="ss-rag ss-rag-amber" /> around average · <i className="ss-rag ss-rag-red" /> below.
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
