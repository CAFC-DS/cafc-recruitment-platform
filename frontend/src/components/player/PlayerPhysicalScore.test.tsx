import React from "react";
import "@testing-library/jest-dom";
import { act, fireEvent, render, screen } from "@testing-library/react";
import axiosInstance from "../../axiosInstance";
import PlayerPhysicalScore from "./PlayerPhysicalScore";
import PlayerDataScore from "./PlayerDataScore";

jest.mock("../../axiosInstance", () => ({ __esModule: true, default: { get: jest.fn() } }));
jest.mock("../../contexts/ThemeContext", () => ({ useTheme: () => ({ theme: { isDark: false } }) }));
const get = axiosInstance.get as jest.Mock;
const row = (score: number) => ({ score, club: "Fixture FC", pos: "RB/RWB", matches: 5, targets_met: 7,
  date_from: null, date_to: null, min_filtered_minutes: 80, metrics: [] });
const response = (score: number) => ({
  scale: { championship_average: 100, charlton_target: 110 },
  benchmark: { available: true, reason: null, rows: [row(score), row(121)] },
});

beforeEach(() => get.mockReset());

test("shows the first tracked sample and opens Physical Data when clicked", async () => {
  get.mockResolvedValue({ data: response(117.4) });
  const open = jest.fn();
  render(<PlayerPhysicalScore playerId="external_7" onOpen={open} />);
  const badge = await screen.findByRole("button", { name: "CAFC Physical Score 117.4. Open Physical Data" });
  expect(get).toHaveBeenCalledWith("/players/external_7/physical-data", { signal: expect.any(AbortSignal) });
  expect(badge).toHaveAttribute("data-at-target", "true");
  expect(screen.getByText("RB/RWB · 5 apps")).toBeInTheDocument();
  expect(screen.queryByText("121.0")).not.toBeInTheDocument();
  fireEvent.click(badge);
  expect(open).toHaveBeenCalledTimes(1);
});

test("hides unavailable and unscored new data rather than showing a legacy score", async () => {
  get.mockResolvedValueOnce({ data: { ...response(117.4), benchmark: { available: false, reason: "no_verified_match", rows: [] }, legacy: { score: 116 } } })
    .mockResolvedValueOnce({ data: { ...response(NaN), benchmark: { available: true, reason: null, rows: [row(NaN)] } } })
    .mockRejectedValueOnce(new Error("Test request failed"));
  const { rerender, container } = render(<PlayerPhysicalScore playerId="covered-by-old-data" onOpen={() => {}} />);
  await act(async () => {});
  expect(container).toBeEmptyDOMElement();
  rerender(<PlayerPhysicalScore playerId="unscored" onOpen={() => {}} />);
  await act(async () => {});
  expect(container).toBeEmptyDOMElement();
  rerender(<PlayerPhysicalScore playerId="request-failed" onOpen={() => {}} />);
  await act(async () => {});
  expect(container).toBeEmptyDOMElement();
});

test("clears the previous player’s score before the next request finishes", async () => {
  let finish: (value: {data: ReturnType<typeof response>}) => void = () => {};
  get.mockResolvedValueOnce({ data: response(117.4) })
    .mockImplementationOnce(() => new Promise(resolve => { finish = resolve; }));
  const { rerender } = render(<PlayerPhysicalScore playerId="first" onOpen={() => {}} />);
  expect(await screen.findByText("117.4")).toBeInTheDocument();
  rerender(<PlayerPhysicalScore playerId="second" onOpen={() => {}} />);
  expect(screen.queryByText("117.4")).not.toBeInTheDocument();
  expect(get.mock.calls[0][1].signal.aborted).toBe(true);
  await act(async () => finish({ data: response(103.2) }));
  expect(screen.getByText("103.2")).toHaveAttribute("data-at-target", "false");
});

test("the benchmark row can load even when Career and Style are unavailable", async () => {
  get.mockImplementation((path: string) => path.endsWith("/physical-data")
    ? Promise.resolve({ data: response(117.4) })
    : Promise.reject({ response: { status: 403 } }));
  render(<PlayerDataScore playerId="external_7"
    belowScores={<PlayerPhysicalScore key="cafc-physical-score" playerId="external_7" onOpen={() => {}} />} />);
  expect(await screen.findByText("117.4")).toBeInTheDocument();
  expect(screen.queryByText("Career Data Score")).not.toBeInTheDocument();
  expect(screen.queryByText("CAFC Style Score")).not.toBeInTheDocument();
});
