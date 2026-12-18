import React from "react";
import EligibilityPills from "../eligibility/EligibilityPills";
import useEligibility from "../eligibility/useEligibility";

/** The GBE and ESC pills in the profile header. Quiet when FMDB has nothing for the player or fails. */
export default function PlayerEligibility({ playerId }: { playerId: string }) {
  const state = useEligibility(playerId);
  if (!state || state === "error" || !state.available || !state.fmdb) return null;
  const { gbe, esc } = state.fmdb;
  if (!gbe && !esc) return null;
  return (
    <div className="info-row profile-eligibility">
      <span className="info-label">Eligibility</span>
      <EligibilityPills gbe={gbe} esc={esc} />
    </div>
  );
}
