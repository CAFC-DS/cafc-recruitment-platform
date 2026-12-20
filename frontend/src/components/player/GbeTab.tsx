import React, { useId, useState } from "react";
import { GBE_PILLS } from "../eligibility/labels";
import { OverlayTrigger, Tooltip } from "react-bootstrap";
import EligibilityPills from "../eligibility/EligibilityPills";
import useEligibility from "../eligibility/useEligibility";
import type { GbeSection } from "../eligibility/types";
import "./GbeTab.css";

// Fixed categorical order, one hue per FMDB section, whatever the player scored (validated palette, light and dark).
const SECTION_COLOR: Record<GbeSection["key"], string> = {
  international: "var(--gbe-s1)", domestic: "var(--gbe-s2)", continental: "var(--gbe-s3)",
  current_club: "var(--gbe-s4)", last_club: "var(--gbe-s5)",
};
const pts = (n: number | null | undefined) => (n == null ? "–" : String(n));

/** Points by section as one stacked bar on a 0–max scale, with the pass mark drawn as a reference line. */
function PointsBar({ sections, total, max, passMark }: { sections: GbeSection[]; total: number; max: number; passMark: number }) {
  const id = useId();
  const pct = (n: number) => `${(100 * n) / max}%`;
  const ticks = [0, 15, 30, 45, 60].filter((t) => t <= max);
  return (
    <figure className="gbe-chart" aria-labelledby={`${id}-cap`}>
      <h3 id={`${id}-cap`}>Points by section</h3>
      <p className="gbe-muted">{total} of {max} points. The line marks the {passMark}-point pass.</p>
      <div className="gbe-plot">
        <div className="gbe-track" role="img" aria-label={`${total} of ${max} points: ${sections.map((s) => `${s.label} ${pts(s.points)}`).join(", ")}`}>
          {sections.filter((s) => (s.points ?? 0) > 0).map((s) => (
            <OverlayTrigger key={s.key} placement="top" trigger={["hover", "focus"]}
              overlay={<Tooltip id={`${id}-${s.key}`}><strong>{s.label}</strong><div>{pts(s.points)} of {pts(s.max)} points</div></Tooltip>}>
              <span className="gbe-seg" tabIndex={0} style={{ width: pct(s.points ?? 0), ["--seg" as string]: SECTION_COLOR[s.key] }}
                aria-label={`${s.label}: ${pts(s.points)} of ${pts(s.max)} points`} />
            </OverlayTrigger>
          ))}
          {total > 0 && <span className="gbe-total-label" style={{ left: `min(${pct(total)}, calc(100% - 3rem))` }}>{total}</span>}
        </div>
        <span className="gbe-ref" style={{ left: pct(passMark) }}><span>{passMark} · pass</span></span>
      </div>
      <div className="gbe-axis" aria-hidden="true">
        {ticks.map((t) => <span key={t} style={{ left: pct(t) }}>{t}</span>)}
      </div>
      <ul className="gbe-legend">
        {sections.map((s) => (
          <li key={s.key} style={{ ["--seg" as string]: SECTION_COLOR[s.key] }}><i aria-hidden="true" />{s.label} <b>{pts(s.points)}/{pts(s.max)}</b></li>
        ))}
      </ul>
    </figure>
  );
}

function Section({ section }: { section: GbeSection }) {
  return (
    <article className="gbe-section" style={{ ["--seg" as string]: SECTION_COLOR[section.key] }}>
      <header>
        <h4><i aria-hidden="true" />{section.label}</h4>
        <strong aria-label={`${pts(section.points)} of ${pts(section.max)} points`}>{pts(section.points)} / {pts(section.max)}</strong>
      </header>
      <table>
        <tbody>
          {section.lines.map((line) => (
            <tr key={line.label}>
              <td>{line.label}</td>
              <td>{line.value}{line.note && <small>{line.note}</small>}</td>
              <td>{line.max != null ? `${pts(line.points)} / ${line.max} pts` : ""}</td>
            </tr>
          ))}
        </tbody>
      </table>
    </article>
  );
}

function GbeView({ playerId }: { playerId: string }) {
  const [attempt, setAttempt] = useState(0);
  const state = useEligibility(playerId, attempt);
  const titleId = useId();
  if (state === "error") {
    return <div className="td-shell td-state" role="alert"><p>GBE data could not load.</p><button type="button" className="td-retry" onClick={() => setAttempt((n) => n + 1)}>Try again</button></div>;
  }
  if (!state) return <div className="td-shell td-state" role="status">Loading GBE data…</div>;
  const fmdb = state.fmdb;
  const gbe = fmdb?.gbe;
  const b = fmdb?.breakdown;
  if (!state.available || !fmdb || !gbe || !b) {
    return <div className="td-shell td-state">{state.message || "FMDB has no GBE data for this player."}</div>;
  }
  return (
    <section className="gbe" aria-labelledby={titleId}>
      <header className="gbe-header">
        <div>
          <h2 id={titleId}>GBE points</h2>
          <p>FMDB's Governing Body Endorsement estimate{b.period ? ` for the ${b.period.replace("-", " ")} window` : ""}. The pills follow our rules.</p>
        </div>
        <EligibilityPills gbe={gbe} esc={fmdb.esc} />
      </header>
      {gbe.key === "exempt" ? (
        <div className="gbe-exempt">
          <strong>No GBE needed</strong>
          <ul>{gbe.lines.map((line) => <li key={line}>{line}</li>)}</ul>
          {b.reason && <p className="gbe-muted gbe-exempt-reason">{b.reason}</p>}
        </div>
      ) : (
        <>
          <div className="gbe-summary">
            <div><span>Total points</span><strong>{pts(b.total)}<small> / {b.max}</small></strong><small>{b.pass_mark} to pass</small></div>
            <div><span>FMDB verdict</span><strong className="gbe-word">{gbe.fmdb_label}</strong><small>{gbe.disagrees ? `Our rules give ${GBE_PILLS[gbe.key]?.label ?? gbe.label}` : "Agrees with the pill"}</small></div>
            <div><span>FMDB accuracy</span><strong className="gbe-word">{b.accuracy ? b.accuracy.split(" ")[0] : "–"}</strong><small>{[b.accuracy?.split(" ").slice(1).join(" "), "FMDB's own rating"].filter(Boolean).join(" · ")}</small></div>
          </div>
          {b.total != null && b.sections.length > 0 && <PointsBar sections={b.sections} total={b.total} max={b.max} passMark={b.pass_mark} />}
          <h3 className="gbe-sections-title">Breakdown</h3>
          <p className="gbe-muted">Each section as FMDB scores it: a line per criterion, with its points.</p>
          <div className="gbe-sections">{b.sections.map((s) => <Section key={s.key} section={s} />)}</div>
          {!b.sections_match_total && <p className="gbe-foot" role="note">The sections don't add up to FMDB's total of {pts(b.total)}; the total shown is FMDB's.</p>}
          {b.reason && <p className="gbe-foot">{b.reason}</p>}
        </>
      )}
      <p className="gbe-foot">Source: FMDB (record {fmdb.fmdb_id}){b.club ? ` · ${b.club}` : ""}.</p>
    </section>
  );
}

// Remount on profile navigation so the previous player's points never flash while loading.
export default function GbeTab({ playerId }: { playerId: string }) {
  return <GbeView key={playerId} playerId={playerId} />;
}
