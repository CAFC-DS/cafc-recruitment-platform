import { useEffect, useState } from "react";
import axiosInstance from "../../axiosInstance";
import type { EligibilityResponse } from "./types";

// One request per player shared by the profile header and the GBE tab.
const pending = new Map<string, Promise<EligibilityResponse>>();

export const fetchEligibility = (playerId: string) => {
  let request = pending.get(playerId);
  if (!request) {
    request = axiosInstance
      .get<EligibilityResponse>(`/players/${encodeURIComponent(playerId)}/eligibility`)
      .then(({ data }) => data);
    request.catch(() => pending.delete(playerId));
    pending.set(playerId, request);
  }
  return request;
};

export const clearEligibilityCache = () => pending.clear();

export default function useEligibility(playerId: string, attempt = 0) {
  const [state, setState] = useState<EligibilityResponse | "error" | null>(null);
  useEffect(() => {
    let live = true;
    setState(null);
    if (!playerId) return;
    fetchEligibility(playerId)
      .then((data) => { if (live) setState(data); })
      .catch(() => { if (live) setState("error"); });
    return () => { live = false; };
  }, [playerId, attempt]);
  return state;
}
