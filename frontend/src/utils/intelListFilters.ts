export interface IntelListFilters {
  intelOnly?: boolean;
  intelDateFrom?: string;
  intelDateTo?: string;
  intelDealTypes?: string[];
  intelReferenceRatings?: string[];
  intelPlayerRecommendations?: string[];
  intelSalaryMin?: string;
  intelSalaryMax?: string;
  intelFeeMin?: string;
  intelFeeMax?: string;
}

export const EMPTY_INTEL_FILTERS = {
  intelOnly: false,
  intelDateFrom: "",
  intelDateTo: "",
  intelDealTypes: [] as string[],
  intelReferenceRatings: [] as string[],
  intelPlayerRecommendations: [] as string[],
  intelSalaryMin: "",
  intelSalaryMax: "",
  intelFeeMin: "",
  intelFeeMax: "",
} satisfies IntelListFilters;

export const INTEL_DEAL_TYPES = [
  { value: "free", label: "Free transfer" },
  { value: "permanent", label: "Permanent transfer" },
  { value: "loan", label: "Loan" },
  { value: "loan_with_option", label: "Loan with option" },
  { value: "na", label: "N/A" },
] as const;

export function intelFilterCount(filters: IntelListFilters): number {
  return [
    filters.intelOnly,
    filters.intelDateFrom || filters.intelDateTo,
    filters.intelDealTypes?.length,
    filters.intelReferenceRatings?.length,
    filters.intelPlayerRecommendations?.length,
    filters.intelSalaryMin || filters.intelSalaryMax,
    filters.intelFeeMin || filters.intelFeeMax,
  ].filter(Boolean).length;
}

export function intelFilterError(filters: IntelListFilters): string | undefined {
  const { intelDateFrom, intelDateTo } = filters;
  if (intelDateFrom && intelDateTo && intelDateFrom > intelDateTo) {
    return "Intel date: From must be on or before To.";
  }
  for (const [min, max, label] of [
    [filters.intelSalaryMin, filters.intelSalaryMax, "Salary"],
    [filters.intelFeeMin, filters.intelFeeMax, "Transfer fee"],
  ] as const) {
    if ([min, max].some(value => value && (!/^\d+(\.\d{1,2})?$/.test(value) || !Number.isFinite(Number(value))))) {
      return `${label}: enter a non-negative amount (up to two decimal places).`;
    }
    if (min && max && Number(min) > Number(max)) {
      return `${label}: minimum must not exceed maximum.`;
    }
  }
}

export function pickIntelFilters(filters: IntelListFilters): IntelListFilters {
  if (intelFilterError(filters)) return {};
  const { intelOnly, intelDateFrom, intelDateTo, intelDealTypes, intelReferenceRatings, intelPlayerRecommendations,
    intelSalaryMin, intelSalaryMax, intelFeeMin, intelFeeMax } = filters;
  return { intelOnly, intelDateFrom, intelDateTo, intelDealTypes, intelReferenceRatings, intelPlayerRecommendations,
    intelSalaryMin, intelSalaryMax, intelFeeMin, intelFeeMax };
}

export function appendIntelFilters(params: URLSearchParams, filters: IntelListFilters): void {
  const valid = pickIntelFilters(filters);
  if (valid.intelOnly) params.append("intel_only", "true");
  for (const [name, value] of [
    ["intel_date_from", valid.intelDateFrom],
    ["intel_date_to", valid.intelDateTo],
    ["intel_deal_types", valid.intelDealTypes?.join(",")],
    ["intel_reference_ratings", valid.intelReferenceRatings?.join(",")],
    ["intel_player_recommendations", valid.intelPlayerRecommendations?.join(",")],
    ["intel_salary_min", valid.intelSalaryMin],
    ["intel_salary_max", valid.intelSalaryMax],
    ["intel_fee_min", valid.intelFeeMin],
    ["intel_fee_max", valid.intelFeeMax],
  ] as const) {
    if (value) params.append(name, value);
  }
}
