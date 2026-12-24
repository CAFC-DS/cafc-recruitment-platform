import React from "react";
import { render, screen } from "@testing-library/react";
import axiosInstance from "../../axiosInstance";
import GbeTab from "./GbeTab";
import EligibilityPills from "../eligibility/EligibilityPills";
import { clearEligibilityCache } from "../eligibility/useEligibility";
import type { EligibilityResponse, GbePill } from "../eligibility/types";

jest.mock("../../axiosInstance", () => ({ __esModule: true, default: { get: jest.fn() } }));
const get = axiosInstance.get as jest.Mock;

const gbe = (over: Partial<GbePill> = {}): GbePill => ({
  key: "borderline", label: "GBE Borderline", points: 14, band: 2, lines: ["14 of 60 points (15 to pass)"],
  fmdb_status: "PANEL", fmdb_label: "Panel", period: "2027-Winter", disagrees: false, ...over,
});
const section = (key: any, label: string, points: number, max: number) => ({
  key, label, points, max, lines: [{ label: "Minutes played", value: "1,117 of 2,889 minutes (39%)", points, max, note: "13 appearances" }],
});
const response = (over: Partial<GbePill> = {}): EligibilityResponse => ({
  available: true, message: null,
  fmdb: {
    fmdb_id: "1090817", gbe: gbe(over),
    esc: { key: "pass", label: "ESC Pass", lines: ["Meets: 1 continental club match"], fmdb_status: "ELIGIBLE" },
    breakdown: {
      name: "Lewis Schouten", club: "AZ", total: 14, max: 60, pass_mark: 15, period: "2027-Winter", accuracy: "Low (76%)",
      reason: null, sections_match_total: true,
      sections: [section("international", "International appearances", 0, 10), section("domestic", "Domestic minutes", 4, 12),
        section("continental", "Continental minutes", 0, 10), section("current_club", "Current club league", 10, 12),
        section("last_club", "Last club's season", 0, 16)],
    },
  },
});

beforeEach(() => { get.mockReset(); clearEligibilityCache(); });

test("the pills show their labels and mark a disagreement with FMDB", () => {
  const { rerender } = render(<EligibilityPills gbe={gbe()} esc={null} />);
  expect(screen.getByText("GBE Borderline")).toBeInTheDocument();
  expect(screen.queryByTestId("elig-warning")).toBeNull();
  rerender(<EligibilityPills gbe={gbe({ key: "unlikely", label: "GBE Unlikely", points: 10, disagrees: true })} esc={null} />);
  expect(screen.getByTestId("elig-warning")).toBeInTheDocument();
  expect(screen.getByTestId("elig-gbe")).toHaveAttribute("aria-label", expect.stringContaining("FMDB's own verdict: Panel (10 points)"));
});

test("no pills: nothing, or a dash in a table cell", () => {
  const { container, rerender } = render(<EligibilityPills />);
  expect(container).toBeEmptyDOMElement();
  rerender(<EligibilityPills emptyDash />);
  expect(screen.getByTitle("No FMDB record linked")).toBeInTheDocument();
});

test("the GBE tab gives the margin, a row per section (most points first) and where the points come from", async () => {
  get.mockResolvedValue({ data: response() });
  const { container } = render(<GbeTab playerId="external_1" />);
  expect(await screen.findByText("GBE points")).toBeInTheDocument();
  expect(get).toHaveBeenCalledWith("/players/external_1/eligibility");
  expect(screen.getAllByText("Domestic minutes").length).toBeGreaterThan(0);
  expect(screen.getByLabelText("Current club league: 10 of 12 points")).toBeInTheDocument();
  expect(screen.getByText("Short by 1 point.")).toBeInTheDocument();
  // Every section gets a row, biggest first; the ones scoring nothing are greyed.
  const rows = container.querySelectorAll(".gbe-row");
  expect(rows).toHaveLength(5);
  expect(rows[0]).toHaveTextContent(/^Current club league/);
  expect(container.querySelectorAll(".gbe-row.is-empty")).toHaveLength(3);
  expect(screen.getAllByText("4 / 12")).toHaveLength(2); // the row and its criterion line
  expect(container.querySelectorAll(".gbe-source.is-earning li")).toHaveLength(2);
  expect(container.querySelectorAll(".gbe-source.is-none li")).toHaveLength(3);
  expect(screen.getByText("15 · pass")).toBeInTheDocument();
  expect(screen.getByText("Panel")).toBeInTheDocument();
});

test("an exempt player gets the reason, not a points breakdown", async () => {
  const data = response({ key: "exempt", label: "No GBE Needed", points: null, lines: ["FMDB exemption: British or Irish nationality", "Nationality: Scotland"], fmdb_status: "EXEMPT", fmdb_label: "Exempt" });
  data.fmdb!.esc = null;
  data.fmdb!.breakdown!.sections = [];
  get.mockResolvedValue({ data });
  const { container } = render(<GbeTab playerId="external_2" />);
  expect(await screen.findByText("No GBE needed")).toBeInTheDocument();
  expect(screen.getByText("Nationality: Scotland")).toBeInTheDocument();
  expect(container.querySelector(".gbe-chart")).toBeNull();
});

test("a player with no FMDB record says so", async () => {
  get.mockResolvedValue({ data: { available: false, message: "No FMDB record is linked to this player.", fmdb: null } });
  render(<GbeTab playerId="external_3" />);
  expect(await screen.findByText("No FMDB record is linked to this player.")).toBeInTheDocument();
});
