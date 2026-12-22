import type { Eligibility } from "../components/eligibility/types";
/**
 * Player Lists Service
 *
 * Centralized API service for all player list operations.
 * Handles API calls, caching, and error handling.
 */
import axiosInstance from "../axiosInstance";
import { appendIntelFilters, type IntelListFilters } from "../utils/intelListFilters";
import type { CafcStyle, PhysicalScore } from "../components/player/PlayerDataScore";

// ========== Type Definitions ==========

export interface PlayerList {
  id: number;
  list_name: string;
  description: string | null;
  user_id: number;
  created_at: string;
  updated_at: string;
  created_by_username: string;
  created_by_firstname: string | null;
  created_by_lastname: string | null;
  player_count: number;
  avg_performance_score: number | null;
}

export interface ClubMove {
  from_club: string | null;
  to_club: string | null;
  last_old_club_appearance: string | null;
  first_new_club_appearance: string | null;
}

/** The CAFC Style export cells: score, position (and role where there is a choice), GI score or N/A. */
export const cafcStyleCells = (cafc?: CafcStyle | null): (string | number)[] =>
  cafc
    ? [cafc.value.toFixed(1), `${cafc.position}${cafc.roles > 1 ? ` · ${cafc.role}` : ""}`, cafc.gi ? cafc.gi.value.toFixed(1) : "N/A"]
    : ["N/A", "N/A", "N/A"];

/** The physical export cells: score, then Volume, High-intensity and Explosive parts; N/A without a score. */
export const physicalCells = (physical?: PhysicalScore | null): string[] => {
  if (!physical || physical.value == null) return ["N/A", "N/A", "N/A", "N/A"];
  const part = (key: string) => physical.parts.find((p) => p.key === key)?.value;
  const cell = (v?: number | null) => (v == null ? "N/A" : v.toFixed(1));
  return [cell(physical.value), cell(part("volume")), cell(part("high_intensity")), cell(part("explosive"))];
};

export interface ListDataScore {
  kind: "career" | "ch_index";
  cafc?: CafcStyle | null; // CAFC Style Score, as the profile shows it; null when the player has none
  physical?: PhysicalScore | null; // physical score, as the profile shows it; null when the player has no physical data
  value: number;
  band: number | null;
  band_name: string | null;
  position: string;
  season: string;
  seasons: number | null;
  min: number | null;
}

export interface PlayerInList {
  club_move?: ClubMove | null;
  data_score?: ListDataScore | null;
  /** GBE / ESC pills from FMDB; null or absent when no FMDB record is linked. */
  eligibility?: Eligibility | null;
  item_id: number;
  player_id: number | null;
  cafc_player_id: number | null;
  universal_id: string;
  display_order: number;
  notes: string | null;
  added_by: number;
  created_at: string;
  player_name: string;
  first_name: string | null;
  last_name: string | null;
  position: string | null;
  squad_name: string | null;
  age: number | null;
  added_by_username: string;
  stage: string;
  list_name?: string;
  list_id?: number | string;
  report_count: number;
  avg_performance_score: number | null;
  live_reports: number;
  video_reports: number;
  last_report_date?: string | null;
  intel_reports_count?: number;
  recent_squad_change?: {
    old_squad: string | null;
    new_squad: string | null;
    changed_at: string | null;
  } | null;
}

export interface ListWithPlayers extends PlayerList {
  players: PlayerInList[];
}

export interface PlayerListMembership {
  list_id: number;
  list_name: string;
  description: string | null;
  item_id: number;
  stage: string;
  added_at: string | null;
}

export interface BulkStageUpdateItem {
  item_id: number;
  // Canonical player identifiers — sent so the backend can resolve the current
  // item_id if the cached one is stale (e.g. player removed and re-added).
  player_id?: number | null;
  cafc_player_id?: number | null;
  stage: string;
  reason?: string;
  description?: string;
}

export interface BulkStageUpdateResponse {
  requested: number;
  updated: number;
  failed: number;
  failures: Array<{
    item_id: number | null;
    player_id?: number | null;
    cafc_player_id?: number | null;
    reason: string;
  }>;
}

export interface FavoriteDetails {
  favorited_at: string | null;
  favorited_by: string | null;
}

export interface FavoriteFlagResponse {
  is_favorite: boolean;
  favorite_details: FavoriteDetails | null;
}

export interface PlayerListFlags {
  favorite_details?: Record<string, FavoriteDetails>;
  favorites: string[];
  decisions: string[];
}

// ========== API Methods ==========

/**
 * Get shared favorite/decision markers for players on internal lists.
 * These are shared across every user with list access, not per-account.
 */
export const getPlayerListFlags = async (): Promise<PlayerListFlags> => {
  const response = await axiosInstance.get("/player-lists/flags");
  return response.data;
};

/**
 * Set the shared favorite marker for a player (visible to everyone with list access).
 */
export const setPlayerFavoriteFlag = async (
  universalId: string,
  isFavorite: boolean
): Promise<FavoriteFlagResponse> => {
  const response = await axiosInstance.put(
    `/player-lists/flags/${encodeURIComponent(universalId)}`,
    { is_favorite: isFavorite }
  );
  return response.data;
};

/**
 * Set the shared decision marker for a player (visible to everyone with list access).
 */
export const setPlayerDecisionFlag = async (
  universalId: string,
  isDecision: boolean
): Promise<boolean> => {
  const response = await axiosInstance.put(
    `/player-lists/flags/${encodeURIComponent(universalId)}`,
    { is_decision: isDecision }
  );
  return response.data.is_decision;
};

/**
 * Get all player lists (summary only)
 */
export const getAllPlayerLists = async (
  category: string = "first_team"
): Promise<PlayerList[]> => {
  const response = await axiosInstance.get("/player-lists", {
    params: { category },
  });
  return response.data.lists;
};


export const getCompetitionOptions = async (): Promise<string[]> => {
  const response = await axiosInstance.get("/leagues");
  return response.data.leagues || [];
};

export interface PlayerListFilters extends IntelListFilters {
  playerName?: string;
  position?: string;
  club?: string;
  competition?: string;
  minAge?: number;
  maxAge?: number;
  minScore?: number;
  maxScore?: number;
  minDataScore?: number;
  maxDataScore?: number;
  minStyleScore?: number;
  maxStyleScore?: number;
  minPhysicalScore?: number;
  maxPhysicalScore?: number;
  minReports?: number;
  maxReports?: number;
  stages?: string; // Comma-separated
  archivedReasons?: string; // Comma-separated
  initialReasons?: string; // Comma-separated
  recencyMonths?: number;
  addedFrom?: string; // YYYY-MM-DD, date added to the list (inclusive)
  addedTo?: string;
  includeArchivedReports?: boolean;
  includeFlagReports?: boolean;
  // Which shortlist to fetch: 'first_team' (default), 'emerging_talent_u21' or
  // 'emerging_talent_u18'. Omitted => backend defaults to first_team.
  category?: string;
}

/**
 * Get all player lists with complete player details (optimized single query)
 */
export const getAllListsWithDetails = async (
  filters?: PlayerListFilters,
  signal?: AbortSignal
): Promise<ListWithPlayers[]> => {
  const params = new URLSearchParams();

  if (filters) {
    if (filters.playerName) params.append("player_name", filters.playerName);
    if (filters.position) params.append("position", filters.position);
    if (filters.club) params.append("club", filters.club);
    if (filters.competition) params.append("competition", filters.competition);
    if (filters.minAge !== undefined) params.append("min_age", filters.minAge.toString());
    if (filters.maxAge !== undefined) params.append("max_age", filters.maxAge.toString());
    if (filters.minScore !== undefined) params.append("min_score", filters.minScore.toString());
    if (filters.maxScore !== undefined) params.append("max_score", filters.maxScore.toString());
    if (filters.minDataScore !== undefined) params.append("min_data_score", filters.minDataScore.toString());
    if (filters.maxDataScore !== undefined) params.append("max_data_score", filters.maxDataScore.toString());
    if (filters.minStyleScore !== undefined) params.append("min_style_score", filters.minStyleScore.toString());
    if (filters.maxStyleScore !== undefined) params.append("max_style_score", filters.maxStyleScore.toString());
    if (filters.minPhysicalScore !== undefined) params.append("min_physical_score", filters.minPhysicalScore.toString());
    if (filters.maxPhysicalScore !== undefined) params.append("max_physical_score", filters.maxPhysicalScore.toString());
    if (filters.minReports !== undefined) params.append("min_reports", filters.minReports.toString());
    if (filters.maxReports !== undefined) params.append("max_reports", filters.maxReports.toString());
    if (filters.stages) params.append("stages", filters.stages);
    if (filters.archivedReasons) params.append("archived_reasons", filters.archivedReasons);
    if (filters.initialReasons) params.append("initial_reasons", filters.initialReasons);
    if (filters.recencyMonths !== undefined) params.append("recency_months", filters.recencyMonths.toString());
    if (filters.addedFrom) params.append("added_from", filters.addedFrom);
    if (filters.addedTo) params.append("added_to", filters.addedTo);
    appendIntelFilters(params, filters);
    if (filters.includeArchivedReports !== undefined) params.append("include_archived", filters.includeArchivedReports.toString());
    if (filters.includeFlagReports !== undefined) params.append("include_flags", filters.includeFlagReports.toString());
    if (filters.category) params.append("category", filters.category);
  }

  const url = params.toString()
    ? `/player-lists/all-with-details?${params.toString()}`
    : "/player-lists/all-with-details";

  const response = await axiosInstance.get(url, { signal });
  return response.data.lists;
};

/**
 * Get a specific player list with player details
 */
export const getPlayerListDetails = async (
  listId: number,
  includeArchivedReports?: boolean,
  includeFlagReports?: boolean
): Promise<ListWithPlayers> => {
  const params = new URLSearchParams();
  if (includeArchivedReports !== undefined) {
    params.append("include_archived", includeArchivedReports.toString());
  }
  if (includeFlagReports !== undefined) {
    params.append("include_flags", includeFlagReports.toString());
  }

  const url = params.toString()
    ? `/player-lists/${listId}?${params.toString()}`
    : `/player-lists/${listId}`;

  const response = await axiosInstance.get(url);
  return response.data;
};

/**
 * Create a new player list
 */
export const createPlayerList = async (
  listName: string,
  description?: string,
  category: string = "first_team"
): Promise<{ message: string; list_id: number }> => {
  const response = await axiosInstance.post("/player-lists", {
    list_name: listName,
    description: description || null,
    list_category: category,
  });
  return response.data;
};

/**
 * Update an existing player list
 */
export const updatePlayerList = async (
  listId: number,
  listName: string,
  description?: string
): Promise<{ message: string }> => {
  const response = await axiosInstance.put(`/player-lists/${listId}`, {
    list_name: listName,
    description: description || null,
  });
  return response.data;
};

/**
 * Delete a player list
 */
export const deletePlayerList = async (listId: number): Promise<{ message: string }> => {
  const response = await axiosInstance.delete(`/player-lists/${listId}`);
  return response.data;
};

/**
 * Add a player to a list
 */
export const addPlayerToList = async (
  listId: number,
  universalId: string,
  reason: string,
  description?: string,
  stage: string = "Stage 1"
): Promise<{ message: string; item_id: number }> => {
  // Parse universal_id to get player_id or cafc_player_id
  let player_id = null;
  let cafc_player_id = null;

  if (universalId.startsWith("internal_")) {
    cafc_player_id = parseInt(universalId.replace("internal_", ""));
  } else if (universalId.startsWith("external_")) {
    player_id = parseInt(universalId.replace("external_", ""));
  }

  const response = await axiosInstance.post(`/player-lists/${listId}/players`, {
    player_id,
    cafc_player_id,
    stage,
    reason,
    description,
  });
  return response.data;
};

/**
 * Remove a player from a list
 */
export const removePlayerFromList = async (
  listId: number,
  itemId: number
): Promise<{ message: string }> => {
  const response = await axiosInstance.delete(`/player-lists/${listId}/players/${itemId}`);
  return response.data;
};

/** Move a player's membership from one list to another, preserving its stage. */
export const movePlayerBetweenLists = async (
  sourceListId: number,
  itemId: number,
  destinationListId: number
): Promise<{ message: string; destination_item_id: number; stage: string }> => {
  const response = await axiosInstance.post(
    `/player-lists/${sourceListId}/players/${itemId}/move`,
    { destination_list_id: destinationListId }
  );
  return response.data;
};

/**
 * Update a player's stage in a list
 */
export const updatePlayerStage = async (
  listId: number,
  itemId: number,
  stage: string,
  reason?: string,
  description?: string
): Promise<{ message: string; stage: string }> => {
  const response = await axiosInstance.put(`/player-lists/${listId}/players/${itemId}/stage`, {
    stage,
    reason,
    description,
  });
  return response.data;
};

/**
 * Bulk update player stages in a list
 */
export const bulkUpdatePlayerStages = async (
  listId: number,
  updates: BulkStageUpdateItem[]
): Promise<BulkStageUpdateResponse> => {
  const response = await axiosInstance.put(`/player-lists/${listId}/players/stage/bulk`, {
    updates,
  });
  return response.data;
};

/**
 * Reorder players in a list
 */
export const reorderPlayers = async (
  listId: number,
  newOrder: number[]
): Promise<{ message: string }> => {
  const response = await axiosInstance.put(`/player-lists/${listId}/reorder`, {
    new_order: newOrder,
  });
  return response.data;
};

/**
 * Get all lists a player belongs to
 */
export const getPlayerListMemberships = async (
  universalId: string
): Promise<PlayerListMembership[]> => {
  const response = await axiosInstance.get(`/players/${universalId}/lists`);
  return response.data.lists;
};

/**
 * Get list memberships for multiple players in a single batch query
 * This eliminates N+1 queries when displaying multi-list badges
 */
export const getBatchPlayerListMemberships = async (
  universalIds: string[],
  category: string = "first_team"
): Promise<Record<string, PlayerListMembership[]>> => {
  if (!universalIds || universalIds.length === 0) {
    return {};
  }
  const response = await axiosInstance.post(
    "/players/list-memberships/batch",
    universalIds,
    { params: { category } }
  );
  return response.data;
};

/**
 * Bulk add players to a list, each with their own reason
 */
export interface BulkAddPlayerError {
  universal_id: string | null;
  error: string;
}

export const bulkAddPlayersToList = async (
  listId: number,
  players: { universal_id: string; reason: string; description?: string; stage?: string }[]
): Promise<{ message: string; added: number; skipped: number; errors: BulkAddPlayerError[] }> => {
  const response = await axiosInstance.post(`/player-lists/${listId}/players/bulk`, {
    players,
  });
  return response.data;
};

/**
 * Bulk remove players from a list
 */
export const bulkRemovePlayersFromList = async (
  listId: number,
  itemIds: number[]
): Promise<{ message: string; removed: number }> => {
  const response = await axiosInstance.post(`/player-lists/${listId}/players/bulk-remove`, {
    item_ids: itemIds,
  });
  return response.data;
};

/**
 * Search for players (reuse existing search endpoint)
 */
export const searchPlayers = async (query: string): Promise<any[]> => {
  if (!query || query.trim().length < 2) {
    return [];
  }
  const response = await axiosInstance.get(`/players/search?query=${encodeURIComponent(query)}`);
  // Handle both old format (plain array) and new paginated format ({players, has_more})
  return Array.isArray(response.data) ? response.data : response.data?.players || [];
};

/**
 * Paginated player search for infinite scroll. Returns a page of results plus
 * whether more pages exist. Tolerates both the legacy plain-array response and
 * the paginated { players, has_more } response.
 */
export const searchPlayersPaginated = async (
  query: string,
  limit: number,
  offset: number
): Promise<{ players: any[]; has_more: boolean }> => {
  if (!query || query.trim().length < 2) {
    return { players: [], has_more: false };
  }
  const response = await axiosInstance.get(`/players/search`, {
    params: { query: query.trim(), limit, offset },
  });
  if (Array.isArray(response.data)) {
    return { players: response.data, has_more: false };
  }
  return {
    players: response.data?.players || [],
    has_more: response.data?.has_more || false,
  };
};

/**
 * Get valid reasons for stage changes
 */
export const getStageChangeReasons = async (
  stage: "stage1" | "archived"
): Promise<string[]> => {
  const response = await axiosInstance.get(`/stage-change-reasons?stage=${stage}`);
  return response.data.reasons;
};

/**
 * Get stage change history for a player in a list
 */
export const getPlayerStageHistory = async (
  listId: number,
  itemId: number
): Promise<any[]> => {
  const response = await axiosInstance.get(`/player-lists/${listId}/players/${itemId}/stage-history`);
  return response.data.history;
};

/**
 * Update the reason and description on an existing stage history record
 */
export const updateStageHistoryReason = async (
  listId: number,
  itemId: number,
  historyId: number,
  reason: string,
  description?: string
): Promise<{ message: string }> => {
  const response = await axiosInstance.put(
    `/player-lists/${listId}/players/${itemId}/stage-history/${historyId}`,
    { reason, description }
  );
  return response.data;
};

// ========== Export Utilities ==========

/**
 * Export players to CSV format
 */
export const exportPlayersToCSV = (players: PlayerInList[], filename: string = "players.csv"): void => {
  // Define CSV headers
  const headers = [
    "Player Name",
    "Age",
    "Position",
    "Club",
    "Stage",
    "Avg Score",
    "Data Score",
    "Data Score Type",
    "CAFC Style Score",
    "CAFC Style Role",
    "CAFC Style Score with GI",
    "Physical",
    "Physical Volume",
    "Physical High-intensity",
    "Physical Explosive",
    "Reports",
    "Live Reports",
    "Video Reports",
    "Intel Reports",
    "Last Report Date",
  ];

  // Build CSV rows
  const rows = players.map((player) => [
    player.player_name,
    player.age || "N/A",
    player.position || "Unknown",
    player.squad_name || "Unknown",
    player.stage,
    player.avg_performance_score?.toFixed(1) || "N/A",
    player.data_score ? Math.round(player.data_score.value) : "N/A",
    player.data_score ? (player.data_score.kind === "career" ? "Career" : "CH index") : "N/A",
    ...cafcStyleCells(player.data_score?.cafc),
    ...physicalCells(player.data_score?.physical),
    player.report_count,
    player.live_reports,
    player.video_reports,
    player.intel_reports_count || 0,
    player.last_report_date
      ? new Date(player.last_report_date).toLocaleDateString("en-GB")
      : "N/A",
  ]);

  // Combine headers and rows
  const csvContent = [
    headers.join(","),
    ...rows.map((row) => row.map((cell) => `"${cell}"`).join(",")),
  ].join("\n");

  // Create blob and download
  const blob = new Blob([csvContent], { type: "text/csv;charset=utf-8;" });
  const link = document.createElement("a");
  const url = URL.createObjectURL(blob);

  link.setAttribute("href", url);
  link.setAttribute("download", filename);
  link.style.visibility = "hidden";

  document.body.appendChild(link);
  link.click();
  document.body.removeChild(link);
};

/**
 * Export a player list to CSV
 */
export const exportListToCSV = async (listId: number): Promise<void> => {
  const list = await getPlayerListDetails(listId);
  const filename = `${list.list_name.replace(/[^a-z0-9]/gi, "_").toLowerCase()}.csv`;
  exportPlayersToCSV(list.players, filename);
};
