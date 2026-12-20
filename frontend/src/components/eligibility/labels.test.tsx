import React from "react";
import { render, screen } from "@testing-library/react";
import EligibilityPills from "./EligibilityPills";
import { matchesEligibility } from "./labels";
import type { Eligibility, EscPill, GbePill } from "./types";

const gbe = (key: GbePill["key"]): GbePill => ({
  key, label: "old", points: 4, band: 6, lines: [], fmdb_status: "FAIL", fmdb_label: "Fail", period: null, disagrees: false,
});
const esc = (key: EscPill["key"]): EscPill => ({ key, label: "ESC Route Possible", lines: [], fmdb_status: "NOT_ELIGIBLE" });
const elig = (g: GbePill | null, e: EscPill | null): Eligibility => ({ fmdb_id: "1", gbe: g, esc: e });

test("pills are named by key, whatever label the data carries", () => {
  render(<EligibilityPills gbe={gbe("unlikely")} esc={esc("possible")} />);
  expect(screen.getByTestId("elig-gbe")).toHaveTextContent("GBE Unlikely");
  expect(screen.getByTestId("elig-esc")).toHaveTextContent("ESC Borderline");
});

test("empty filters let every row through", () => {
  expect(matchesEligibility(null)).toBe(true);
  expect(matchesEligibility(elig(gbe("pass"), null), [], [])).toBe(true);
});

test("GBE filter picks several statuses, and No data means no FMDB link", () => {
  expect(matchesEligibility(elig(gbe("pass"), null), ["pass", "borderline"])).toBe(true);
  expect(matchesEligibility(elig(gbe("unlikely"), null), ["pass", "borderline"])).toBe(false);
  expect(matchesEligibility(null, ["none"])).toBe(true);
  expect(matchesEligibility(undefined, ["pass"])).toBe(false);
});

test("ESC filter tells a linked player without an ESC pill from one with no data", () => {
  const exempt = elig(gbe("exempt"), null);
  expect(matchesEligibility(exempt, [], ["not_applicable"])).toBe(true);
  expect(matchesEligibility(exempt, [], ["none"])).toBe(false);
  expect(matchesEligibility(null, [], ["none"])).toBe(true);
  expect(matchesEligibility(elig(gbe("borderline"), esc("possible")), ["borderline"], ["possible"])).toBe(true);
  expect(matchesEligibility(elig(gbe("borderline"), esc("possible")), ["pass"], ["possible"])).toBe(false);
});
