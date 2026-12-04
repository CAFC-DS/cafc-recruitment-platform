import React from "react";
import { render, screen, fireEvent } from "@testing-library/react";
import ZeroAttributeWarningModal from "./ZeroAttributeWarningModal";

const items = [
  { label: "Bob Smith · LCB(2)", zeros: ["Tackling", "Composure"] },
  { label: "Ade Okafor · CF", zeros: ["Heading"] },
];

const renderModal = (overrides = {}) => {
  const onConfirm = jest.fn();
  const onCancel = jest.fn();
  render(
    <ZeroAttributeWarningModal
      show
      title="Submit 3 reports?"
      intro="2 of these reports have attributes graded 0:"
      items={items}
      confirmLabel="Submit anyway"
      cancelLabel="Go back and fix"
      onConfirm={onConfirm}
      onCancel={onCancel}
      {...overrides}
    />,
  );
  return { onConfirm, onCancel };
};

describe("ZeroAttributeWarningModal", () => {
  it("names each report and its 0-graded attributes", () => {
    renderModal();
    expect(screen.getByText("Submit 3 reports?")).toBeInTheDocument();
    expect(screen.getByText("Bob Smith · LCB(2)")).toBeInTheDocument();
    expect(screen.getByText("Ade Okafor · CF")).toBeInTheDocument();
    ["Tackling", "Composure", "Heading"].forEach((attr) =>
      expect(screen.getByText(attr)).toBeInTheDocument(),
    );
  });

  it("hides the report label when there is only one report", () => {
    renderModal({ items: [items[0]] });
    expect(screen.queryByText("Bob Smith · LCB(2)")).not.toBeInTheDocument();
    expect(screen.getByText("Tackling")).toBeInTheDocument();
  });

  it("calls onConfirm and onCancel from the buttons", () => {
    const { onConfirm, onCancel } = renderModal();
    fireEvent.click(screen.getByText("Submit anyway"));
    expect(onConfirm).toHaveBeenCalledTimes(1);
    fireEvent.click(screen.getByText("Go back and fix"));
    expect(onCancel).toHaveBeenCalledTimes(1);
  });
});
