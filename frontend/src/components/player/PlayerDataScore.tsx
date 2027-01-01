import React, { useEffect, useState } from "react";
import { OverlayTrigger, Popover } from "react-bootstrap";
import axiosInstance from "../../axiosInstance";
import { useTheme } from "../../contexts/ThemeContext";
import { cafcStyleFit, getCafcStyleStyle, getDataScoreBandStyle } from "../../utils/colorUtils";
import "./PlayerDataScore.css";

interface DataScoreRow {
  season: string;
  league: string;
  club: string;
  position: string;
  min: number | null;
  ch: number | null;
  chLo: number | null;
  chHi: number | null;
  fc: number | null;
  fcLo: number | null;
  fcHi: number | null;
  band: number | null;
  band_name: string | null;
  fc_band: number | null;
  fc_band_name: string | null;
  rel: number | null;
  relN: number | null;
  rel_band: number | null;
  rel_band_name: string | null;
}

/** Style fit to the Charlton brief (0–100), the player's best role. gi: the same role with SkillCorner game intelligence. */
export interface CafcStyle {
  value: number;
  role: string;
  roles: number; // roles the position has in the Charlton brief; the role is named only when there is a choice
  position: string;
  season: string;
  min: number | null;
  gi_status: string | null;
  gi: { value: number; delta: number } | null;
}

/**
 * The physical score (head of sport science's six SkillCorner metrics) for the data score's headline season, league
 * and position. On the CH index's scale, so the same band colours: 100 = the average Championship player at his
 * position, 10 points = one SD between players. value is null when he has too few full games (status says so).
 */
export interface PhysicalScore {
  value: number | null;
  low: number | null;
  high: number | null;
  band: number | null;
  band_name: string | null;
  status: "sport_science" | "sport_science_provisional" | "sport_science_too_few_full_games" | string;
  full_games: number | null;
  short_games?: number; // games of 60-89 minutes behind a provisional score (data-scoring PR #12)
  provisional?: boolean; // scored from shorter games: fewer than 3 full games
  // With no score this season, his most recent earlier score, shown labelled with its season: never this season's value.
  previous?: { value: number; band: number | null; band_name: string | null; low: number | null; high: number | null;
               season: string; league: string; provisional: boolean;
               parts: { key: string; label: string; value: number | null; low: number | null; high: number | null }[] } | null;
  min_full_games: number | null;
  group: string | null;
  caution: string | null; // e.g. a one-off competition whose scores run high
  season: string;
  league: string;
  position: string;
  parts: { key: string; label: string; value: number | null; low: number | null; high: number | null }[];
}

const games = (n: number | null) => (n == null ? "—" : `${Math.round(n)} full game${Math.round(n) === 1 ? "" : "s"}`);
const allGames = (physical: PhysicalScore) => games(physical.full_games)
  + (physical.short_games ? ` + ${physical.short_games} shorter game${physical.short_games === 1 ? "" : "s"}` : "");

/** "25/26 score (Championship)": the earlier season a shown score comes from, when there is none this season. */
export const physicalPrevious = (physical: PhysicalScore) => physical.previous
  ? `${physical.previous.season} score (${physical.previous.league}${physical.previous.provisional ? ", short games" : ""}): none this season`
  : "";

/** Why there is no physical score, for a tooltip: "2 full games (90+ min); the score needs 3". */
export const physicalMissing = (physical: PhysicalScore) =>
  `No physical score this season: ${games(physical.full_games)} (90+ min)${physical.min_full_games != null ? `; the score needs ${physical.min_full_games}, or ${physical.min_full_games} games of 60+ min totalling 270` : ""}.`
  + (physical.previous ? ` His ${physical.previous.season} score was ${Math.round(physical.previous.value)}.` : "");

/** "Championship · 25/26 · 12 full games": where the physical score comes from. */
export const physicalSource = (physical: PhysicalScore) =>
  `${physical.league} · ${physical.season} · ${allGames(physical)}`;

export const PHYSICAL_PROVISIONAL_NOTE = "Short games: fewer than 3 full games, so games of 60–89 minutes are scaled to a full match. The range is wider.";

export const PHYSICAL_SCALE_NOTE = "100 is the average Championship player at his position; 10 points is one SD.";

/** A season at a position: his own position, or a secondary one (10%+ of his events there, 400+ minutes). */
export interface SeasonPosition {
  season: string;
  league: string;
  club: string;
  position: string;
  kind: "primary" | "secondary";
  min: number | null; // his minutes that season
  share: number | null; // secondary: % of his events at this position
  position_min: number | null; // secondary: minutes at this position
  ch: number | null;
  band: number | null;
  band_name: string | null;
  cafc: { value: number; role: string; roles: number; gi: { value: number; delta: number } | null } | null;
}

/** His career score at one position, as it stood after his last scored season there. */
export type CareerPosition = Pick<DataScoreRow, "position" | "season" | "rel" | "relN" | "rel_band" | "rel_band_name">;

interface DataScoreResponse {
  available: boolean;
  message: string | null;
  run: { run_id: string; built_at: string | null } | null;
  headline: DataScoreRow | null;
  rows: DataScoreRow[];
  cafc?: CafcStyle | null;
  physical?: PhysicalScore | null;
  other_positions?: SeasonPosition[];
  /** The career score the profile leads with: the position he has played most in the career window. */
  main?: CareerPosition;
  career_positions?: CareerPosition[];
  history?: SeasonPosition[];
}

/** Band index for a CH-scale score, as the backend's band(): cut-offs 92/98/103/108/116 on the rounded value. */
export const bandOf = (value: number): number => {
  const r = Math.floor(value + 0.5);
  return r >= 116 ? 5 : r >= 108 ? 4 : r >= 103 ? 3 : r >= 98 ? 2 : r >= 92 ? 1 : 0;
};

const fmt = (v: number | null, decimals = 0) => (v == null ? "—" : decimals > 0 ? v.toFixed(decimals) : String(Math.round(v)));

/** A CH score in its band colour, as the scout app draws it. Averages pass decimals={1}. */
export const DataScoreBox: React.FC<{ value: number | null; band: number | null; size?: "sm" | "md"; decimals?: number }> = ({ value, band, size = "md", decimals = 0 }) => {
  const { theme } = useTheme();
  return (
    <span className={`data-score-box data-score-box-${size}`} style={getDataScoreBandStyle(band, theme.isDark)}>
      {fmt(value, decimals)}
    </span>
  );
};

/** Which way game intelligence moves the score: an arrow, or "=" when it leaves it where it is. */
const GiMove: React.FC<{ cafc: CafcStyle }> = ({ cafc }) => {
  if (!cafc.gi) return null;
  const { value, delta } = cafc.gi;
  const dir = delta > 0 ? "up" : delta < 0 ? "down" : "level";
  const change = delta === 0 ? "same as the IMPECT score" : `${delta > 0 ? "+" : "−"}${Math.abs(delta).toFixed(1)} vs the IMPECT score`;
  const title = `CAFC Style Score with SkillCorner game intelligence: ${value.toFixed(1)} (${change}). A separate score, not an amount to add.`;
  return (
    <span className={`cafc-gi cafc-gi-${dir}`} title={title} aria-label={title}>
      {dir === "up" ? "▲" : dir === "down" ? "▼" : "="} With GI: {Math.round(value)}
    </span>
  );
};

/** The GI arrow on its own, for tight spaces: "▲ 21" with the same colours and explanation as GiMove. */
const GiArrow: React.FC<{ gi: { value: number; delta: number } | null }> = ({ gi }) => {
  if (!gi) return null;
  const dir = gi.delta > 0 ? "up" : gi.delta < 0 ? "down" : "level";
  const change = gi.delta === 0 ? "same as the IMPECT score" : `${gi.delta > 0 ? "+" : "−"}${Math.abs(gi.delta).toFixed(1)} vs the IMPECT score`;
  const title = `With SkillCorner game intelligence: ${gi.value.toFixed(1)} (${change}). A separate score, not an amount to add.`;
  return (
    <span className={`cafc-gi cafc-gi-${dir}`} title={title} aria-label={title}>
      {dir === "up" ? "▲" : dir === "down" ? "▼" : "="} {Math.round(gi.value)}
    </span>
  );
};

const fmt1 = (v: number | null) => (v == null ? "—" : v.toFixed(1));

/** "Winger · 2026 · secondary (26%) · CH 89.7 · Style 59": secondary positions in the headline season. */
export const OtherPositions: React.FC<{ rows: SeasonPosition[] }> = ({ rows }) => {
  const { theme } = useTheme();
  if (!rows.length) return null;
  return (
    <div className="info-row">
      <span className="info-label">Other positions</span>
      <div className="d-flex flex-column gap-2">
        {rows.map((r) => (
          <div key={`${r.season}-${r.position}`} className="score-stack other-position" data-testid="other-position">
            <span className="data-score-band">{r.position}</span>
            <div className="score-main text-nowrap">
            <span className="d-inline-flex align-items-center gap-1 text-nowrap">
              <span className="data-score-context">CH</span>
              <DataScoreBox value={r.ch} band={r.band} size="sm" decimals={1} />
            </span>
            {r.cafc && (
              <span className="d-inline-flex align-items-center gap-1 text-nowrap">
                <span className="data-score-context">Style</span>
                <span className="data-score-box data-score-box-sm" style={getCafcStyleStyle(r.cafc.value, theme.isDark)}
                      title={`${r.cafc.value.toFixed(1)} (${cafcStyleFit(r.cafc.value).toLowerCase()}) as ${r.cafc.role}`}>
                  {Math.round(r.cafc.value)}
                </span>
                <GiArrow gi={r.cafc.gi} />
              </span>
            )}
            </div>
            <div className="score-sub data-score-context">
              {r.season} · secondary ({r.share != null ? `${Math.round(r.share)}%` : "—"}
              {r.position_min != null ? `, ${r.position_min} min` : ""})
            </div>
          </div>
        ))}
      </div>
    </div>
  );
};

/** Every season and position he has a score at, newest first; secondary positions tagged with their share. */
export const SeasonsPositionsTable: React.FC<{ rows: SeasonPosition[] }> = ({ rows }) => {
  const { theme } = useTheme();
  return (
    <table className="data-score-table seasons-positions-table">
      <thead>
        <tr><th>Season</th><th>Position</th><th>Club</th><th className="num">Min</th><th>CH index</th><th>Style</th></tr>
      </thead>
      <tbody>
        {rows.map((r, i) => (
          <tr key={i} className={r.kind === "secondary" ? "is-secondary" : undefined}>
            <td>{r.season}</td>
            <td>
              {r.position}
              {r.kind === "secondary" && (
                <span className="secondary-tag" title={`Secondary position: ${r.share ?? "—"}% of his events, ${r.position_min ?? "—"} min there`}>
                  {" "}secondary {r.share != null ? `${Math.round(r.share)}%` : ""}
                </span>
              )}
            </td>
            <td title={r.league}>{r.club}</td>
            <td className="num">{r.kind === "secondary" ? r.position_min ?? "—" : r.min ?? "—"}</td>
            <td title={r.band_name ?? undefined}><DataScoreBox value={r.ch} band={r.band} size="sm" decimals={1} /></td>
            <td>
              {r.cafc ? (
                <span className="d-inline-flex align-items-center gap-1">
                  <span className="data-score-box data-score-box-sm" style={getCafcStyleStyle(r.cafc.value, theme.isDark)}
                        title={`${r.cafc.value.toFixed(1)} (${cafcStyleFit(r.cafc.value).toLowerCase()})${r.cafc.roles > 1 ? ` as ${r.cafc.role}` : ""}`}>
                    {Math.round(r.cafc.value)}
                  </span>
                  <GiArrow gi={r.cafc.gi} />
                </span>
              ) : <span className="data-score-context">—</span>}
            </td>
          </tr>
        ))}
      </tbody>
    </table>
  );
};

/** CAFC Style on the profile header: style fit to the Charlton brief (0–100), not quality, so its own colours. */
export const PlayerCafcStyle: React.FC<{ cafc: CafcStyle; history?: SeasonPosition[] }> = ({ cafc, history = [] }) => {
  const { theme } = useTheme();
  const popover = (
    <Popover id="cafc-style-popover" className="data-score-popover cafc-history-popover">
      <Popover.Body>
        <div className="data-score-popover-note">
          Every season and position with a score, newest first. Secondary: a position he played 10%+ of his events at
          (400+ min there), scored but kept out of the headline. Style is the best role there, 0–100; the arrow is the
          score with SkillCorner game intelligence.
        </div>
        <SeasonsPositionsTable rows={history} />
      </Popover.Body>
    </Popover>
  );
  return (
  <div className="info-row">
    <span className="info-label">CAFC Style Score</span>
    <div className="score-stack">
     <div className="score-main profile-score-line">
      <span className="data-score-box data-score-box-md" style={getCafcStyleStyle(cafc.value, theme.isDark)}
            title={`${cafc.value.toFixed(1)} (${cafcStyleFit(cafc.value).toLowerCase()}): style fit to the Charlton brief, 0–100, from IMPECT data; 60 or more fits the brief. Not a quality score.`}>
        {Math.round(cafc.value)}
      </span>
      <div className="profile-score-details" role="group" aria-label="Style score details" tabIndex={0}>
        <span className="data-score-band">
          {cafc.position}{cafc.roles > 1 ? ` · ${cafc.role}` : ""}
        </span>
        <span className="data-score-context">
          {cafc.roles > 1 ? `Best of ${cafc.roles} roles · ` : ""}{cafc.season}{cafc.min != null ? ` · ${cafc.min.toLocaleString("en-GB")} min` : ""}
        </span>
        <GiMove cafc={cafc} />
      </div>
      {history.length > 0 && (
        <OverlayTrigger placement="bottom" trigger={["hover", "focus"]} overlay={popover}>
          <span className="info-icon" tabIndex={0} aria-label="Seasons and positions">ⓘ</span>
        </OverlayTrigger>
      )}
     </div>
    </div>
  </div>
  );
};

/** The physical score on the profile header, under the data score and CAFC Style: score, likely range, three parts. */
export const PlayerPhysical: React.FC<{ physical: PhysicalScore }> = ({ physical }) => {
  const fmt0 = (v: number | null) => (v == null ? "—" : String(Math.round(v)));
  return (
    <div className="info-row">
      <span className="info-label">Physical Score</span>
      <div className="score-stack">
        {physical.value == null && physical.previous ? (
          <div className="score-main profile-score-line">
            <span title={`${physical.previous.value.toFixed(1)} · ${physical.previous.band_name ?? ""}. ${PHYSICAL_SCALE_NOTE}`}>
              <DataScoreBox value={physical.previous.value} band={physical.previous.band} />
            </span>
            <div className="profile-score-details" role="group" aria-label="Earlier physical score" tabIndex={0}>
              <span className="data-score-band">{physical.previous.season} score</span>
              <span className="data-score-context">{physical.previous.league}{physical.previous.provisional ? " · short games" : ""}</span>
              <span className="data-score-context">None this season ({allGames(physical)})</span>
            </div>
          </div>
        ) : physical.value == null ? (
          <span className="data-score-context" title={physicalSource(physical)}>{physicalMissing(physical)}</span>
        ) : (
          <div className="score-main profile-score-line">
            <span title={`${physical.value.toFixed(1)} · ${physical.band_name ?? ""}. ${PHYSICAL_SCALE_NOTE}`}>
              <DataScoreBox value={physical.value} band={physical.band} />
            </span>
            <div className="profile-score-details" role="group" aria-label="Physical score details" tabIndex={0}>
              <span className="data-score-band">{physical.band_name}</span>
              <span className="data-score-context">{physicalSource(physical)}</span>
            </div>
            <OverlayTrigger placement="bottom" trigger={["hover", "focus"]} overlay={
              <Popover id="physical-parts-popover" className="data-score-popover physical-parts-popover">
                <Popover.Body>
                  <div className="physical-pop-head">
                    <b>{fmt0(physical.value)}</b>
                    <span>{physical.band_name} · likely {fmt0(physical.low)}–{fmt0(physical.high)}</span>
                  </div>
                  {physical.provisional && <div className="data-score-popover-note">{PHYSICAL_PROVISIONAL_NOTE}</div>}
                  <div className="physical-parts" aria-label="Physical score parts">
                    {physical.parts.map((part) => (
                      <div key={part.key} className="physical-part">
                        <span>{part.label}</span>
                        <small>likely {fmt0(part.low)}–{fmt0(part.high)}</small>
                        <DataScoreBox value={part.value} band={part.value == null ? null : bandOf(part.value)} size="sm" />
                      </div>
                    ))}
                  </div>
                  <div className="data-score-popover-note">{PHYSICAL_SCALE_NOTE}</div>
                </Popover.Body>
              </Popover>
            }>
              <span className="info-icon" tabIndex={0} aria-label="Physical score breakdown">ⓘ</span>
            </OverlayTrigger>
          </div>
        )}
        {physical.caution && <span className="physical-caution" role="note">⚠ {physical.caution}</span>}
      </div>
    </div>
  );
};

/** The data-scoring app's CH index for the profile header (weekly, from its Railway bucket). */
const SHORT_POSITION: Record<string, string> = {
  "Full-back / wing-back": "Full-back", "Attacking midfielder": "Attacking mid", "Central midfielder": "Central mid",
  "Defensive midfielder": "Defensive mid",
};
/** Career scores at the other positions he has been scored at, in one line like "With GI": higher or lower than the
 * headline score. */
const CareerPositions: React.FC<{ rows: CareerPosition[]; headline: number }> = ({ rows, headline }) => {
  const scored = rows.filter((r) => r.rel != null);
  if (!scored.length) return null;
  return (
    <span className="career-positions" data-testid="career-positions">
      {scored.map((r) => {
        const gap = Math.round(r.rel!) - Math.round(headline);
        const dir = gap > 0 ? "up" : gap < 0 ? "down" : "level";
        const title = `Career score as ${r.position}: ${r.rel!.toFixed(1)}, ${r.rel_band_name}, after the last scored season there (${r.season}). Seasons at related positions are included at a lower weight.`;
        return (
          <span key={r.position} className={`cafc-gi cafc-gi-${dir}`} title={title} aria-label={title}>
            {dir === "up" ? "▲" : dir === "down" ? "▼" : "="} {SHORT_POSITION[r.position] ?? r.position}: {Math.round(r.rel!)}
          </span>
        );
      })}
    </span>
  );
};

const PlayerDataScore: React.FC<{ playerId: string }> = ({ playerId }) => {
  const [attempt, setAttempt] = useState(0);
  const [result, setResult] = useState<{
    playerId: string;
    attempt: number;
    data: DataScoreResponse | null;
    failed: boolean;
  } | null>(null);

  useEffect(() => {
    const controller = new AbortController();
    const delays = [700, 1800];
    let timer: ReturnType<typeof setTimeout> | undefined;
    const finish = (data: DataScoreResponse | null, failed = false) => {
      if (!controller.signal.aborted) setResult({ playerId, attempt, data, failed });
    };

    const load = async (retry: number) => {
      const scheduleRetry = () => {
        if (retry >= delays.length || controller.signal.aborted) return false;
        timer = setTimeout(() => { void load(retry + 1); }, delays[retry]);
        return true;
      };
      try {
        const { data } = await axiosInstance.get<DataScoreResponse>(
          `/players/${playerId}/data-scores`, { signal: controller.signal },
        );
        if (controller.signal.aborted) return;
        // The score service can report a temporarily unavailable bundle with HTTP 200.
        if (!data.available && data.message === "Data scores are unavailable right now.") {
          if (!scheduleRetry()) finish(null, true);
          return;
        }
        finish(data);
      } catch (error) {
        if (controller.signal.aborted) return;
        const status = (error as { response?: { status?: number } })?.response?.status;
        if (status == null || status === 408 || status >= 500) {
          if (scheduleRetry()) return;
        }
        // Not found/unauthorized profiles should not present an unusable retry button.
        finish(null, status !== 401 && status !== 403 && status !== 404 && status !== 422);
      }
    };
    void load(0);
    return () => {
      controller.abort();
      if (timer !== undefined) clearTimeout(timer);
    };
  }, [playerId, attempt]);

  const current = result?.playerId === playerId && result.attempt === attempt ? result : null;
  if (!current || current.failed) return (
    <div className="info-row">
      <span className="info-label">Profile scores</span>
      {!current ? <span className="data-score-context" role="status">Loading scores…</span> : (
        <div className="score-stack">
          <span className="data-score-context" role="status">Scores could not load.</span>
          <button type="button" className="btn btn-link btn-sm p-0 align-self-start" onClick={() => setAttempt(a => a + 1)}>
            Retry scores
          </button>
        </div>
      )}
    </div>
  );
  const data = current.data;
  const head = data?.available ? data.headline : null;
  if (!head) return null;
  const lead = data?.main ?? head;
  const hasCareer = lead.rel != null; // no career score yet: headline that season's CH index instead

  const popover = (
    <Popover id="data-score-popover" className="data-score-popover">
      <Popover.Body>
        <div className="data-score-popover-note">
          Career weights each season by how reliable it is, age-adjusted. CH index is that season alone; 100 is the
          Championship benchmark. Forecast is next season in an average Championship team.
        </div>
        <table className="data-score-table">
          <thead>
            <tr><th>Season</th><th>Position</th><th>Club</th><th className="num">Min</th><th>CH index</th><th>Forecast</th></tr>
          </thead>
          <tbody>
            {data!.rows.map((r, i) => (
              <tr key={i}>
                <td>{r.season}</td>
                <td>{r.position}</td>
                <td title={r.league}>{r.club}</td>
                <td className="num">{r.min ?? "—"}</td>
                <td title={r.band_name ? `${r.band_name}; 80% range ${fmt(r.chLo)}–${fmt(r.chHi)}` : undefined}>
                  <DataScoreBox value={r.ch} band={r.band} size="sm" />
                </td>
                <td title={r.fc_band_name ? `${r.fc_band_name}; likely ${fmt(r.fcLo)}–${fmt(r.fcHi)}` : undefined}>
                  <DataScoreBox value={r.fc} band={r.fc_band} size="sm" />
                </td>
              </tr>
            ))}
          </tbody>
        </table>
        {data!.run?.built_at && <div className="data-score-popover-meta">Weekly refresh {data!.run.built_at.slice(0, 10)}</div>}
      </Popover.Body>
    </Popover>
  );

  return (
    <>
    <div className="info-row">
      {/* No career score yet: the season's CH index stands in, so the label does not say Career. */}
      <span className="info-label">{hasCareer ? "Career Data Score" : "Data Score"}</span>
      <div className="score-stack">
        <div className="score-main profile-score-line">
          <DataScoreBox value={hasCareer ? lead.rel : head.ch} band={hasCareer ? lead.rel_band : head.band} />
          <div className="profile-score-details" role="group" aria-label="Data score details" tabIndex={0}>
            <span className="data-score-band">{hasCareer ? lead.rel_band_name : head.band_name ?? "No current score"}</span>
            <span className="data-score-context">
              {hasCareer
                ? <span title={data?.main ? "The position he has played most in his career-score seasons" : undefined}>
                    {lead.position}{lead.relN != null ? ` · ${lead.relN} season${lead.relN === 1 ? "" : "s"}` : ""}{lead.season !== head.season ? ` · up to ${lead.season}` : ""}
                  </span>
                : <>CH index · {head.position} · {head.season}{head.min != null ? ` · ${head.min} min` : ""}</>}
            </span>
            {hasCareer && <CareerPositions rows={data!.career_positions ?? []} headline={lead.rel!} />}
          </div>
          <OverlayTrigger placement="bottom" trigger={["hover", "focus"]} overlay={popover}>
            <span className="info-icon" tabIndex={0} aria-label="Data score detail">ⓘ</span>
          </OverlayTrigger>
        </div>
      </div>
    </div>
    {data!.cafc && <PlayerCafcStyle cafc={data!.cafc} history={data!.history ?? []} />}
    {data!.physical && <PlayerPhysical physical={data!.physical} />}
    <OtherPositions rows={data!.other_positions ?? []} />
    </>
  );
};

export default PlayerDataScore;
