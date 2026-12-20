/** GBE / ESC eligibility from FMDB, as the backend's services/fmdb_eligibility.py serves it. */
export type GbeKey = "exempt" | "pass" | "borderline" | "unlikely";
export type EscKey = "pass" | "possible" | "unlikely";

export interface GbePill {
  key: GbeKey;
  label: string;
  /** The rule behind the pill, for the hover. */
  rule?: string;
  points: number | null;
  band: number | null;
  lines: string[];
  fmdb_status: string;
  fmdb_label: string;
  period: string | null;
  /** FMDB's own GBE status would give a different pill: show the warning mark. */
  disagrees: boolean;
}

export interface EscPill {
  key: EscKey;
  label: string;
  rule?: string;
  lines: string[];
  fmdb_status: string;
}

export interface Eligibility {
  fmdb_id: string;
  gbe: GbePill | null;
  esc: EscPill | null;
  breakdown?: GbeBreakdown;
}

export interface GbeLine {
  label: string;
  value: string;
  points: number | null;
  max: number | null;
  note: string | null;
}

export interface GbeSection {
  key: "international" | "domestic" | "continental" | "current_club" | "last_club";
  label: string;
  points: number | null;
  max: number | null;
  lines: GbeLine[];
}

export interface GbeBreakdown {
  name: string | null;
  club: string | null;
  total: number | null;
  max: number;
  pass_mark: number;
  period: string | null;
  accuracy: string | null;
  reason: string | null;
  sections: GbeSection[];
  sections_match_total: boolean;
}

export interface EligibilityResponse {
  available: boolean;
  /** False when the platform has no FMDB data configured (the GBE tab stays hidden). */
  connected?: boolean;
  message: string | null;
  fmdb: Eligibility | null;
}
