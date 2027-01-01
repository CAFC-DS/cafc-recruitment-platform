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

test("shows the score, its three parts and each of the six metrics as a bar from the average with two lines", async () => {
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
    { key: "peak", part: "high_intensity", label: "Peak speed", unit: "km/h", lower_better: false, value: 32.64, average: 31.585, sd: 0.96 },
    { key: "t_hsr", part: "explosive", label: "Time to HSR", unit: "s", lower_better: true, value: 0.72, average: 0.741, sd: 0.056 },
    { key: "t_hsr_cod", part: "explosive", label: "Time to HSR after a change of direction", unit: "s", lower_better: true, value: 0.9, average: null },
  ];
  get.mockResolvedValue({ data: { physical: { ...physical, extras } } });
  const { container } = render(<SportScienceSection playerId="external_7" />);
  expect(await screen.findByText(/not part of the physical score/)).toBeInTheDocument();
  const rows = container.querySelectorAll(".ssb-extra");
  expect(rows[0]).toHaveTextContent(/Peak speed \*Avg 31.632.6km\/h\+3%\+1.0 km\/h/);
  expect(rows[1]).toHaveTextContent(/Time to HSR \*Avg 0.740.72seconds\+3%quicker/);
  // A quicker time is drawn to the right of the average, like every other better-than-average reading.
  const avg = parseFloat(rows[1].querySelector<HTMLElement>(".ssb-avg")!.style.left);
  expect(parseFloat(rows[1].querySelector<HTMLElement>(".ssb-track i")!.style.left)).toBeCloseTo(avg, 5);
  expect(rows[2].querySelector(".ssb-track i")).toBeNull();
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

test("lines up the average and the CAFC bar in every row, and makes room for a metric far beyond them", async () => {
  const far = { ...physical, parts: [{ ...physical.parts[0], metrics: [metric("distance", "Total distance (m)", 9800, 10000, "red")] },
    { ...physical.parts[1], metrics: [metric("sprint_dist", "Sprint distance (m)", 240, 200, "green")] }] };
  const slow = { key: "t_hsr", part: "volume", label: "Time to HSR", unit: "s", lower_better: true, value: 0.8, average: 0.741, sd: 0.059 };
  get.mockResolvedValue({ data: { physical: { ...far, extras: [slow] } } });
  const { container } = render(<SportScienceSection playerId="external_7" />);
  await screen.findByText("Well above average");
  const all = (css: string, side: "left" | "width") => Array.from(container.querySelectorAll<HTMLElement>(css)).map((e) => parseFloat(e.style[side]));
  const avg = all(".ssb-avg", "left"), bar = all(".ssb-bar", "left");
  expect(avg).toHaveLength(3);
  avg.forEach((v) => expect(v).toBeCloseTo(50, 5)); // always the middle
  expect(bar[1]).toBeCloseTo(bar[0], 5);
  const left = all(".ssb-track i", "left"), width = all(".ssb-track i", "width"), step = bar[0] - avg[0];
  expect(left[0] + width[0]).toBeCloseTo(avg[0], 5); // below average: the bar ends at the line
  expect(width[0]).toBeCloseTo(step * 0.4, 5); // 200 of the 500 m between the average and the bar
  expect(left[1] + width[1]).toBeCloseTo(avg[0], 5); // a slower time sits left of the average: one step
  expect(width[1]).toBeCloseTo(step, 5);
  expect(width[2]).toBeCloseTo(step * 4, 5); // four steps past the average is drawn in full, not cut short
  expect(left[2] + width[2]).toBeLessThanOrEqual(100);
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
