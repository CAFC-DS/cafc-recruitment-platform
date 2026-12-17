export interface PhysicalMetric {
  key: string;
  label: string;
  unit: string;
  weight: number;
  value: number;
  score: number;
  mean: number;
  target: number;
  target_met: boolean;
}

export interface BenchmarkRow {
  club: string;
  pos: string;
  matches: number;
  score: number;
  targets_met: number;
  date_from: string | null;
  date_to: string | null;
  min_filtered_minutes: number | null;
  metrics: PhysicalMetric[];
}

export interface PhysicalDataResponse {
  scale: { championship_average: number; charlton_target: number };
  benchmark: {
    available: boolean;
    source?: "SkillCorner";
    reason: "not_configured" | "no_verified_match" | "source_unavailable" | null;
    rows: BenchmarkRow[];
  };
}

// The API orders the default tracked sample first. Never fall back to the old Physical Score.
export const physicalBenchmarkRows = (data: PhysicalDataResponse | null | undefined): BenchmarkRow[] => {
  const rows = data?.benchmark?.rows;
  return data?.benchmark?.available && Array.isArray(rows)
    ? rows.filter((row) => row != null && Number.isFinite(row.score))
    : [];
};
