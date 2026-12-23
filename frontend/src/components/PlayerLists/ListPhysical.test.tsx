import React from "react";
import "@testing-library/jest-dom";
import { fireEvent, render, screen } from "@testing-library/react";
import ListPhysical from "./ListPhysical";
import { physicalCells } from "../../services/playerListsService";
import type { PhysicalScore } from "../player/PlayerDataScore";

jest.mock("../../axiosInstance", () => ({ __esModule: true, default: { get: jest.fn() } }));
jest.mock("../../contexts/ThemeContext", () => ({ useTheme: () => ({ theme: { isDark: false } }) }));

const physical: PhysicalScore = {
  value: 110.4, low: 106.2, high: 114.6, band: 4, band_name: "Well above average", status: "sport_science",
  full_games: 14, min_full_games: 3, group: "CF", caution: null, season: "25/26", league: "League One", position: "Striker",
  parts: [{ key: "volume", label: "Volume", value: 98.2, low: 95, high: 101 },
          { key: "high_intensity", label: "High-intensity running", value: 116.4, low: 112, high: 120 },
          { key: "explosive", label: "Explosive actions", value: 107.1, low: 103, high: 111 }],
};
const tooFew: PhysicalScore = {
  ...physical, value: null, low: null, high: null, band: null, band_name: null, status: "sport_science_too_few_full_games",
  full_games: 2, parts: physical.parts.map((p) => ({ ...p, value: null, low: null, high: null })),
};

test("the box takes the data score's band colour, the hover the range, parts, season, league and full games", async () => {
  render(<ListPhysical physical={physical} />);
  const box = screen.getByText("110");
  expect(box).toHaveStyle({ backgroundColor: "#2A7360", color: "#FFFFFF" }); // band 4, as the data score draws it
  fireEvent.mouseOver(box);
  const tip = await screen.findByRole("tooltip");
  expect(tip).toHaveTextContent("Physical 110.4 · Well above average");
  expect(tip).toHaveTextContent("Likely 106–115");
  expect(tip).toHaveTextContent("Volume 98 · High-intensity running 116 · Explosive actions 107");
  expect(tip).toHaveTextContent("Striker · League One · 25/26 · 14 full games");
});

test("a caution shows as a warning mark and in the hover", async () => {
  render(<ListPhysical physical={{ ...physical, caution: "One-off 2026 competition." }} />);
  expect(screen.getByText("⚠")).toHaveClass("physical-caution-mark");
  fireEvent.mouseOver(screen.getByText("110"));
  expect(await screen.findByRole("tooltip")).toHaveTextContent("⚠ One-off 2026 competition.");
});

test("no score: a dash that says why, or nothing where the cell hides empties", () => {
  const { unmount } = render(<ListPhysical physical={tooFew} />);
  expect(screen.getByText("—")).toHaveAttribute("title", "No physical score this season: 2 full games (90+ min); the score needs 3, or 3 games of 60+ min totalling 270.");
  unmount();
  const none = render(<ListPhysical physical={null} />);
  expect(screen.getByTitle("No physical score")).toHaveTextContent("—");
  none.unmount();
  expect(render(<ListPhysical physical={tooFew} hideEmpty />).container).toBeEmptyDOMElement();
});

test("the CSV export gets the score and its three parts", () => {
  expect(physicalCells(physical)).toEqual(["110.4", "98.2", "116.4", "107.1"]);
  expect(physicalCells(tooFew)).toEqual(["N/A", "N/A", "N/A", "N/A"]);
  expect(physicalCells(undefined)).toEqual(["N/A", "N/A", "N/A", "N/A"]);
});

test("short-game and earlier-season scores are labelled", () => {
  const base = { value: 108.6, low: 101, high: 116, band: 4, band_name: "Above average", status: "sport_science_provisional",
    full_games: 0, short_games: 5, provisional: true, previous: null, min_full_games: 3, group: "W", caution: null,
    season: "26/27", league: "Championship", position: "Winger", parts: [] };
  const { unmount } = render(<ListPhysical physical={base} />);
  expect(screen.getByText("short games")).toBeInTheDocument();
  unmount();
  render(<ListPhysical physical={{ ...base, value: null, low: null, high: null, band: null, band_name: null, provisional: false,
    status: "sport_science_too_few_full_games", short_games: 0,
    previous: { value: 98.97, band: 2, band_name: "Around average", low: 96, high: 102, season: "25/26", league: "Championship",
                provisional: false, parts: [] } }} />);
  expect(screen.getByText("25/26")).toBeInTheDocument();
  expect(screen.getByLabelText("25/26 physical score 99")).toHaveAttribute("title", expect.stringContaining("25/26 score (Championship): none this season"));
});
