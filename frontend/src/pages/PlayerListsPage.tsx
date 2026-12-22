import { EMPTY_INTEL_FILTERS, pickIntelFilters } from "../utils/intelListFilters";
import { ESC_FILTER_OPTIONS, GBE_FILTER_OPTIONS, filterLabels, matchesEligibility } from "../components/eligibility/labels";
import { favoriteTooltip } from "../utils/favoriteTooltip";
/**
 * PlayerListsPage Component - REDESIGNED
 *
 * Clean table view for player lists with:
 * - List selection with toggle pills
 * - Sortable columns
 * - Multi-list badges showing all player lists
 * - Inline stage editing
 * - CSV export
 * - Optimized data fetching
 */

import { ACTIVE_STAGES, emptyStageCounts } from "../constants/stages";
import React, { useState, useEffect, useMemo, useCallback, useRef } from "react";
import { createPortal } from "react-dom";
import {
  Container,
  Button,
  Alert,
  Form,
  Table,
  Badge,
  Modal,
  Spinner,
  ProgressBar,
  ListGroup,
  Dropdown,
  OverlayTrigger,
  Popover,
} from "react-bootstrap";
import { useNavigate } from "react-router-dom";
import { usePersistentIdSet, usePersistentState } from "../hooks/usePersistentState";
import { useCurrentUser } from "../hooks/useCurrentUser";
import { usePlayerLists } from "../hooks/usePlayerLists";
import ClubMoveDot from "../components/PlayerLists/ClubMoveDot";
import MultiListBadges from "../components/PlayerLists/MultiListBadges";
import EmptyState from "../components/PlayerLists/EmptyState";
import { AdvancedFilters, PlayerListFilters as AdvancedFiltersType } from "../components/PlayerLists/AdvancedFilters";
import { PitchViewListSelector } from "../components/PlayerLists/PitchViewListSelector";
import ListLoadingStatus from "../components/PlayerLists/ListLoadingStatus";
import ShortlistPitch from "../components/PlayerLists/ShortlistPitch";
import "./PlayerListsPage.css";
import PlayerNotesModal from "../components/PlayerLists/PlayerNotesModal";
import StageChangeReasonModal from "../components/PlayerLists/StageChangeReasonModal";
import StageHistoryModal from "../components/PlayerLists/StageHistoryModal";
import { getPlayerNotes, setPlayerNotes } from "../utils/playerListPreferences";
import {
  createPlayerList,
  updatePlayerList,
  deletePlayerList,
  bulkAddPlayersToList,
  bulkRemovePlayersFromList,
  removePlayerFromList,
  movePlayerBetweenLists,
  bulkUpdatePlayerStages,
  searchPlayersPaginated,
  updatePlayerStage,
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
import GradeChip from "../components/GradeChip";
import ListDataScore from "../components/PlayerLists/ListDataScore";
import ListCafcStyle from "../components/PlayerLists/ListCafcStyle";
import ListPhysical from "../components/PlayerLists/ListPhysical";
import EligibilityPills from "../components/eligibility/EligibilityPills";
import ScoutingTypeBadge from "../components/ScoutingTypeBadge";
import {
  Goal,
  ChevronLeft,
  ChevronRight,
  Plus,
  Settings,
  Kanban,
  Pencil,
  Trash2,
  FileSpreadsheet,
  FileSearch,
  StickyNote,
  History,
  Star,
  CircleAlert,
  Circle,
  Info,
  ArrowRightLeft,
  Check,
} from "lucide-react";
import { useTheme } from "../contexts/ThemeContext";
import {
  colors,
  borderRadius,
  buttonStyles,
  badgeStyles,
  getStageBgColor,
  getStageTextColor,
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

interface PlayerList {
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

type SortField = "name" | "age" | "club" | "stage" | "score" | "dataScore" | "cafcStyle" | "physical" | "reports" | "lastReport" | "favorites" | "decisions";
type SortDirection = "asc" | "desc";
type SaveProgressState = "idle" | "saving" | "refetching" | "success" | "error";

// Archive Info Content Component for Popover
const ArchiveInfoContent: React.FC<{
  itemId: number;
  fetchArchiveInfo: (itemId: number) => Promise<any>;
}> = ({ itemId, fetchArchiveInfo }) => {
  const [archiveData, setArchiveData] = useState<any>(null);
  const [loading, setLoading] = useState(true);

  useEffect(() => {
    const loadData = async () => {
      setLoading(true);
      const data = await fetchArchiveInfo(itemId);
      setArchiveData(data);
      setLoading(false);
    };
    loadData();
  }, [itemId, fetchArchiveInfo]);

  if (loading) {
    return (
      <div style={{ padding: "0.5rem", textAlign: "center" }}>
        <Spinner animation="border" size="sm" />
      </div>
    );
  }

  if (!archiveData) {
    return (
      <div style={{ padding: "0.5rem", fontSize: "0.85rem", color: "var(--color-text-muted)" }}>
        No archive information available
      </div>
    );
  }

  return (
    <div style={{ fontSize: "0.85rem" }}>
      <div style={{ marginBottom: "0.5rem" }}>
        <strong style={{ color: "var(--color-text)" }}>Archive Information</strong>
      </div>
      <div style={{ lineHeight: "1.6", color: "var(--color-text)" }}>
        <div>
          <strong>Reason:</strong> {archiveData.reason}
        </div>
        <div>
          <strong>Date:</strong>{" "}
          {archiveData.date
            ? new Date(archiveData.date).toLocaleDateString("en-GB", {
                day: "numeric",
                month: "short",
                year: "numeric",
                timeZone: "Europe/London",
              })
            : "N/A"}
        </div>
        <div>
          <strong>By:</strong> {archiveData.changedBy}
        </div>
        {archiveData.previousStage && (
          <div>
            <strong>Previous:</strong> {archiveData.previousStage}
          </div>
        )}
      </div>
    </div>
  );
};

interface PlayerListsPageProps {
  // Which shortlist this page renders. Defaults to the first-team lists; the
  // emerging-talent wrappers pass 'emerging_talent_u21' / 'emerging_talent_u18'.
  category?: string;
  // Where the "Kanban view" switch navigates (kept category-aware so the
  // emerging-talent section stays within its own routes).
  kanbanPath?: string;
  // Header customisation (the emerging-talent wrappers pass a title and render
  // the U21/U18 toggle in the header accessory slot).
  headerTitle?: string;
  headerCopy?: string;
  headerAccessory?: React.ReactNode;
}

const PlayerListsPage: React.FC<PlayerListsPageProps> = ({
  category = "first_team",
  kanbanPath = "/lists/internal/kanban",
  headerTitle = "Internal Lists",
  headerCopy = "Review recruitment coverage by position and stage.",
  headerAccessory = null,
}) => {
  const navigate = useNavigate();
  const { user: currentUser, loading: userLoading, canAccessLists } = useCurrentUser();
  const { theme } = useTheme();

  // Advanced Filters State
  // The filter drawer is modal, so it isn't remembered: it would reopen on every visit.
  const [showFilters, setShowFilters] = useState(false);
  const [listsPaneOpen, setListsPaneOpen] = usePersistentState(`lists:${category}:listsPaneOpen`, true);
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

  // Use custom hook for data
  const { lists, loading, error: fetchError, refetch } = usePlayerLists(debouncedFilters);

  // Local error
  const [error, setError] = useState<string | null>(null);

  // Show archived state (not part of API filters)
  const [showArchived, setShowArchived] = usePersistentState(`lists:${category}:showArchived`, false);
  const [includeArchivedReports, setIncludeArchivedReports] = usePersistentState(`lists:${category}:includeArchivedReports`, false);
  const [includeFlagReports, setIncludeFlagReports] = usePersistentState(`lists:${category}:includeFlagReports`, false);
  const [competitionOptions, setCompetitionOptions] = useState<string[]>([]);

  // Visible lists (multi-select)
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


  // Sorting
  const [sortField, setSortField] = usePersistentState<SortField>(`lists:${category}:table:sortField`, "name");
  const [sortDirection, setSortDirection] = usePersistentState<SortDirection>(`lists:${category}:table:sortDirection`, "asc");

  // Pitch view expanded toggle
  const [pitchViewExpanded, setPitchViewExpanded] = usePersistentState(`lists:${category}:pitchViewExpanded`, false);
  const [showShortlistPitch, setShowShortlistPitch] = usePersistentState(`lists:${category}:showShortlistPitch`, false);

  // Modals
  const [showListModal, setShowListModal] = useState(false);
  const [editingList, setEditingList] = useState<PlayerList | null>(null);
  const [listName, setListName] = useState("");
  const [listDescription, setListDescription] = useState("");
  const [savingList, setSavingList] = useState(false);

  // Add player modal
  const [showAddPlayerModal, setShowAddPlayerModal] = useState(false);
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

  // Batch add-player state: players accumulated in the Add Players modal
  // before a single bulk submit, each with its own reason.
  const [batchPlayers, setBatchPlayers] = useState<
    { player: PlayerSearchResult; reason: string }[]
  >([]);
  const [batchRowStatus, setBatchRowStatus] = useState<
    Record<string, { status: "pending" | "saving" | "success" | "error"; error?: string }>
  >({});
  const [batchSubmitting, setBatchSubmitting] = useState(false);
  const [batchProgress, setBatchProgress] = useState({ current: 0, total: 0 });

  // Player notes and favorites
  const [showNotesModal, setShowNotesModal] = useState(false);
  const [selectedPlayerForNotes, setSelectedPlayerForNotes] = useState<{
    universalId: string;
    name: string;
  } | null>(null);
  const [playerFavorites, setPlayerFavorites] = useState<Set<string>>(new Set());
  const [favoriteDetails, setFavoriteDetails] = useState<Record<string, FavoriteDetails>>({});
  const [playerDecisions, setPlayerDecisions] = useState<Set<string>>(new Set());

  // Remove player (currently using batch removal with pending state)
  // const [removingPlayerId, setRemovingPlayerId] = useState<number | null>(null);

  // Batch list memberships (for MultiListBadges performance)
  const [batchMemberships, setBatchMemberships] = useState<Record<string, PlayerListMembership[]>>({});
  const [loadingMemberships, setLoadingMemberships] = useState(false);

  // Batch save state for pending changes
  const [pendingStageChanges, setPendingStageChanges] = useState<Map<number, string>>(new Map());
  const [pendingRemovals, setPendingRemovals] = useState<Set<number>>(new Set());
  const [savingChanges, setSavingChanges] = useState(false);
  const [saveProgress, setSaveProgress] = useState<{
    state: SaveProgressState;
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

  // Stage change reason modal state
  const [showStageReasonModal, setShowStageReasonModal] = useState(false);
  const [stageReasonModalData, setStageReasonModalData] = useState<{
    playerName: string;
    targetStage: "Stage 1" | "Archived";
    itemId: number;
    listId: number;
    oldStage: string;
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
  const [selectedMembershipContexts, setSelectedMembershipContexts] = useState<Record<string, PlayerListMembership>>({});
  const [moveModalPlayer, setMoveModalPlayer] = useState<any | null>(null);
  const [moveSourceMembership, setMoveSourceMembership] = useState<PlayerListMembership | null>(null);
  const [moveDestinationListId, setMoveDestinationListId] = useState<string>("");
  const [movingPlayer, setMovingPlayer] = useState(false);

  // Archive info cache for popovers
  const [archiveInfoCache, setArchiveInfoCache] = useState<{
    [key: string]: {
      reason: string;
      date: string | null;
      changedBy: string;
      previousStage: string | null;
    } | null;
  }>({});

  // Permission check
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

  // Merge errors
  useEffect(() => {
    if (fetchError) {
      setError(fetchError);
    }
  }, [fetchError]);

  // Turn the UI filter state into API filters. Typing (names, club, age/report
  // ranges) is debounced; dropdowns, score/stage/competition selections and
  // toggles apply immediately.
  const textKey = JSON.stringify([
    filters.playerName,
    filters.club,
    filters.minAge,
    filters.maxAge,
    filters.minReports,
    filters.maxReports,
  ]);
  const prevTextKeyRef = useRef(textKey);
  const appliedKeyRef = useRef<string>("");

  useEffect(() => {
    const textChanged = prevTextKeyRef.current !== textKey;
    prevTextKeyRef.current = textKey;

    const apply = () => {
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

      // Skip no-op updates so identical filters don't trigger a refetch
      const key = JSON.stringify(apiFilters);
      if (key === appliedKeyRef.current) return;
      appliedKeyRef.current = key;
      setDebouncedFilters(apiFilters);
    };

    if (!textChanged) {
      apply();
      return;
    }
    const timer = setTimeout(apply, 500);
    return () => clearTimeout(timer);
  }, [filters, textKey, includeArchivedReports, includeFlagReports, category]);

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
      gbeStatuses: [],
      escStatuses: [],
      ...EMPTY_INTEL_FILTERS,
    });
    setShowArchived(false);
    setIncludeArchivedReports(false);
    setIncludeFlagReports(false);
  }, [setFilters, setShowArchived, setIncludeArchivedReports, setIncludeFlagReports]);

  // Toggle list visibility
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

  // Toggle all lists
  const toggleAllLists = (visible: boolean) => {
    if (visible) {
      setVisibleListIds(new Set(lists.map((list) => list.id)));
    } else {
      setVisibleListIds(new Set());
    }
  };

  // Get visible lists and merged players
  // The GBE and ESC filters run here, on the rows' FMDB eligibility, so the table and the pitch both follow them.
  const gbeStatuses = filters.gbeStatuses;
  const escStatuses = filters.escStatuses;
  const visibleLists = useMemo(() => {
    const shown = lists.filter((list) => visibleListIds.has(list.id));
    if (!gbeStatuses?.length && !escStatuses?.length) return shown;
    return shown.map((list) => ({
      ...list,
      players: list.players.filter((player) => matchesEligibility(player.eligibility, gbeStatuses, escStatuses)),
    }));
  }, [lists, visibleListIds, gbeStatuses, escStatuses]);

  // Merge players from all visible lists (deduplicate by universal_id)
  const mergedPlayers = useMemo(() => {
    const playerMap = new Map();

    visibleLists.forEach((list) => {
      list.players.forEach((player) => {
        // If player not yet in map, add them
        if (!playerMap.has(player.universal_id)) {
          playerMap.set(player.universal_id, {
            ...player,
            // Track which lists this player is in
            _listIds: [list.id],
            _listNames: [list.list_name],
          });
        } else {
          // Player already exists, add this list to their tracking
          const existing = playerMap.get(player.universal_id);
          existing._listIds.push(list.id);
          existing._listNames.push(list.list_name);
        }
      });
    });

    return Array.from(playerMap.values());
  }, [visibleLists]);

  // For backwards compatibility, use first visible list as "current" for certain operations
  const currentList = useMemo(() => {
    return visibleLists.length === 1 ? visibleLists[0] : null;
  }, [visibleLists]);

  // Fetch batch memberships when merged players change
  useEffect(() => {
    const fetchBatchMemberships = async () => {
      if (mergedPlayers.length === 0) {
        setBatchMemberships({});
        return;
      }

      try {
        setLoadingMemberships(true);
        const universalIds = mergedPlayers.map((p) => p.universal_id);
        const memberships = await getBatchPlayerListMemberships(universalIds, category);
        setBatchMemberships(memberships);
      } catch (err) {
        console.error("Error fetching batch memberships:", err);
        setBatchMemberships({});
      } finally {
        setLoadingMemberships(false);
      }
    };

    fetchBatchMemberships();
  }, [mergedPlayers, category]);

  // Sort players with optimistic updates applied
  const sortedPlayers = useMemo(() => {
    // Filter out pending removals (optimistic update)
    let result = mergedPlayers.filter(
      (player) => !pendingRemovals.has(player.item_id)
    );

    // Filter out archived players if showArchived is false
    if (!showArchived) {
      result = result.filter((player) => {
        const currentStage = pendingStageChanges.get(player.item_id) || player.stage;
        return currentStage !== "Archived";
      });
    }

    // Sort
    result.sort((a, b) => {
      let aVal: any;
      let bVal: any;

      switch (sortField) {
        case "name":
          aVal = (a.player_name || "").toLowerCase();
          bVal = (b.player_name || "").toLowerCase();
          break;
        case "age":
          aVal = a.age || 0;
          bVal = b.age || 0;
          break;
        case "club":
          aVal = (a.squad_name || "").toLowerCase();
          bVal = (b.squad_name || "").toLowerCase();
          break;
        case "stage":
          // Check pending stage changes (optimistic update)
          aVal = pendingStageChanges.get(a.item_id) || a.stage;
          bVal = pendingStageChanges.get(b.item_id) || b.stage;
          break;
        case "score":
          aVal = a.avg_performance_score || 0;
          bVal = b.avg_performance_score || 0;
          break;
        case "dataScore":
          aVal = a.data_score?.value ?? 0;
          bVal = b.data_score?.value ?? 0;
          break;
        case "cafcStyle":
          aVal = a.data_score?.cafc?.value ?? -1;
          bVal = b.data_score?.cafc?.value ?? -1;
          break;
        case "physical":
          aVal = a.data_score?.physical?.value ?? -1;
          bVal = b.data_score?.physical?.value ?? -1;
          break;
        case "reports":
          aVal = a.report_count;
          bVal = b.report_count;
          break;
        case "lastReport":
          aVal = a.last_report_date ? new Date(a.last_report_date).getTime() : 0;
          bVal = b.last_report_date ? new Date(b.last_report_date).getTime() : 0;
          break;
        case "favorites":
          aVal = playerFavorites.has(a.universal_id) ? 1 : 0;
          bVal = playerFavorites.has(b.universal_id) ? 1 : 0;
          break;
        case "decisions":
          aVal = playerDecisions.has(a.universal_id) ? 1 : 0;
          bVal = playerDecisions.has(b.universal_id) ? 1 : 0;
          break;
      }

      if (aVal < bVal) return sortDirection === "asc" ? -1 : 1;
      if (aVal > bVal) return sortDirection === "asc" ? 1 : -1;
      return 0;
    });

    return result;
  }, [mergedPlayers, sortField, sortDirection, pendingStageChanges, pendingRemovals, showArchived, playerFavorites, playerDecisions]);

  const stageCounts = useMemo(() => {
    const counts: Record<string, number> = emptyStageCounts();

    mergedPlayers.forEach((player) => {
      if (pendingRemovals.has(player.item_id)) {
        return;
      }

      const stage = pendingStageChanges.get(player.item_id) || player.stage || "Stage 1";
      if (stage in counts) {
        counts[stage] += 1;
      }
    });

    return counts;
  }, [mergedPlayers, pendingStageChanges, pendingRemovals]);

  // Handlers
  const handleSort = (field: SortField) => {
    if (sortField === field) {
      setSortDirection(sortDirection === "asc" ? "desc" : "asc");
    } else {
      setSortField(field);
      setSortDirection("asc");
    }
  };


  const openCreateModal = () => {
    setEditingList(null);
    setListName("");
    setListDescription("");
    setShowListModal(true);
  };

  const openEditModal = (list: PlayerList) => {
    setEditingList(list);
    setListName(list.list_name);
    setListDescription(list.description || "");
    setShowListModal(true);
  };

  const handleSaveList = async () => {
    if (!listName.trim()) {
      setError("List name is required");
      return;
    }

    try {
      setSavingList(true);
      setError(null);

      if (editingList) {
        await updatePlayerList(editingList.id, listName, listDescription);
      } else {
        const result = await createPlayerList(listName, listDescription, category);
        // Show only the newly created list
        setVisibleListIds(new Set([result.list_id]));
      }

      await refetch();
      setShowListModal(false);
      setEditingList(null);
      setListName("");
      setListDescription("");
    } catch (err: any) {
      console.error("Error saving list:", err);
      setError(err.response?.data?.detail || "Failed to save list.");
    } finally {
      setSavingList(false);
    }
  };

  const handleDeleteList = async (listId: number) => {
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

  // Is this player already on the currently selected list?
  const isPlayerAlreadyOnList = useCallback(
    (universalId: string) => {
      if (!currentList) return false;
      return currentList.players.some((p) => p.universal_id === universalId);
    },
    [currentList]
  );

  // Is this player already staged in the current batch?
  const isPlayerAlreadyInBatch = useCallback(
    (universalId: string) => batchPlayers.some((b) => b.player.universal_id === universalId),
    [batchPlayers]
  );

  // Add a player to the in-progress batch (does not submit or close the modal,
  // so the analyst can keep searching and adding more players).
  const handleAddPlayerToBatch = (player: PlayerSearchResult) => {
    if (!currentList) return;
    if (isPlayerAlreadyOnList(player.universal_id) || isPlayerAlreadyInBatch(player.universal_id)) {
      return;
    }
    setBatchPlayers((prev) => [...prev, { player, reason: "" }]);
    setPlayerSearchQuery("");
    setPlayerSearchResults([]);
  };

  const handleRemovePlayerFromBatch = (universalId: string) => {
    setBatchPlayers((prev) => prev.filter((b) => b.player.universal_id !== universalId));
    setBatchRowStatus((prev) => {
      const next = { ...prev };
      delete next[universalId];
      return next;
    });
  };

  const handleBatchReasonChange = (universalId: string, reason: string) => {
    setBatchPlayers((prev) =>
      prev.map((b) => (b.player.universal_id === universalId ? { ...b, reason } : b))
    );
  };

  const closeAddPlayerModal = () => {
    if (batchSubmitting) return;
    setShowAddPlayerModal(false);
    setPlayerSearchQuery("");
    setPlayerSearchResults([]);
    setBatchPlayers([]);
    setBatchRowStatus({});
    setBatchProgress({ current: 0, total: 0 });
  };

  const sleep = (ms: number) => new Promise((resolve) => setTimeout(resolve, ms));

  // Submit the whole batch in a single bulk request, then reveal per-row
  // success/failure as a staggered checklist for a more satisfying feel.
  const confirmAddPlayerBatch = async () => {
    if (!currentList || batchPlayers.length === 0) return;
    if (batchPlayers.some((b) => !b.reason)) return;

    try {
      setBatchSubmitting(true);
      setError(null);
      setBatchProgress({ current: 0, total: batchPlayers.length });
      setBatchRowStatus(
        Object.fromEntries(
          batchPlayers.map((b) => [b.player.universal_id, { status: "saving" as const }])
        )
      );

      const response = await bulkAddPlayersToList(
        currentList.id,
        batchPlayers.map((b) => ({ universal_id: b.player.universal_id, reason: b.reason }))
      );

      const errorsByUniversalId = new Map(
        response.errors.map((e) => [e.universal_id, e.error])
      );

      // Reveal each row in sequence for the staggered checklist effect.
      let completed = 0;
      for (const { player } of batchPlayers) {
        await sleep(180);
        const failure = errorsByUniversalId.get(player.universal_id);
        completed += 1;
        setBatchProgress({ current: completed, total: batchPlayers.length });
        setBatchRowStatus((prev) => ({
          ...prev,
          [player.universal_id]: failure
            ? { status: "error", error: failure }
            : { status: "success" },
        }));
      }

      await refetch();

      if (errorsByUniversalId.size === 0) {
        closeAddPlayerModal();
      } else {
        // Keep only the failed rows so the analyst can fix and retry them
        // without re-searching for players that already succeeded.
        setBatchPlayers((prev) =>
          prev.filter((b) => errorsByUniversalId.has(b.player.universal_id))
        );
      }
    } catch (err: any) {
      console.error("Error bulk adding players:", err);
      setError(err.response?.data?.detail || "Failed to add players.");
      setBatchRowStatus(
        Object.fromEntries(
          batchPlayers.map((b) => [
            b.player.universal_id,
            { status: "error" as const, error: "Failed to save" },
          ])
        )
      );
    } finally {
      setBatchSubmitting(false);
    }
  };

  const handleRemovePlayer = async (itemId: number, listId?: number) => {
    // In the merged view, changes must be applied against the membership the
    // user selected for this player rather than an arbitrary merged row.
    if (!currentList && listId) {
      try {
        setError(null);
        await removePlayerFromList(listId, itemId);
        await refetch();
      } catch (err: any) {
        setError(err.response?.data?.detail || "Failed to remove player from list.");
      }
      return;
    }
    // Add to pending removals instead of saving immediately (batch mode)
    setPendingRemovals((prev) => {
      const newSet = new Set(prev);
      newSet.add(itemId);
      return newSet;
    });
  };

  const getMembershipContext = (player: any): PlayerListMembership | null => {
    if (currentList) {
      return {
        list_id: currentList.id,
        list_name: currentList.list_name,
        description: currentList.description,
        item_id: player.item_id,
        stage: player.stage,
        added_at: player.created_at || null,
      };
    }
    return selectedMembershipContexts[player.universal_id] || null;
  };

  const getPlayerMemberships = (player: any): PlayerListMembership[] => {
    if (!player) return [];
    const memberships = batchMemberships[player.universal_id] || [];
    if (!currentList || memberships.some((membership) => membership.list_id === currentList.id)) {
      return memberships;
    }
    return [{
      list_id: currentList.id,
      list_name: currentList.list_name,
      description: currentList.description,
      item_id: player.item_id,
      stage: player.stage,
      added_at: player.created_at || null,
    }, ...memberships];
  };

  const setMembershipContext = (player: any, membership: PlayerListMembership) => {
    setSelectedMembershipContexts((previous) => ({ ...previous, [player.universal_id]: membership }));
  };

  const openMoveModal = (player: any) => {
    const memberships = getPlayerMemberships(player);
    const source = getMembershipContext(player) || memberships[0] || null;
    if (!source) {
      setError("This player's list memberships are still loading. Please try again in a moment.");
      return;
    }
    setMoveModalPlayer(player);
    setMoveSourceMembership(source);
    setMoveDestinationListId("");
  };

  const confirmMovePlayer = async () => {
    if (!moveModalPlayer || !moveSourceMembership || !moveDestinationListId) return;
    try {
      setMovingPlayer(true);
      setError(null);
      await movePlayerBetweenLists(
        moveSourceMembership.list_id,
        moveSourceMembership.item_id,
        Number(moveDestinationListId)
      );
      setMoveModalPlayer(null);
      setMoveSourceMembership(null);
      setMoveDestinationListId("");
      await refetch();
    } catch (err: any) {
      setError(err.response?.data?.detail || "Failed to move player between lists.");
    } finally {
      setMovingPlayer(false);
    }
  };

  // Notes and favorites handlers
  const handleOpenNotesModal = (player: any) => {
    setSelectedPlayerForNotes({
      universalId: player.universal_id,
      name: player.player_name,
    });
    setShowNotesModal(true);
  };

  const handleSaveNotes = (universalId: string, notes: string) => {
    setPlayerNotes(universalId, notes);
    setShowNotesModal(false);
  };

  // Favorites/decisions are shared across every user with list access (stored
  // server-side), not per-account. Update optimistically and roll back on error.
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

  // Load shared favorites/decisions (visible to everyone with list access)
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

  const handleStageChange = (itemId: number, newStage: string, player?: any, listId?: number) => {
    const targetListId = listId || currentList?.id;
    if (!targetListId) return;
    // Stage 1 and Archived require reason modal
    if (newStage === "Stage 1" || newStage === "Archived") {
      if (!player) {
        console.error("Player data required for Stage 1/Archived change");
        return;
      }

      setStageReasonModalData({
        playerName: player.player_name,
        targetStage: newStage as "Stage 1" | "Archived",
        itemId: itemId,
        listId: targetListId,
        oldStage: player.stage,
      });
      setShowStageReasonModal(true);
    } else {
      if (!currentList) {
        updatePlayerStage(targetListId, itemId, newStage)
          .then(refetch)
          .catch((err: any) => setError(err.response?.data?.detail || "Failed to update player stage."));
        return;
      }
      // Stage 2–5 use batch mode in a single-list view.
      setPendingStageChanges((prev) => {
        const newMap = new Map(prev);
        newMap.set(itemId, newStage);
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
  const openStageHistory = (player: any, membership?: PlayerListMembership | null) => {
    const targetMembership = membership || getMembershipContext(player);
    if (!targetMembership) return;

    setHistoryModalData({
      listId: targetMembership.list_id,
      itemId: targetMembership.item_id,
      playerName: player.player_name,
    });
    setShowHistoryModal(true);
  };

  // Fetch archive info for popover
  const fetchArchiveInfo = async (itemId: number) => {
    if (!currentList) return null;

    const cacheKey = `${currentList.id}-${itemId}`;

    // Return cached data if available
    if (archiveInfoCache[cacheKey]) {
      return archiveInfoCache[cacheKey];
    }

    try {
      const history = await getPlayerStageHistory(currentList.id, itemId);
      // Find the most recent archive entry
      const archiveEntry = history.find((h: any) => h.newStage === "Archived");

      if (archiveEntry) {
        const info = {
          reason: archiveEntry.reason,
          date: archiveEntry.changedAt,
          changedBy: archiveEntry.changedByName || "Unknown",
          previousStage: archiveEntry.oldStage,
        };

        // Cache the result
        setArchiveInfoCache(prev => ({
          ...prev,
          [cacheKey]: info,
        }));

        return info;
      }
    } catch (error) {
      console.error("Error fetching archive info:", error);
    }

    return null;
  };

  const handleExport = () => {
    if (visibleListIds.size === 0) return;
    const filename = visibleListIds.size === 1
      ? `${lists.find((list) => visibleListIds.has(list.id))?.list_name || "export"}.csv`
      : "player-lists-export.csv";
    exportPlayersToCSV(sortedPlayers, filename);
  };

  const formatLastReportDate = (lastReportDate?: string | null) => {
    if (!lastReportDate) return "N/A";
    return new Date(lastReportDate).toLocaleDateString("en-GB");
  };

  const getPlayerPath = (universalId: string): string => {
    if (universalId.startsWith("internal_")) {
      return `/player-profile/${universalId.replace("internal_", "")}`;
    } else if (universalId.startsWith("external_")) {
      return `/player/${universalId.replace("external_", "")}`;
    }
    return "/";
  };

  /**
   * Save all pending changes in batch
   */
  const savePendingChanges = async () => {
    if (!currentList || (pendingStageChanges.size === 0 && pendingRemovals.size === 0)) {
      return;
    }

    const stageEntries = Array.from(pendingStageChanges.entries());
    const removalItemIds = Array.from(pendingRemovals);
    const totalChanges = stageEntries.length + removalItemIds.length;
    const totalSteps =
      1 + // pre-save refresh
      (stageEntries.length > 0 ? 1 : 0) +
      (removalItemIds.length > 0 ? 1 : 0) +
      1; // post-save refresh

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
        console.time("player-lists-save-pending-changes");
      }

      let step = 0;
      let savedCount = 0;
      let failedCount = 0;
      const failedStageIds = new Set<number>();
      let keepAllRemovalsPending = false;

      // Pre-save refresh: pull the latest server state so the UI reflects any
      // concurrent edits before we commit. Combined with the backend's player_id
      // fallback, this minimises the chance of sending dead item_ids.
      step += 1;
      setSaveProgress((prev) => ({
        ...prev,
        state: "refetching",
        currentStep: step,
        message: `Checking for updates... (${step}/${totalSteps})`,
      }));
      await refetch();

      if (stageEntries.length > 0) {
        // Map each pending item_id back to its canonical player identifiers. The
        // refetch above updates `lists` state asynchronously, so this closure still
        // sees the snapshot the user actually interacted with — which is what we
        // want, since pendingStageChanges keys come from that same snapshot.
        // player_id / cafc_player_id are stable across re-adds, so the backend can
        // resolve the current item_id even if it has since changed server-side.
        const playerLookup = new Map<number, { player_id: number | null; cafc_player_id: number | null }>();
        currentList.players.forEach((p) => {
          playerLookup.set(p.item_id, {
            player_id: p.player_id ?? null,
            cafc_player_id: p.cafc_player_id ?? null,
          });
        });

        step += 1;
        setSaveProgress((prev) => ({
          ...prev,
          state: "saving",
          currentStep: step,
          message: `Saving stage changes... (${step}/${totalSteps})`,
        }));

        const stageResponse = await bulkUpdatePlayerStages(
          currentList.id,
          stageEntries.map(([itemId, stage]) => {
            const ids = playerLookup.get(itemId);
            return {
              item_id: itemId,
              player_id: ids?.player_id ?? null,
              cafc_player_id: ids?.cafc_player_id ?? null,
              stage,
            };
          })
        );
        savedCount += stageResponse.updated;
        failedCount += stageResponse.failed;
        stageResponse.failures.forEach((failure) => {
          if (failure.item_id != null) failedStageIds.add(failure.item_id);
        });
      }

      if (removalItemIds.length > 0) {
        step += 1;
        setSaveProgress((prev) => ({
          ...prev,
          state: "saving",
          currentStep: step,
          message: `Saving removals... (${step}/${totalSteps})`,
        }));

        const removalResponse = await bulkRemovePlayersFromList(currentList.id, removalItemIds);
        savedCount += removalResponse.removed;
        const removalFailures = Math.max(0, removalItemIds.length - removalResponse.removed);
        failedCount += removalFailures;
        keepAllRemovalsPending = removalFailures > 0;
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
        stageEntries.filter(([itemId]) => failedStageIds.has(itemId))
      );
      const nextPendingRemovals = keepAllRemovalsPending ? new Set(removalItemIds) : new Set<number>();

      setPendingStageChanges(nextPendingStageChanges);
      setPendingRemovals(nextPendingRemovals);

      const resultState: SaveProgressState = failedCount > 0 ? "error" : "success";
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
    } finally{
      setSavingChanges(false);
      if (process.env.NODE_ENV !== "production") {
        console.timeEnd("player-lists-save-pending-changes");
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
    setPendingRemovals(new Set());
  };

  // Debounce player search in modal
  useEffect(() => {
    const timer = setTimeout(() => {
      handlePlayerSearch(playerSearchQuery);
    }, 300);

    return () => clearTimeout(timer);
  }, [playerSearchQuery]);

  // Loading state
  if (userLoading || (loading && lists.length === 0)) {
    return (
      <Container className="mt-4 page-lists-cafc lists-workspace" aria-label="Loading recruitment lists">
        <header className="lists-workspace__header"><h1>{headerTitle}</h1><p>{headerCopy}</p></header>
        <ListLoadingStatus loading initial />
        <div className={`lists-workspace__body lists-workspace__skeleton${listsPaneOpen ? "" : " lists-workspace__body--lists-hidden"}`} aria-hidden="true">
          <aside className="lists-workspace__sidebar" hidden={!listsPaneOpen}>
            <div className="lists-workspace__placeholder lists-workspace__placeholder--search" />
            {Array.from({ length: 11 }, (_, index) => <div key={index} className="lists-workspace__placeholder lists-workspace__placeholder--list" />)}
          </aside>
          <div className="lists-workspace__main">
            <div className="lists-workspace__placeholder lists-workspace__placeholder--toolbar" />
            <div className="lists-workspace__skeleton-table">
              {Array.from({ length: 9 }, (_, row) => <div key={row} className="lists-workspace__skeleton-row">
                {Array.from({ length: 5 }, (_, column) => <span key={column} className="lists-workspace__placeholder" />)}
              </div>)}
            </div>
          </div>
        </div>
      </Container>
    );
  }

  return (
    <Container className="mt-4 page-lists-cafc lists-workspace">
      {/* Error Alert */}
      {error && (
        <Alert variant="danger" dismissible onClose={() => setError(null)} className="mb-3">
          {error}
          {fetchError && <Button size="sm" variant="outline-danger" className="ms-3" onClick={() => { setError(null); void refetch(); }}>Try again</Button>}
        </Alert>
      )}

      {/* Header */}
      <div className="lists-workspace__header">
        <div className="d-flex justify-content-between align-items-center flex-wrap gap-3">
          <div>
            <h1>{headerTitle}</h1>
            <p>{headerCopy}</p>
          </div>
          <div className="d-flex align-items-center gap-3 flex-wrap">
            <div className="lists-workspace__header-meta">
              {headerAccessory}
              <span>{visibleListIds.size} lists selected</span>
            </div>
          </div>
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
        <div className={`lists-workspace__body${listsPaneOpen ? "" : " lists-workspace__body--lists-hidden"}`}>

          <div className={`lists-workspace__sidebar lists-workspace__pane${listsPaneOpen ? "" : " lists-workspace__pane--collapsed"}`}>
            <div className="lists-workspace__pane-heading">
              <h2 className="lists-workspace__section-title" hidden={!listsPaneOpen}>Lists</h2>
              <Button
                type="button"
                size="sm"
                variant="outline-secondary"
                className="lists-workspace__pane-toggle"
                aria-label={listsPaneOpen ? "Collapse lists pane" : "Expand lists pane"}
                aria-expanded={listsPaneOpen}
                aria-controls="recruitment-lists-selection-pane"
                title={listsPaneOpen ? "Collapse lists pane" : "Expand lists pane"}
                onClick={() => setListsPaneOpen((open) => !open)}
              >
                {listsPaneOpen ? <ChevronLeft size={16} aria-hidden="true" /> : <ChevronRight size={16} aria-hidden="true" />}
              </Button>
              <div className="lists-workspace__pane-bulk" hidden={!listsPaneOpen}>
                <Button size="sm" variant="link" onClick={() => toggleAllLists(true)}>
                  All
                </Button>
                <Button size="sm" variant="link" onClick={() => toggleAllLists(false)}>
                  None
                </Button>
              </div>
            </div>
          <aside id="recruitment-lists-selection-pane" aria-label="Shortlist selection" hidden={!listsPaneOpen}>
          {/* List Selection */}
          <div className="lists-workspace__selection">
            <div className="d-flex align-items-center flex-wrap gap-2 mb-2">
              <Button
                size="sm"
                variant="link"
                onClick={() => setPitchViewExpanded(!pitchViewExpanded)}
                aria-pressed={pitchViewExpanded}
                style={{ fontWeight: pitchViewExpanded ? "bold" : "normal" }}
                className="d-inline-flex align-items-center gap-1 lists-workspace__position-switch"
              >
                <Goal size={14} />
                Choose lists by position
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
              <div className="d-flex gap-2 flex-wrap align-items-center lists-workspace__list-options">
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
                      as="button"
                      type="button"
                      key={list.id}
                      bg=""
                      aria-pressed={isVisible}
                      onClick={() => toggleListVisibility(list.id)}
                      style={{
                        ...badgeStyles.pill,
                        border: 0,
                        backgroundColor: isVisible ? colors.primary : colors.gray[300],
                        color: isVisible ? colors.white : colors.gray[600],
                        cursor: "pointer",
                        transition: "all 0.2s ease",
                      }}
                    >
                      <span className="lists-workspace__list-check" aria-hidden="true">{isVisible && <Check size={12} />}</span><span className="lists-workspace__list-name">{list.list_name}</span><span className="lists-workspace__list-count">{list.player_count}</span>
                    </Badge>
                  );
                })}
              </div>
            )}
          </div>

          </aside>
          </div>

          <section className="lists-workspace__main" aria-label="Recruitment lists workspace">

          {/* Advanced Filters */}
          <AdvancedFilters
            compact
            pitchView={showShortlistPitch}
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
            showEligibilityFilters
          />


          {/* Actions Container */}
          <div className="lists-workspace__actions">
            {/* Action Buttons */}
            <div className="d-flex align-items-center gap-2 flex-wrap">
              <div role="group" aria-label="Player list view" className="d-inline-flex gap-1">
                <Button size="sm" variant={showShortlistPitch ? "outline-dark" : "dark"} aria-pressed={!showShortlistPitch} onClick={() => setShowShortlistPitch(false)}>
                  Table
                </Button>
                <Button
                  size="sm"
                  variant={showShortlistPitch ? "dark" : "outline-dark"}
                  aria-pressed={showShortlistPitch}
                  onClick={() => {
                    if (!filters.stages.length) handleFilterChange({ stages: ["Stage 4", "Stage 5"] });
                    setShowShortlistPitch(true);
                  }}
                >
                  <Goal size={14} className="me-1" />Shortlist Pitch
                </Button>
              </div>
              {/* Create New List Pill - Always visible */}
              <Button
                size="sm"
                variant="outline-secondary"
                onClick={openCreateModal}
                className="d-inline-flex align-items-center gap-1"
              >
                <Plus size={14} />
                New List
              </Button>

              {/* Add Players Button - Only visible when single list is selected */}
              {currentList && (
                <Button
                  size="sm"
                  variant="dark"
                  onClick={() => setShowAddPlayerModal(true)}
                >
                  + Add Players
                </Button>
              )}

              {/* List Actions Dropdown - Only visible when lists are selected */}
              {visibleListIds.size > 0 && (
                <Dropdown>
                  <Dropdown.Toggle
                    variant="outline-secondary"
                    size="sm"
                  >
                    <Settings size={14} className="me-1" />
                    List Actions
                  </Dropdown.Toggle>

                    <Dropdown.Menu>
                      <Dropdown.Item onClick={() => navigate(kanbanPath)} className="d-flex align-items-center gap-2">
                        <Kanban size={15} />
                        Switch to Kanban View
                      </Dropdown.Item>
                      <Dropdown.Divider />
                      <Dropdown.Item onClick={() => currentList && openEditModal(currentList)} disabled={!currentList} className="d-flex align-items-center gap-2">
                        <Pencil size={15} />
                        {currentList ? "Edit List" : "Edit List (select one)"}
                      </Dropdown.Item>
                      <Dropdown.Item onClick={() => currentList && handleDeleteList(currentList.id)} disabled={!currentList} className="d-flex align-items-center gap-2">
                        <Trash2 size={15} />
                        {currentList ? "Delete List" : "Delete List (select one)"}
                      </Dropdown.Item>
                      <Dropdown.Divider />
                      <Dropdown.Item onClick={handleExport} className="d-flex align-items-center gap-2">
                        <FileSpreadsheet size={15} />
                        Export CSV
                      </Dropdown.Item>
                    </Dropdown.Menu>
                  </Dropdown>
                )}

              {/* Sort Controls */}
              {visibleListIds.size > 0 && !showShortlistPitch && (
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
                    <option value="dataScore">Data score</option>
                    <option value="cafcStyle">CAFC Style Score</option>
                    <option value="physical">Physical</option>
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
                  {includeFlagReports && (
                    <Badge bg="secondary" className="ms-2" style={{ fontSize: "0.7rem" }}>
                      Report counts incl. flags
                    </Badge>
                  )}
                </>
              )}
            </div>

            {!showShortlistPitch && <ListLoadingStatus loading={loading} error={fetchError} onRetry={() => { setError(null); void refetch(); }} />}
            {visibleListIds.size > 0 && !currentList && !showShortlistPitch && (
              <div className="mt-2 text-muted" style={{ fontSize: "0.875rem" }}>
                Stage history is available for each of a player’s lists from their Actions menu. List edit and delete require one selected list.
              </div>
            )}
          </div>

          {showShortlistPitch && (
            <ShortlistPitch
              lists={visibleLists}
              loading={loading}
              loadingError={fetchError}
              onRetry={() => { setError(null); void refetch(); }}
              filterSummary={[
                filters.playerName && `Name: ${filters.playerName}`,
                filters.position && `Position: ${filters.position}`,
                filters.club && `Club: ${filters.club}`,
                filters.competition.length > 0 && `Competitions: ${filters.competition.join(", ")}`,
                (filters.minScore || filters.maxScore) && `Performance score: ${filters.minScore || "Any"}–${filters.maxScore || "Any"}`,
                (filters.minDataScore || filters.maxDataScore) && `Data score: ${filters.minDataScore || "Any"}–${filters.maxDataScore || "Any"}`,
                (filters.minStyleScore || filters.maxStyleScore) && `CAFC Style Score: ${filters.minStyleScore || "Any"}–${filters.maxStyleScore || "Any"}`,
                (filters.minPhysicalScore || filters.maxPhysicalScore) && `Physical: ${filters.minPhysicalScore || "Any"}–${filters.maxPhysicalScore || "Any"}`,
                (filters.minAge || filters.maxAge) && `Age: ${filters.minAge || "Any"}–${filters.maxAge || "Any"}`,
                (filters.minReports || filters.maxReports) && `Reports: ${filters.minReports || "Any"}–${filters.maxReports || "Any"}`,
                filters.recencyMonths && `Last ${filters.recencyMonths} months`,
                (filters.addedFrom || filters.addedTo) && `Added: ${filters.addedFrom || "Any"} to ${filters.addedTo || "Any"}`,
                filters.initialReasons.length > 0 && `Initial reasons: ${filters.initialReasons.join(", ")}`,
                !!filters.gbeStatuses?.length && `GBE: ${filterLabels(GBE_FILTER_OPTIONS, filters.gbeStatuses).join(", ")}`,
                !!filters.escStatuses?.length && `ESC: ${filterLabels(ESC_FILTER_OPTIONS, filters.escStatuses).join(", ")}`,
                filters.showFavourites === false && "Favourites hidden",
                filters.showSummerTransfers === false && "Summer transfers hidden",
                includeArchivedReports && "Archived reports included",
                includeFlagReports && "Flag reports included",
              ].filter((value): value is string => typeof value === "string" && value.length > 0)}
              stages={filters.stages}
              onStagesChange={(stages) => handleFilterChange({ stages })}
              getPlayerPath={getPlayerPath}
              pendingStageChanges={pendingStageChanges}
              pendingRemovals={pendingRemovals}
            />
          )}

          {!showShortlistPitch && visibleListIds.size === 0 && (
            <div className="lists-workspace__start">
              <h2>Select a list to start</h2>
              <p>Choose one or more lists from the filters to review players in the table.</p>
            </div>
          )}

          {visibleListIds.size > 0 && !showShortlistPitch && (
            <>
              {/* Content */}
              {sortedPlayers.length === 0 ? (
                <EmptyState
                  title="No Players Found"
                  message={currentList ? "Add players to start building your recruitment pipeline." : "No players in the selected lists."}
                  actionLabel={currentList ? "Add Players" : undefined}
                  onAction={currentList ? () => setShowAddPlayerModal(true) : undefined}
                />
              ) : (
                // Table View
                <div className="table-responsive">
                  <Table responsive hover striped className="table-compact table-sm">
                    <thead className="table-dark">
                      <tr>
                        <th onClick={() => handleSort("name")} style={{ cursor: "pointer" }}>
                          Player {sortField === "name" && (sortDirection === "asc" ? "↑" : "↓")}
                        </th>
                        <th onClick={() => handleSort("age")} style={{ cursor: "pointer" }}>
                          Age {sortField === "age" && (sortDirection === "asc" ? "↑" : "↓")}
                        </th>
                        <th onClick={() => handleSort("club")} style={{ cursor: "pointer" }}>
                          Club {sortField === "club" && (sortDirection === "asc" ? "↑" : "↓")}
                        </th>
                        <th onClick={() => handleSort("stage")} style={{ cursor: "pointer" }}>
                          Stage {sortField === "stage" && (sortDirection === "asc" ? "↑" : "↓")}
                        </th>
                        <th>Lists</th>
                        <th onClick={() => handleSort("score")} style={{ cursor: "pointer" }}>
                          Score {sortField === "score" && (sortDirection === "asc" ? "↑" : "↓")}
                        </th>
                        <th onClick={() => handleSort("dataScore")} style={{ cursor: "pointer" }}>
                          Data {sortField === "dataScore" && (sortDirection === "asc" ? "↑" : "↓")}
                        </th>
                        <th onClick={() => handleSort("cafcStyle")} style={{ cursor: "pointer" }} title="CAFC Style Score: style fit to the Charlton brief, 0–100">
                          Style {sortField === "cafcStyle" && (sortDirection === "asc" ? "↑" : "↓")}
                        </th>
                        <th onClick={() => handleSort("physical")} style={{ cursor: "pointer" }} title="Physical score: 100 is the average Championship player at his position">
                          Physical {sortField === "physical" && (sortDirection === "asc" ? "↑" : "↓")}
                        </th>
                        <th title="GBE and ESC eligibility from FMDB">GBE / ESC</th>
                        <th onClick={() => handleSort("reports")} style={{ cursor: "pointer" }}>
                          Reports {sortField === "reports" && (sortDirection === "asc" ? "↑" : "↓")}
                        </th>
                        <th onClick={() => handleSort("lastReport")} style={{ cursor: "pointer" }}>
                          Last Report {sortField === "lastReport" && (sortDirection === "asc" ? "↑" : "↓")}
                        </th>
                        <th>Actions</th>
                      </tr>
                    </thead>
                    <tbody>
                      {sortedPlayers.map((player) => {
                        const activeMembership = getMembershipContext(player);
                        const playerMemberships = getPlayerMemberships(player);

                        // Check for pending changes (for visual indicators)
                        const hasPendingStageChange = pendingStageChanges.has(player.item_id);
                        const pendingRemoval = pendingRemovals.has(player.item_id);
                        const currentStage = hasPendingStageChange
                          ? pendingStageChanges.get(player.item_id)!
                          : activeMembership?.stage || player.stage;
                        const isArchived = currentStage === "Archived";

                        return (
                          <tr
                            key={player.item_id}
                            style={{
                              backgroundColor: pendingRemoval
                                ? "rgba(239, 68, 68, 0.05)" // Light red for removals
                                : hasPendingStageChange
                                ? "rgba(245, 158, 11, 0.05)" // Light orange for stage changes
                                : isArchived
                                ? "#f9fafb" // Muted background for archived
                                : "transparent",
                              opacity: pendingRemoval ? 0.6 : isArchived ? 0.85 : 1,
                              textDecoration: pendingRemoval ? "line-through" : "none",
                              borderLeft: isArchived ? "3px solid #9ca3af" : "none",
                            }}
                          >
                            <td>
                              <a
                                href={getPlayerPath(player.universal_id)}
                                onClick={(e) => {
                                  e.preventDefault();
                                  navigate(getPlayerPath(player.universal_id));
                                }}
                                style={{ textDecoration: "none", color: theme.isDark ? "#60a5fa" : colors.primary }}
                              >
                                {player.recent_squad_change && (
                                  <OverlayTrigger
                                    trigger={["hover", "focus"]}
                                    placement="top"
                                    overlay={
                                      <Popover id={`squad-change-${player.item_id}`}>
                                        <Popover.Body>
                                          <strong>Recent squad change</strong><br />
                                          {player.recent_squad_change.old_squad || "Unknown"} → {player.recent_squad_change.new_squad || "Unknown"}
                                          {player.recent_squad_change.changed_at && (
                                            <><br /><small>{new Date(player.recent_squad_change.changed_at).toLocaleDateString("en-GB")}</small></>
                                          )}
                                        </Popover.Body>
                                      </Popover>
                                    }
                                  >
                                    <span
                                      role="img"
                                      aria-label="Recent squad change"
                                      title="Recent squad change"
                                      className="me-2 d-inline-block"
                                      style={{ width: "8px", height: "8px", borderRadius: "50%", backgroundColor: "#f59e0b", boxShadow: "0 0 4px rgba(245, 158, 11, 0.55)" }}
                                    />
                                  </OverlayTrigger>
                                )}
                                <strong>
                                  {player.player_name || `Unknown Player (ID: ${player.player_id || player.cafc_player_id})`}
                                </strong>
                                {filters.showSummerTransfers !== false && <ClubMoveDot move={player.club_move} />}
                                {filters.showFavourites !== false && playerFavorites.has(player.universal_id) && (
                                  <span
                                    className="ms-2 d-inline-flex align-items-center"
                                    title={favoriteTooltip(favoriteDetails[player.universal_id])}
                                    aria-label={favoriteTooltip(favoriteDetails[player.universal_id])}
                                    tabIndex={0}
                                    style={{ color: "#FFD700" }}
                                  >
                                    <Star size={14} fill="currentColor" aria-hidden="true" />
                                  </span>
                                )}
                                {getPlayerNotes(player.universal_id) && (
                                  <span
                                    className="ms-2 d-inline-flex align-items-center"
                                    style={{ opacity: 0.7 }}
                                    title="Has notes"
                                  >
                                    <StickyNote size={13} />
                                  </span>
                                )}
                                {hasPendingStageChange && (
                                  <Badge
                                    bg=""
                                    className="ms-2"
                                    style={{
                                      backgroundColor: "#f59e0b",
                                      color: "white",
                                      fontSize: "0.6rem",
                                      padding: "2px 6px",
                                      fontWeight: "600",
                                    }}
                                    title="Unsaved stage change"
                                  >
                                    UNSAVED
                                  </Badge>
                                )}
                                {pendingRemoval && (
                                  <Badge
                                    bg=""
                                    className="ms-2"
                                    style={{
                                      backgroundColor: "#ef4444",
                                      color: "white",
                                      fontSize: "0.6rem",
                                      padding: "2px 6px",
                                      fontWeight: "600",
                                    }}
                                    title="Pending removal"
                                  >
                                    REMOVING
                                  </Badge>
                                )}
                                {isArchived && !pendingRemoval && !hasPendingStageChange && (
                                  <>
                                    <Badge
                                      bg=""
                                      className="ms-2"
                                      style={{
                                        backgroundColor: "#9ca3af",
                                        color: "white",
                                        fontSize: "0.6rem",
                                        padding: "2px 6px",
                                        fontWeight: "600",
                                      }}
                                      title="Archived player"
                                    >
                                      ARCHIVED
                                    </Badge>
                                    {currentList && (
                                      <OverlayTrigger
                                        trigger={["hover", "focus"]}
                                        placement="top"
                                        overlay={
                                          <Popover id={`archive-popover-${player.item_id}`} style={{ maxWidth: "300px" }}>
                                            <Popover.Body>
                                              <ArchiveInfoContent
                                                itemId={player.item_id}
                                                fetchArchiveInfo={fetchArchiveInfo}
                                              />
                                            </Popover.Body>
                                          </Popover>
                                        }
                                      >
                                        <span
                                          style={{
                                            marginLeft: "4px",
                                            cursor: "pointer",
                                            color: "var(--color-text-muted)",
                                            display: "inline-flex",
                                            alignItems: "center",
                                          }}
                                          title="Archive details"
                                        >
                                          <Info size={12} />
                                        </span>
                                      </OverlayTrigger>
                                    )}
                                  </>
                                )}
                              </a>
                            </td>
                            <td>{player.age || "N/A"}</td>
                            <td>{player.squad_name || "Unknown"}</td>
                            <td>
                              {currentList && activeMembership ? (
                                <Form.Select
                                  size="sm"
                                  value={currentStage}
                                  onChange={(e) => handleStageChange(activeMembership.item_id, e.target.value, { ...player, stage: activeMembership.stage }, activeMembership.list_id)}
                                  disabled={pendingRemoval}
                                  style={{
                                    fontSize: "0.75rem",
                                    width: "110px",
                                    backgroundColor: getStageBgColor(currentStage),
                                    color: getStageTextColor(currentStage),
                                    border: hasPendingStageChange ? "2px solid #f59e0b" : "none",
                                    fontWeight: "600",
                                  }}
                                >
                                  {ACTIVE_STAGES.map(stage => (
                                    <option key={stage} value={stage}>{stage}</option>
                                  ))}
                                  <option value="Archived">Archived</option>
                                </Form.Select>
                              ) : (
                                <div className="d-flex flex-column gap-1" style={{ minWidth: "105px" }}>
                                  {playerMemberships.map((membership) => (
                                    <Badge
                                      key={`stage-${membership.item_id}`}
                                      bg=""
                                      style={{
                                        fontSize: "0.7rem",
                                        backgroundColor: getStageBgColor(membership.stage),
                                        color: getStageTextColor(membership.stage),
                                        fontWeight: "600",
                                        textAlign: "left",
                                      }}
                                      title={`${membership.list_name}: ${membership.stage}`}
                                    >
                                      {membership.stage}
                                    </Badge>
                                  ))}
                                  {!loadingMemberships && playerMemberships.length === 0 && (
                                    <span className="text-muted" style={{ fontSize: "0.75rem" }}>No stage</span>
                                  )}
                                </div>
                              )}
                            </td>
                            <td>
                              <MultiListBadges
                                universalId={player.universal_id}
                                maxVisible={99}
                                showStage={false}
                                memberships={batchMemberships[player.universal_id] || []}
                                loading={loadingMemberships}
                              />
                            </td>
                            <td>
                              {player.avg_performance_score !== null ? (
                                <GradeChip score={player.avg_performance_score} decimals={1} size="md" />
                              ) : (
                                <span className="text-muted">N/A</span>
                              )}
                            </td>
                            <td>
                              <ListDataScore score={player.data_score} />
                            </td>
                            <td>
                              <ListCafcStyle cafc={player.data_score?.cafc} />
                            </td>
                            <td>
                              <ListPhysical physical={player.data_score?.physical} />
                            </td>
                            <td>
                              <EligibilityPills gbe={player.eligibility?.gbe} esc={player.eligibility?.esc} size="sm" emptyDash />
                            </td>
                            <td>
                              <div className="d-inline-flex align-items-center gap-2">
                                <span>{player.report_count}</span>
                                {player.live_reports > 0 && (
                                  <ScoutingTypeBadge scoutingType="Live" count={player.live_reports} />
                                )}
                                {player.video_reports > 0 && (
                                  <ScoutingTypeBadge scoutingType="Video" count={player.video_reports} />
                                )}
                                {(player.intel_reports_count || 0) > 0 && (
                                  <Badge
                                    bg=""
                                    className="d-inline-flex align-items-center gap-1"
                                    title={`${player.intel_reports_count} intel report${player.intel_reports_count === 1 ? "" : "s"}`}
                                    style={{
                                      backgroundColor: "var(--color-surface)",
                                      color: "var(--color-text)",
                                      border: "1px solid var(--color-border)",
                                      fontSize: "0.75rem",
                                      padding: "3px 6px",
                                    }}
                                  >
                                    <FileSearch size={12} />
                                    {player.intel_reports_count}
                                  </Badge>
                                )}
                              </div>
                            </td>
                            <td>{formatLastReportDate(player.last_report_date)}</td>
                            <td>
                              <Dropdown align="end">
                                <Dropdown.Toggle size="sm" variant="outline-secondary">Actions</Dropdown.Toggle>
                                {/* Keep the menu outside the table's overflow clipping. */}
                                {createPortal(<Dropdown.Menu popperConfig={{ strategy: "fixed" }}>
                                  <Dropdown.Item onClick={() => handleOpenNotesModal(player)}><StickyNote size={14} className="me-2" />Notes</Dropdown.Item>
                                  {currentList ? (
                                    <Dropdown.Item onClick={() => openStageHistory(player, activeMembership)}>
                                      <History size={14} className="me-2" />Stage history
                                    </Dropdown.Item>
                                  ) : (
                                    <>
                                      <Dropdown.Header>Stage history</Dropdown.Header>
                                      {playerMemberships.map((membership) => (
                                        <Dropdown.Item key={`history-${membership.item_id}`} onClick={() => openStageHistory(player, membership)}>
                                          <History size={14} className="me-2" />{membership.list_name}
                                        </Dropdown.Item>
                                      ))}
                                    </>
                                  )}
                                  <Dropdown.Item onClick={() => openMoveModal(player)} disabled={playerMemberships.length === 0 && !activeMembership}>
                                    <ArrowRightLeft size={14} className="me-2" />Move to list
                                  </Dropdown.Item>
                                  <Dropdown.Divider />
                                  <Dropdown.Item onClick={() => handleToggleFavorite(player.universal_id)}>
                                    <Star size={14} className="me-2" fill={playerFavorites.has(player.universal_id) ? "currentColor" : "none"} />
                                    {playerFavorites.has(player.universal_id) ? "Remove from favorites" : "Add to favorites"}
                                  </Dropdown.Item>
                                  <Dropdown.Item onClick={() => handleToggleDecision(player.universal_id)}>
                                    {playerDecisions.has(player.universal_id) ? <CircleAlert size={14} className="me-2" /> : <Circle size={14} className="me-2" />}
                                    {playerDecisions.has(player.universal_id) ? "Remove decision" : "Mark as decision"}
                                  </Dropdown.Item>
                                  <Dropdown.Divider />
                                  <Dropdown.Item
                                    className="text-danger"
                                    onClick={() => handleRemovePlayer(activeMembership?.item_id || player.item_id, activeMembership?.list_id)}
                                    disabled={!activeMembership || pendingRemoval}
                                  >
                                    <Trash2 size={14} className="me-2" />{pendingRemoval ? "Removing…" : "Remove from list"}
                                  </Dropdown.Item>
                                </Dropdown.Menu>, document.body)}
                              </Dropdown>
                            </td>
                          </tr>
                        );
                      })}
                    </tbody>
                  </Table>
                </div>
              )}
            </>
          )}
          </section>
        </div>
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
                placeholder="e.g., Priority Targets"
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
          <Button variant="primary" onClick={handleSaveList} disabled={savingList || !listName.trim()}>
            {savingList ? (
              <>
                <Spinner as="span" animation="border" size="sm" className="me-2" />
                Saving...
              </>
            ) : editingList ? (
              "Update"
            ) : (
              "Create"
            )}
          </Button>
        </Modal.Footer>
      </Modal>

      {/* Add Players Modal (batch) */}
      <Modal show={showAddPlayerModal} onHide={closeAddPlayerModal} size="lg">
        <Modal.Header closeButton={!batchSubmitting}>
          <Modal.Title>
            Add Players to {visibleListIds.size === 1
              ? lists.find((list) => visibleListIds.has(list.id))?.list_name
              : "Selected Lists"}
          </Modal.Title>
        </Modal.Header>
        <Modal.Body>
          <Form.Group className="mb-3">
            <Form.Label>Search for players</Form.Label>
            <Form.Control
              type="text"
              placeholder="Search by name, club, or position..."
              value={playerSearchQuery}
              onChange={(e) => setPlayerSearchQuery(e.target.value)}
              disabled={batchSubmitting}
              autoFocus
            />
          </Form.Group>

          {searchingPlayers && (
            <div className="text-center py-4">
              <Spinner animation="border" className="me-2" />
              <span className="text-muted">Searching...</span>
            </div>
          )}

          {!searchingPlayers && playerSearchResults.length > 0 && (
            <div style={{ maxHeight: "260px", overflowY: "auto" }}>
              <ListGroup>
                {playerSearchResults.map((player, index) => {
                  const isLast = index === playerSearchResults.length - 1;
                  const alreadyOnList = isPlayerAlreadyOnList(player.universal_id);
                  const alreadyInBatch = isPlayerAlreadyInBatch(player.universal_id);
                  const blocked = alreadyOnList || alreadyInBatch;
                  return (
                    <ListGroup.Item
                      key={player.universal_id}
                      ref={isLast ? (lastPlayerResultRef as any) : undefined}
                      action={!blocked}
                      disabled={blocked || batchSubmitting}
                      onClick={() => !blocked && !batchSubmitting && handleAddPlayerToBatch(player)}
                      className="d-flex justify-content-between align-items-center"
                      style={{ cursor: blocked ? "default" : "pointer" }}
                    >
                      <div>
                        <strong>
                          {player.player_name || `Unknown Player (ID: ${player.player_id || player.cafc_player_id})`}
                        </strong>
                        <div className="text-muted small">
                          {player.position && `${player.position} • `}
                          {player.squad_name || "Unknown Club"}
                          {player.age && ` • Age ${player.age}`}
                        </div>
                      </div>
                      {blocked ? (
                        <span className="text-muted small">
                          {alreadyOnList ? "Already on this list" : "Already added"}
                        </span>
                      ) : (
                        <span style={{ color: colors.primary, fontSize: "0.9rem" }}>Add →</span>
                      )}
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
            playerSearchQuery.trim() &&
            playerSearchResults.length === 0 && (
              <Alert variant="info">No players found matching "{playerSearchQuery}"</Alert>
            )}

          {!searchingPlayers && !playerSearchQuery.trim() && batchPlayers.length === 0 && (
            <div className="text-center text-muted py-4">
              <p>Start typing to search for players</p>
            </div>
          )}

          {batchPlayers.length > 0 && (
            <div className="mt-3">
              <div className="d-flex justify-content-between align-items-center mb-2">
                <Form.Label className="mb-0">
                  {batchPlayers.length} player{batchPlayers.length === 1 ? "" : "s"} selected
                </Form.Label>
                {batchSubmitting && (
                  <span className="text-muted small">
                    {batchProgress.current} of {batchProgress.total} added...
                  </span>
                )}
              </div>
              <div style={{ maxHeight: "300px", overflowY: "auto", display: "flex", flexDirection: "column", gap: "6px" }}>
                {batchPlayers.map(({ player, reason }) => {
                  const row = batchRowStatus[player.universal_id];
                  const isDone = row?.status === "success" || row?.status === "error";
                  return (
                    <div
                      key={player.universal_id}
                      className="d-flex align-items-center"
                      style={{
                        gap: "10px",
                        padding: "8px 10px",
                        border: `1px solid ${row?.status === "success" ? colors.success ?? "#2f855a" : row?.status === "error" ? colors.danger ?? "#c53030" : colors.gray[300]}`,
                        borderRadius: borderRadius.md ?? "6px",
                        background: row?.status === "success" ? "rgba(47,133,90,0.08)" : "transparent",
                        transition: "background 0.2s ease, border-color 0.2s ease",
                      }}
                    >
                      <div style={{ width: "20px", textAlign: "center", flexShrink: 0 }}>
                        {row?.status === "saving" && <Spinner animation="border" size="sm" />}
                        {row?.status === "success" && <span style={{ color: "#2f855a" }}>✔</span>}
                        {row?.status === "error" && <span style={{ color: "#c53030" }}>✕</span>}
                      </div>
                      <div style={{ flex: 1, minWidth: 0 }}>
                        <div className="text-truncate" style={{ fontSize: "0.9rem", fontWeight: 500 }}>
                          {player.player_name}
                        </div>
                        <div className="text-muted small text-truncate">
                          {player.position && `${player.position} • `}
                          {player.squad_name || "Unknown Club"}
                        </div>
                        {row?.status === "error" && row.error && (
                          <div className="small" style={{ color: "#c53030" }}>{row.error}</div>
                        )}
                      </div>
                      <Form.Select
                        size="sm"
                        style={{ width: "220px", flexShrink: 0 }}
                        value={reason}
                        disabled={batchSubmitting}
                        onChange={(e) => handleBatchReasonChange(player.universal_id, e.target.value)}
                      >
                        <option value="">Select a reason...</option>
                        {stage1ReasonOptions.map((r) => (
                          <option key={r} value={r}>{r}</option>
                        ))}
                      </Form.Select>
                      {!isDone && (
                        <span
                          role="button"
                          className="text-muted"
                          style={{ cursor: batchSubmitting ? "default" : "pointer", flexShrink: 0 }}
                          onClick={() => !batchSubmitting && handleRemovePlayerFromBatch(player.universal_id)}
                        >
                          ✕
                        </span>
                      )}
                    </div>
                  );
                })}
              </div>
            </div>
          )}
        </Modal.Body>
        <Modal.Footer>
          <Button variant="outline-secondary" onClick={closeAddPlayerModal} disabled={batchSubmitting}>
            Cancel
          </Button>
          <Button
            style={buttonStyles.primary}
            disabled={
              batchPlayers.length === 0 ||
              batchPlayers.some((b) => !b.reason) ||
              batchSubmitting
            }
            onClick={confirmAddPlayerBatch}
          >
            {batchSubmitting ? (
              <>
                <Spinner animation="border" size="sm" className="me-2" />
                Adding...
              </>
            ) : (
              `Add ${batchPlayers.length || ""} Player${batchPlayers.length === 1 ? "" : "s"}`
            )}
          </Button>
        </Modal.Footer>
      </Modal>

      {/* Move Player Modal */}
      <Modal
        show={!!moveModalPlayer}
        onHide={() => !movingPlayer && setMoveModalPlayer(null)}
        centered
      >
        <Modal.Header closeButton={!movingPlayer}>
          <Modal.Title>Move {moveModalPlayer?.player_name}</Modal.Title>
        </Modal.Header>
        <Modal.Body>
          <p className="text-muted small">
            This removes the player from the source list and adds them to the destination list with the same stage.
          </p>
          <Form.Group className="mb-3">
            <Form.Label>Move from</Form.Label>
            <Form.Select
              value={moveSourceMembership?.item_id || ""}
              disabled={movingPlayer}
              onChange={(event) => {
                const membership = getPlayerMemberships(moveModalPlayer).find(
                  (item) => item.item_id === Number(event.target.value)
                );
                setMoveSourceMembership(membership || null);
                setMoveDestinationListId("");
              }}
            >
              <option value="">Select source list</option>
              {getPlayerMemberships(moveModalPlayer).map((membership) => (
                <option key={membership.item_id} value={membership.item_id}>
                  {membership.list_name} · {membership.stage}
                </option>
              ))}
            </Form.Select>
          </Form.Group>
          <Form.Group>
            <Form.Label>Move to</Form.Label>
            <Form.Select
              value={moveDestinationListId}
              disabled={!moveSourceMembership || movingPlayer}
              onChange={(event) => setMoveDestinationListId(event.target.value)}
            >
              <option value="">Select destination list</option>
              {lists
                .filter((list) => list.id !== moveSourceMembership?.list_id)
                .map((list) => {
                  const alreadyMember = getPlayerMemberships(moveModalPlayer).some(
                    (membership) => membership.list_id === list.id
                  );
                  return (
                    <option key={list.id} value={list.id} disabled={alreadyMember}>
                      {list.list_name}{alreadyMember ? " (already in this list)" : ""}
                    </option>
                  );
                })}
            </Form.Select>
          </Form.Group>
        </Modal.Body>
        <Modal.Footer>
          <Button variant="secondary" onClick={() => setMoveModalPlayer(null)} disabled={movingPlayer}>Cancel</Button>
          <Button variant="primary" onClick={confirmMovePlayer} disabled={!moveSourceMembership || !moveDestinationListId || movingPlayer}>
            {movingPlayer ? <><Spinner animation="border" size="sm" className="me-2" />Moving...</> : "Move player"}
          </Button>
        </Modal.Footer>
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
        }}
        playerName={stageReasonModalData?.playerName || ""}
        targetStage={stageReasonModalData?.targetStage || "Stage 1"}
        reasons={
          stageReasonModalData?.targetStage === "Stage 1"
            ? stage1ReasonOptions
            : archivedReasonOptions
        }
        onConfirm={confirmStageChange}
        loading={savingChanges}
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

      {/* Floating Save/Discard Changes Button */}
      {currentList && (pendingStageChanges.size > 0 || pendingRemovals.size > 0 || saveProgress.state !== "idle") && (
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
    </Container>
  );
};

export default PlayerListsPage;
