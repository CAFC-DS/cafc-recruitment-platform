import React, { useEffect, useState } from "react";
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
const SportScienceSection: React.FC<{ playerId: string }> = ({ playerId }) => {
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
  return (
    <section className="ss" aria-label="Sport science physical score">
      <header className="ss-head">
        <div>
          <h3>Physical score</h3>
          <p>{physical.position} · {physicalSource(physical)}{physical.provisional ? " · short games" : ""}</p>
        </div>
        {physical.value != null && (
          <div className="ss-score" title={`${physical.value.toFixed(1)}. ${PHYSICAL_SCALE_NOTE}`}>
            <DataScoreBox value={physical.value} band={physical.band} />
            <span><b>{physical.band_name}</b><small>likely {physical.low == null ? "—" : Math.round(physical.low)}–{physical.high == null ? "—" : Math.round(physical.high)}</small></span>
          </div>
        )}
      </header>
      {physical.value == null ? <p className="ss-state">{physicalMissing(physical)}</p> : (
        <div className="ss-parts">
          {parts.map((part) => (
            <div key={part.key} className="ss-part">
              <div className="ss-part-head">
                <b>{part.label}</b>
                <DataScoreBox value={part.value} band={part.value == null ? null : bandOf(part.value)} size="sm" />
              </div>
              {(part.metrics || []).map((m) => (
                <div key={m.key} className="ss-metric" title={m.rag ? RAG_WORDS[m.rag] : undefined}>
                  <i className={`ss-rag ss-rag-${m.rag ?? "none"}`} aria-label={m.rag ? RAG_WORDS[m.rag] : "No reading"} />
                  <span className="ss-mname">{shortLabel(m.label)}</span>
                  <span className="ss-mval">{fmt(m.value, m.label)}</span>
                  <span className="ss-mavg">avg {fmt(m.average, m.label)}</span>
                </div>
              ))}
            </div>
          ))}
        </div>
      )}
      <p className="ss-foot">
        Per full game. <i className="ss-rag ss-rag-green" /> at or above the CAFC bar · <i className="ss-rag ss-rag-amber" /> around the position average · <i className="ss-rag ss-rag-red" /> below it. {PHYSICAL_SCALE_NOTE}
        {physical.provisional && ` ${PHYSICAL_PROVISIONAL_NOTE}`}
      </p>
    </section>
  );
};

export default SportScienceSection;
