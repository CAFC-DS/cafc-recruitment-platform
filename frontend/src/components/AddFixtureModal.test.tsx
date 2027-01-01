import React from "react";
import { fireEvent, render, screen, waitFor } from "@testing-library/react";
import axiosInstance from "../axiosInstance";
import AddFixtureModal from "./AddFixtureModal";

jest.mock("../axiosInstance", () => ({ __esModule: true, default: { get: jest.fn(), post: jest.fn() } }));
const get = axiosInstance.get as jest.Mock;
const post = axiosInstance.post as jest.Mock;
const onHide = jest.fn();

const team = (id: number, name: string) => ({
  id, name, type: null, countryId: null, countryName: null, skillCornerId: null, heimspielId: null, wyscoutId: null,
});

const open = async () => {
  get.mockResolvedValue({ data: { teams: [team(78, "Panama"), team(1873, "Panama U20"), team(687, "Curaçao")] } });
  render(<AddFixtureModal show onHide={onHide} />);
  await screen.findByLabelText("Home Team");
};
const type = (label: string, value: string) => fireEvent.change(screen.getByLabelText(label), { target: { value } });
const pick = (label: string, search: string, name: string) => {
  type(label, search);
  fireEvent.click(screen.getByText(name));
};
const submit = () => fireEvent.click(screen.getByRole("button", { name: "Submit" }));

beforeEach(() => jest.spyOn(console, "error").mockImplementation(() => {}));
afterEach(() => jest.restoreAllMocks());

test("finds a team typed without its accent", async () => {
  await open();
  type("Away Team", "Curacao");
  expect(screen.getByText("Curaçao")).toBeInTheDocument();
  expect(screen.queryByText("No teams found")).not.toBeInTheDocument();
});

test("says so when no team matches", async () => {
  await open();
  type("Home Team", "Atlantis");
  expect(screen.getByText("No teams found")).toBeInTheDocument();
});

test("sends both team ids and the date, then closes", async () => {
  post.mockResolvedValue({ data: {} });
  await open();
  pick("Home Team", "panama", "Panama");
  pick("Away Team", "curacao", "Curaçao");
  type("Date", "2026-11-15");
  submit();
  await waitFor(() => expect(onHide).toHaveBeenCalledTimes(1));
  expect(post).toHaveBeenCalledWith("/matches", expect.objectContaining({
    homeTeam: "Panama", homeTeamId: 78, awayTeam: "Curaçao", awayTeamId: 687, date: "2026-11-15",
  }));
});

test("doesn't send a team that was typed but not picked from the list", async () => {
  await open();
  pick("Home Team", "panama", "Panama");
  type("Away Team", "Curaçao");
  type("Date", "2026-11-15");
  submit();
  expect(await screen.findByText("Please select both teams from the search results.")).toBeInTheDocument();
  expect(post).not.toHaveBeenCalled();
});

test("editing a picked team's name un-picks it", async () => {
  await open();
  pick("Home Team", "panama", "Panama");
  expect(screen.getByText("✓ Selected: Panama")).toBeInTheDocument();
  type("Home Team", "Panam");
  expect(screen.queryByText("✓ Selected: Panama")).not.toBeInTheDocument();
});

test("keeps the form open with its teams when saving fails", async () => {
  post.mockRejectedValue(new Error("500"));
  await open();
  pick("Home Team", "panama", "Panama");
  pick("Away Team", "curacao", "Curaçao");
  type("Date", "2026-11-15");
  submit();
  expect(await screen.findByText("Error adding fixture. Please try again.")).toBeInTheDocument();
  expect(onHide).not.toHaveBeenCalled();
  expect(screen.getByLabelText("Home Team")).toHaveValue("Panama");
});

test("says a fixture is already there instead of claiming it was added", async () => {
  post.mockResolvedValue({ data: { message: "Match already exists", existing_match: {
    home_team: "Panama", away_team: "Curaçao", date: "2026-11-15T19:00:00" } } });
  await open();
  pick("Home Team", "panama", "Panama");
  pick("Away Team", "curacao", "Curaçao");
  type("Date", "2026-11-15");
  submit();
  expect(await screen.findByText(/Not added: Panama vs Curaçao \(15\/11\/2026\) is already in the system/)).toBeInTheDocument();
  expect(screen.queryByText("Fixture added successfully!")).not.toBeInTheDocument();
  expect(onHide).not.toHaveBeenCalled();
});
