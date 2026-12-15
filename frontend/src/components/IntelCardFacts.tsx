import React from "react";
import { formatDealType } from "./IntelReportContent";

export interface IntelCardFactsReport {
  intel_type?: string | null;
  potential_deal_types?: string[] | null;
  confirmed_contract_expiry?: string | null;
  relationship_to_player?: string[] | null;
  length_of_relationship?: string | null;
}

const lineStyle = { fontSize: "0.75rem", lineHeight: "1.2" };

const formatDealTypes = (dealTypes?: string[] | null) =>
  dealTypes?.length ? dealTypes.map(formatDealType).join(", ") : "Not specified";

/**
 * The two short facts on an intel card. A general note has no deal or
 * contract, so it shows neither. A reference form shows its relationship
 * instead when `referenceDetails` is set (the Intel page); otherwise it keeps
 * the deal and contract lines, as the profile always has.
 */
const IntelCardFacts: React.FC<{ report: IntelCardFactsReport; referenceDetails?: boolean }> = ({ report, referenceDetails = false }) => {
  if (report.intel_type === "general_note") return null;
  const asReference = referenceDetails && report.intel_type === "reference_form";
  const first = asReference
    ? report.relationship_to_player?.length ? report.relationship_to_player.join(", ") : "—"
    : formatDealTypes(report.potential_deal_types);
  const contract = report.confirmed_contract_expiry
    ? new Date(report.confirmed_contract_expiry).toLocaleDateString("en-GB")
    : "—";
  return (
    <div>
      <small className="text-muted d-block mb-1" style={lineStyle}>
        <span className="fw-semibold">{asReference ? "Relationship:" : "Deal Types:"}</span> {first}
      </small>
      <small className="text-muted d-block" style={lineStyle}>
        <span className="fw-semibold">{asReference ? "Length:" : "Contract Expiry:"}</span>{" "}
        {asReference ? report.length_of_relationship || "—" : contract}
      </small>
    </div>
  );
};

export default IntelCardFacts;
