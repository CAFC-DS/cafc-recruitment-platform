import { appendIntelFilters, intelFilterError } from "./intelListFilters";

it("serializes open-ended date and money ranges including zero", () => {
  const params = new URLSearchParams();
  appendIntelFilters(params, {
    intelOnly: true, intelDateFrom: "2026-03-01", intelDealTypes: ["free", "loan"],
    intelSalaryMax: "6250.50", intelFeeMin: "0",
  });
  expect(Object.fromEntries(params)).toEqual({
    intel_only: "true", intel_date_from: "2026-03-01", intel_deal_types: "free,loan",
    intel_salary_max: "6250.50", intel_fee_min: "0",
  });
});

it("rejects negative or reversed money ranges", () => {
  expect(intelFilterError({ intelFeeMin: "-1" })).toContain("non-negative");
  expect(intelFilterError({ intelSalaryMin: "6000", intelSalaryMax: "5000" })).toContain("minimum");
});

it("serializes multiple reference form ratings and omits an empty selection", () => {
  const params = new URLSearchParams();
  appendIntelFilters(params, { intelReferenceRatings: ["Extremely Positive", "Positive"] });
  expect(params.get("intel_reference_ratings")).toBe("Extremely Positive,Positive");
  const empty = new URLSearchParams();
  appendIntelFilters(empty, { intelReferenceRatings: [] });
  expect(empty.has("intel_reference_ratings")).toBe(false);
});

it("serializes Player Information recommendations separately from reference ratings", () => {
  const params = new URLSearchParams();
  appendIntelFilters(params, { intelPlayerRecommendations: ["discuss urgently", "monitor"], intelReferenceRatings: ["Mixed"] });
  expect(Object.fromEntries(params)).toEqual({
    intel_reference_ratings: "Mixed",
    intel_player_recommendations: "discuss urgently,monitor",
  });
});

it("sends DD/MM/YYYY dates as ISO, including ranges across months and years", () => {
  const params = new URLSearchParams();
  appendIntelFilters(params, { intelDateFrom: "29/02/2024", intelDateTo: "03/01/2027" });
  expect(params.get("intel_date_from")).toBe("2024-02-29");
  expect(params.get("intel_date_to")).toBe("2027-01-03");
  expect(intelFilterError({ intelDateFrom: "31/12/2026", intelDateTo: "03/01/2027" })).toBeUndefined();
  expect(intelFilterError({ intelDateFrom: "01/02/2027", intelDateTo: "31/01/2027" })).toContain("before To");
});

it.each(["29/02/2025", "31/04/2026", "13/13/2026", "11/2", "01/01/0000"])(
  "rejects invalid or incomplete dates: %s", (input) => {
    expect(intelFilterError({ intelDateFrom: input })).toContain("valid From date");
    const params = new URLSearchParams();
    appendIntelFilters(params, { intelDateFrom: input });
    expect(params.has("intel_date_from")).toBe(false);
  }
);
