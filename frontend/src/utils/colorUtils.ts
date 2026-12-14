// Unified color utility functions for consistent scoring colors across the platform
import type { CSSProperties } from "react";

/**
 * Get standardized performance score color (1-10 scale)
 * 0: Grey (for No Action)
 * 1-3: Red variants (darkest red for 1)
 * 4-5: Amber/Orange
 * 6-8: Green variants
 * 9: Silver
 * 10: Gold
 */
export const getPerformanceScoreColor = (score: number): string => {
  if (score === 0) return "#6b7280"; // Grey for score 0 (No Action)
  if (score < 0) return "#ef4444"; // Red for invalid scores

  if (score <= 1) return "#991b1b"; // Darkest red
  if (score <= 2) return "#dc2626"; // Dark red
  if (score <= 3) return "#ef4444"; // Red
  if (score <= 4) return "#f97316"; // Orange-ish
  if (score <= 5) return "#f59e0b"; // Amber
  if (score <= 6) return "#84cc16"; // Light green
  if (score <= 7) return "#1ebc58ff"; // Green
  if (score <= 8) return "#16a34a"; // Darker green
  if (score < 10) return "#c4c4c4"; // Silver (9.0 up to but not including 10)
  return "#EFBF04"; // Gold (10)
};

/**
 * Get standardized attribute score color (0-100 scale)
 * 1-30: Red variants
 * 40-50: Amber/Orange
 * 60-80: Green variants
 * 80-100: Dark green
 */
export const getAttributeScoreColor = (score: number): string => {
  if (score === 0) return "#6b7280"; // Grey for 0 (no data / no action)
  if (score < 0) return "#ef4444"; // Red for invalid scores

  if (score <= 10) return "#991b1b"; // Darkest red
  if (score <= 20) return "#dc2626"; // Red
  if (score <= 30) return "#ef4444"; // Light red
  if (score <= 40) return "#f97316"; // Amber
  if (score <= 50) return "#f59e0b"; // Light amber
  if (score <= 60) return "#84cc16"; // Light green
  if (score <= 70) return "#1ebc58ff"; // Green
  if (score <= 80) return "#16a34a"; // Darker green
  if (score <= 90) return "#15803d"; // Dark green
  return "#166534"; // Darkest green for 90-100
};

export const getAverageAttributeScoreColor = (score: number): string => {
  if (score <= 0) return "#ef4444"; // Red for invalid scores

  if (score <= 1) return "#991b1b"; // Darkest red
  if (score <= 2) return "#dc2626"; // Red
  if (score <= 3) return "#ef4444"; // Light red
  if (score <= 4) return "#f97316"; // Amber
  if (score <= 5) return "#f59e0b"; // Light amber
  if (score <= 6) return "#84cc16"; // Light green
  if (score <= 7) return "#1ebc58ff"; // Green
  if (score <= 8) return "#16a34a"; // Darker green
  if (score <= 9) return "#15803d"; // Dark green
  return "#166534"; // Darkest green for 90-100
};

/**
 * Get Bootstrap badge variant for performance scores
 * For backwards compatibility with existing badge components
 */
export const getPerformanceScoreVariant = (score: number): string => {
  if (score <= 3) return "danger";
  if (score <= 5) return "warning";
  if (score <= 8) return "success";
  if (score === 9) return "silver";
  if (score === 10) return "gold";
  return "success";
};

/**
 * Get Bootstrap badge variant for attribute scores
 * For backwards compatibility with existing badge components
 */
export const getAttributeScoreVariant = (score: number): string => {
  if (score <= 30) return "danger";
  if (score <= 50) return "warning";
  if (score <= 80) return "success";
  if (score >= 90) return "silver";
  if (score === 100) return "gold";
  return "success";
};

/**
 * Flag colors as specified:
 * - Positive: Green (similar to score 7 equivalent)
 * - Neutral: Grey (#6b7280)
 * - Negative: Amber (similar to score 2 equivalent)
 */
export const getFlagColor = (flagType: string): string => {
  switch (flagType?.toLowerCase()) {
    case "positive":
      return "#22c55e"; // Green (score 7 equivalent)
    case "neutral":
      return "#6b7280"; // Grey
    case "negative":
      return "#ef4444"; // Red (score 2 equivalent)
    default:
      return "#6b7280"; // Default to neutral grey
  }
};

/**
 * Recommendation colors for intel reports.
 * Matches the visual intent used in the intel modal states.
 */
export const getRecommendationColor = (recommendation: string): string => {
  switch (recommendation?.toLowerCase()) {
    case "discuss urgently":
      return "#dc3545";
    case "monitor":
      return "#f59e0b";
    case "beyond us":
    case "unavailable":
      return "#6c757d";
    case "no action":
      return "#f8f9fa";
    default:
      return "#6c757d";
  }
};

/**
 * Get text color (white/black) based on background color
 * For optimal contrast and readability
 */
export const getContrastTextColor = (backgroundColor: string): string => {
  // Convert hex to RGB and calculate brightness
  const hex = backgroundColor.replace("#", "");
  const r = parseInt(hex.substring(0, 2), 16);
  const g = parseInt(hex.substring(2, 4), 16);
  const b = parseInt(hex.substring(4, 6), 16);

  // Calculate brightness using relative luminance formula
  const brightness = (r * 299 + g * 587 + b * 114) / 1000;

  return brightness > 128 ? "#000000" : "#ffffff";
};

/**
 * Get color for archived report grades
 * Maps old report grades to performance score color equivalents:
 * - Outstanding/Above Level → 10 (Gold)
 * - Target → 8 (Darker green)
 * - Monitor → 6 (Light green)
 * - Scout → 4 (Orange)
 * - No Action → 1 (Darkest red)
 */
export const getGradeColor = (grade: string): string => {
  const gradeMap: { [key: string]: number } = {
    "Outstanding/Above Level": 10,
    "outstanding/above level": 10,
    "Outstanding": 10,
    "outstanding": 10,
    "Above Level": 10,
    "above level": 10,
    "Target": 8,
    "target": 8,
    "Monitor": 6,
    "monitor": 6,
    "Scout": 4,
    "scout": 4,
    "No Action": 1,
    "no action": 1,
  };

  const scoreEquivalent = gradeMap[grade] || 1;
  return getPerformanceScoreColor(scoreEquivalent);
};

/**
 * Data score (CH index) band colours, copied from the data-scoring scout app
 * (dashboard/scout/scout.css --b2..--b5) so a score looks the same in both.
 * Band 5 Elite … 2 Average are filled screens of one green; 1 Squad level is
 * an outlined box; 0 Below Championship level is plain text. The backend
 * assigns the band.
 */
const DATA_SCORE_BANDS: Record<"light" | "dark", Record<number, { bg: string; ink: string }>> = {
  light: {
    5: { bg: "#0B4A3B", ink: "#FFFFFF" },
    4: { bg: "#2A7360", ink: "#FFFFFF" },
    3: { bg: "#549A82", ink: "#151A1E" },
    2: { bg: "#84BAA6", ink: "#151A1E" },
  },
  dark: {
    5: { bg: "#A8E6D0", ink: "#0E1214" },
    4: { bg: "#6DBBA1", ink: "#0E1214" },
    3: { bg: "#47917A", ink: "#0E1214" },
    2: { bg: "#2A5A4B", ink: "#E6EBE8" },
  },
};

export const getDataScoreBandStyle = (band: number | null | undefined, isDark: boolean): CSSProperties => {
  const filled = band == null ? undefined : DATA_SCORE_BANDS[isDark ? "dark" : "light"][band];
  if (filled) return { backgroundColor: filled.bg, color: filled.ink, fontWeight: 700 };
  const ink3 = isDark ? "#97A1A6" : "#646C72";
  if (band === 1) return { boxShadow: `inset 0 0 0 1.5px ${ink3}`, fontWeight: 700 };
  return { color: band == null ? ink3 : undefined, fontWeight: 500 };
};

/**
 * CAFC Style colours: its own blue, so it is never read on the data score's
 * Championship scale. Style fit runs 0–100 and 60 is where the scout app counts
 * an attribute as meeting the brief: 80+ strong fit, 60–79 fits the brief,
 * 40–59 partial (filled screens of one blue), under 40 an outlined box.
 */
const CAFC_STYLE_STEPS: Record<"light" | "dark", { min: number; bg: string; ink: string }[]> = {
  light: [
    { min: 80, bg: "#1D3F73", ink: "#FFFFFF" },
    { min: 60, bg: "#3D68A8", ink: "#FFFFFF" },
    { min: 40, bg: "#A9C1E3", ink: "#151A1E" },
  ],
  dark: [
    { min: 80, bg: "#B5CCF0", ink: "#0E1214" },
    { min: 60, bg: "#7097D1", ink: "#0E1214" },
    { min: 40, bg: "#2E4A72", ink: "#E6EBE8" },
  ],
};

export const cafcStyleFit = (value: number): string =>
  value >= 80 ? "Strong fit" : value >= 60 ? "Fits the brief" : value >= 40 ? "Partial fit" : "Weak fit";

export const getCafcStyleStyle = (value: number | null | undefined, isDark: boolean): CSSProperties => {
  const ink3 = isDark ? "#97A1A6" : "#646C72";
  if (value == null) return { color: ink3, fontWeight: 500 };
  const rounded = Math.round(value); // the box shows the rounded score, so colour by it
  const step = CAFC_STYLE_STEPS[isDark ? "dark" : "light"].find(s => rounded >= s.min);
  if (step) return { backgroundColor: step.bg, color: step.ink, fontWeight: 700 };
  return { boxShadow: `inset 0 0 0 1.5px ${ink3}`, fontWeight: 700 };
};
