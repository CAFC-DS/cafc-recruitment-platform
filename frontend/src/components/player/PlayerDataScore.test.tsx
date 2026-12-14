import React from "react";
import { render, screen, waitFor } from "@testing-library/react";
import axiosInstance from "../../axiosInstance";
import PlayerDataScore from "./PlayerDataScore";

jest.mock("../../axiosInstance", () => ({ __esModule: true, default: { get: jest.fn() } }));
let mockIsDark = false;
jest.mock("../../contexts/ThemeContext", () => ({ useTheme: () => ({ theme: { isDark: mockIsDark } }) }));
const get = axiosInstance.get as jest.Mock;

const row = (ch: number | null, band: number | null, bandName: string | null) => ({
  season: "25/26", league: "Championship", club: "Club A", position: "Centre-back", min: 3000,
  ch, chLo: 100, chHi: 120, fc: 110, fcLo: 104, fcHi: 116, band, band_name: bandName, fc_band: 4, fc_band_name: "Strong starter",
  rel: ch, relN: 3 as number | null, rel_band: band, rel_band_name: bandName,
});
const response = (headline: ReturnType<typeof row> | null) => ({
  available: headline != null, message: null, run: { run_id: "r1", built_at: "2026-10-26T06:00:00" }, headline, rows: headline ? [headline] : [],
});
beforeEach(() => { get.mockReset(); mockIsDark = false; });

test("shows the career score in the scout app's band colour", async () => {
  get.mockResolvedValue({ data: response(row(123.6, 5, "Elite")) });
  render(<PlayerDataScore playerId="external_7" />);
  const box = (await screen.findAllByText("124"))[0];
  expect(get).toHaveBeenCalledWith("/players/external_7/data-scores");
  expect(box).toHaveStyle({ backgroundColor: "#0B4A3B", color: "#FFFFFF" });
  expect(screen.getByText("Elite")).toBeInTheDocument();
  expect(screen.getByText("Career · Centre-back · 3 seasons")).toBeInTheDocument();
});

test("uses the dark palette and the outlined squad-level box", async () => {
  mockIsDark = true;
  get.mockResolvedValue({ data: response(row(103, 3, "Starter")) });
  const { unmount } = render(<PlayerDataScore playerId="external_7" />);
  expect(await screen.findByText("103")).toHaveStyle({ backgroundColor: "#47917A", color: "#0E1214" });
  unmount();
  get.mockResolvedValue({ data: response(row(95, 1, "Squad level")) });
  render(<PlayerDataScore playerId="external_8" />);
  expect(await screen.findByText("95")).toHaveStyle({ boxShadow: "inset 0 0 0 1.5px #97A1A6" });
});

test("falls back to the CH index when there is no career score", async () => {
  get.mockResolvedValue({ data: response({ ...row(110.2, 4, "Strong starter"), rel: null, relN: null, rel_band: null, rel_band_name: null }) });
  render(<PlayerDataScore playerId="external_7" />);
  expect((await screen.findAllByText("110"))[0]).toHaveStyle({ backgroundColor: "#2A7360", color: "#FFFFFF" });
  expect(screen.getByText("Strong starter")).toBeInTheDocument();
  expect(screen.getByText("CH index · Centre-back · 25/26 · 3000 min")).toBeInTheDocument();
});

test("renders nothing when there is no score or the request is refused", async () => {
  get.mockResolvedValue({ data: response(null) });
  const { container, unmount } = render(<PlayerDataScore playerId="external_9" />);
  await waitFor(() => expect(get).toHaveBeenCalled());
  expect(container).toBeEmptyDOMElement();
  unmount();
  get.mockRejectedValue({ response: { status: 403 } });
  const refused = render(<PlayerDataScore playerId="external_9" />);
  await waitFor(() => expect(get).toHaveBeenCalledTimes(2));
  expect(refused.container).toBeEmptyDOMElement();
});

const cafc = (gi: { value: number; delta: number } | null, status: string | null = gi ? "ok" : "no_skillcorner") => ({
  value: 74.5, role: "CF In Behind", roles: 2, position: "Striker", season: "25/26", min: 2500, gi_status: status, gi,
});
const withCafc = (style: ReturnType<typeof cafc> | null) => ({ ...response(row(110.2, 4, "Strong starter")), cafc: style });

test("shows the CAFC Style score under the data score with its best role", async () => {
  get.mockResolvedValue({ data: withCafc(cafc(null)) });
  render(<PlayerDataScore playerId="external_7" />);
  expect(await screen.findByText("CAFC Style")).toBeInTheDocument();
  expect(screen.getByText("75")).toHaveStyle({ backgroundColor: "#3D68A8", color: "#FFFFFF" }); // 60–79: fits the brief
  expect(screen.getByText("Striker · CF In Behind")).toBeInTheDocument();
  expect(screen.getByText("Best of 2 roles · 25/26 · 2500 min at striker")).toBeInTheDocument();
  expect(screen.queryByText(/GI/)).not.toBeInTheDocument();
});

test("an arrow shows which way game intelligence moves the score", async () => {
  get.mockResolvedValue({ data: withCafc(cafc({ value: 69, delta: -5.5 })) });
  const { unmount } = render(<PlayerDataScore playerId="external_7" />);
  const down = await screen.findByText("▼ With GI: 69");
  expect(down).toHaveAttribute("title", "CAFC Style with SkillCorner game intelligence: 69.0 (−5.5 vs the IMPECT score). A separate score, not an amount to add.");
  unmount();
  get.mockResolvedValue({ data: withCafc(cafc({ value: 81.8, delta: 7.3 })) });
  const up = render(<PlayerDataScore playerId="external_8" />);
  expect(await screen.findByText("▲ With GI: 82")).toHaveClass("cafc-gi-up");
  up.unmount();
  get.mockResolvedValue({ data: withCafc(cafc({ value: 74.5, delta: 0 })) });
  render(<PlayerDataScore playerId="external_9" />);
  expect(await screen.findByText("= With GI: 75")).toHaveAttribute("title", expect.stringContaining("(same as the IMPECT score)"));
});

test("no CAFC Style row when the player has no CAFC Style score", async () => {
  get.mockResolvedValue({ data: withCafc(null) });
  render(<PlayerDataScore playerId="external_7" />);
  expect(await screen.findByText("Data Score")).toBeInTheDocument();
  expect(screen.queryByText("CAFC Style")).not.toBeInTheDocument();
});

test("a position with one role is named without repeating the role", async () => {
  get.mockResolvedValue({ data: withCafc({ ...cafc(null), role: "Winger", roles: 1, position: "Winger" }) });
  render(<PlayerDataScore playerId="external_7" />);
  expect(await screen.findByText("Winger")).toBeInTheDocument();
  expect(screen.getByText("25/26 · 2500 min at winger")).toBeInTheDocument();
});

test("CAFC Style has its own blue steps on the 0–100 scale, never the data score's green", async () => {
  const shown: [number, Record<string, unknown>][] = [
    [85, { backgroundColor: "#1D3F73" }], [79.6, { backgroundColor: "#1D3F73" }], [45, { backgroundColor: "#A9C1E3" }],
    [12, { boxShadow: "inset 0 0 0 1.5px #646C72" }],
  ];
  for (const [value, style] of shown) {
    get.mockResolvedValue({ data: withCafc({ ...cafc(null), value }) });
    const { unmount } = render(<PlayerDataScore playerId="external_7" />);
    expect(await screen.findByText(String(Math.round(value)))).toHaveStyle(style);
    unmount();
  }
  mockIsDark = true;
  get.mockResolvedValue({ data: withCafc({ ...cafc(null), value: 90 }) });
  render(<PlayerDataScore playerId="external_7" />);
  expect(await screen.findByText("90")).toHaveStyle({ backgroundColor: "#B5CCF0", color: "#0E1214" });
});
