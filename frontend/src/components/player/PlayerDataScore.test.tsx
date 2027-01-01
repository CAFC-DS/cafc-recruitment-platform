import React from "react";
import "@testing-library/jest-dom";
import { fireEvent, render, screen, waitFor } from "@testing-library/react";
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
  expect(get).toHaveBeenCalledWith("/players/external_7/data-scores", expect.objectContaining({ signal: expect.anything() }));
  expect(box).toHaveStyle({ backgroundColor: "#0B4A3B", color: "#FFFFFF" });
  expect(screen.getByText("Elite")).toBeInTheDocument();
  expect(screen.getByText("Career Data Score")).toBeInTheDocument();
  expect(screen.getByText("Centre-back · 3 seasons")).toBeInTheDocument();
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
  expect(screen.getByText("Data Score")).toBeInTheDocument(); // a season's CH index is not a career score
  expect(screen.queryByText("Career Data Score")).not.toBeInTheDocument();
});

test("renders nothing when there is no score or the request is refused", async () => {
  get.mockResolvedValue({ data: response(null) });
  const { container, unmount } = render(<PlayerDataScore playerId="external_9" />);
  await waitFor(() => expect(container).toBeEmptyDOMElement());
  unmount();
  get.mockRejectedValue({ response: { status: 403 } });
  const refused = render(<PlayerDataScore playerId="external_9" />);
  await waitFor(() => expect(refused.container).toBeEmptyDOMElement());
  expect(get).toHaveBeenCalledTimes(2); // a 403 is not retried
});

const cafc = (gi: { value: number; delta: number } | null, status: string | null = gi ? "ok" : "no_skillcorner") => ({
  value: 74.5, role: "CF In Behind", roles: 2, position: "Striker", season: "25/26", min: 2500, gi_status: status, gi,
});
const withCafc = (style: ReturnType<typeof cafc> | null) => ({ ...response(row(110.2, 4, "Strong starter")), cafc: style });

test("shows the CAFC Style score under the data score with its best role", async () => {
  get.mockResolvedValue({ data: withCafc(cafc(null)) });
  render(<PlayerDataScore playerId="external_7" />);
  expect(await screen.findByText("CAFC Style Score")).toBeInTheDocument();
  expect(screen.getByText("75")).toHaveStyle({ backgroundColor: "#3D68A8", color: "#FFFFFF" }); // 60–79: fits the brief
  expect(screen.getByText("Striker · CF In Behind")).toBeInTheDocument();
  expect(screen.getByText("Best of 2 roles · 25/26 · 2,500 min")).toBeInTheDocument();
  expect(screen.queryByText(/GI/)).not.toBeInTheDocument();
});

test("an arrow shows which way game intelligence moves the score", async () => {
  get.mockResolvedValue({ data: withCafc(cafc({ value: 69, delta: -5.5 })) });
  const { unmount } = render(<PlayerDataScore playerId="external_7" />);
  const down = await screen.findByText("▼ With GI: 69");
  expect(down).toHaveAttribute("title", "CAFC Style Score with SkillCorner game intelligence: 69.0 (−5.5 vs the IMPECT score). A separate score, not an amount to add.");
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
  expect(await screen.findByText("Career Data Score")).toBeInTheDocument();
  expect(screen.queryByText("CAFC Style Score")).not.toBeInTheDocument();
});

test("a position with one role is named without repeating the role", async () => {
  get.mockResolvedValue({ data: withCafc({ ...cafc(null), role: "Winger", roles: 1, position: "Winger" }) });
  render(<PlayerDataScore playerId="external_7" />);
  expect(await screen.findByText("Winger")).toBeInTheDocument();
  expect(screen.getByText("25/26 · 2,500 min")).toBeInTheDocument();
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

const seasonRow = (over: Record<string, unknown>) => ({
  season: "2026", league: "Liga Profesional", club: "Club B", position: "Centre-back", kind: "primary", min: 2600,
  share: null, position_min: null, ch: 101.0, band: 3, band_name: "Starter",
  cafc: { value: 40.0, role: "CB", roles: 1, gi: null }, ...over,
});
const secondary = seasonRow({
  position: "Full-back / wing-back", kind: "secondary", share: 26.4, position_min: 698, ch: 117.3, band: 5, band_name: "Elite",
  cafc: { value: 79.5, role: "FB", roles: 1, gi: { value: 81.0, delta: 1.5 } },
});

test("other positions say the season, that it is secondary, its share, CH and style", async () => {
  get.mockResolvedValue({ data: { ...response(row(101, 3, "Starter")), other_positions: [secondary], history: [seasonRow({}), secondary] } });
  render(<PlayerDataScore playerId="external_68313" />);
  const line = await screen.findByTestId("other-position");
  expect(line).toHaveTextContent("Full-back / wing-backCH117.3Style80▲ 812026 · secondary (26%, 698 min)");
  expect(screen.getByText("Other positions")).toBeInTheDocument();
});

test("seasons & positions sit in a tooltip on the CAFC Style, own and secondary rows newest first", async () => {
  const history = [
    seasonRow({ season: "26/27", position: "Defensive midfielder", min: 1386, ch: 103.7, cafc: { value: 16.5, role: "DM", roles: 1, gi: { value: 20.5, delta: 4.0 } } }),
    seasonRow({ season: "25/26", position: "Attacking midfielder", min: 2953, ch: 109.1 }),
    seasonRow({ season: "25/26", position: "Winger", kind: "secondary", share: 15.5, position_min: 572, ch: 106.6, cafc: null }),
    seasonRow({ season: "24/25" }), seasonRow({ season: "23/24" }), seasonRow({ season: "22/23" }),
  ];
  const cafc = { value: 16.5, role: "DM", roles: 1, position: "Defensive midfielder", season: "26/27", min: 1386, gi_status: "ok", gi: { value: 20.5, delta: 4.0 } };
  get.mockResolvedValue({ data: { ...response(row(103.7, 3, "Starter")), cafc, other_positions: [], history } });
  render(<PlayerDataScore playerId="external_67813" />);
  const icon = await screen.findByLabelText("Seasons and positions");
  expect(screen.queryByText("Seasons & positions")).not.toBeInTheDocument(); // not in the profile body
  expect(document.querySelector(".seasons-positions-table")).toBeNull();
  fireEvent.mouseOver(icon);
  await waitFor(() => expect(document.querySelectorAll(".seasons-positions-table tbody tr")).toHaveLength(6));
  const rows = document.querySelectorAll(".seasons-positions-table tbody tr");
  expect(rows[0]).toHaveTextContent("26/27Defensive midfielderClub B1386103.717▲ 21");
  expect(rows[2]).toHaveTextContent("25/26Winger secondary 16%Club B572106.6—");
  expect(rows[2]).toHaveClass("is-secondary");
});

test("an older response without history shows neither section", async () => {
  get.mockResolvedValue({ data: response(row(101, 3, "Starter")) });
  render(<PlayerDataScore playerId="external_1" />);
  await screen.findAllByText("101");
  expect(screen.queryByLabelText("Seasons and positions")).not.toBeInTheDocument();
  expect(screen.queryByText("Other positions")).not.toBeInTheDocument();
});

const physical = {
  value: 104.6, low: 101.5, high: 107.7, band: 3, band_name: "Above average", status: "sport_science",
  full_games: 12, min_full_games: 3, group: "CB", caution: null as string | null, season: "25/26", league: "Championship", position: "Centre-back",
  parts: [{ key: "volume", label: "Volume", value: 98.2, low: 95.4, high: 100.9 },
          { key: "high_intensity", label: "High-intensity running", value: 116.4, low: 112.1, high: 120.2 },
          { key: "explosive", label: "Explosive actions", value: 91.1, low: 87.3, high: 95.8 }],
};

test("shows the physical score under the data score; its range and three parts are in a hover", async () => {
  get.mockResolvedValue({ data: { ...response(row(110.2, 4, "Strong starter")), physical } });
  render(<PlayerDataScore playerId="external_7" />);
  expect(await screen.findByText("Physical Score")).toBeInTheDocument();
  expect(screen.getByText("105")).toBeInTheDocument();
  expect(screen.getByText("Above average")).toBeInTheDocument();
  expect(screen.getByText("Championship · 25/26 · 12 full games")).toBeInTheDocument();
  expect(screen.queryByLabelText("Physical score parts")).not.toBeInTheDocument();
  fireEvent.mouseOver(screen.getByLabelText("Physical score breakdown"));
  expect(await screen.findByText(/likely 102–108/)).toBeInTheDocument();
  const parts = screen.getByLabelText("Physical score parts");
  expect(parts).toHaveTextContent("Volumelikely 95–10198");
  expect(parts).toHaveTextContent("High-intensity runninglikely 112–120116");
  expect(parts).toHaveTextContent("Explosive actionslikely 87–9691");
  // each part in its own band colour, on the data score's scale: 116 is band 5, 91 below Championship level
  expect(screen.getByText("116")).toHaveStyle({ backgroundColor: "#0B4A3B" });
});

test("too few full games: the physical row says so; a caution is shown as a warning", async () => {
  const tooFew = { ...physical, value: null, low: null, high: null, band: null, band_name: null,
                   status: "sport_science_too_few_full_games", full_games: 1, caution: "One-off 2026 competition." };
  get.mockResolvedValue({ data: { ...response(row(110.2, 4, "Strong starter")), physical: tooFew } });
  render(<PlayerDataScore playerId="external_7" />);
  expect(await screen.findByText("No physical score this season: 1 full game (90+ min); the score needs 3, or 3 games of 60+ min totalling 270.")).toBeInTheDocument();
  expect(screen.queryByLabelText("Physical score parts")).not.toBeInTheDocument();
  expect(screen.getByRole("note")).toHaveTextContent("⚠ One-off 2026 competition.");
});

test("no physical row when the player has no physical data", async () => {
  get.mockResolvedValue({ data: { ...response(row(110.2, 4, "Strong starter")), physical: null } });
  render(<PlayerDataScore playerId="external_7" />);
  await screen.findByText("Strong starter");
  expect(screen.queryByText("Physical Score")).not.toBeInTheDocument();
});

test("shows career scores at other positions as small arrows against the headline, like With GI", async () => {
  const at = (position: string, rel: number) => ({ position, season: "25/26", rel, relN: 3, rel_band: 4, rel_band_name: "Strong starter" });
  get.mockResolvedValue({ data: { ...response(row(101, 2, "Rotation")), career_positions: [at("Winger", 108.4), at("Full-back / wing-back", 85.3), at("Striker", 101.2)] } });
  render(<PlayerDataScore playerId="external_7" />);
  const other = await screen.findByTestId("career-positions");
  expect(other).toHaveTextContent("▲ Winger: 108▼ Full-back: 85= Striker: 101");
  expect(other.querySelector(".data-score-box")).toBeNull();
  expect(other.previousElementSibling).toHaveClass("data-score-context"); // the main position comes first
  expect(other.firstElementChild).toHaveAttribute("title", expect.stringContaining("Strong starter, after the last scored season there (25/26)"));
});

test("leads with the career score at his most-played position, with this season's position beside it", async () => {
  const at = (position: string, season: string, rel: number) => ({ position, season, rel, relN: 2, rel_band: 4, rel_band_name: "Strong starter" });
  get.mockResolvedValue({ data: { ...response(row(101, 2, "Rotation")), main: at("Winger", "24/25", 109), career_positions: [at("Centre-back", "25/26", 101)] } });
  render(<PlayerDataScore playerId="external_7" />);
  expect(await screen.findByText("Winger · 2 seasons · up to 24/25")).toBeInTheDocument();
  expect(screen.getByText("109")).toBeInTheDocument();
  expect(screen.getByTestId("career-positions")).toHaveTextContent("Centre-back: 101");
});
