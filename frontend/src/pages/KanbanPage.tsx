import { EMPTY_INTEL_FILTERS, pickIntelFilters } from "../utils/intelListFilters";
/**
 * KanbanPage Component - REDESIGNED
 *
 * Clean Kanban view for player lists with:
 * - Stage-based columns (Stage 1-5) spanning full width
 * - List selection with toggle pills
 * - Drag & drop stage changes
 * - Batch save mode for stage changes
 * - Better empty states
 * - Optimized data fetching
 */

import { ACTIVE_STAGES, emptyStageCounts } from "../constants/stages";
import React, { useState, useEffect, useRef, useMemo, useCallback } from "react";
import {
  Container,
  Button,
  Alert,
  Form,
  ListGroup,
  Modal,
  Badge,
  Spinner,
  ProgressBar,
  Dropdown,
} from "react-bootstrap";
import { useNavigate } from "react-router-dom";
import { usePersistentIdSet, usePersistentState } from "../hooks/usePersistentState";
import { useCurrentUser } from "../hooks/useCurrentUser";
import { usePlayerLists } from "../hooks/usePlayerLists";
import KanbanBoard from "../components/Kanban/KanbanBoard";
import { PlayerList } from "../components/Kanban/KanbanColumn";
import { PlayerInList } from "../components/Kanban/PlayerKanbanCard";
import EmptyState from "../components/PlayerLists/EmptyState";
import { AdvancedFilters, PlayerListFilters as AdvancedFiltersType } from "../components/PlayerLists/AdvancedFilters";
import { PitchViewListSelector } from "../components/PlayerLists/PitchViewListSelector";
import PlayerNotesModal from "../components/PlayerLists/PlayerNotesModal";
import StageChangeReasonModal from "../components/PlayerLists/StageChangeReasonModal";
import StageHistoryModal from "../components/PlayerLists/StageHistoryModal";
import { getPlayerNotes, setPlayerNotes } from "../utils/playerListPreferences";
import { useTheme } from "../contexts/ThemeContext";
import {
  createPlayerList,
  updatePlayerList,
  deletePlayerList,
  addPlayerToList,
  bulkRemovePlayersFromList,
  bulkUpdatePlayerStages,
  updatePlayerStage,
  searchPlayersPaginated,
  exportPlayersToCSV,
  getBatchPlayerListMemberships,
  getStageChangeReasons,
  getPlayerStageHistory,
  getCompetitionOptions,
  getPlayerListFlags,
  setPlayerFavoriteFlag,
  setPlayerDecisionFlag,
  FavoriteDetails,
  PlayerListMembership,
  PlayerListFilters,
} from "../services/playerListsService";
import {
  colors,
  borderRadius,
  buttonStyles,
  badgeStyles,
} from "../styles/playerLists.theme";

interface PlayerSearchResult {
  player_id: number;
  cafc_player_id: number | null;
  player_name: string;
  position: string | null;
  squad_name: string | null;
  age: number | null;
  universal_id: string;
}

interface KanbanPageProps {
  // Which shortlist this board renders. Defaults to first-team; the
  // emerging-talent wrappers pass 'emerging_talent_u21' / 'emerging_talent_u18'.
  category?: string;
  // Where the "List view" switch navigates (category-aware so the
  // emerging-talent section stays within its own routes).
  listPath?: string;
  // Header customisation (the emerging-talent wrappers pass a title and render
  // the U21/U18 toggle in the header accessory slot).
  headerTitle?: string;
  headerCopy?: string;
  headerAccessory?: React.ReactNode;
}

const KanbanPage: React.FC<KanbanPageProps> = ({
  category = "first_team",
  listPath = "/lists/internal",
  headerTitle = "Internal Lists - Kanban",
  headerCopy = "Manage Charlton recruitment lists in kanban format without changing the existing workflow.",
  headerAccessory = null,
}) => {
  const navigate = useNavigate();
  const { theme } = useTheme();
  const { user: currentUser, loading: userLoading, canAccessLists } = useCurrentUser();

  // Advanced Filters State
  const [showFilters, setShowFilters] = usePersistentState(`lists:${category}:showFilters`, false);
  const [filters, setFilters] = usePersistentState<AdvancedFiltersType>(`lists:${category}:filters`, {
    playerName: "",
    position: "",
    club: "",
    competition: [],
    minScore: "",
    maxScore: "",
    minDataScore: "",
    maxDataScore: "",
    minStyleScore: "",
    maxStyleScore: "",
    minPhysicalScore: "",
    maxPhysicalScore: "",
    minAge: "",
    maxAge: "",
    minReports: "",
    maxReports: "",
    stages: [],
    archivedReasons: [],
    initialReasons: [],
    recencyMonths: "",
    addedFrom: "",
    addedTo: "",
    ...EMPTY_INTEL_FILTERS,
  });

  // Debounced filters for API. Seed with the category so the very first fetch is
  // scoped correctly (otherwise it would briefly load first_team data).
  const [debouncedFilters, setDebouncedFilters] = useState<PlayerListFilters>({ category });

  // Use the custom hook for data fetching
  const { lists, loading, error: fetchError, refetch } = usePlayerLists(debouncedFilters);

  // Local error state
  const [error, setError] = useState<string | null>(null);

  // Filter states
  const [visibleListIds, setVisibleListIds] = usePersistentIdSet(`lists:${category}:visibleListIds`);
  // Saved selections can name a list that has since been deleted.
  useEffect(() => {
    if (loading || fetchError || lists.length === 0) return;
    const available = new Set(lists.map((list) => list.id));
    setVisibleListIds((previous) => {
      const kept = Array.from(previous).filter((id) => available.has(id));
      return kept.length === previous.size ? previous : new Set(kept);
    });
  }, [lists, loading, fetchError, setVisibleListIds]);

  const [showArchived, setShowArchived] = usePersistentState(`lists:${category}:showArchived`, false);
  const [includeArchivedReports, setIncludeArchivedReports] = usePersistentState(`lists:${category}:includeArchivedReports`, false);
  const [includeFlagReports, setIncludeFlagReports] = usePersistentState(`lists:${category}:includeFlagReports`, false);
  const [competitionOptions, setCompetitionOptions] = useState<string[]>([]);

  // Pitch view expanded toggle
  const [pitchViewExpanded, setPitchViewExpanded] = usePersistentState(`lists:${category}:pitchViewExpanded`, false);

  // Sort state
  type SortField = "name" | "age" | "club" | "stage" | "score" | "reports" | "favorites" | "decisions";
  const [sortField, setSortField] = usePersistentState<SortField>(`lists:${category}:kanban:sortField`, "name");
  const [sortDirection, setSortDirection] = usePersistentState<"asc" | "desc">(`lists:${category}:kanban:sortDirection`, "asc");

  // Batch save mode for stage changes and removals
  const [pendingStageChanges, setPendingStageChanges] = useState<Map<number, { fromStage: string; toStage: string; listId: number }>>(new Map());
  const [pendingRemovals, setPendingRemovals] = useState<Map<number, number>>(new Map()); // itemId -> listId
  const [savingChanges, setSavingChanges] = useState(false);
  const [saveProgress, setSaveProgress] = useState<{
    state: "idle" | "saving" | "refetching" | "success" | "error";
    currentStep: number;
    totalSteps: number;
    savedCount: number;
    failedCount: number;
    message: string;
  }>({
    state: "idle",
    currentStep: 0,
    totalSteps: 0,
    savedCount: 0,
    failedCount: 0,
    message: "",
  });

  // Batch list memberships (for MultiListBadges performance)
  const [batchMemberships, setBatchMemberships] = useState<Record<string, PlayerListMembership[]>>({});
  const [loadingMemberships, setLoadingMemberships] = useState(false);

  // Modals
  const [showListModal, setShowListModal] = useState(false);
  const [editingList, setEditingList] = useState<PlayerList | null>(null);
  const [listName, setListName] = useState("");
  const [listDescription, setListDescription] = useState("");
  const [savingList, setSavingList] = useState(false);

  // Add player modal
  const [showAddPlayerModal, setShowAddPlayerModal] = useState(false);
  const [currentListId, setCurrentListId] = useState<number | null>(null);
  const [playerSearchQuery, setPlayerSearchQuery] = useState("");
  const [playerSearchResults, setPlayerSearchResults] = useState<PlayerSearchResult[]>([]);
  const [searchingPlayers, setSearchingPlayers] = useState(false);
  // Infinite scroll pagination for the add-player search
  const [playerSearchOffset, setPlayerSearchOffset] = useState(0);
  const [hasMorePlayerResults, setHasMorePlayerResults] = useState(false);
  const [loadingMorePlayers, setLoadingMorePlayers] = useState(false);
  const currentPlayerSearchQueryRef = useRef<string>("");
  const playerSearchObserverRef = useRef<IntersectionObserver | null>(null);
  const PLAYER_SEARCH_PAGE_SIZE = 20;
  const [addingPlayer, setAddingPlayer] = useState(false);
  const searchTimeoutRef = useRef<NodeJS.Timeout | null>(null);

  // Remove player state
  const [removingPlayerId, setRemovingPlayerId] = useState<number | null>(null);

  // Notes and favorites state
  const [showNotesModal, setShowNotesModal] = useState(false);
  const [selectedPlayerForNotes, setSelectedPlayerForNotes] = useState<{
    universalId: string;
    name: string;
  } | null>(null);
  const [playerFavorites, setPlayerFavorites] = useState<Set<string>>(new Set());
  const [favoriteDetails, setFavoriteDetails] = useState<Record<string, FavoriteDetails>>({});
  const [playerDecisions, setPlayerDecisions] = useState<Set<string>>(new Set());

  // Stage change reason modal state
  const [showStageReasonModal, setShowStageReasonModal] = useState(false);
  const [stageReasonModalData, setStageReasonModalData] = useState<{
    playerName: string;
    targetStage: "Stage 1" | "Archived";
    itemId: number;
    oldStage: string;
    listId: number;
  } | null>(null);
  const [stage1ReasonOptions, setStage1ReasonOptions] = useState<string[]>([]);
  const [archivedReasonOptions, setArchivedReasonOptions] = useState<string[]>([]);
  const [loadingReasons, setLoadingReasons] = useState(false);

  // Stage history modal state
  const [showHistoryModal, setShowHistoryModal] = useState(false);
  const [historyModalData, setHistoryModalData] = useState<{
    listId: number;
    itemId: number;
    playerName: string;
  } | null>(null);

  // Archive info cache for popover
  const [archiveInfoCache, setArchiveInfoCache] = useState<{
    [key: string]: {
      reason: string;
      date: string | null;
      changedBy: string;
      previousStage: string | null;
    } | null;
  }>({});

  // Temporary player selection for add modal
  const [tempSelectedPlayer, setTempSelectedPlayer] = useState<PlayerSearchResult | null>(null);

  // Permission check - redirect if unauthorized
  useEffect(() => {
    if (!userLoading && !canAccessLists) {
      navigate("/");
    }
  }, [userLoading, canAccessLists, navigate]);

  // Fetch stage change reasons on mount
  useEffect(() => {
    const fetchReasons = async () => {
      setLoadingReasons(true);
      try {
        const [stage1, archived] = await Promise.all([
          getStageChangeReasons("stage1"),
          getStageChangeReasons("archived"),
        ]);
        setStage1ReasonOptions(stage1);
        setArchivedReasonOptions(archived);
      } catch (err) {
        console.error("Error fetching stage change reasons:", err);
      } finally {
        setLoadingReasons(false);
      }
    };
    fetchReasons();
  }, []);

  useEffect(() => {
    const fetchDropdownOptions = async () => {
      try {
        const competitions = await getCompetitionOptions();
        setCompetitionOptions(competitions);
      } catch (err) {
        console.error("Error fetching competition options:", err);
      }
    };

    fetchDropdownOptions();
  }, []);

  // Don't auto-select lists - let user choose
  // useEffect removed - lists start deselected

  // Merge fetch error with local error
  useEffect(() => {
    if (fetchError) {
      setError(fetchError);
    }
  }, [fetchError]);

  // Debounce filters (500ms delay like scouting page)
  useEffect(() => {
    const timer = setTimeout(() => {
      const apiFilters: PlayerListFilters = pickIntelFilters(filters);

      if (filters.playerName) apiFilters.playerName = filters.playerName;
      if (filters.position) apiFilters.position = filters.position;
      if (filters.club) apiFilters.club = filters.club;
      if (filters.competition.length > 0) apiFilters.competition = filters.competition.join(",");
      if (filters.minAge) apiFilters.minAge = parseInt(filters.minAge);
      if (filters.maxAge) apiFilters.maxAge = parseInt(filters.maxAge);
      if (filters.minReports) apiFilters.minReports = parseInt(filters.minReports);
      if (filters.maxReports) apiFilters.maxReports = parseInt(filters.maxReports);
      if (filters.recencyMonths) apiFilters.recencyMonths = parseInt(filters.recencyMonths);
      if (filters.addedFrom) apiFilters.addedFrom = filters.addedFrom;
      if (filters.addedTo) apiFilters.addedTo = filters.addedTo;

      if (filters.minScore) apiFilters.minScore = parseFloat(filters.minScore);
      if (filters.maxScore) apiFilters.maxScore = parseFloat(filters.maxScore);
      if (filters.minDataScore) apiFilters.minDataScore = parseFloat(filters.minDataScore);
      if (filters.maxDataScore) apiFilters.maxDataScore = parseFloat(filters.maxDataScore);
      if (filters.minStyleScore) apiFilters.minStyleScore = parseFloat(filters.minStyleScore);
      if (filters.maxStyleScore) apiFilters.maxStyleScore = parseFloat(filters.maxStyleScore);
      if (filters.minPhysicalScore) apiFilters.minPhysicalScore = parseFloat(filters.minPhysicalScore);
      if (filters.maxPhysicalScore) apiFilters.maxPhysicalScore = parseFloat(filters.maxPhysicalScore);

      // Handle stages array
      if (filters.stages.length > 0) {
        apiFilters.stages = filters.stages.join(",");
      }

      // Handle archived/initial reason arrays
      if (filters.archivedReasons.length > 0) {
        apiFilters.archivedReasons = filters.archivedReasons.join(",");
      }
      if (filters.initialReasons.length > 0) {
        apiFilters.initialReasons = filters.initialReasons.join(",");
      }

      // Include archived reports in counts
      apiFilters.includeArchivedReports = includeArchivedReports;

      // Include flag reports in counts
      apiFilters.includeFlagReports = includeFlagReports;

      // Which shortlist to fetch (first team vs emerging talent U21/U18)
      apiFilters.category = category;

      setDebouncedFilters(apiFilters);
    }, 500);

    return () => clearTimeout(timer);
  }, [filters, includeArchivedReports, includeFlagReports, category]);

  // Filter handlers
  const handleFilterChange = useCallback((newFilters: Partial<AdvancedFiltersType>) => {
    setFilters((prev) => ({ ...prev, ...newFilters }));
  }, [setFilters]);

  const handleClearFilters = useCallback(() => {
    setFilters({
      playerName: "",
      position: "",
      club: "",
      competition: [],
      minScore: "",
      maxScore: "",
      minDataScore: "",
      maxDataScore: "",
      minStyleScore: "",
      maxStyleScore: "",
    minPhysicalScore: "",
    maxPhysicalScore: "",
      minAge: "",
      maxAge: "",
      minReports: "",
      maxReports: "",
      stages: [],
      archivedReasons: [],
      initialReasons: [],
      recencyMonths: "",
      addedFrom: "",
      addedTo: "",
      ...EMPTY_INTEL_FILTERS,
    });
    setShowArchived(false);
  }, [setFilters, setShowArchived]);

  // Get visible lists
  const visibleLists = useMemo(() => {
    return lists.filter((list) => visibleListIds.has(list.id));
  }, [lists, visibleListIds]);

  // For backwards compatibility, use first visible list as "current" for certain operations
  const currentList = useMemo(() => {
    return visibleLists.length === 1 ? visibleLists[0] : null;
  }, [visibleLists]);

  /**
   * Transform lists into stage-based columns
   * Only show columns for stages selected in the filter (or all if no filter)
   */
  const stageColumns = useMemo(() => {
    // Determine which stages to show
    const stagesToShow = filters.stages.length > 0
      ? filters.stages
      : [...ACTIVE_STAGES, ...(showArchived ? ["Archived"] : [])];

    // Initialize stages object with only the stages to show
    const stages: Record<string, PlayerInList[]> = {};
    stagesToShow.forEach(stage => {
      stages[stage] = [];
    });

    lists.forEach((list) => {
      // Skip lists that are not visible
      if (!visibleListIds.has(list.id)) return;

      list.players.forEach((player) => {
        // Filter out players with pending removals (optimistic update)
        if (pendingRemovals.has(player.item_id)) {
          return;
        }

        // Check if this player has a pending stage change (optimistic update)
        const pendingChange = pendingStageChanges.get(player.item_id);
        const stage = pendingChange ? pendingChange.toStage : (player.stage || "Stage 1");

        const stageArray = stages[stage as keyof typeof stages];
        if (stageArray) {
          stageArray.push({
            ...player,
            list_id: list.id,
            list_name: list.list_name,
          });
        }
      });
    });

    // Sort players within each stage
    const sortPlayers = (players: PlayerInList[]) => {
      return [...players].sort((a, b) => {
        let aVal: any;
        let bVal: any;

        switch (sortField) {
          case "name":
            aVal = a.player_name?.toLowerCase() || "";
            bVal = b.player_name?.toLowerCase() || "";
            break;
          case "age":
            aVal = a.age || 0;
            bVal = b.age || 0;
            break;
          case "club":
            aVal = a.squad_name?.toLowerCase() || "";
            bVal = b.squad_name?.toLowerCase() || "";
            break;
          case "stage":
            aVal = a.stage?.toLowerCase() || "";
            bVal = b.stage?.toLowerCase() || "";
            break;
          case "score":
            aVal = a.avg_performance_score || 0;
            bVal = b.avg_performance_score || 0;
            break;
          case "reports":
            aVal = a.report_count || 0;
            bVal = b.report_count || 0;
            break;
          case "favorites":
            aVal = playerFavorites.has(a.universal_id) ? 1 : 0;
            bVal = playerFavorites.has(b.universal_id) ? 1 : 0;
            break;
          case "decisions":
            aVal = playerDecisions.has(a.universal_id) ? 1 : 0;
            bVal = playerDecisions.has(b.universal_id) ? 1 : 0;
            break;
          default:
            return 0;
        }

        if (aVal < bVal) return sortDirection === "asc" ? -1 : 1;
        if (aVal > bVal) return sortDirection === "asc" ? 1 : -1;
        return 0;
      });
    };

    // Convert to array format for KanbanBoard
    return Object.entries(stages).map(([stageName, players]) => ({
      id: stageName,
      list_name: stageName,
      description: null,
      user_id: 0,
      created_at: "",
      updated_at: "",
      created_by_username: "",
      created_by_firstname: null,
      created_by_lastname: null,
      player_count: players.length,
      avg_performance_score:
        players.length > 0
          ? players.reduce((sum, p) => sum + (p.avg_performance_score || 0), 0) /
            players.filter((p) => p.avg_performance_score).length
          : null,
      players: sortPlayers(players),
    }));
  }, [lists, visibleListIds, pendingStageChanges, pendingRemovals, showArchived, filters.stages, sortField, sortDirection, playerFavorites, playerDecisions]);

  const stageCounts = useMemo(() => {
    const counts: Record<string, number> = emptyStageCounts();

    visibleLists.forEach((list) => {
      list.players.forEach((player) => {
        if (pendingRemovals.has(player.item_id)) {
          return;
        }

        const pendingChange = pendingStageChanges.get(player.item_id);
        const stage = pendingChange ? pendingChange.toStage : (player.stage || "Stage 1");
        if (stage in counts) {
          counts[stage] += 1;
        }
      });
    });

    return counts;
  }, [visibleLists, pendingStageChanges, pendingRemovals]);

  /**
   * Fetch batch memberships when stage columns change
   * This eliminates N+1 queries - one batch request instead of one per player
   */
  useEffect(() => {
    const fetchBatchMemberships = async () => {
      // Collect all unique universal_ids from all stage columns
      const allUniversalIds = new Set<string>();
      stageColumns.forEach((column) => {
        column.players.forEach((player) => {
          allUniversalIds.add(player.universal_id);
        });
      });

      if (allUniversalIds.size === 0) {
        setBatchMemberships({});
        return;
      }

      try {
        setLoadingMemberships(true);
        const universalIdsArray = Array.from(allUniversalIds);
        const memberships = await getBatchPlayerListMemberships(universalIdsArray, category);
        setBatchMemberships(memberships);
      } catch (err) {
        console.error("Error fetching batch memberships:", err);
        setBatchMemberships({});
      } finally {
        setLoadingMemberships(false);
      }
    };

    fetchBatchMemberships();
  }, [stageColumns, category]);

  /**
   * Toggle list visibility
   */
  const toggleListVisibility = (listId: number) => {
    setVisibleListIds((prev) => {
      const newSet = new Set(prev);
      if (newSet.has(listId)) {
        newSet.delete(listId);
      } else {
        newSet.add(listId);
      }
      return newSet;
    });
  };

  /**
   * Toggle all lists
   */
  const toggleAllLists = (visible: boolean) => {
    if (visible) {
      const allListIds = new Set(lists.map((list) => list.id));
      setVisibleListIds(allListIds);
    } else {
      setVisibleListIds(new Set());
    }
  };

  /**
   * Create or update list
   */
  const handleSaveList = async () => {
    if (!listName.trim()) {
      setError("List name is required");
      return;
    }

    try {
      setSavingList(true);
      setError(null);

      if (editingList) {
        // Cast to number since stage columns can't be edited (id is always number for real lists)
        await updatePlayerList(Number(editingList.id), listName, listDescription);
      } else {
        await createPlayerList(listName, listDescription, category);
      }

      await refetch();

      setShowListModal(false);
      setEditingList(null);
      setListName("");
      setListDescription("");
    } catch (err: any) {
      console.error("Error saving list:", err);
      setError(err.response?.data?.detail || "Failed to save list. Please try again.");
    } finally {
      setSavingList(false);
    }
  };

  /**
   * Open create modal
   */
  const openCreateModal = () => {
    setEditingList(null);
    setListName("");
    setListDescription("");
    setShowListModal(true);
  };

  /**
   * Open edit modal
   */
  const openEditModal = (list: PlayerList) => {
    setEditingList(list);
    setListName(list.list_name);
    setListDescription(list.description || "");
    setShowListModal(true);
  };

  /**
   * Delete a list
   */
  const handleDeleteList = async (listId: number | string) => {
    if (typeof listId !== "number") return; // Can't delete stage columns

    if (!window.confirm("Are you sure you want to delete this list?")) {
      return;
    }

    try {
      setError(null);
      await deletePlayerList(listId);

      // Remove the deleted list from visible lists
      setVisibleListIds((prev) => {
        const newSet = new Set(prev);
        newSet.delete(listId);
        return newSet;
      });

      await refetch();
    } catch (err: any) {
      console.error("Error deleting list:", err);
      setError(err.response?.data?.detail || "Failed to delete list.");
    }
  };

  /**
   * Export players to CSV
   */
  const handleExport = () => {
    // Get all players from visible lists
    const allPlayers: any[] = [];
    stageColumns.forEach((column) => {
      column.players.forEach((player) => {
        allPlayers.push(player);
      });
    });

    if (allPlayers.length === 0) {
      alert("No players to export");
      return;
    }

    const listNames = lists
      .filter((list) => visibleListIds.has(list.id))
      .map((list) => list.list_name)
      .join("_");

    exportPlayersToCSV(allPlayers, `${listNames || "players"}.csv`);
  };

  /**
   * Search for players with debounce
   */
  const handlePlayerSearch = async (query: string) => {
    const trimmed = query.trim();
    if (!trimmed) {
      setPlayerSearchResults([]);
      setHasMorePlayerResults(false);
      setPlayerSearchOffset(0);
      return;
    }

    currentPlayerSearchQueryRef.current = trimmed;
    try {
      setSearchingPlayers(true);
      const { players, has_more } = await searchPlayersPaginated(
        trimmed,
        PLAYER_SEARCH_PAGE_SIZE,
        0
      );
      // Ignore stale responses if the query changed during the request
      if (currentPlayerSearchQueryRef.current !== trimmed) return;
      setPlayerSearchResults(players);
      setHasMorePlayerResults(has_more);
      setPlayerSearchOffset(0);
    } catch (err) {
      console.error("Error searching players:", err);
      setPlayerSearchResults([]);
      setHasMorePlayerResults(false);
    } finally {
      setSearchingPlayers(false);
    }
  };

  // Load the next page of player search results (infinite scroll)
  const loadMorePlayerResults = useCallback(async () => {
    if (loadingMorePlayers || !hasMorePlayerResults) return;
    const query = currentPlayerSearchQueryRef.current;
    if (!query) return;

    setLoadingMorePlayers(true);
    const nextOffset = playerSearchOffset + PLAYER_SEARCH_PAGE_SIZE;
    try {
      const { players, has_more } = await searchPlayersPaginated(
        query,
        PLAYER_SEARCH_PAGE_SIZE,
        nextOffset
      );
      if (currentPlayerSearchQueryRef.current !== query) return;
      setPlayerSearchResults((prev) => [...prev, ...players]);
      setHasMorePlayerResults(has_more);
      setPlayerSearchOffset(nextOffset);
    } catch (err) {
      console.error("Error loading more players:", err);
    } finally {
      setLoadingMorePlayers(false);
    }
  }, [loadingMorePlayers, hasMorePlayerResults, playerSearchOffset]);

  // Attach an IntersectionObserver to the last result so scrolling loads more
  const lastPlayerResultRef = useCallback(
    (node: HTMLElement | null) => {
      if (loadingMorePlayers) return;
      if (playerSearchObserverRef.current) playerSearchObserverRef.current.disconnect();
      playerSearchObserverRef.current = new IntersectionObserver((entries) => {
        if (entries[0].isIntersecting && hasMorePlayerResults) {
          loadMorePlayerResults();
        }
      });
      if (node) playerSearchObserverRef.current.observe(node);
    },
    [loadingMorePlayers, hasMorePlayerResults, loadMorePlayerResults]
  );

  /**
   * Debounced search handler
   */
  useEffect(() => {
    if (searchTimeoutRef.current) {
      clearTimeout(searchTimeoutRef.current);
    }

    searchTimeoutRef.current = setTimeout(() => {
      handlePlayerSearch(playerSearchQuery);
    }, 300);

    return () => {
      if (searchTimeoutRef.current) {
        clearTimeout(searchTimeoutRef.current);
      }
    };
  }, [playerSearchQuery]);

  /**
   * Add player to list
   */
  const handleAddPlayer = async (player: PlayerSearchResult) => {
    if (!currentListId) return;

    // Store selected player and open reason modal
    setTempSelectedPlayer(player);
    setStageReasonModalData({
      playerName: player.player_name,
      targetStage: "Stage 1",
      itemId: -1, // Not applicable for new additions
      oldStage: "",
      listId: currentListId,
    });
    setShowAddPlayerModal(false);
    setShowStageReasonModal(true);
  };

  // Confirm adding player with reason
  const confirmAddPlayer = async (reason: string, description?: string) => {
    if (!currentListId || !tempSelectedPlayer) return;

    try {
      setAddingPlayer(true);
      setError(null);

      await addPlayerToList(
        currentListId,
        tempSelectedPlayer.universal_id,
        reason,
        description
      );
      await refetch();

      setShowStageReasonModal(false);
      setStageReasonModalData(null);
      setTempSelectedPlayer(null);
      setCurrentListId(null);
      setPlayerSearchQuery("");
      setPlayerSearchResults([]);
    } catch (err: any) {
      console.error("Error adding player:", err);
      setError(
        err.response?.data?.detail ||
          "Failed to add player. They may already be in this list."
      );
    } finally {
      setAddingPlayer(false);
    }
  };

  /**
   * Remove player from list (batch mode)
   * Adds to pending removals instead of immediately saving
   */
  const handleRemovePlayer = async (itemId: number, listId: number | string): Promise<void> => {
    setPendingRemovals((prev) => {
      const newMap = new Map(prev);
      newMap.set(itemId, Number(listId));
      return newMap;
    });
  };

  /**
   * Handle stage change (drag-and-drop)
   * Now adds to pending changes instead of immediately saving
   */
  const handleStageChange = (
    itemId: number,
    fromStage: string,
    toStage: string,
    listId: number | string,
    player?: PlayerInList
  ) => {
    // Stage 1 and Archived require reason modal
    if (toStage === "Stage 1" || toStage === "Archived") {
      if (!player) {
        console.error("Player data required for Stage 1/Archived change");
        return;
      }

      setStageReasonModalData({
        playerName: player.player_name,
        targetStage: toStage as "Stage 1" | "Archived",
        itemId: itemId,
        oldStage: fromStage,
        listId: Number(listId),
      });
      setShowStageReasonModal(true);
    } else {
      // Stage 2–5 use batch mode as before
      setPendingStageChanges((prev) => {
        const newMap = new Map(prev);

        // If there's already a pending change for this item, update the toStage
        // but keep the original fromStage
        const existing = newMap.get(itemId);
        if (existing) {
          newMap.set(itemId, {
            fromStage: existing.fromStage, // Keep original fromStage
            toStage,
            listId: Number(listId),
          });
        } else {
          newMap.set(itemId, {
            fromStage,
            toStage,
            listId: Number(listId),
          });
        }

        return newMap;
      });
    }
  };

  // Confirm stage change with reason
  const confirmStageChange = async (reason: string, description?: string) => {
    if (!stageReasonModalData) return;

    try {
      setSavingChanges(true);
      setError(null);

      await updatePlayerStage(
        stageReasonModalData.listId,
        stageReasonModalData.itemId,
        stageReasonModalData.targetStage,
        reason,
        description
      );
      await refetch();

      setShowStageReasonModal(false);
      setStageReasonModalData(null);
    } catch (err: any) {
      console.error("Error updating stage:", err);
      setError(err.response?.data?.detail || "Failed to update player stage.");
    } finally {
      setSavingChanges(false);
    }
  };

  // Open stage history modal
  const openStageHistory = (player: PlayerInList) => {
    if (!player.list_id) return;

    setHistoryModalData({
      listId: Number(player.list_id),
      itemId: player.item_id,
      playerName: player.player_name,
    });
    setShowHistoryModal(true);
  };

  /**
   * Save all pending stage changes in a batch
   */
  const savePendingChanges = async () => {
    if (pendingStageChanges.size === 0 && pendingRemovals.size === 0) return;

    const stageEntries = Array.from(pendingStageChanges.entries());
    const removalEntries = Array.from(pendingRemovals.entries());
    const totalChanges = stageEntries.length + removalEntries.length;

    // Lookup canonical player identifiers by item_id so the backend can resolve
    // a stale item_id (e.g. player removed and re-added on another tab).
    const playerLookup = new Map<number, { player_id: number | null; cafc_player_id: number | null }>();
    lists.forEach((list) => {
      list.players.forEach((p) => {
        playerLookup.set(p.item_id, {
          player_id: p.player_id ?? null,
          cafc_player_id: p.cafc_player_id ?? null,
        });
      });
    });

    const stageGroups = new Map<
      number,
      Array<{ item_id: number; player_id: number | null; cafc_player_id: number | null; stage: string }>
    >();
    stageEntries.forEach(([itemId, change]) => {
      const existing = stageGroups.get(change.listId) || [];
      const ids = playerLookup.get(itemId);
      existing.push({
        item_id: itemId,
        player_id: ids?.player_id ?? null,
        cafc_player_id: ids?.cafc_player_id ?? null,
        stage: change.toStage,
      });
      stageGroups.set(change.listId, existing);
    });

    const removalGroups = new Map<number, number[]>();
    removalEntries.forEach(([itemId, listId]) => {
      const existing = removalGroups.get(listId) || [];
      existing.push(itemId);
      removalGroups.set(listId, existing);
    });

    const totalSteps = 1 + stageGroups.size + removalGroups.size + 1; // pre-save + bulk steps + post-save refetch

    try {
      setSavingChanges(true);
      setError(null);
      setSaveProgress({
        state: "saving",
        currentStep: 0,
        totalSteps,
        savedCount: 0,
        failedCount: 0,
        message: "Preparing save...",
      });

      if (process.env.NODE_ENV !== "production") {
        console.time("kanban-save-pending-changes");
      }

      let step = 0;
      let savedCount = 0;
      let failedCount = 0;
      const failedStageIds = new Set<number>();
      const failedRemovalIds = new Set<number>();

      // Pre-save refresh: pull the latest server state before committing. Combined
      // with the backend's player_id fallback, this minimises the chance of sending
      // dead item_ids when the page has been open across concurrent edits.
      step += 1;
      setSaveProgress({
        state: "refetching",
        currentStep: step,
        totalSteps,
        savedCount,
        failedCount,
        message: `Checking for updates... (${step}/${totalSteps})`,
      });
      await refetch();

      const stageGroupEntries = Array.from(stageGroups.entries());
      for (let i = 0; i < stageGroupEntries.length; i += 1) {
        const [listId, updates] = stageGroupEntries[i];
        step += 1;
        setSaveProgress({
          state: "saving",
          currentStep: step,
          totalSteps,
          savedCount,
          failedCount,
          message: `Saving stage changes... (${step}/${totalSteps})`,
        });

        const stageResponse = await bulkUpdatePlayerStages(listId, updates);
        savedCount += stageResponse.updated;
        failedCount += stageResponse.failed;
        stageResponse.failures.forEach((failure) => {
          if (failure.item_id != null) failedStageIds.add(failure.item_id);
        });
      }

      const removalGroupEntries = Array.from(removalGroups.entries());
      for (let i = 0; i < removalGroupEntries.length; i += 1) {
        const [listId, itemIds] = removalGroupEntries[i];
        step += 1;
        setSaveProgress({
          state: "saving",
          currentStep: step,
          totalSteps,
          savedCount,
          failedCount,
          message: `Saving removals... (${step}/${totalSteps})`,
        });

        const removalResponse = await bulkRemovePlayersFromList(listId, itemIds);
        savedCount += removalResponse.removed;
        const removalFailures = Math.max(0, itemIds.length - removalResponse.removed);
        failedCount += removalFailures;
        if (removalFailures > 0) {
          itemIds.forEach((itemId) => failedRemovalIds.add(itemId));
        }
      }

      step += 1;
      setSaveProgress((prev) => ({
        ...prev,
        state: "refetching",
        currentStep: step,
        message: `Refreshing data... (${step}/${totalSteps})`,
      }));
      await refetch();

      const nextPendingStageChanges = new Map(
        stageEntries
          .filter(([itemId]) => failedStageIds.has(itemId))
          .map(([itemId, change]) => [itemId, change])
      );
      const nextPendingRemovals = new Map(
        removalEntries
          .filter(([itemId]) => failedRemovalIds.has(itemId))
          .map(([itemId, listId]) => [itemId, listId])
      );

      setPendingStageChanges(nextPendingStageChanges);
      setPendingRemovals(nextPendingRemovals);

      const resultState = failedCount > 0 ? "error" : "success";
      setSaveProgress({
        state: resultState,
        currentStep: totalSteps,
        totalSteps,
        savedCount,
        failedCount,
        message:
          failedCount > 0
            ? `Saved ${savedCount}/${totalChanges} changes. ${failedCount} failed and can be retried.`
            : `Saved ${savedCount} changes successfully.`,
      });

      if (failedCount > 0) {
        setError(`Partial save completed: ${savedCount} saved, ${failedCount} failed. Failed changes remain pending.`);
      }
    } catch (err: any) {
      console.error("Error saving changes:", err);
      setError(err.response?.data?.detail || "Failed to save changes. Please try again.");
      setSaveProgress((prev) => ({
        ...prev,
        state: "error",
        message: "Save failed. Pending changes were not cleared.",
      }));
    } finally {
      setSavingChanges(false);
      if (process.env.NODE_ENV !== "production") {
        console.timeEnd("kanban-save-pending-changes");
      }
      setTimeout(() => {
        setSaveProgress((prev) => (prev.state === "success" ? {
          state: "idle",
          currentStep: 0,
          totalSteps: 0,
          savedCount: 0,
          failedCount: 0,
          message: "",
        } : prev));
      }, 3500);
    }
  };

  /**
   * Discard all pending changes
   */
  const discardPendingChanges = () => {
    const totalChanges = pendingStageChanges.size + pendingRemovals.size;
    if (totalChanges === 0) return;

    if (!window.confirm(`Discard ${totalChanges} unsaved change(s)?`)) {
      return;
    }
    setPendingStageChanges(new Map());
    setPendingRemovals(new Map());
    refetch(); // Refresh to show original state
  };

  /**
   * Handle opening notes modal
   */
  const handleOpenNotesModal = (player: PlayerInList) => {
    setSelectedPlayerForNotes({
      universalId: player.universal_id,
      name: player.player_name,
    });
    setShowNotesModal(true);
  };

  /**
   * Handle saving notes
   */
  const handleSaveNotes = (universalId: string, notes: string) => {
    setPlayerNotes(universalId, notes);
    setShowNotesModal(false);
  };

  /**
   * Handle toggling favorite status. Shared across every user with list
   * access (stored server-side), not per-account. Optimistic with rollback.
   */
  const handleToggleFavorite = async (universalId: string) => {
    const wasFavorite = playerFavorites.has(universalId);
    setPlayerFavorites((prev) => {
      const newSet = new Set(prev);
      if (wasFavorite) {
        newSet.delete(universalId);
      } else {
        newSet.add(universalId);
      }
      return newSet;
    });

    try {
      const result = await setPlayerFavoriteFlag(universalId, !wasFavorite);
      setFavoriteDetails((prev) => {
        const next = { ...prev };
        if (result.favorite_details) next[universalId] = result.favorite_details;
        else delete next[universalId];
        return next;
      });
    } catch (err) {
      console.error("Error updating favorite:", err);
      setPlayerFavorites((prev) => {
        const newSet = new Set(prev);
        if (wasFavorite) {
          newSet.add(universalId);
        } else {
          newSet.delete(universalId);
        }
        return newSet;
      });
    }
  };

  /**
   * Handle toggling decision status. Shared across every user with list
   * access (stored server-side), not per-account. Optimistic with rollback.
   */
  const handleToggleDecision = async (universalId: string) => {
    const wasDecision = playerDecisions.has(universalId);
    setPlayerDecisions((prev) => {
      const newSet = new Set(prev);
      if (wasDecision) {
        newSet.delete(universalId);
      } else {
        newSet.add(universalId);
      }
      return newSet;
    });

    try {
      await setPlayerDecisionFlag(universalId, !wasDecision);
    } catch (err) {
      console.error("Error updating decision:", err);
      setPlayerDecisions((prev) => {
        const newSet = new Set(prev);
        if (wasDecision) {
          newSet.add(universalId);
        } else {
          newSet.delete(universalId);
        }
        return newSet;
      });
    }
  };

  /**
   * Fetch archive info for a player
   */
  const fetchArchiveInfo = async (itemId: number) => {
    // Find the player in stage columns to get their list_id
    let listId: number | null = null;
    for (const column of stageColumns) {
      const player = column.players.find((p) => p.item_id === itemId);
      if (player && player.list_id !== undefined) {
        listId = typeof player.list_id === 'number' ? player.list_id : parseInt(player.list_id as string);
        break;
      }
    }

    if (!listId) {
      return null;
    }

    const cacheKey = `${listId}-${itemId}`;

    if (archiveInfoCache[cacheKey]) {
      return archiveInfoCache[cacheKey];
    }

    try {
      const history = await getPlayerStageHistory(listId, itemId);
      const archiveEntry = history.find((h: any) => h.newStage === "Archived");

      if (archiveEntry) {
        const info = {
          reason: archiveEntry.reason,
          date: archiveEntry.changedAt,
          changedBy: archiveEntry.changedByName || "Unknown",
          previousStage: archiveEntry.oldStage,
        };

        setArchiveInfoCache((prev) => ({ ...prev, [cacheKey]: info }));
        return info;
      }

      return null;
    } catch (err) {
      console.error("Error fetching archive info:", err);
      return null;
    }
  };

  /**
   * Load shared favorites/decisions (visible to everyone with list access)
   */
  useEffect(() => {
    let cancelled = false;
    getPlayerListFlags()
      .then(({ favorites, decisions, favorite_details }) => {
        if (cancelled) return;
        setPlayerFavorites(new Set(favorites));
        setFavoriteDetails(favorite_details || {});
        setPlayerDecisions(new Set(decisions));
      })
      .catch((err) => console.error("Error loading player list flags:", err));
    return () => {
      cancelled = true;
    };
  }, []);

  /**
   * Open add player modal
   */
  const openAddPlayerModal = (listId: number | string) => {
    setCurrentListId(Number(listId));
    setPlayerSearchQuery("");
    setPlayerSearchResults([]);
    setShowAddPlayerModal(true);
  };

  // Loading state
  if (userLoading || loading) {
    return (
      <Container className="mt-4 page-lists-cafc">
        <div className="agent-portal-card mb-3">
          <div className="agent-portal-card-body">
            <div className="agent-portal-section-title">{headerTitle}</div>
            <div className="agent-portal-section-copy">{headerCopy}</div>
          </div>
        </div>
        <div className="d-flex gap-3" style={{ overflowX: "hidden" }}>
          {Array.from({ length: 5 }).map((_, colIdx) => (
            <div key={colIdx} style={{ minWidth: "260px", flex: "1 1 0" }}>
              <div
                className="shimmer-line mb-3"
                style={{ width: "70%", height: "20px" }}
              />
              {Array.from({ length: 3 }).map((_, cardIdx) => (
                <div
                  key={cardIdx}
                  className="card shimmer-card mb-2"
                  style={{ height: "90px" }}
                >
                  <div className="card-body">
                    <div
                      className="shimmer-line mb-2"
                      style={{ width: "80%", height: "16px" }}
                    />
                    <div
                      className="shimmer-line"
                      style={{ width: "50%", height: "14px" }}
                    />
                  </div>
                </div>
              ))}
            </div>
          ))}
        </div>
      </Container>
    );
  }

  return (
    <Container className="mt-4 page-lists-cafc">
      {/* Error Alert */}
      {error && (
        <Alert variant="danger" dismissible onClose={() => setError(null)} className="mb-3">
          {error}
        </Alert>
      )}

      {/* Header */}
      <div className="agent-portal-card mb-3">
        <div className="agent-portal-card-body d-flex justify-content-between align-items-center flex-wrap gap-3">
          <div>
            <div className="agent-portal-section-title">{headerTitle}</div>
            <div className="agent-portal-section-copy">{headerCopy}</div>
          </div>
          {headerAccessory}
        </div>
      </div>

      {lists.length === 0 ? (
        <EmptyState
          title="No Player Lists Yet"
          message="Create your first player list to start organizing your recruitment pipeline."
          actionLabel="Create Your First List"
          onAction={openCreateModal}
        />
      ) : (
        <>
          {/* List Selection */}
          <div className="mb-3">
            <div className="d-flex align-items-center gap-2 mb-2">
              <span className="fw-semibold" style={{ fontSize: "0.9rem" }}>
                Lists:
              </span>
              <Button size="sm" variant="link" onClick={() => toggleAllLists(true)}>
                All
              </Button>
              <span>|</span>
              <Button size="sm" variant="link" onClick={() => toggleAllLists(false)}>
                None
              </Button>
              <span>|</span>
              <Button
                size="sm"
                variant="link"
                onClick={() => setPitchViewExpanded(!pitchViewExpanded)}
                style={{ fontWeight: pitchViewExpanded ? "bold" : "normal" }}
              >
                {pitchViewExpanded ? "▼ Hide Pitch" : "⚽ Show Pitch"}
              </Button>
            </div>

            {/* Toggle between Pills and Pitch View */}
            {pitchViewExpanded ? (
              <PitchViewListSelector
                lists={lists}
                visibleListIds={visibleListIds}
                onToggleList={toggleListVisibility}
              />
            ) : (
              <div className="d-flex gap-2 flex-wrap align-items-center">
                {[...lists].sort((a, b) => {
                  const getRank = (name: string) => {
                    const u = name.toUpperCase();
                    if (/\bGK\b/.test(u)) return 0;
                    if (u.includes("RB/RWB")) return 1;
                    if (/\bRCB\b/.test(u)) return 2;
                    if (/\bCCB\b/.test(u)) return 3;
                    if (/\bLCB\b/.test(u)) return 4;
                    if (u.includes("LB/LWB")) return 5;
                    if (u.includes("DM/CM")) return 6;
                    if (/\bAM\b/.test(u)) return 7;
                    if (/\bRW\b/.test(u)) return 8;
                    if (/\bLW\b/.test(u)) return 9;
                    if (/\bCF\b/.test(u)) return 10;
                    return 11;
                  };
                  return getRank(a.list_name) - getRank(b.list_name);
                }).map((list) => {
                  const isVisible = visibleListIds.has(list.id);
                  return (
                    <Badge
                      key={list.id}
                      bg=""
                      onClick={() => toggleListVisibility(list.id)}
                      style={{
                        ...badgeStyles.pill,
                        backgroundColor: isVisible ? colors.primary : colors.gray[300],
                        color: isVisible ? colors.white : colors.gray[600],
                        cursor: "pointer",
                        transition: "all 0.2s ease",
                      }}
                    >
                      {list.list_name} ({list.player_count})
                    </Badge>
                  );
                })}
              </div>
            )}
          </div>

          {/* Advanced Filters */}
          <AdvancedFilters
            showFilters={showFilters}
            setShowFilters={setShowFilters}
            filters={filters}
            onFilterChange={handleFilterChange}
            onClearFilters={handleClearFilters}
            showArchived={showArchived}
            onShowArchivedChange={setShowArchived}
            includeArchivedReports={includeArchivedReports}
            onIncludeArchivedReportsChange={setIncludeArchivedReports}
            includeFlagReports={includeFlagReports}
            onIncludeFlagReportsChange={setIncludeFlagReports}
            competitionOptions={competitionOptions}
            archivedReasonOptions={archivedReasonOptions}
            initialReasonOptions={stage1ReasonOptions}
            stageCounts={stageCounts}
          />

          {/* Actions Container */}
          <div className="mb-3">
            {/* Action Buttons */}
            <div className="d-flex align-items-center gap-2 flex-wrap">
              {/* Create New List Pill - Always visible */}
              <Button
                size="sm"
                variant="dark"
                onClick={openCreateModal}
              >
                ➕ New List
              </Button>

              {/* List Actions Dropdown - Only visible when lists are selected */}
              {visibleListIds.size > 0 && (
                <Dropdown>
                  <Dropdown.Toggle
                    variant="dark"
                    size="sm"
                  >
                    ⚙️ List Actions
                  </Dropdown.Toggle>

                  <Dropdown.Menu>
                    <Dropdown.Item onClick={() => navigate(listPath)}>
                      🔄 Switch to Table View
                    </Dropdown.Item>
                    <Dropdown.Divider />
                    <Dropdown.Item onClick={() => currentList && openEditModal(currentList)}>
                      ✏️ Edit List
                    </Dropdown.Item>
                    <Dropdown.Item onClick={() => currentList && handleDeleteList(currentList.id)}>
                      🗑️ Delete List
                    </Dropdown.Item>
                    <Dropdown.Divider />
                    <Dropdown.Item onClick={handleExport}>
                      📊 Export CSV
                    </Dropdown.Item>
                  </Dropdown.Menu>
                </Dropdown>
              )}

              {/* Sort Controls */}
              {visibleListIds.size > 0 && (
                <>
                  <span className="text-muted">|</span>
                  <span className="fw-semibold" style={{ fontSize: "0.9rem" }}>Sort:</span>
                  <Form.Select
                    size="sm"
                    value={sortField}
                    onChange={(e) => setSortField(e.target.value as SortField)}
                    style={{ width: "auto" }}
                  >
                    <option value="name">Name</option>
                    <option value="age">Age</option>
                    <option value="club">Club</option>
                    <option value="stage">Stage</option>
                    <option value="score">Score</option>
                    <option value="reports">Reports</option>
                    <option value="favorites">Favorites</option>
                    <option value="decisions">Decisions</option>
                  </Form.Select>
                  <Button
                    size="sm"
                    variant="outline-secondary"
                    onClick={() => setSortDirection(sortDirection === "asc" ? "desc" : "asc")}
                  >
                    {sortDirection === "asc" ? "↑" : "↓"}
                  </Button>
                  {includeArchivedReports && (
                    <Badge bg="secondary" className="ms-2" style={{ fontSize: "0.7rem" }}>
                      Report counts incl. archived
                    </Badge>
                  )}
                </>
              )}
            </div>

            {visibleListIds.size > 0 && !currentList && (
              <div className="mt-2 text-muted" style={{ fontSize: "0.875rem" }}>
                Select a single list to access actions
              </div>
            )}
          </div>

          {/* Kanban Board */}
          <KanbanBoard
            lists={stageColumns}
            onListsChange={() => {}}
            onEditList={() => {}}
            onDeleteList={() => {}}
            onAddPlayer={openAddPlayerModal}
            onRemovePlayer={handleRemovePlayer}
            onMovePlayer={async (itemId, fromStageId, toStageId) => {
              console.log("onMovePlayer called:", { itemId, fromStageId, toStageId });
              // Search in the target column because optimistic update already moved the player there
              const toStageColumn = stageColumns.find((c) => c.id === toStageId);
              console.log("toStageColumn:", toStageColumn);
              const player = toStageColumn?.players.find((p) => p.item_id === itemId);
              console.log("player found:", player);
              if (player && player.list_id !== undefined) {
                const fromStage = typeof fromStageId === "string" ? fromStageId : "";
                const toStage = typeof toStageId === "string" ? toStageId : "";
                console.log("Calling handleStageChange:", { itemId, fromStage, toStage, listId: player.list_id });
                handleStageChange(itemId, fromStage, toStage, player.list_id, player);
              } else {
                console.warn("Player not found or list_id is undefined:", { player, itemId, toStageId });
              }
            }}
            onReorderPlayer={async () => {}}
            removingPlayerId={removingPlayerId}
            pendingStageChanges={pendingStageChanges}
            pendingRemovals={pendingRemovals}
            batchMemberships={batchMemberships}
            loadingMemberships={loadingMemberships}
            onOpenNotes={handleOpenNotesModal}
            // Hiding favourites hides the star button, which is also the favourite marker.
            onToggleFavorite={filters.showFavourites !== false ? handleToggleFavorite : undefined}
            onToggleDecision={handleToggleDecision}
            onViewHistory={openStageHistory}
            playerFavorites={playerFavorites}
            favoriteDetails={favoriteDetails}
            playerDecisions={playerDecisions}
            showSummerTransfers={filters.showSummerTransfers !== false}
            fetchArchiveInfo={fetchArchiveInfo}
          />

          {/* Floating Save/Discard Changes Button */}
          {(pendingStageChanges.size > 0 || pendingRemovals.size > 0 || saveProgress.state !== "idle") && (
            <div
              style={{
                position: "fixed",
                bottom: "30px",
                right: "30px",
                zIndex: 1000,
                display: "flex",
                gap: "10px",
                boxShadow: "0 4px 12px rgba(0,0,0,0.15)",
                borderRadius: borderRadius.lg,
                backgroundColor: colors.white,
                padding: "12px 16px",
                border: `2px solid ${colors.primary}`,
              }}
            >
              <div className="d-flex align-items-center gap-2">
                <span style={{ fontSize: "0.9rem", fontWeight: 600, color: colors.gray[700] }}>
                  {pendingStageChanges.size + pendingRemovals.size > 0 ? (
                    <>
                      {pendingStageChanges.size + pendingRemovals.size} unsaved change
                      {pendingStageChanges.size + pendingRemovals.size > 1 ? "s" : ""}
                      {pendingStageChanges.size > 0 && pendingRemovals.size > 0 && (
                        <span style={{ fontSize: "0.8rem", fontWeight: 400 }}>
                          {" "}({pendingStageChanges.size} stage, {pendingRemovals.size} removal{pendingRemovals.size > 1 ? "s" : ""})
                        </span>
                      )}
                    </>
                  ) : (
                    "No pending changes"
                  )}
                </span>
                <Button
                  variant="outline-secondary"
                  size="sm"
                  onClick={discardPendingChanges}
                  disabled={savingChanges}
                  style={{
                    ...buttonStyles.secondary,
                    fontSize: "0.85rem",
                    padding: "6px 14px",
                  }}
                >
                  Discard
                </Button>
                <Button
                  variant="primary"
                  size="sm"
                  onClick={savePendingChanges}
                  disabled={savingChanges}
                  style={{
                    ...buttonStyles.primary,
                    fontSize: "0.85rem",
                    padding: "6px 14px",
                  }}
                >
                  {savingChanges ? (
                    <>
                      <Spinner as="span" animation="border" size="sm" className="me-2" style={{ width: "12px", height: "12px" }} />
                      Saving...
                    </>
                  ) : (
                    `Save ${pendingStageChanges.size + pendingRemovals.size} Change${pendingStageChanges.size + pendingRemovals.size > 1 ? "s" : ""}`
                  )}
                </Button>
              </div>
              {(saveProgress.state !== "idle" && saveProgress.message) && (
                <div style={{ minWidth: "260px", marginLeft: "8px" }}>
                  <small
                    className="d-block mb-1"
                    style={{
                      color: saveProgress.state === "error" ? "#b91c1c" : colors.gray[700],
                      fontWeight: 600,
                    }}
                  >
                    {saveProgress.message}
                  </small>
                  <ProgressBar
                    now={
                      saveProgress.totalSteps > 0
                        ? (saveProgress.currentStep / saveProgress.totalSteps) * 100
                        : 0
                    }
                    variant={saveProgress.state === "error" ? "danger" : "dark"}
                    style={{ height: "8px" }}
                  />
                </div>
              )}
            </div>
          )}
        </>
      )}

      {/* Create/Edit List Modal */}
      <Modal show={showListModal} onHide={() => !savingList && setShowListModal(false)}>
        <Modal.Header closeButton>
          <Modal.Title>{editingList ? "Edit List" : "Create New List"}</Modal.Title>
        </Modal.Header>
        <Modal.Body>
          <Form>
            <Form.Group className="mb-3">
              <Form.Label>List Name *</Form.Label>
              <Form.Control
                type="text"
                placeholder="e.g., Priority Targets, Shortlist"
                value={listName}
                onChange={(e) => setListName(e.target.value)}
                disabled={savingList}
              />
            </Form.Group>
            <Form.Group className="mb-3">
              <Form.Label>Description (Optional)</Form.Label>
              <Form.Control
                as="textarea"
                rows={3}
                placeholder="Describe this list..."
                value={listDescription}
                onChange={(e) => setListDescription(e.target.value)}
                disabled={savingList}
              />
            </Form.Group>
          </Form>
        </Modal.Body>
        <Modal.Footer>
          <Button variant="secondary" onClick={() => setShowListModal(false)} disabled={savingList}>
            Cancel
          </Button>
          <Button
            variant="primary"
            onClick={handleSaveList}
            disabled={savingList || !listName.trim()}
          >
            {savingList ? (
              <>
                <Spinner as="span" animation="border" size="sm" className="me-2" />
                Saving...
              </>
            ) : editingList ? (
              "Update List"
            ) : (
              "Create List"
            )}
          </Button>
        </Modal.Footer>
      </Modal>

      {/* Add Player Modal */}
      <Modal
        show={showAddPlayerModal}
        onHide={() => !addingPlayer && setShowAddPlayerModal(false)}
        size="lg"
      >
        <Modal.Header closeButton>
          <Modal.Title>Add Player to List</Modal.Title>
        </Modal.Header>
        <Modal.Body>
          <Form.Group className="mb-3">
            <Form.Label>Search for a player</Form.Label>
            <Form.Control
              type="text"
              placeholder="Search by name, club, or position..."
              value={playerSearchQuery}
              onChange={(e) => setPlayerSearchQuery(e.target.value)}
              disabled={addingPlayer}
              autoFocus
            />
          </Form.Group>

          {searchingPlayers && (
            <div className="text-center py-4">
              <Spinner animation="border" className="me-2" />
              <span className="text-muted">Searching...</span>
            </div>
          )}

          {addingPlayer && (
            <div className="text-center py-4">
              <Spinner animation="border" className="me-2" />
              <span className="text-muted">Adding player...</span>
            </div>
          )}

          {!searchingPlayers && !addingPlayer && playerSearchResults.length > 0 && (
            <div style={{ maxHeight: "400px", overflowY: "auto" }}>
              <ListGroup>
                {playerSearchResults.map((player, index) => {
                  const isLast = index === playerSearchResults.length - 1;
                  return (
                    <ListGroup.Item
                      key={player.universal_id}
                      ref={isLast ? (lastPlayerResultRef as any) : undefined}
                      action
                      onClick={() => handleAddPlayer(player)}
                      className="d-flex justify-content-between align-items-center"
                      style={{ cursor: "pointer" }}
                    >
                      <div>
                        <strong>{player.player_name}</strong>
                        <div className="text-muted small">
                          {player.position && `${player.position} • `}
                          {player.squad_name || "Unknown Club"}
                          {player.age && ` • Age ${player.age}`}
                        </div>
                      </div>
                      <span style={{ color: theme.isDark ? "#6ea8fe" : "#0d6efd", fontSize: "0.9rem" }}>Add →</span>
                    </ListGroup.Item>
                  );
                })}
                {loadingMorePlayers && (
                  <ListGroup.Item className="d-flex justify-content-center align-items-center text-muted">
                    <Spinner animation="border" size="sm" className="me-2" />
                    Loading more...
                  </ListGroup.Item>
                )}
              </ListGroup>
            </div>
          )}

          {!searchingPlayers &&
            !addingPlayer &&
            playerSearchQuery.trim() &&
            playerSearchResults.length === 0 && (
              <Alert variant="info">No players found matching "{playerSearchQuery}"</Alert>
            )}

          {!searchingPlayers && !addingPlayer && !playerSearchQuery.trim() && (
            <div className="text-center text-muted py-4">
              <p>Start typing to search for players</p>
            </div>
          )}
        </Modal.Body>
      </Modal>

      {/* Player Notes Modal */}
      <PlayerNotesModal
        show={showNotesModal}
        onHide={() => setShowNotesModal(false)}
        playerName={selectedPlayerForNotes?.name || ""}
        universalId={selectedPlayerForNotes?.universalId || ""}
        currentNotes={getPlayerNotes(selectedPlayerForNotes?.universalId || "")}
        onSave={handleSaveNotes}
      />

      {/* Stage Change Reason Modal */}
      <StageChangeReasonModal
        show={showStageReasonModal}
        onHide={() => {
          setShowStageReasonModal(false);
          setStageReasonModalData(null);
          setTempSelectedPlayer(null);
        }}
        playerName={stageReasonModalData?.playerName || ""}
        targetStage={stageReasonModalData?.targetStage || "Stage 1"}
        reasons={
          stageReasonModalData?.targetStage === "Stage 1"
            ? stage1ReasonOptions
            : archivedReasonOptions
        }
        onConfirm={
          stageReasonModalData?.itemId === -1
            ? confirmAddPlayer
            : confirmStageChange
        }
        loading={addingPlayer || savingChanges}
      />

      {/* Stage History Modal */}
      <StageHistoryModal
        show={showHistoryModal}
        onHide={() => {
          setShowHistoryModal(false);
          setHistoryModalData(null);
        }}
        listId={historyModalData?.listId || 0}
        itemId={historyModalData?.itemId || 0}
        playerName={historyModalData?.playerName || ""}
      />
    </Container>
  );
};

export default KanbanPage;
