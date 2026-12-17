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
