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

interface DataScoreResponse {
  available: boolean;
  message: string | null;
  run: { run_id: string; built_at: string | null } | null;
  headline: DataScoreRow | null;
  rows: DataScoreRow[];
  cafc?: CafcStyle | null;
}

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
  const title = `CAFC Style with SkillCorner game intelligence: ${value.toFixed(1)} (${change}). A separate score, not an amount to add.`;
  return (
    <span className={`cafc-gi cafc-gi-${dir}`} title={title} aria-label={title}>
      {dir === "up" ? "▲" : dir === "down" ? "▼" : "="} With GI: {Math.round(value)}
    </span>
  );
};

/** CAFC Style on the profile header: style fit to the Charlton brief (0–100), not quality, so its own colours. */
export const PlayerCafcStyle: React.FC<{ cafc: CafcStyle }> = ({ cafc }) => {
  const { theme } = useTheme();
  return (
  <div className="info-row">
    <span className="info-label">CAFC Style</span>
    <div className="d-flex align-items-center gap-2 flex-wrap">
      <span className="data-score-box data-score-box-md" style={getCafcStyleStyle(cafc.value, theme.isDark)}
            title={`${cafc.value.toFixed(1)} (${cafcStyleFit(cafc.value).toLowerCase()}): style fit to the Charlton brief, 0–100, from IMPECT data; 60 or more fits the brief. Not a quality score.`}>
        {Math.round(cafc.value)}
      </span>
      <span className="data-score-band">
        {cafc.position}{cafc.roles > 1 ? ` · ${cafc.role}` : ""}
      </span>
      <GiMove cafc={cafc} />
      <span className="data-score-context">
        {cafc.roles > 1 ? `Best of ${cafc.roles} roles · ` : ""}{cafc.season}{cafc.min != null ? ` · ${cafc.min} min at ${cafc.position.toLowerCase()}` : ""}
      </span>
    </div>
  </div>
  );
};

/** The data-scoring app's CH index for the profile header (weekly, from its Railway bucket). */
const PlayerDataScore: React.FC<{ playerId: string }> = ({ playerId }) => {
  const [data, setData] = useState<DataScoreResponse | null>(null);

  useEffect(() => {
    let cancelled = false;
    setData(null);
    axiosInstance.get<DataScoreResponse>(`/players/${playerId}/data-scores`)
      .then(({ data: response }) => { if (!cancelled) setData(response); })
      .catch(() => { if (!cancelled) setData(null); });
    return () => { cancelled = true; };
  }, [playerId]);

  const head = data?.available ? data.headline : null;
  if (!head) return null;
  const hasCareer = head.rel != null; // no career score yet: headline that season's CH index instead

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
      <span className="info-label">Data Score</span>
      <div className="d-flex align-items-center gap-2 flex-wrap">
        {hasCareer ? (
          <>
            <DataScoreBox value={head.rel} band={head.rel_band} />
            <span className="data-score-band">{head.rel_band_name}</span>
            <span className="data-score-context">
              Career · {head.position}{head.relN != null ? ` · ${head.relN} season${head.relN === 1 ? "" : "s"}` : ""}
            </span>
          </>
        ) : (
          <>
            <DataScoreBox value={head.ch} band={head.band} />
            <span className="data-score-band">{head.band_name ?? "No current score"}</span>
            <span className="data-score-context">
              CH index · {head.position} · {head.season}{head.min != null ? ` · ${head.min} min` : ""}
            </span>
          </>
        )}
        <OverlayTrigger placement="right" trigger={["hover", "focus"]} overlay={popover}>
          <span className="info-icon" tabIndex={0} aria-label="Data score detail">ⓘ</span>
        </OverlayTrigger>
      </div>
    </div>
    {data!.cafc && <PlayerCafcStyle cafc={data!.cafc} />}
    </>
  );
};

export default PlayerDataScore;
