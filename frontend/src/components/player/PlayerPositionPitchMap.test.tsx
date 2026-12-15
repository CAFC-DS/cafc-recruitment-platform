import React from "react";
import { fireEvent, render, screen, waitFor } from "@testing-library/react";
import "@testing-library/jest-dom";
import axiosInstance from "../../axiosInstance";
import PlayerPositionPitchMap, { describeSelection, PositionHistoryResponse } from "./PlayerPositionPitchMap";

jest.mock("../../axiosInstance", () => ({ __esModule: true, default: { get: jest.fn() } }));
const get = axiosInstance.get as jest.Mock;

const base: PositionHistoryResponse = {
  available: true, message: null,
  filters: {
    competition: "Allsvenskan", season: "2026",
    available: [
      { competition: "Allsvenskan", season: "2026" },
      { competition: "Allsvenskan", season: "2025" },
      { competition: "EFL Cup", season: "25/26" },
    ],
  },
  positions: [{ position: "LEFT_WINGER", side: null, match_count: 29, starts: 15, minutes: 1522, share_pct: 94 }],
  totals: { matches: 29, minutes: 1522 },
  selection: { reason: "default", competition_type: "League" },
};
beforeEach(() => get.mockReset());

test("the default says what it shows and that it is the latest season's main league", () => {
  expect(describeSelection(base)).toEqual({
    text: "Showing: Allsvenskan 2026 · 29 matches · 1,522 min",
    why: "latest season, league with most minutes",
  });
});

test("a default with no league, or with few minutes, says so", () => {
  const cup = { ...base, filters: { ...base.filters, competition: "EFL Cup", season: "25/26" }, totals: { matches: 1, minutes: 94 }, selection: { reason: "default" as const, competition_type: "Cup" } };
  expect(describeSelection(cup)).toEqual({
    text: "Showing: EFL Cup 25/26 · 1 match · 94 min",
    why: "latest season has no league games; only 94 min played",
  });
});

test("picked seasons and older responses are labelled for what they are", () => {
  expect(describeSelection({ ...base, selection: { reason: "chosen" } })?.why).toBe("your selection");
  expect(describeSelection({ ...base, selection: { reason: "competition_latest" } })?.why).toBe("latest season in this competition");
  expect(describeSelection({ ...base, totals: undefined, selection: undefined })).toEqual({ text: "Showing: Allsvenskan 2026", why: null });
  expect(describeSelection(null)).toBeNull();
});

test("the label follows the season the user picks", async () => {
  get.mockResolvedValueOnce({ data: base });
  render(<PlayerPositionPitchMap playerId="42" />);
  expect(await screen.findByTestId("pitch-map-showing")).toHaveTextContent(
    "Showing: Allsvenskan 2026 · 29 matches · 1,522 min (latest season, league with most minutes)",
  );
  get.mockResolvedValueOnce({ data: {
    ...base, filters: { ...base.filters, season: "2025" },
    totals: { matches: 8, minutes: 308 }, selection: { reason: "chosen", competition_type: "League" },
  } });
  fireEvent.change(screen.getByLabelText("Season"), { target: { value: "2025" } });
  await waitFor(() => expect(screen.getByTestId("pitch-map-showing")).toHaveTextContent(
    "Showing: Allsvenskan 2025 · 8 matches · 308 min (your selection)",
  ));
  expect(get).toHaveBeenLastCalledWith("/players/42/position-history?competition=Allsvenskan&season=2025");
});
