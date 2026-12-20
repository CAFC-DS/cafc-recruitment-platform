import type { Eligibility, EscKey, GbeKey } from "./types";

/** Pill names and the rule behind each, as the user set them (20 Dec). The pill shows the name; hovers and
 * legends add the rule. The backend sends the same, but the page names pills by key so older data reads right. */
export const GBE_PILLS: Record<GbeKey, { label: string; rule: string }> = {
  pass: { label: "GBE Pass", rule: "FMDB 15+" },
  borderline: { label: "GBE Borderline", rule: "FMDB 12+, or under 12 but in a Band 1-3 league" },
  unlikely: { label: "GBE Unlikely", rule: "FMDB 0-11" },
  exempt: { label: "No GBE Needed", rule: "Has UK passport or has settled status" },
};

export const ESC_PILLS: Record<EscKey, { label: string; rule: string }> = {
  pass: { label: "ESC Pass", rule: "Already passes 1 or more of the ESC criteria" },
  possible: { label: "ESC Borderline", rule: "Ticks part of the criteria but not fully, or in a Band 1-5 league and under 23" },
  unlikely: { label: "ESC Unlikely", rule: "Meets none of the ESC criteria" },
};

/** Filter values: a pill key, or one of these for players without that pill. */
export const NO_DATA = "none";
export const NO_ESC_PILL = "not_applicable";

export const GBE_FILTER_OPTIONS: { value: string; label: string }[] = [
  ...(["pass", "borderline", "unlikely", "exempt"] as GbeKey[]).map((key) => ({ value: key, label: GBE_PILLS[key].label })),
  { value: NO_DATA, label: "No data" },
];

export const ESC_FILTER_OPTIONS: { value: string; label: string }[] = [
  ...(["pass", "possible", "unlikely"] as EscKey[]).map((key) => ({ value: key, label: ESC_PILLS[key].label })),
  { value: NO_ESC_PILL, label: "Not applicable (no GBE needed, or born before 2003)" },
  { value: NO_DATA, label: "No data" },
];

export const filterLabels = (options: { value: string; label: string }[], values: string[]) =>
  options.filter((option) => values.includes(option.value)).map((option) => option.label.replace(/ \(.*\)$/, ""));

/** Whether a list row's eligibility passes the GBE and ESC status filters (an empty filter passes everything). */
export const matchesEligibility = (eligibility: Eligibility | null | undefined, gbe: string[] = [], esc: string[] = []) => {
  const linked = !!eligibility && !!(eligibility.gbe || eligibility.esc);
  if (gbe.length && !gbe.includes(linked ? eligibility!.gbe?.key ?? NO_DATA : NO_DATA)) return false;
  if (esc.length && !esc.includes(!linked ? NO_DATA : eligibility!.esc?.key ?? NO_ESC_PILL)) return false;
  return true;
};
