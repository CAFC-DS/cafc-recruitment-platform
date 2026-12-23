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

test("shows the score, its three parts and how far each of the six metrics is from the CAFC bar", async () => {
  get.mockResolvedValue({ data: { physical } });
  const { container } = render(<SportScienceSection playerId="external_7" />);
  expect(await screen.findByText("Well above average")).toBeInTheDocument();
  expect(get).toHaveBeenCalledWith("/players/external_7/data-scores", { signal: expect.anything() });
  expect(container.querySelectorAll(".td-scores > div")).toHaveLength(4);
  expect(container.querySelectorAll(".ss-tb-row")).toHaveLength(6);
  // Total distance 10,714 against a bar of 11,359: 646 m (6%) short.
  expect(container.querySelector(".ss-tb-row")).toHaveTextContent(/Total distance10,714 per game · bar 11,359.*−6%.*−646 m short/);
  expect(container.querySelectorAll(".ss-tb-val.is-up")).toHaveLength(4);
  expect(container.querySelectorAll(".ss-tb-val.is-down")).toHaveLength(2);
  expect(container.querySelectorAll(".pp .pp-slice")).toHaveLength(6);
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
