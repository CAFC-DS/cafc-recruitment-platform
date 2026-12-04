// Scouts sometimes forget to grade attributes: sliders start at 0, so an
// untouched slider is submitted as a 0. These helpers find those attributes
// so the report form can warn before a report is queued or submitted.

export interface ReportForZeroCheck {
  assessmentType?: string | null;
  attributeScores?: { [attribute: string]: number } | null;
  positionAttributes?: string[] | null;
}

export interface ZeroAttributeItem {
  label: string;
  zeros: string[];
}

// Names of the attributes graded 0 (or never graded) on a Player Assessment.
// Flags and Clips have no attribute grades, so they never have any.
export const getZeroAttributes = (report: ReportForZeroCheck): string[] => {
  if (report.assessmentType !== "Player Assessment") return [];
  const scores = report.attributeScores || {};
  const attributes =
    report.positionAttributes && report.positionAttributes.length > 0
      ? report.positionAttributes
      : Object.keys(scores);
  return attributes.filter((attr) => !scores[attr]);
};

// For a set of reports, the ones with attributes graded 0, labelled for display.
export const findReportsWithZeroAttributes = <T extends ReportForZeroCheck>(
  reports: T[],
  getLabel: (report: T) => string,
): ZeroAttributeItem[] =>
  reports
    .map((report) => ({ label: getLabel(report), zeros: getZeroAttributes(report) }))
    .filter((item) => item.zeros.length > 0);

// "Bob Smith · LCB(2)" — how a queued report is named in the warning.
export const describeQueuedReport = (report: {
  player?: { player_name?: string } | null;
  formData?: { playerPosition?: string } | null;
}): string => {
  const name = report.player?.player_name || "Unknown player";
  const position = report.formData?.playerPosition;
  return position ? `${name} · ${position}` : name;
};
