import React, { useId, useState } from "react";
import { GBE_PILLS } from "../eligibility/labels";
import EligibilityPills from "../eligibility/EligibilityPills";
import useEligibility from "../eligibility/useEligibility";
import type { GbeSection } from "../eligibility/types";
import "./GbeTab.css";

const pts = (n: number | null | undefined) => (n == null ? "–" : String(n));
const plural = (n: number) => `${n} point${n === 1 ? "" : "s"}`;
const listOf = (xs: string[]) => (xs.length < 2 ? xs.join("") : `${xs.slice(0, -1).join(", ")} and ${xs[xs.length - 1]}`);

/** Sections with the most points first; a section FMDB left blank goes last. */
const ranked = (sections: GbeSection[]) => [...sections].sort((x, y) => (y.points ?? -1) - (x.points ?? -1));

/** One sentence: how far over or under the pass mark, where the points come from and where none do. */
function verdictLine(total: number, passMark: number, sections: GbeSection[]) {
  const gap = total - passMark;
  const head = gap > 0 ? `Passes by ${plural(gap)}.` : gap === 0 ? "Exactly on the pass mark." : `Short by ${plural(-gap)}.`;
  const earning = ranked(sections).filter((s) => (s.points ?? 0) > 0).slice(0, 2).map((s) => s.label.toLowerCase());
  const none = sections.filter((s) => s.points === 0).map((s) => s.label.toLowerCase());
  const tail = [earning.length ? `Most points come from ${listOf(earning)}` : "", none.length ? `none yet from ${listOf(none)}` : ""].filter(Boolean).join("; ");
  return { head, tail: tail ? `${tail.charAt(0).toUpperCase()}${tail.slice(1)}.` : "" };
}

/** The total against the pass mark on the 0–max scale. */
function TotalBar({ total, max, passMark }: { total: number; max: number; passMark: number }) {
  const pct = (n: number) => `${(100 * Math.min(n, max)) / max}%`;
  const ticks = [0, 15, 30, 45, 60].filter((t) => t <= max);
  return (
    <figure className="gbe-chart" aria-label={`${total} of ${max} points, ${passMark} to pass`}>
      <div className="gbe-plot">
        <div className="gbe-track"><span className={`gbe-fill${total >= passMark ? " is-pass" : " is-short"}`} style={{ width: pct(total) }} /></div>
        <span className="gbe-ref" style={{ left: pct(passMark) }}><span>{passMark} · pass</span></span>
      </div>
      <div className="gbe-axis" aria-hidden="true">{ticks.map((t) => <span key={t} style={{ left: pct(t) }}>{t}</span>)}</div>
    </figure>
  );
}

/** One section as a Technical-style row: name, a bar of its points out of its maximum, the points, and its criteria underneath. */
function SectionRow({ section }: { section: GbeSection }) {
  const p = section.points ?? 0;
  const empty = !section.points;
  const lead = section.lines[0];
  return (
    <div className={`gbe-row${empty ? " is-empty" : ""}`}>
      <span className="gbe-row-name"><b>{section.label}</b>{lead && <small>{lead.value}</small>}</span>
      <span className="gbe-row-track" aria-hidden="true">{!empty && section.max ? <i style={{ width: `${(100 * p) / section.max}%` }} /> : null}</span>
      <span className="gbe-row-pts" aria-label={`${section.label}: ${pts(section.points)} of ${pts(section.max)} points`}>{pts(section.points)} / {pts(section.max)}</span>
      {section.lines.length > 0 && (
        <dl className="gbe-row-detail">
          {section.lines.map((line) => (
            <div key={line.label}>
              <dt>{line.label}</dt>
              <dd>{line.value}{line.note && <small> · {line.note}</small>}</dd>
              <dd className="gbe-row-detail-pts">{line.max != null ? `${pts(line.points)} / ${line.max}` : ""}</dd>
            </div>
          ))}
        </dl>
      )}
    </div>
  );
}

/** Where the points come from, and which sections give none. */
function Sources({ sections }: { sections: GbeSection[] }) {
  const earning = ranked(sections).filter((s) => (s.points ?? 0) > 0);
  const none = sections.filter((s) => s.points === 0);
  if (!earning.length && !none.length) return null;
  const line = (s: GbeSection) => <li key={s.key}><b>{s.label} {pts(s.points)}/{pts(s.max)}</b>{s.lines[0] && <span>: {s.lines[0].value}</span>}</li>;
  return (
    <div className="gbe-sources">
      <div className="gbe-source is-earning"><h3>Earning points</h3>{earning.length ? <ul>{earning.map(line)}</ul> : <p>None yet.</p>}</div>
      <div className="gbe-source is-none"><h3>Not earning points</h3>{none.length ? <ul>{none.map(line)}</ul> : <p>Every section scores.</p>}</div>
    </div>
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
          <p>FMDB estimate{b.period ? `, ${b.period.replace("-", " ")} window` : ""}. Pills follow our rules.</p>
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
            <div><span>Margin</span><strong>{b.total == null ? "–" : `${b.total - b.pass_mark > 0 ? "+" : b.total - b.pass_mark < 0 ? "−" : ""}${Math.abs(b.total - b.pass_mark)}`}</strong><small>{b.total == null ? "No total" : b.total >= b.pass_mark ? "points over the pass mark" : "points short of the pass mark"}</small></div>
            <div><span>FMDB accuracy</span><strong className="gbe-word">{b.accuracy ? b.accuracy.split(" ")[0] : "–"}</strong><small>{[b.accuracy?.split(" ").slice(1).join(" "), "FMDB's own rating"].filter(Boolean).join(" · ")}</small></div>
          </div>
          {b.total != null && (() => { const v = verdictLine(b.total, b.pass_mark, b.sections); return <p className="gbe-verdict"><b>{v.head}</b> {v.tail}</p>; })()}
          {b.total != null && <TotalBar total={b.total} max={b.max} passMark={b.pass_mark} />}
          {b.sections.length > 0 && <div className="gbe-rows" role="list" aria-label="Points by section">{ranked(b.sections).map((sec) => <SectionRow key={sec.key} section={sec} />)}</div>}
          <Sources sections={b.sections} />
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
