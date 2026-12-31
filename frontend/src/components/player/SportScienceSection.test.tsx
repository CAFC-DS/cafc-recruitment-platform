import React from "react";
import "@testing-library/jest-dom";
import { render, screen, waitFor } from "@testing-library/react";
import axiosInstance from "../../axiosInstance";
import SportScienceSection from "./SportScienceSection";

jest.mock("../../axiosInstance", () => ({ __esModule: true, default: { get: jest.fn() } }));
jest.mock("../../contexts/ThemeContext", () => ({ useTheme: () => ({ theme: { isDark: false } }) }));
const get = axiosInstance.get as jest.Mock;

const metric = (key: string, label: string, value: number, average: number, rag: string) =>
  ({ key, label, value, average, bar: average * 1.05, z: 0, rag });
const physical = {
  value: 112.4, low: 108, high: 117, band: 4, band_name: "Well above average", status: "sport_science", full_games: 9,
  short_games: 0, provisional: false, previous: null, min_full_games: 3, group: "FB", caution: null,
  season: "26/27", league: "Championship", position: "Full-back",
  parts: [
    { key: "volume", label: "Volume", value: 104, low: 100, high: 108, metrics: [metric("distance", "Total distance (m)", 10713.5, 10818.2, "amber")] },
    { key: "high_intensity", label: "High-intensity running", value: 118, low: 112, high: 124,
      metrics: [metric("hsr_dist", "HSR distance (m)", 812, 700, "green"), metric("sprint_dist", "Sprint distance (m)", 260, 240, "green"),
                metric("sprints", "Sprint count", 7.9, 12.4, "red")] },
    { key: "explosive", label: "Explosive actions", value: 109, low: 104, high: 114,
      metrics: [metric("haccel", "High accelerations", 6.2, 5.8, "amber"), metric("hdecel", "High decelerations", 7.1, 6.0, "green")] },
  ],
};

test("shows the score, its three parts and each of the six metrics as a bar from 0 with two lines", async () => {
  get.mockResolvedValue({ data: { physical } });
  const { container } = render(<SportScienceSection playerId="external_7" />);
  expect(await screen.findByText("Well above average")).toBeInTheDocument();
  expect(get).toHaveBeenCalledWith("/players/external_7/data-scores", { signal: expect.anything() });
  expect(container.querySelectorAll(".td-scores > div")).toHaveLength(4);
  const rows = container.querySelectorAll(".ssb-metric");
  expect(rows).toHaveLength(6);
  // Total distance 10,714 against an average of 10,818 (105 m, 1% short) and a bar of 11,359 (646 m, 6% short).
  expect(rows[0]).toHaveTextContent(/Total distanceAvg 10,818 · Bar 11,359.*10,714metres−1%−105 m−6%−646 m/);
  expect(container.querySelectorAll(".ssb-avg")).toHaveLength(6);
  expect(container.querySelectorAll(".ssb-bar")).toHaveLength(6);
  // The lines are named once, on the first row.
  expect(screen.getAllByText("Championship average")).toHaveLength(1);
  expect(container.querySelector(".tb-lead")).toHaveTextContent("Above the Championship average on 4 of 6. Meets the CAFC bar on 4 of 6.");
  expect(container.querySelectorAll(".pp .pp-slice")).toHaveLength(6);
});

test("shows the starred metrics inside their part, with a shorter time read as better", async () => {
  const extras = [
    { key: "peak", part: "high_intensity", label: "Peak speed", unit: "km/h", lower_better: false, value: 32.64, average: 31.585 },
    { key: "t_hsr", part: "explosive", label: "Time to HSR", unit: "s", lower_better: true, value: 0.72, average: 0.741 },
    { key: "t_hsr_cod", part: "explosive", label: "Time to HSR after a change of direction", unit: "s", lower_better: true, value: 0.9, average: null },
  ];
  get.mockResolvedValue({ data: { physical: { ...physical, extras } } });
  const { container } = render(<SportScienceSection playerId="external_7" />);
  expect(await screen.findByText(/not part of the physical score/)).toBeInTheDocument();
  const rows = container.querySelectorAll(".ssb-extra");
  expect(rows[0]).toHaveTextContent(/Peak speed \*Avg 31.632.6km\/h\+1.0faster/);
  expect(rows[1]).toHaveTextContent(/Time to HSR \*Avg 0.740.72seconds−0.02quicker/);
  expect(rows[1].querySelector(".ssb-gap")).toHaveClass("is-up");
  expect(rows[2]).toHaveTextContent(/No average yet0.90seconds——/);
  const groups = container.querySelectorAll(".tb-group");
  expect([...Array.from(groups)].map((g) => g.querySelectorAll(".ssb-extra").length)).toEqual([0, 1, 2]);
  // The score's own count of metrics is unchanged.
  expect(container.querySelector(".tb-lead")).toHaveTextContent("4 of 6");
});

test("says why there is no score, and shows nothing without physical data", async () => {
  get.mockResolvedValue({ data: { physical: { ...physical, value: null, low: null, high: null, band: null, band_name: null,
    status: "sport_science_too_few_full_games", full_games: 1 } } });
  const { unmount } = render(<SportScienceSection playerId="external_7" />);
  expect(await screen.findByText(/No physical score this season: 1 full game/)).toBeInTheDocument();
  unmount();
  get.mockResolvedValue({ data: { physical: null } });
  const { container } = render(<SportScienceSection playerId="external_8" />);
  await waitFor(() => expect(container.querySelector(".ss")).toBeNull());
});

test("starts every bar at 0, lines the CAFC bar up, and makes room for a metric far beyond it", async () => {
  const far = { ...physical, parts: [{ ...physical.parts[0], metrics: [metric("distance", "Total distance (m)", 11000, 10000, "green")] },
    { ...physical.parts[1], metrics: [metric("sprint_dist", "Sprint distance (m)", 420, 200, "green")] }] };
  get.mockResolvedValue({ data: { physical: far } });
  const { container } = render(<SportScienceSection playerId="external_7" />);
  await screen.findByText("Well above average");
  const left = Array.from(container.querySelectorAll<HTMLElement>(".ssb-bar")).map((e) => parseFloat(e.style.left));
  expect(left[0]).toBeCloseTo(left[1], 5);
  const width = Array.from(container.querySelectorAll<HTMLElement>(".ssb-track i")).map((e) => parseFloat(e.style.width));
  expect(width[1]).toBeCloseTo(left[1] * 2, 5); // twice the bar is drawn twice as long, not cut short
  expect(width[1]).toBeLessThanOrEqual(100);
});

test("the pizza uses each metric's score when the data has one, so a one-metric part matches its slice", async () => {
  const scored = { ...physical, parts: [{ ...physical.parts[0], metrics: [{ ...physical.parts[0].metrics[0], z: 0.2, score: 104 }] }] };
  get.mockResolvedValue({ data: { physical: scored } });
  const { container } = render(<SportScienceSection playerId="external_7" />);
  await screen.findByText("Well above average");
  expect(container.querySelector(".pp-badge text")).toHaveTextContent("104");
});

test("a metric with no value keeps its row and shows a dash", async () => {
  const gone = { ...physical, parts: [{ ...physical.parts[0], metrics: [{ ...physical.parts[0].metrics[0], value: null }] }] };
  get.mockResolvedValue({ data: { physical: gone } });
  const { container } = render(<SportScienceSection playerId="external_7" />);
  await screen.findByText("Well above average");
  expect(container.querySelector(".ssb-metric")).toHaveTextContent("—");
  expect(container.querySelector(".tb-lead")).toBeNull();
});
