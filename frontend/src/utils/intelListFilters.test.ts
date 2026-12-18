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
