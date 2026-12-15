import React from "react";
import { render, screen } from "@testing-library/react";
import "@testing-library/jest-dom";
import IntelCardFacts from "./IntelCardFacts";
import IntelReportContent, { IntelReportDetails } from "./IntelReportContent";

const deal = { potential_deal_types: ["loan", "permanent"], confirmed_contract_expiry: "2027-06-30" };

test("a general note card shows no deal types or contract, on either page", () => {
  for (const referenceDetails of [false, true]) {
    const { container, unmount } = render(<IntelCardFacts report={{ intel_type: "general_note", ...deal }} referenceDetails={referenceDetails} />);
    expect(container).toBeEmptyDOMElement();
    unmount();
  }
});

test("player information cards keep their deal types and contract", () => {
  render(<IntelCardFacts report={{ intel_type: "player_information", ...deal }} />);
  expect(screen.getByText("Deal Types:").parentElement).toHaveTextContent("Deal Types: Loan, Permanent");
  expect(screen.getByText("Contract Expiry:").parentElement).toHaveTextContent("Contract Expiry: 30/06/2027");
});

test("reference forms are unchanged: relationship on the Intel page, deal lines on the profile", () => {
  const ref = { intel_type: "reference_form", relationship_to_player: ["Former coach"], length_of_relationship: "3 years", ...deal };
  const { unmount } = render(<IntelCardFacts report={ref} referenceDetails />);
  expect(screen.getByText("Relationship:").parentElement).toHaveTextContent("Relationship: Former coach");
  expect(screen.getByText("Length:").parentElement).toHaveTextContent("Length: 3 years");
  expect(screen.queryByText("Deal Types:")).not.toBeInTheDocument();
  unmount();
  render(<IntelCardFacts report={ref} />);
  expect(screen.getByText("Deal Types:").parentElement).toHaveTextContent("Deal Types: Loan, Permanent");
});

test("the opened general note (and so its PDF) has no deal or contract sections", () => {
  const note = {
    id: 1, player_name: "Test Player", intel_type: "general_note", created_at: "2026-12-01",
    date_of_information: "2026-11-30", notes: "Seen at training.", contact_name: "A Contact",
    ...deal, contract_options: "Option year", transfer_fee: 100000,
  } as unknown as IntelReportDetails;
  render(<IntelReportContent intel={note} />);
  expect(screen.getByText("Seen at training.")).toBeInTheDocument();
  for (const text of ["Contract Information", "Deal Information", "Potential Deal Types:", "Contract Expiry:", "Contract Options:"]) {
    expect(screen.queryByText(text)).not.toBeInTheDocument();
  }
});
