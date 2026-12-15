import React from "react";
import { fireEvent, render, screen } from "@testing-library/react";
import ListCafcStyle from "./ListCafcStyle";
import { cafcStyleCells } from "../../services/playerListsService";

jest.mock("../../axiosInstance", () => ({ __esModule: true, default: { get: jest.fn() } }));
jest.mock("../../contexts/ThemeContext", () => ({ useTheme: () => ({ theme: { isDark: false } }) }));

const striker = { value: 74.5, role: "CF In Behind", roles: 2, position: "Striker", season: "25/26", min: 2500,
                  gi_status: "ok", gi: { value: 69, delta: -5.5 } };

test("the box takes the profile's blue step, the arrow GI's direction, the hover the detail", async () => {
  render(<ListCafcStyle cafc={striker} />);
  const box = screen.getByText("75");
  expect(box).toHaveStyle({ backgroundColor: "#3D68A8", color: "#FFFFFF" });
  expect(screen.getByText("▼")).toHaveClass("cafc-gi-down");
  fireEvent.mouseOver(box);
  const tip = await screen.findByRole("tooltip");
  expect(tip).toHaveTextContent("CAFC Style Score 74.5 · Fits the brief");
  expect(tip).toHaveTextContent("Striker · CF In Behind (best of 2 roles)");
  expect(tip).toHaveTextContent("With SkillCorner GI: 69.0 (−5.5)");
});

test("level GI shows =, no GI shows no arrow", () => {
  const { unmount } = render(<ListCafcStyle cafc={{ ...striker, gi: { value: 74.5, delta: 0 } }} />);
  expect(screen.getByText("=")).toHaveClass("cafc-gi-level");
  unmount();
  render(<ListCafcStyle cafc={{ ...striker, gi_status: "no_skillcorner", gi: null }} />);
  expect(screen.queryByText(/[▲▼=]/)).not.toBeInTheDocument();
});

test("no CAFC Style score: a dash, or nothing where the cell hides empties", () => {
  const { container, unmount } = render(<ListCafcStyle cafc={null} />);
  expect(screen.getByTitle("No CAFC Style Score")).toHaveTextContent("—");
  unmount();
  const hidden = render(<ListCafcStyle cafc={undefined} hideEmpty />);
  expect(hidden.container).toBeEmptyDOMElement();
  expect(container).toBeEmptyDOMElement();
});

test("the CSV export gets the score, the position and role, and the GI score", () => {
  expect(cafcStyleCells(striker)).toEqual(["74.5", "Striker · CF In Behind", "69.0"]);
  expect(cafcStyleCells({ ...striker, roles: 1, role: "Winger", position: "Winger", gi: null })).toEqual(["74.5", "Winger", "N/A"]);
  expect(cafcStyleCells(null)).toEqual(["N/A", "N/A", "N/A"]);
});

test("the label tags the box as Style where it sits beside the data score", () => {
  const { unmount } = render(<ListCafcStyle cafc={striker} size="sm" label />);
  expect(screen.getByText("Style")).toHaveClass("cafc-style-label");
  unmount();
  render(<ListCafcStyle cafc={striker} />);
  expect(screen.queryByText("Style")).not.toBeInTheDocument();
});
