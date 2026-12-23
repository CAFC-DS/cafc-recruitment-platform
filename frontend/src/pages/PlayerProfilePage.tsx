import IntelCardFacts from "../components/IntelCardFacts";
import React, { useState, useEffect, useMemo, lazy, Suspense } from "react";
import { useParams, useNavigate, useSearchParams } from "react-router-dom";
import {
  Container,
  Row,
  Col,
  Card,
  Button,
  Form,
  Alert,
  Spinner,
  Modal,
  Table,
  Dropdown,
  Collapse,
  OverlayTrigger,
  Popover,
} from "react-bootstrap";
import { PolarArea } from "react-chartjs-2";
import ChartDataLabels from "chartjs-plugin-datalabels";
import {
  Chart as ChartJS,
  RadialLinearScale,
  PointElement,
  LineElement,
  Filler,
  ArcElement,
  Tooltip,
  Legend,
} from "chart.js";
import axiosInstance from "../axiosInstance";
import PlayerReportModal from "../components/PlayerReportModal";
import IntelReportModal from "../components/IntelReportModal";
import IntelModal from "../components/IntelModal";
import ScoutingAssessmentModal from "../components/ScoutingAssessmentModal";
import AgentRecommendationModal from "../components/AgentRecommendationModal";
import SubmissionStatusBadge from "../components/agents/SubmissionStatusBadge";
import ShareLinkModal from "../components/ShareLinkModal";
import { useViewMode } from "../contexts/ViewModeContext";
import { useCurrentUser } from "../hooks/useCurrentUser";
import { useTheme } from "../contexts/ThemeContext";
import { getFlagColor, getRecommendationColor, getContrastTextColor, getGradeColor } from "../utils/colorUtils";
import { extractVSSScore } from "../utils/reportUtils";
import GradeChip from "../components/GradeChip";
import GradeLabelChip from "../components/GradeLabelChip";
import ScoutingTypeBadge from "../components/ScoutingTypeBadge";
import ShimmerLoading from "../components/ShimmerLoading";

import PlayerPositionPitchMap from "../components/player/PlayerPositionPitchMap";
import PlayerDataScore from "../components/player/PlayerDataScore";
import PlayerEligibility from "../components/player/PlayerEligibility";
import useEligibility from "../components/eligibility/useEligibility";
import "../components/player/TechnicalDataSection.css";
import "../components/player/PlayerProfileTabs.css";
import {
  Activity,
  Flag,
  Clapperboard,
  TriangleAlert,
  History,
  Calendar,
  Eye,
  Link2,
  Pencil,
  Trash2,
  ClipboardList,
  BarChart3,
  Target,
  BadgeCheck,
} from "lucide-react";
import { getStageBgColor, getStageTextColor } from "../styles/playerLists.theme";
import { getRecommendationStatusConfig } from "../utils/agentRecommendationStatus";
import {
  PlayerProfile,
  PlayerAttributes,
  AttributeData,
  PlayerFlowHistoryResponse,
  FlowHistoryEvent,
} from "../types/Player";
import {
  getAttributeGroup as getAttributeGroupFor,
  getAttributeGroupColor as getAttributeGroupColorFor,
} from "../utils/attributeGroups";

// Load the analysis panels only when selected.
const TechnicalDataSection = lazy(() => import("../components/player/TechnicalDataSection"));
const PhysicalDataTab = lazy(() => import("../components/player/PhysicalDataTab"));
const PlayerStyleData = lazy(() => import("../components/player/PlayerStyleData"));
const GbeTab = lazy(() => import("../components/player/GbeTab"));

const PLAYER_PROFILE_TABS = [
  { id: "profile", label: "Profile", Icon: ClipboardList },
  { id: "technical", label: "Technical Data", Icon: BarChart3 },
  { id: "physical", label: "Physical Data", Icon: Activity },
  { id: "style", label: "Style Score", Icon: Target },
  { id: "gbe", label: "GBE", Icon: BadgeCheck },
] as const;
type PlayerProfileTab = typeof PLAYER_PROFILE_TABS[number]["id"];

ChartJS.register(
  RadialLinearScale,
  PointElement,
  LineElement,
  Filler,
  Tooltip,
  Legend,
  ArcElement,
  ChartDataLabels,
);

interface ScoutReport {
  report_id: number;
  report_date: string;
  scout_name: string;
  is_archived?: boolean;
  summary?: string;
  game_date: string | null;
  fixture: string | null;
  fixture_date: string | null;
  overall_rating: number | null;
  attribute_count: number;
  report_type: string | null;
  position_played: string | null;
  flag_category?: string;
  clip_category?: string;
  scouting_type?: string;
  is_potential?: boolean;
  user_id?: number;
}

interface ScoutReportsData {
  player_id: number;
  total_reports: number;
  reports: ScoutReport[];
}

// Helper functions for flag badges
const getFlagBadge = (report: ScoutReport) => {
  // For archived reports, show grade badge in table view
  if (report.is_archived && report.flag_category) {
    // Format grade text to split on "/" for better wrapping
    const gradeText = report.flag_category.includes('/')
      ? report.flag_category.split('/').map((part, index, array) => (
          <React.Fragment key={index}>
            {part.trim()}{index < array.length - 1 && '/'}
            {index < array.length - 1 && <br />}
          </React.Fragment>
        ))
      : report.flag_category;

    return (
      <span
        className="badge-grade"
        style={{
          backgroundColor: getGradeColor(report.flag_category),
          color: "white",
          fontSize: "0.8rem",
          padding: "4px 8px",
          fontWeight: "500",
          lineHeight: "1.2",
        }}
        title={`Grade: ${report.flag_category}`}
      >
        {gradeText}
      </span>
    );
  }

  // For regular flag reports, show flag emoji with color
  const flagColor = getFlagColor(report.flag_category || "");
  return (
    <span
      className="badge"
      style={{
        backgroundColor: flagColor,
        color: "white",
        border: "none",
        cursor: "pointer",
        fontWeight: "500",
      }}
      title={`Flag: ${report.flag_category || "Unknown"}`}
    >
      <Flag size={12} fill="white" stroke="white" />
    </span>
  );
};

const getScoutingTypeBadge = (scoutingType: string) => {
  return <ScoutingTypeBadge scoutingType={scoutingType} size="md" />;
};

// Age at a given date (used so clip cards show the player's age at the report's
// match date, matching the report modal — not the player's current age).
const ageAtDate = (
  birthDateStr?: string | null,
  atDateStr?: string | null,
): number | null => {
  if (!birthDateStr) return null;
  const bd = new Date(birthDateStr);
  const at =
    atDateStr && atDateStr !== "N/A" ? new Date(atDateStr) : new Date();
  if (isNaN(bd.getTime()) || isNaN(at.getTime())) return null;
  let age = at.getFullYear() - bd.getFullYear();
  const m = at.getMonth() - bd.getMonth();
  if (m < 0 || (m === 0 && at.getDate() < bd.getDate())) age--;
  return age < 0 || isNaN(age) ? null : age;
};

const getReportTypeBadge = (
  reportType: string,
  _scoutingType: string,
  report: ScoutReport,
) => {
  // Archived reports show the ARCHIVED banner at the top instead of a tag badge
  // — except Clips, which still surface their sentiment badge.
  if (report.is_archived && reportType.toLowerCase() !== "clips") {
    return null;
  }

  switch (reportType.toLowerCase()) {
    case "flag":
    case "flag assessment":
      return getFlagBadge(report);
    case "clips":
      return (
        <>
          <span className="badge badge-neutral-grey" title="Clip">
            <Clapperboard size={13} />
          </span>
          {report.clip_category && (
            <span
              className="badge ms-1"
              style={{
                backgroundColor: getFlagColor(report.clip_category),
                color: "white",
                border: "none",
                fontWeight: "500",
              }}
              title={`Sentiment: ${report.clip_category}`}
            >
              {report.clip_category}
            </span>
          )}
        </>
      );
    case "player assessment":
    case "player":
      return null; // Remove Player Assessment badge
    default:
      return <span className="badge badge-neutral-grey">{reportType}</span>;
  }
};

const getFlowHistoryEventLabel = (eventType: FlowHistoryEvent["event_type"]) => {
  const labels: Record<FlowHistoryEvent["event_type"], string> = {
    list_added: "List Added",
    stage_changed: "Stage Change",
    recommendation_submitted: "Recommendation",
    recommendation_status_changed: "Review Update",
    recommendation_agent_status_changed: "Agent Update",
    recommendation_note_added: "Note Added",
  };

  return labels[eventType] || "Flow Event";
};

const getFlowHistoryBadgeStyle = (eventType: FlowHistoryEvent["event_type"], isDark: boolean): React.CSSProperties => {
  const lightStyles: Record<FlowHistoryEvent["event_type"], React.CSSProperties> = {
    list_added: {
      backgroundColor: "#e8f7ee",
      color: "#166534",
      border: "1px solid #bbf7d0",
    },
    stage_changed: {
      backgroundColor: "#eef2ff",
      color: "#3730a3",
      border: "1px solid #c7d2fe",
    },
    recommendation_submitted: {
      backgroundColor: "#fff4e5",
      color: "#9a3412",
      border: "1px solid #fed7aa",
    },
    recommendation_status_changed: {
      backgroundColor: "#ecfeff",
      color: "#155e75",
      border: "1px solid #a5f3fc",
    },
    recommendation_agent_status_changed: {
      backgroundColor: "#f5f3ff",
      color: "#6b21a8",
      border: "1px solid #ddd6fe",
    },
    recommendation_note_added: {
      backgroundColor: "#f1f5f9",
      color: "#334155",
      border: "1px solid #e2e8f0",
    },
  };

  // Light pastel backgrounds read poorly against a dark page - translucent
  // tinted backgrounds with lighter text instead.
  const darkStyles: Record<FlowHistoryEvent["event_type"], React.CSSProperties> = {
    list_added: {
      backgroundColor: "rgba(34, 197, 94, 0.15)",
      color: "#4ade80",
      border: "1px solid rgba(34, 197, 94, 0.4)",
    },
    stage_changed: {
      backgroundColor: "rgba(129, 140, 248, 0.18)",
      color: "#a5b4fc",
      border: "1px solid rgba(129, 140, 248, 0.4)",
    },
    recommendation_submitted: {
      backgroundColor: "rgba(245, 158, 11, 0.18)",
      color: "#fbbf24",
      border: "1px solid rgba(245, 158, 11, 0.4)",
    },
    recommendation_status_changed: {
      backgroundColor: "rgba(45, 212, 191, 0.18)",
      color: "#5eead4",
      border: "1px solid rgba(45, 212, 191, 0.4)",
    },
    recommendation_agent_status_changed: {
      backgroundColor: "rgba(167, 139, 250, 0.18)",
      color: "#c4b5fd",
      border: "1px solid rgba(167, 139, 250, 0.4)",
    },
    recommendation_note_added: {
      backgroundColor: "rgba(148, 163, 184, 0.18)",
      color: "#cbd5e1",
      border: "1px solid rgba(148, 163, 184, 0.4)",
    },
  };

  const styles = isDark ? darkStyles : lightStyles;
  return styles[eventType] || styles.list_added;
};

const getFlowHistoryAccentColor = (eventType: FlowHistoryEvent["event_type"], isDark: boolean) => {
  const lightColors: Record<FlowHistoryEvent["event_type"], string> = {
    list_added: "#b91c1c",
    stage_changed: "#374151",
    recommendation_submitted: "#d97706",
    recommendation_status_changed: "#0f766e",
    recommendation_agent_status_changed: "#6d28d9",
    recommendation_note_added: "#475569",
  };
  const darkColors: Record<FlowHistoryEvent["event_type"], string> = {
    list_added: "#ef4444",
    stage_changed: "#9ca3af",
    recommendation_submitted: "#f59e0b",
    recommendation_status_changed: "#2dd4bf",
    recommendation_agent_status_changed: "#a78bfa",
    recommendation_note_added: "#94a3b8",
  };

  const colors = isDark ? darkColors : lightColors;
  return colors[eventType] || (isDark ? "#ef4444" : "#b91c1c");
};

const formatFlowHistoryTimestamp = (value?: string | null) =>
  value ? new Date(value).toLocaleString("en-GB") : "Unknown date";

const formatFlowHistoryWage = (event: FlowHistoryEvent) => {
  if (!event.expected_wages_per_week) return null;
  return `${event.expected_wages_currency || "GBP"} ${event.expected_wages_per_week} p/w${
    event.wage_basis ? ` (${event.wage_basis})` : ""
  }`;
};

const getFlowHistoryContext = (event: FlowHistoryEvent) => {
  if (event.event_type === "list_added") {
    return [event.list_name, event.actor_name].filter(Boolean).join(" · ");
  }

  if (event.event_type === "stage_changed") {
    return [event.list_name, event.reason, event.actor_name].filter(Boolean).join(" · ");
  }

  if (event.event_type === "recommendation_submitted") {
    // Deal details as submitted - not the recommendation's current status,
    // which reflects a later decision, not what was true on submission day.
    return [event.transfer_fee, formatFlowHistoryWage(event), event.agreement_type]
      .filter(Boolean)
      .join(" · ");
  }

  if (event.event_type === "recommendation_status_changed") {
    return [event.agent_name, event.agency, event.actor_name].filter(Boolean).join(" · ");
  }

  if (event.event_type === "recommendation_agent_status_changed") {
    return [event.agent_name, event.agency].filter(Boolean).join(" · ");
  }

  if (event.event_type === "recommendation_note_added") {
    return event.actor_name ? `Written by ${event.actor_name}` : "";
  }

  return [event.list_name, event.actor_name].filter(Boolean).join(" · ");
};

const getFlowHistorySnapshot = (event: FlowHistoryEvent) => {
  if (event.event_type === "stage_changed") {
    return [event.old_stage ? `From ${event.old_stage}` : null, event.reason].filter(Boolean).join(" · ");
  }

  if (event.event_type === "list_added") {
    return event.list_name || event.subtitle || "";
  }

  if (event.event_type === "recommendation_submitted") {
    return [event.agent_name, event.agency].filter(Boolean).join(" · ");
  }

  if (event.event_type === "recommendation_status_changed") {
    return event.subtitle || event.recommendation_status || "";
  }

  if (event.event_type === "recommendation_agent_status_changed") {
    return event.agent_status ? `Availability: ${event.agent_status}` : "";
  }

  if (event.event_type === "recommendation_note_added") {
    return event.subtitle || "";
  }

  return event.subtitle || "";
};

// Small pill used inside the compact per-event-type visual (not the badge/kicker).
const FlowHistoryChip: React.FC<{ children: React.ReactNode; tone?: "neutral" | "accent" }> = ({
  children,
  tone = "neutral",
}) => (
  <span
    className={`flow-history-chip ${tone === "accent" ? "flow-history-chip-accent" : ""}`}
  >
    {children}
  </span>
);

// Compact, event-type-specific visual shown by default in the detail card
// (replaces a generic label/value grid with something tailored to what
// actually happened - a stage arrow for stage changes, deal chips for
// recommendations, etc). The fuller grid is still available on expand.
// A chip colored to match a recommendation review status's real brand color
// (the same green/amber/purple/red used everywhere else that status appears -
// SubmissionStatusBadge, the agent portal, etc) rather than a generic tone.
const FlowHistoryStatusChip: React.FC<{ status?: string | null; isDark: boolean }> = ({ status, isDark }) => {
  if (!status) return null;
  const config = getRecommendationStatusConfig(status);
  const palette = isDark ? config.darkColor : config.color;
  return (
    <span
      className="flow-history-chip"
      style={{ backgroundColor: palette.bg, color: palette.text, borderColor: palette.border }}
    >
      {status}
    </span>
  );
};

const FlowHistoryCompactVisual: React.FC<{ event: FlowHistoryEvent; isDark: boolean }> = ({ event, isDark }) => {
  if (event.event_type === "stage_changed") {
    return (
      <div className="flow-history-compact-transition">
        {event.old_stage ? (
          <>
            <span
              className="badge"
              style={{
                backgroundColor: getStageBgColor(event.old_stage),
                color: getStageTextColor(event.old_stage),
                fontSize: "0.78rem",
                fontWeight: 600,
              }}
            >
              {event.old_stage}
            </span>
            <span className="flow-history-compact-arrow">→</span>
          </>
        ) : null}
        {event.new_stage ? (
          <span
            className="badge"
            style={{
              backgroundColor: getStageBgColor(event.new_stage),
              color: getStageTextColor(event.new_stage),
              fontSize: "0.78rem",
              fontWeight: 600,
            }}
          >
            {event.new_stage}
          </span>
        ) : null}
        {event.reason ? <FlowHistoryChip>{event.reason}</FlowHistoryChip> : null}
      </div>
    );
  }

  if (event.event_type === "list_added") {
    return (
      <div className="flow-history-compact-chips">
        {event.list_name ? <FlowHistoryChip tone="accent">{event.list_name}</FlowHistoryChip> : null}
        {event.new_stage ? (
          <span
            className="badge"
            style={{
              backgroundColor: getStageBgColor(event.new_stage),
              color: getStageTextColor(event.new_stage),
              fontSize: "0.78rem",
              fontWeight: 600,
            }}
          >
            {event.new_stage}
          </span>
        ) : null}
      </div>
    );
  }

  if (event.event_type === "recommendation_submitted") {
    return (
      <div className="flow-history-compact-chips">
        {event.agent_name ? <FlowHistoryChip tone="accent">{event.agent_name}</FlowHistoryChip> : null}
        {event.agency ? <FlowHistoryChip>{event.agency}</FlowHistoryChip> : null}
      </div>
    );
  }

  if (event.event_type === "recommendation_status_changed") {
    return (
      <>
        <div className="flow-history-compact-transition">
          {event.subtitle ? (
            event.subtitle.split(" → ").map((part, index, arr) => (
              <React.Fragment key={`${part}-${index}`}>
                <FlowHistoryStatusChip status={part} isDark={isDark} />
                {index < arr.length - 1 ? <span className="flow-history-compact-arrow">→</span> : null}
              </React.Fragment>
            ))
          ) : (
            <FlowHistoryStatusChip status={event.recommendation_status} isDark={isDark} />
          )}
        </div>
        {event.description ? <div className="flow-history-compact-note">{event.description}</div> : null}
      </>
    );
  }

  if (event.event_type === "recommendation_agent_status_changed") {
    return (
      <div className="flow-history-compact-chips">
        {event.agent_status ? <FlowHistoryChip tone="accent">{event.agent_status}</FlowHistoryChip> : null}
        {event.agent_name ? <FlowHistoryChip>{event.agent_name}</FlowHistoryChip> : null}
      </div>
    );
  }

  if (event.event_type === "recommendation_note_added") {
    return (
      <div className="flow-history-compact-note">
        {event.description}
      </div>
    );
  }

  return null;
};

const PlayerProfilePage: React.FC = () => {
  const { playerId, cafcPlayerId } = useParams<{
    playerId?: string;
    cafcPlayerId?: string;
  }>();

  // Determine which ID to use - external or manual
  const actualPlayerId = playerId || cafcPlayerId;
  const navigate = useNavigate();
  const { theme } = useTheme();
  const { viewMode, setViewMode } = useViewMode();
  const { canAccessScoutApp, canGenerateShareLinks, canManageIntel, canSeeAllReports, canViewFlowHistory, isAdmin, isIntelReviewer, user } = useCurrentUser();
  const [profile, setProfile] = useState<PlayerProfile | null>(null);
  const [attributes, setAttributes] = useState<PlayerAttributes | null>(null);
  const [scoutReportsData, setScoutReportsData] =
    useState<ScoutReportsData | null>(null);
  const [flowHistoryData, setFlowHistoryData] =
    useState<PlayerFlowHistoryResponse | null>(null);
  const [selectedFlowHistoryEventId, setSelectedFlowHistoryEventId] = useState<string | null>(null);
  const [flowDetailExpanded, setFlowDetailExpanded] = useState(false);
  const [loading, setLoading] = useState(true);
  const [attributesLoading, setAttributesLoading] = useState(true);
  const [scoutReportsLoading, setScoutReportsLoading] = useState(true);
  const [flowHistoryLoading, setFlowHistoryLoading] = useState(true);
  const [error, setError] = useState("");
  const [flowHistoryError, setFlowHistoryError] = useState("");
  const [selectedReport, setSelectedReport] = useState(null);
  const [showReportModal, setShowReportModal] = useState(false);
  const [showIntelModal, setShowIntelModal] = useState(false);
  const [selectedIntelId, setSelectedIntelId] = useState<number | null>(null);
  const [loadingReportId, setLoadingReportId] = useState<number | null>(null);
  const [showEditIntelModal, setShowEditIntelModal] = useState(false);
  const [editMode, setEditMode] = useState(false);
  const [editReportData, setEditReportData] = useState<any>(null);
  const [editReportId, setEditReportId] = useState<number | null>(null);
  const [showDeleteModal, setShowDeleteModal] = useState(false);
  const [deleteReportId, setDeleteReportId] = useState<number | null>(null);
  const [deleteLoading, setDeleteLoading] = useState(false);
  const [showShareModal, setShowShareModal] = useState(false);
  const [shareReportId, setShareReportId] = useState<number | null>(null);
  const [shareReportKind, setShareReportKind] = useState<"scout" | "intel">("scout");

  // Scout report edit/delete state
  const [editScoutReportId, setEditScoutReportId] = useState<number | null>(null);
  const [editScoutReportData, setEditScoutReportData] = useState<any>(null);
  const [showEditScoutModal, setShowEditScoutModal] = useState(false);
  const [deleteScoutReportId, setDeleteScoutReportId] = useState<number | null>(null);
  const [deleteScoutLoading, setDeleteScoutLoading] = useState(false);
  const [showDeleteScoutModal, setShowDeleteScoutModal] = useState(false);

  // Archive information state
  const [archiveInfo, setArchiveInfo] = useState<Array<{
    listName: string;
    reason: string;
    date: string;
    changedBy: string;
    previousStage: string;
  }>>([]);

  // Notes functionality
  const [showAddNoteModal, setShowAddNoteModal] = useState(false);
  const [newNote, setNewNote] = useState("");
  const [isPrivateNote, setIsPrivateNote] = useState(true);
  const [addingNote, setAddingNote] = useState(false);

  // Position filter for radar charts - updated for multi-select
  const [selectedPositions, setSelectedPositions] = useState<string[]>([]);
  const [positionAttributes, setPositionAttributes] = useState<string[]>([]);
  // { attribute name: chart group } for the positions behind positionAttributes,
  // from the backend's POSITION_ATTRIBUTES (see utils/attributeGroups.ts).
  const [positionAttributeGroups, setPositionAttributeGroups] = useState<Record<string, string>>({});

  // Load the chart group of every attribute for the given positions. When two
  // positions disagree on an attribute's group, the first position wins.
  const loadPositionAttributeGroups = async (positions: string[]) => {
    try {
      const responses = await Promise.all(
        positions.map((pos) => axiosInstance.get(`/attribute_groups/${pos}`))
      );
      const merged: Record<string, string> = {};
      responses.forEach((res) => {
        Object.entries(res.data || {}).forEach(([name, group]) => {
          if (!(name in merged)) merged[name] = group as string;
        });
      });
      setPositionAttributeGroups(merged);
    } catch (error) {
      console.error("Error fetching attribute groups:", error);
      setPositionAttributeGroups({});
    }
  };
  const [positionAttributeScores, setPositionAttributeScores] = useState<{
    [key: string]: number;
  }>({});
  const [availablePositions, setAvailablePositions] = useState<string[]>([]);
  const [positionCounts, setPositionCounts] = useState<Array<{position: string, report_count: number}>>([]);

  // Report filtering for attribute analysis
  const [selectedReportIds, setSelectedReportIds] = useState<number[]>([]);
  const [filteredReports, setFilteredReports] = useState<any[]>([]);
  const [filteredAttributeScores, setFilteredAttributeScores] = useState<{
    [key: string]: { avg_score: number; report_count: number };
  }>({});

  // Report carousel controls
  const [currentReportPage, setCurrentReportPage] = useState(0);

  // Collapsible sections
  const [flowHistoryExpanded, setFlowHistoryExpanded] = useState(true);
  const [scoutingHistoryExpanded, setScoutingHistoryExpanded] = useState(true);
  const [intelExpanded, setIntelExpanded] = useState(true);
  const [attributeBreakdownExpanded, setAttributeBreakdownExpanded] = useState(true);
  const [profileSearchParams, setProfileSearchParams] = useSearchParams();
  const requestedProfileTab = profileSearchParams.get("tab");
  // The GBE tab shows once the platform answers with FMDB connected, so nobody sees an empty tab before then.
  const eligibility = useEligibility(canAccessScoutApp && actualPlayerId ? actualPlayerId : "");
  const fmdbConnected = !!eligibility && eligibility !== "error" && eligibility.connected !== false;
  const profileTabs = PLAYER_PROFILE_TABS.filter(({ id }) => id !== "gbe" || fmdbConnected);
  const activeProfileTab = canAccessScoutApp && actualPlayerId
    ? profileTabs.find(({ id }) => id === requestedProfileTab)?.id ?? "profile"
    : "profile";
  const selectProfileTab = (tab: PlayerProfileTab) => {
    if (tab === activeProfileTab) return;
    setProfileSearchParams((previous) => {
      const next = new URLSearchParams(previous);
      if (tab === "profile") next.delete("tab");
      else next.set("tab", tab);
      return next;
    }, { preventScrollReset: true });
  };

  // View mode for Intel section
  const [intelViewMode, setIntelViewMode] = useState<"cards" | "table">("cards");

  // Player stages from lists
  const [playerStages, setPlayerStages] = useState<Array<{ list_name: string; stage: string }>>([]);
  const showScoutingContent = !isIntelReviewer;

  // Red-green gradient color functions for scoring (now using utility)

  // Group-based color mapping using same colors as PlayerReportModal
  const getAttributeGroupColor = (groupName: string) => {
    // Define attribute groups and their colors - Professional Teal/Purple/Blue palette
    const groupColors = {
      "PHYSICAL / PSYCHOLOGICAL": "#009FB7", // Light blue - calm, balanced
      ATTACKING: "#9370DB", // Purple - energetic, forward-thinking
      DEFENDING: "#7FC8F8", // Light blue - strong, protective
    };

    // Map common group names to our color categories
    const normalizedName = groupName.toUpperCase();
    if (
      normalizedName.includes("PHYSICAL") ||
      normalizedName.includes("MENTAL") ||
      normalizedName.includes("PSYCHOLOGICAL")
    ) {
      return groupColors["PHYSICAL / PSYCHOLOGICAL"];
    }
    if (
      normalizedName.includes("ATTACKING") ||
      normalizedName.includes("TECHNICAL") ||
      normalizedName.includes("OFFENSIVE")
    ) {
      return groupColors["ATTACKING"];
    }
    if (
      normalizedName.includes("DEFENDING") ||
      normalizedName.includes("DEFENSIVE")
    ) {
      return groupColors["DEFENDING"];
    }

    // Default fallback color
    return "#6c757d";
  };

  // Position options from ScoutingAssessmentModal
  const playerPositions = [
    "GK",
    "RB",
    "RWB",
    "RCB(3)",
    "RCB(2)",
    "CCB(3)",
    "LCB(2)",
    "LCB(3)",
    "LWB",
    "LB",
    "DM",
    "CM",
    "RAM",
    "AM",
    "LAM",
    "RW",
    "LW",
    "Target Man CF",
    "In Behind CF",
  ];

  // Get available positions from scout reports
  const getAvailablePositions = () => {
    if (!profile?.scout_reports) return [];
    const positions = profile.scout_reports
      .map((report) => report.position_played)
      .filter((pos) => pos && pos.trim() !== "")
      .filter((pos, index, arr) => arr.indexOf(pos) === index);
    return positions;
  };

  // Helper functions for intel cards
  const formatRecommendation = (recommendation?: string) => {
    if (!recommendation) return "Not specified";
    const formatted: { [key: string]: string } = {
      "discuss urgently": "Discuss Urgently",
      "monitor": "Monitor",
      "beyond us": "Beyond Us",
      "unavailable": "Unavailable",
      "no action": "No Action",
    };
    return formatted[recommendation.toLowerCase()] || recommendation;
  };

  const getRecommendationBadge = (recommendation?: string) => {
    const backgroundColor = getRecommendationColor(recommendation || "");
    return (
      <span
        className="badge"
        style={{
          fontSize: "0.875rem",
          backgroundColor,
          color: getContrastTextColor(backgroundColor),
          fontWeight: 600,
          display: "inline-flex",
          alignItems: "center",
          whiteSpace: "nowrap",
        }}
      >
        {formatRecommendation(recommendation)}
      </span>
    );
  };

  const formatIntelType = (intelType?: string) =>
    intelType === "general_note" ? "General Note" : "Player Information";

  const isGeneralNoteIntel = (intel: any) => intel?.intel_type === "general_note";

  const formatDealTypes = (dealTypes: string[]) => {
    if (!dealTypes || dealTypes.length === 0) return "Not specified";

    const labels: { [key: string]: string } = {
      free: "Free Transfer",
      permanent: "Permanent",
      loan: "Loan",
      loan_with_option: "Loan with Option",
      na: "N/A",
    };

    return dealTypes.map(type => labels[type] || type).join(", ");
  };

  const formatIntelReportDate = (intel: any) =>
    intel?.created_at ? new Date(intel.created_at).toLocaleDateString("en-GB") : "N/A";

  const formatIntelInformationDate = (intel: any) =>
    intel?.date_of_information
      ? new Date(intel.date_of_information).toLocaleDateString("en-GB")
      : "—";

  const getIntelReportId = (intel: any) => intel?.intel_id ?? intel?.id ?? null;

  // Unified Intel + Agent feed for the Intel History section. Items keep their
  // native shape and are tagged with a source discriminator so the renderers
  // can branch (visual distinction, action buttons, modal target).
  type IntelFeedItem =
    | { source: "intel"; data: any }
    | { source: "agent"; data: any };

  const intelFeed: IntelFeedItem[] = useMemo(() => {
    const intel: IntelFeedItem[] = (profile?.intel_reports ?? []).map(
      (item: any) => ({ source: "intel" as const, data: item }),
    );
    const agent: IntelFeedItem[] = (profile?.agent_recommendations ?? []).map(
      (item: any) => ({ source: "agent" as const, data: item }),
    );
    const getIntelHistorySortTime = (item: IntelFeedItem) => {
      const primaryDate =
        item.source === "intel"
          ? item.data.date_of_information ?? item.data.created_at
          : item.data.submission_date ?? item.data.created_at;
      const fallbackDate = item.data.created_at ?? 0;
      const primaryTime = new Date(primaryDate ?? 0).getTime();
      const fallbackTime = new Date(fallbackDate).getTime();

      return {
        primary: Number.isNaN(primaryTime) ? 0 : primaryTime,
        fallback: Number.isNaN(fallbackTime) ? 0 : fallbackTime,
      };
    };

    return [...intel, ...agent].sort((a, b) => {
      const aTime = getIntelHistorySortTime(a);
      const bTime = getIntelHistorySortTime(b);

      if (bTime.primary !== aTime.primary) {
        return bTime.primary - aTime.primary;
      }

      return bTime.fallback - aTime.fallback;
    });
  }, [profile?.intel_reports, profile?.agent_recommendations]);

  const formatAgentDealTypes = (csv?: string | null) => {
    if (!csv) return "Not specified";
    return csv
      .split(",")
      .map((part: string) => part.trim())
      .filter(Boolean)
      .join(", ");
  };

  const formatAgentDate = (iso?: string | null) =>
    iso ? new Date(iso).toLocaleDateString("en-GB") : "—";

  const agentSubmissionDate = (agent: any) =>
    formatAgentDate(agent?.submission_date ?? agent?.created_at);
  const agentReportDate = (agent: any) => formatAgentDate(agent?.created_at);

  const [selectedAgentRecommendation, setSelectedAgentRecommendation] =
    useState<any | null>(null);
  const [showAgentRecommendationModal, setShowAgentRecommendationModal] =
    useState(false);

  // Intel report handlers
  const handleEditIntelReport = async (reportId: number) => {
    try {
      setLoadingReportId(reportId);
      const response = await axiosInstance.get(`/intel_reports/${reportId}`);
      setEditReportData(response.data);
      setEditReportId(reportId);
      setEditMode(true);
      setShowEditIntelModal(true);
    } catch (error) {
      console.error("Error fetching report for edit:", error);
    } finally {
      setLoadingReportId(null);
    }
  };

  const handleDeleteIntelReport = (reportId: number) => {
    setDeleteReportId(reportId);
    setShowDeleteModal(true);
  };

  const confirmDeleteIntelReport = async () => {
    if (!deleteReportId) return;

    try {
      setDeleteLoading(true);
      await axiosInstance.delete(`/intel_reports/${deleteReportId}`);
      setShowDeleteModal(false);
      setDeleteReportId(null);

      // Refresh the profile data to update the intel reports list
      fetchPlayerProfile();
    } catch (error) {
      console.error("Error deleting intel report:", error);
    } finally {
      setDeleteLoading(false);
    }
  };

  const handleEditIntelModalHide = () => {
    setShowEditIntelModal(false);
    setEditMode(false);
    setEditReportData(null);
    setEditReportId(null);
  };

  // Scout report handlers
  const handleEditScoutReport = async (reportId: number) => {
    try {
      setLoadingReportId(reportId);
      const response = await axiosInstance.get(`/scout_reports/details/${reportId}`);
      setEditScoutReportData(response.data);
      setEditScoutReportId(reportId);
      setShowEditScoutModal(true);
    } catch (error) {
      console.error("Error initiating edit for scout report:", error);
    } finally {
      setLoadingReportId(null);
    }
  };

  const handleEditScoutModalHide = () => {
    setShowEditScoutModal(false);
    setEditScoutReportId(null);
    setEditScoutReportData(null);
  };

  const handleDeleteScoutReport = (reportId: number) => {
    setDeleteScoutReportId(reportId);
    setShowDeleteScoutModal(true);
  };

  const confirmDeleteScoutReport = async () => {
    if (!deleteScoutReportId) return;

    try {
      setDeleteScoutLoading(true);
      await axiosInstance.delete(`/scout_reports/${deleteScoutReportId}`);
      setShowDeleteScoutModal(false);
      setDeleteScoutReportId(null);

      // Refresh the scout reports list
      fetchScoutReports();
    } catch (error) {
      console.error("Error deleting scout report:", error);
      alert("Failed to delete scout report. You may not have permission to delete this report.");
    } finally {
      setDeleteScoutLoading(false);
    }
  };

  // Handle position change - updated to support multiple positions
  const handlePositionChange = async (positions: string[]) => {
    setSelectedPositions(positions);

    if (positions.length > 0) {
      try {
        // Fetch attributes for all selected positions
        const attributePromises = positions.map(position =>
          axiosInstance.get(`/attributes/${position}`)
        );
        const responses = await Promise.all(attributePromises);

        // Union of all attributes from selected positions
        const allPositionAttributes = new Set<string>();
        responses.forEach(response => {
          response.data.forEach((attr: string) => allPositionAttributes.add(attr));
        });

        const mergedAttributes = Array.from(allPositionAttributes);
        setPositionAttributes(mergedAttributes);
        loadPositionAttributeGroups(positions);

        // If reports are selected, re-fetch data from ALL selected reports (no position filter to backend)
        // Position selection only determines which attributes to DISPLAY, not which reports to include
        if (selectedReportIds.length > 0) {
          // Fetch all attributes from selected reports without position filter
          await fetchFilteredAttributes(selectedReportIds);
        } else {
          // No reports selected - fetch position-based aggregation across all reports
          const params = new URLSearchParams();
          params.append('position_filter', positions.join(','));

          const attributeResponse = await axiosInstance.get(
            `/players/${playerId}/attributes?${params.toString()}`
          );

          // Extract scores from the response
          const positionScores: { [key: string]: number } = {};
          if (attributeResponse.data?.attribute_groups) {
            Object.values(attributeResponse.data.attribute_groups).flat().forEach((attr: any) => {
              positionScores[attr.name] = attr.average_score;
            });
          }

          setPositionAttributeScores(positionScores);
        }

        // Update filtered reports based on selected positions
        updateFilteredReports(positions, selectedReportIds);
      } catch (error) {
        console.error("Error fetching attributes:", error);
        setPositionAttributes([]);
        setPositionAttributeScores({});
      }
    } else {
      setPositionAttributes([]);
      setPositionAttributeScores({});
      // If reports are still selected, re-fetch with auto-detected positions
      if (selectedReportIds.length > 0) {
        fetchFilteredAttributes(selectedReportIds);
      } else {
        setFilteredAttributeScores({});
      }
      // Reset filtered reports when no positions selected
      updateFilteredReports([], selectedReportIds);
    }
  };

  // Update filtered reports based on position and report selections
  const updateFilteredReports = (positions: string[], reportIds: number[]) => {
    if (!scoutReportsData?.reports) {
      setFilteredReports([]);
      return;
    }

    let filtered = scoutReportsData.reports;

    // Filter by positions if any are selected
    if (positions.length > 0) {
      filtered = filtered.filter(report =>
        report.position_played && positions.includes(report.position_played)
      );
    }

    setFilteredReports(filtered);
  };

  // Handle report selection for attribute filtering
  const handleReportSelection = (reportIds: number[]) => {
    setSelectedReportIds(reportIds);
    // Fetch filtered attribute scores from backend
    if (reportIds.length > 0) {
      fetchFilteredAttributes(reportIds);
    } else {
      setFilteredAttributeScores({});
    }
  };

  // Fetch filtered attributes based on selected reports
  const fetchFilteredAttributes = async (reportIds: number[]) => {
    if (!playerId || reportIds.length === 0) {
      setFilteredAttributeScores({});
      return;
    }

    try {
      const params = new URLSearchParams();
      params.append('report_ids', reportIds.join(','));

      // If no position is manually selected, extract positions from the selected reports
      // and update positionAttributes for chart display
      if (selectedPositions.length === 0 && scoutReportsData?.reports) {
        const selectedReports = scoutReportsData.reports.filter(r => reportIds.includes(r.report_id));
        const reportPositions = Array.from(new Set(selectedReports.map(r => r.position_played).filter((pos): pos is string => Boolean(pos))));

        // Update position attributes for the chart
        if (reportPositions.length > 0) {
          try {
            const positionAttrs = await Promise.all(
              reportPositions.map((pos) =>
                axiosInstance.get(`/attributes/${pos}`)
              )
            );
            const allPositionAttributes = new Set<string>();
            positionAttrs.forEach((res) => {
              res.data.forEach((attr: string) =>
                allPositionAttributes.add(attr)
              );
            });
            setPositionAttributes(Array.from(allPositionAttributes));
            loadPositionAttributeGroups(reportPositions);
          } catch (error) {
            console.error("Error fetching position attributes:", error);
          }
        }
      }

      // Do NOT send position_filter to backend when fetching report-based data
      // Position selection only controls which attributes to DISPLAY on frontend
      // Backend should return ALL attributes from the selected reports
      const response = await axiosInstance.get(
        `/players/${playerId}/attributes?${params.toString()}`
      );

      // Transform response to match expected format
      const scores: { [key: string]: { avg_score: number; report_count: number } } = {};

      if (response.data?.attribute_groups) {
        Object.values(response.data.attribute_groups).flat().forEach((attr: any) => {
          scores[attr.name] = {
            avg_score: attr.average_score,
            report_count: attr.report_count,
          };
        });
      }

      setFilteredAttributeScores(scores);
    } catch (error) {
      console.error("Error fetching filtered attributes:", error);
      setFilteredAttributeScores({});
    }
  };

  // Clear all filters
  const clearFilters = () => {
    setSelectedPositions([]);
    setSelectedReportIds([]);
    setFilteredReports([]);
    setFilteredAttributeScores({});
    setPositionAttributes([]);
    setPositionAttributeScores({});
  };

  // Attribute grouping for the polar chart, driven by the backend's per-position groups
  const getAttributeGroup = (attributeName: string) =>
    getAttributeGroupFor(attributeName, positionAttributeGroups);

  const getPositionAttributeGroupColor = (attributeName: string) =>
    getAttributeGroupColorFor(attributeName, positionAttributeGroups);

  // Function to convert score to level description (from PlayerReportModal)
  const getScoreLevel = (score: number) => {
    if (score === 0) return "0";
    switch (score) {
      case 10:
        return "Mid Prem & Above";
      case 9:
        return "Bottom Prem";
      case 8:
        return "Top Champ";
      case 7:
        return "Average Champ";
      case 6:
        return "Top L1";
      case 5:
        return "Average L1";
      case 4:
        return "Top L2";
      case 3:
        return "Average L2";
      case 2:
        return "National League";
      case 1:
        return "Step 2 & Below";
      default:
        return score.toString();
    }
  };

  // Get polar area chart data using exact logic from PlayerReportModal
  const getPolarAreaChartData = () => {
    // Check if we have attributes and scores (either from position selection or report selection)
    const hasScores = Object.keys(positionAttributeScores).length > 0 || Object.keys(filteredAttributeScores).length > 0;
    if (!positionAttributes.length || !hasScores) return null;

    // Use filtered scores if reports are selected, otherwise use position-filtered scores
    const scoresToUse = selectedReportIds.length > 0 && Object.keys(filteredAttributeScores).length > 0
      ? filteredAttributeScores
      : positionAttributeScores;

    // When both reports and positions are selected:
    // - scoresToUse contains ALL attributes from selected reports (no position filter on backend)
    // - positionAttributes contains only attributes from manually selected positions
    // - We filter to show only attributes that are BOTH in positionAttributes AND have scores in the selected reports

    // Sort attributes by group like PlayerReportModal
    const sortedAttributes = positionAttributes
      .filter((attr) => {
        // Only include attributes that exist in the score data
        // This ensures we only show position-relevant attributes that actually have data in the selected reports
        return scoresToUse[attr] !== undefined;
      })
      .map((attr) => {
        // Handle both formats: direct number or object with avg_score
        const score = typeof scoresToUse[attr] === 'object'
          ? (scoresToUse[attr] as { avg_score: number; report_count: number }).avg_score
          : (scoresToUse[attr] || 0);
        return [attr, score];
      })
      .sort(([a], [b]) => {
        const groupA = getAttributeGroup(a as string);
        const groupB = getAttributeGroup(b as string);
        // First sort by group order, then alphabetically within group
        if (groupA.order !== groupB.order) {
          return groupA.order - groupB.order;
        }
        return (a as string).localeCompare(b as string);
      });

    const chartLabels = sortedAttributes.map(([label]) => label as string);
    const chartData = sortedAttributes.map(([, value]) => {
      // Give zero-scored attributes a large value (10) so they appear as prominent grey segments
      return (value as number) === 0 ? 10 : value;
    });

    // Keep track of actual values for tooltip display
    const actualValues = sortedAttributes.map(([, value]) => value as number);

    const sortedColors = sortedAttributes.map(([attributeName, value]) =>
      (value as number) === 0
        ? "rgba(224, 224, 224, 0.5)"
        : getPositionAttributeGroupColor(attributeName as string),
    );

    const sortedBorderColors = sortedColors.map((color) => {
      // Keep light grey for zero attributes, darken others
      if (color.includes("rgba(224, 224, 224")) {
        return "rgba(192, 192, 192, 0.5)"; // Slightly darker grey for border with transparency
      }
      // Simple darkening: convert hex to RGB, reduce values, convert back to hex
      let r = parseInt(color.slice(1, 3), 16);
      let g = parseInt(color.slice(3, 5), 16);
      let b = parseInt(color.slice(5, 7), 16);
      r = Math.max(0, r - 40);
      g = Math.max(0, g - 40);
      b = Math.max(0, b - 40);
      return `#${r.toString(16).padStart(2, "0")}${g.toString(16).padStart(2, "0")}${b.toString(16).padStart(2, "0")}`;
    });

    return {
      labels: chartLabels,
      datasets: [
        {
          label: "Attribute Score",
          data: chartData,
          backgroundColor: sortedColors,
          borderColor: sortedBorderColors,
          borderWidth: 2,
        },
      ],
      actualValues, // Store actual values for tooltips
    };
  };

  // Calculate average performance score from scout reports
  const calculateAveragePerformanceScore = () => {
    if (!profile?.scout_reports || profile.scout_reports.length === 0) {
      return null;
    }

    const reportsWithScores = profile.scout_reports.filter(
      (report) => report.performance_score && report.performance_score > 0,
    );
    if (reportsWithScores.length === 0) {
      return null;
    }

    const total = reportsWithScores.reduce(
      (sum, report) => sum + report.performance_score,
      0,
    );
    return Math.round((total / reportsWithScores.length) * 10) / 10; // Round to 1 decimal place
  };

  useEffect(() => {
    if (actualPlayerId) {
      setLoading(true);
      fetchPlayerProfile();
      fetchPlayerAttributes();
      fetchScoutReports();
      fetchFlowHistory();
      fetchPositionCounts();
      fetchPlayerStages();
    }
  }, [actualPlayerId, showScoutingContent, canViewFlowHistory]);

  // Update available positions when profile changes
  useEffect(() => {
    if (profile) {
      const positions = getAvailablePositions();
      setAvailablePositions(positions);
      // No default selection - user must select positions manually
    }
  }, [profile]);

  const profileDisplayName = useMemo(() => {
    if (!profile) {
      return { firstLine: "", secondLine: "" };
    }

    const firstName = profile.first_name?.trim() || "";
    const lastName = profile.last_name?.trim() || "";

    if (firstName || lastName) {
      return {
        firstLine: firstName,
        secondLine: lastName,
      };
    }

    const fallbackName =
      profile.player_name?.trim() ||
      profile.name?.trim() ||
      profile.full_name?.trim() ||
      profile.fullname?.trim() ||
      profile.playername?.trim() ||
      "";

    if (!fallbackName) {
      return { firstLine: "", secondLine: "" };
    }

    const nameParts = fallbackName.split(/\s+/).filter(Boolean);
    if (nameParts.length === 1) {
      return { firstLine: nameParts[0], secondLine: "" };
    }

    return {
      firstLine: nameParts.slice(0, -1).join(" "),
      secondLine: nameParts[nameParts.length - 1],
    };
  }, [profile]);

  const fetchPlayerProfile = async () => {
    if (!actualPlayerId) {
      setError("No player ID provided");
      setLoading(false);
      return;
    }

    try {
      const response = await axiosInstance.get(
        `/players/${actualPlayerId}/profile`,
      );
      setProfile(response.data);
    } catch (error: any) {
      console.error("Error fetching player profile:", error);
      setError("Failed to load player profile");
    } finally {
      setLoading(false);
    }
  };

  const fetchPlayerAttributes = async () => {
    if (!showScoutingContent) {
      setAttributes(null);
      setAttributesLoading(false);
      return;
    }

    if (!actualPlayerId) {
      setAttributesLoading(false);
      return;
    }

    try {
      const response = await axiosInstance.get(
        `/players/${actualPlayerId}/attributes`,
      );
      setAttributes(response.data);
    } catch (error: any) {
      console.error("Error fetching player attributes:", error);
      // Don't set main error - attributes are optional
    } finally {
      setAttributesLoading(false);
    }
  };

  const fetchScoutReports = async () => {
    if (!showScoutingContent) {
      setScoutReportsData({ player_id: 0, total_reports: 0, reports: [] });
      setScoutReportsLoading(false);
      return;
    }

    if (!actualPlayerId) {
      setScoutReportsLoading(false);
      return;
    }

    try {
      const response = await axiosInstance.get(
        `/players/${actualPlayerId}/scout-reports`,
      );
      setScoutReportsData(response.data);
    } catch (error: any) {
      console.error("Error fetching scout reports:", error);
      // Don't set main error - scout reports are optional
    } finally {
      setScoutReportsLoading(false);
    }
  };

  const fetchFlowHistory = async () => {
    if (!actualPlayerId || !canViewFlowHistory) {
      setFlowHistoryLoading(false);
      return;
    }

    try {
      setFlowHistoryLoading(true);
      setFlowHistoryError("");
      const response = await axiosInstance.get(
        `/players/${actualPlayerId}/flow-history`,
      );
      setFlowHistoryData(response.data);
      setSelectedFlowHistoryEventId(null);
    } catch (error: any) {
      console.error("Error fetching flow history:", error);
      setFlowHistoryError("Failed to load flow history");
    } finally {
      setFlowHistoryLoading(false);
    }
  };

  const fetchPositionCounts = async () => {
    if (!showScoutingContent) {
      setPositionCounts([]);
      return;
    }

    if (!actualPlayerId) {
      return;
    }

    try {
      const response = await axiosInstance.get(
        `/players/${actualPlayerId}/position-counts`,
      );
      setPositionCounts(response.data.position_counts || []);
    } catch (error: any) {
      console.error("Error fetching position counts:", error);
    }
  };

  const fetchPlayerStages = async () => {
    if (!actualPlayerId) {
      console.log("fetchPlayerStages: No actualPlayerId");
      return;
    }

    try {
      console.log(`fetchPlayerStages: Fetching stages for player ${actualPlayerId}`);
      const response = await axiosInstance.get(
        `/players/${actualPlayerId}/lists`,
      );
      console.log("fetchPlayerStages: Response received:", response.data);
      // Extract list name and stage from each list membership
      const listData = response.data.lists || response.data; // Handle both formats
      const stages = listData.map((item: any) => ({
        list_name: item.list_name,
        stage: item.stage,
      }));
      console.log("fetchPlayerStages: Extracted stages:", stages);
      setPlayerStages(stages);

      // Fetch archive details for any archived stages
      const archivedStages = listData.filter((item: any) => item.stage === "Archived");
      if (archivedStages.length > 0) {
        const archiveDetails = await Promise.all(
          archivedStages.map(async (item: any) => {
            try {
              const historyResponse = await axiosInstance.get(
                `/player-lists/${item.list_id}/players/${item.item_id}/stage-history`
              );
              const history = historyResponse.data.history || [];
              // Find the most recent archive entry
              const archiveEntry = history.find((h: any) => h.newStage === "Archived");
              if (archiveEntry) {
                return {
                  listName: item.list_name,
                  reason: archiveEntry.reason,
                  date: archiveEntry.changedAt,
                  changedBy: archiveEntry.changedByName || "Unknown",
                  previousStage: archiveEntry.oldStage,
                };
              }
            } catch (error) {
              console.error(`Error fetching archive history for list ${item.list_name}:`, error);
            }
            return null;
          })
        );
        // Filter out null entries and update state
        setArchiveInfo(archiveDetails.filter((info) => info !== null) as any);
      } else {
        setArchiveInfo([]);
      }
    } catch (error: any) {
      console.error("Error fetching player stages:", error);
      console.error("Error details:", error.response?.data);
    }
  };

  // Intel rows share through their own endpoints (and only intel managers may
  // share them); everything else uses the scout report links.
  const isIntelReportRow = (report: { report_type?: string | null }) => {
    const type = report.report_type?.toLowerCase();
    return type === "intel" || type === "intel report";
  };

  const canShareReport = (report: { report_type?: string | null }) =>
    isIntelReportRow(report) ? canManageIntel : canGenerateShareLinks;

  const openShareModal = (report: { report_id: number; report_type?: string | null }) => {
    setShareReportKind(isIntelReportRow(report) ? "intel" : "scout");
    setShareReportId(report.report_id);
    setShowShareModal(true);
  };

  const handleOpenReportModal = async (reportId: number) => {
    setLoadingReportId(reportId);
    try {
      const response = await axiosInstance.get(`/scout_reports/${reportId}`);
      setSelectedReport(response.data);
      setShowReportModal(true);
    } catch (error) {
      console.error("Error fetching report:", error);
    } finally {
      setLoadingReportId(null);
    }
  };

  const addNote = async () => {
    if (!profile || !newNote.trim()) return;

    setAddingNote(true);
    try {
      await axiosInstance.post(`/players/${profile.player_id}/notes`, {
        player_id: profile.player_id,
        note_content: newNote.trim(),
        is_private: isPrivateNote,
      });

      setNewNote("");
      setIsPrivateNote(true);
      setShowAddNoteModal(false);

      fetchPlayerProfile();
    } catch (error) {
      console.error("Error adding note:", error);
    } finally {
      setAddingNote(false);
    }
  };

  const flowHistoryEvents = [...(flowHistoryData?.events || [])].sort((a, b) => {
    const aTime = a.event_at ? new Date(a.event_at).getTime() : 0;
    const bTime = b.event_at ? new Date(b.event_at).getTime() : 0;
    return aTime - bTime;
  });
  const selectedFlowHistoryEvent =
    flowHistoryEvents.find((event) => event.id === selectedFlowHistoryEventId) || null;
  const flowHistorySummary = {
    listAdds: flowHistoryEvents.filter((event) => event.event_type === "list_added").length,
    stageChanges: flowHistoryEvents.filter((event) => event.event_type === "stage_changed").length,
    recommendationEvents: flowHistoryEvents.filter((event) =>
      event.event_type.startsWith("recommendation_"),
    ).length,
  };

  if (loading) {
    return (
      <Container fluid className="py-4">
        <div className="mb-4 d-flex align-items-center gap-3">
          <div
            className="shimmer-line"
            style={{ width: "96px", height: "96px", borderRadius: "50%" }}
          />
          <div className="flex-grow-1">
            <div
              className="shimmer-line mb-2"
              style={{ width: "260px", height: "28px" }}
            />
            <div
              className="shimmer-line"
              style={{ width: "180px", height: "16px" }}
            />
          </div>
        </div>
        <Row className="mb-4 g-3">
          {Array.from({ length: 4 }).map((_, idx) => (
            <Col md={3} key={idx}>
              <div className="card shimmer-card" style={{ height: "90px" }}>
                <div className="card-body">
                  <div
                    className="shimmer-line mb-2"
                    style={{ width: "60%", height: "14px" }}
                  />
                  <div
                    className="shimmer-line"
                    style={{ width: "40%", height: "20px" }}
                  />
                </div>
              </div>
            </Col>
          ))}
        </Row>
        <div className="shimmer-line mb-3" style={{ width: "220px", height: "24px" }} />
        <Row className="g-3">
          {Array.from({ length: 3 }).map((_, idx) => (
            <Col md={4} key={idx}>
              <div className="card shimmer-card" style={{ height: "160px" }}>
                <div className="card-body">
                  <div
                    className="shimmer-line mb-3"
                    style={{ width: "50%", height: "18px" }}
                  />
                  <div
                    className="shimmer-line mb-2"
                    style={{ width: "90%", height: "14px" }}
                  />
                  <div
                    className="shimmer-line mb-2"
                    style={{ width: "75%", height: "14px" }}
                  />
                  <div
                    className="shimmer-line"
                    style={{ width: "80%", height: "14px" }}
                  />
                </div>
              </div>
            </Col>
          ))}
        </Row>
      </Container>
    );
  }

  if (error || !profile) {
    return (
      <Container className="mt-5">
        <div className="error-container">
          <Alert variant="danger" className="clean-alert">
            <h5 className="d-flex align-items-center gap-2">
              <TriangleAlert size={18} />
              {error || "Player not found"}
            </h5>
            <Button
              variant="outline-dark"
              size="sm"
              onClick={() => navigate(-1)}
            >
              ← Go Back
            </Button>
          </Alert>
        </div>
      </Container>
    );
  }

  return (
    <div className="player-profile-page">
      <Container fluid className="px-4">
        {/* Clean Header */}
        <div className="profile-header-layout">
        <div className="profile-header">
          <div className="header-content">
            <div className="player-info">
              {/* Player Name */}
              <div className="player-name-section mb-4">
                <div className="player-name-line">
                  <span className="player-firstname">{profileDisplayName.firstLine}</span>
                </div>
                <h1 className="player-lastname">{profileDisplayName.secondLine}</h1>
              </div>

              {/* Two Column Info Layout */}
              <Row className="g-3">
                {/* Left Column - Basic info, eligibility and list status */}
                <Col md={6}>
                  <div className="info-group">
                    <div className="info-row">
                      <span className="info-label">Club</span>
                      <span className="info-value">{profile.squad_name}</span>
                    </div>
                    <div className="info-row">
                      <span className="info-label">Birth Date</span>
                      <span className="info-value">
                        {profile.birth_date
                          ? `${new Date(profile.birth_date).toLocaleDateString("en-GB", { timeZone: "Europe/London" })} (${profile.age})`
                          : "N/A"}
                      </span>
                    </div>
                    <div className="info-row">
                      <span className="info-label">Reports</span>
                      <span className="info-value">
                        {scoutReportsData?.total_reports || 0} Scout, {profile.intel_reports?.length || 0} Intel
                      </span>
                    </div>
                    {canAccessScoutApp && actualPlayerId && <PlayerEligibility playerId={actualPlayerId} />}
                    {(playerStages.length > 0 || archiveInfo.length > 0) && (
                      <div className="info-row">
                        <span className="info-label">Status</span>
                        <div className="d-flex align-items-center gap-2">
                          {/* Non-archived stage badges */}
                          {playerStages
                            .filter(s => s.stage !== "Archived")
                            .map((stageInfo, index) => (
                              <span
                                key={index}
                                className="badge stage-badge"
                                style={{
                                  backgroundColor: getStageBgColor(stageInfo.stage),
                                  color: getStageTextColor(stageInfo.stage),
                                  fontWeight: "500",
                                  fontSize: "0.8rem",
                                  padding: "0.3rem 0.6rem",
                                }}
                              >
                                {stageInfo.stage}
                              </span>
                            ))}

                          {/* Archived badge */}
                          {archiveInfo.length > 0 && (
                            <span
                              className="badge stage-badge"
                              style={{
                                backgroundColor: getStageBgColor("Archived"),
                                color: getStageTextColor("Archived"),
                                fontWeight: "500",
                                fontSize: "0.8rem",
                                padding: "0.3rem 0.6rem",
                              }}
                            >
                              Archived
                            </span>
                          )}

                          {/* Info icon with popover */}
                          <OverlayTrigger
                            placement="right"
                            overlay={
                              <Popover id="status-popover" className="status-popover">
                                <Popover.Body>
                                  {/* Active stages */}
                                  {playerStages
                                    .filter(s => s.stage !== "Archived")
                                    .map((stageInfo, index) => (
                                      <div key={index} className="popover-list-item">
                                        <div className="popover-list-header">
                                          {stageInfo.list_name}
                                        </div>
                                        <div className="popover-list-detail">
                                          • {stageInfo.stage}
                                        </div>
                                      </div>
                                    ))}

                                  {/* Archived items */}
                                  {archiveInfo.map((info, index) => (
                                    <div key={index} className="popover-list-item">
                                      <div className="popover-list-header">
                                        {info.listName} - Archived
                                      </div>
                                      <div className="popover-list-detail">
                                        • {info.reason}
                                      </div>
                                      <div className="popover-list-meta">
                                        • {info.date ? new Date(info.date).toLocaleDateString("en-GB", {
                                          day: "numeric",
                                          month: "short",
                                          year: "numeric",
                                          timeZone: "Europe/London",
                                        }) : "N/A"} · {info.changedBy}
                                      </div>
                                    </div>
                                  ))}
                                </Popover.Body>
                              </Popover>
                            }
                          >
                            <span className="info-icon">ⓘ</span>
                          </OverlayTrigger>
                        </div>
                      </div>
                    )}
                  </div>
                </Col>

                {/* Right Column - Performance and scores */}
                <Col md={6}>
                  {(() => {
                    const avgScore = calculateAveragePerformanceScore();

                    return (
                      <div className="info-group">
                        {avgScore && (
                          <div className="info-row">
                            <span className="info-label">Average Performance Score</span>
                            <div>
                              <GradeChip score={avgScore} decimals={1} size="md" />
                            </div>
                          </div>
                        )}

                        {canAccessScoutApp && actualPlayerId && (
                          <div className="profile-score-strip" role="region" aria-label="Data and Style scores">
                            <PlayerDataScore playerId={actualPlayerId} />
                          </div>
                        )}

                      </div>
                    );
                  })()}
                </Col>
              </Row>
            </div>

            <div className="header-actions">
              <Button
                variant="outline-secondary"
                size="sm"
                className="clean-btn"
                onClick={() => navigate(-1)}
              >
                ← Back
              </Button>
            </div>
          </div>
        </div>
        {actualPlayerId && <PlayerPositionPitchMap playerId={actualPlayerId} />}
        </div>

        {canAccessScoutApp && actualPlayerId && (
          <div className="profile-section-tabs" role="tablist" aria-label="Player profile sections">
            {profileTabs.map(({ id, label, Icon }, index) => (
              <button key={id} id={`profile-tab-${id}`} type="button" role="tab"
                aria-controls="player-profile-panel" aria-selected={activeProfileTab === id}
                tabIndex={activeProfileTab === id ? 0 : -1}
                className={activeProfileTab === id ? "is-active" : ""}
                onClick={() => selectProfileTab(id)}
                onKeyDown={(event) => {
                  const count = profileTabs.length;
                  const next = event.key === "ArrowRight" ? (index + 1) % count
                    : event.key === "ArrowLeft" ? (index + count - 1) % count
                    : event.key === "Home" ? 0 : event.key === "End" ? count - 1 : -1;
                  if (next === -1) return;
                  event.preventDefault();
                  // Move focus without loading three panels as someone arrows through the tabs.
                  event.currentTarget.parentElement?.querySelectorAll<HTMLButtonElement>("[role=tab]")[next]?.focus();
                }}>
                <Icon size={16} aria-hidden="true" />
                <span>{label}</span>
              </button>
            ))}
          </div>
        )}

        <div id="player-profile-panel" role={canAccessScoutApp && actualPlayerId ? "tabpanel" : undefined}
          aria-labelledby={canAccessScoutApp && actualPlayerId ? `profile-tab-${activeProfileTab}` : undefined}>
        {canAccessScoutApp && actualPlayerId && activeProfileTab !== "profile" ? (
          <Suspense key={`${actualPlayerId}-${activeProfileTab}`} fallback={<div role="status" className="td-shell td-state">Loading {PLAYER_PROFILE_TABS.find(({ id }) => id === activeProfileTab)?.label.toLowerCase()}…</div>}>
            {activeProfileTab === "technical" && <TechnicalDataSection playerId={actualPlayerId} />}
            {activeProfileTab === "physical" && <PhysicalDataTab playerId={actualPlayerId} />}
            {activeProfileTab === "style" && <PlayerStyleData playerId={actualPlayerId} />}
            {activeProfileTab === "gbe" && <GbeTab playerId={actualPlayerId} />}
          </Suspense>
        ) : (
        <>
        {/* Reports Sections - Full Width Stacked Layout */}
        <div className="mt-4 mb-4">
          {showScoutingContent && canViewFlowHistory && (
          <div className="mb-4">
            <div className="horizontal-timeline-section mb-4">
              <div className="d-flex justify-content-between align-items-center mb-3">
                <div className="d-flex align-items-center gap-2">
                  <h4 className="section-title mb-0 d-flex align-items-center gap-2">
                    <History size={18} />
                    Flow History
                  </h4>
                  <Button
                    variant="link"
                    size="sm"
                    onClick={() => setFlowHistoryExpanded(!flowHistoryExpanded)}
                    style={{
                      textDecoration: "none",
                      color: "var(--color-text-muted)",
                      fontSize: "1.2rem",
                      padding: "0",
                    }}
                    title={flowHistoryExpanded ? "Collapse" : "Expand"}
                  >
                    {flowHistoryExpanded ? "▲" : "▼"}
                  </Button>
                </div>
              </div>

              {flowHistoryLoading ? (
                <div className="py-2">
                  {Array.from({ length: 3 }).map((_, idx) => (
                    <div key={idx} className="d-flex align-items-center gap-2 mb-2">
                      <div
                        className="shimmer-line"
                        style={{ width: "8px", height: "8px", borderRadius: "50%" }}
                      />
                      <div
                        className="shimmer-line"
                        style={{ width: "70%", height: "14px" }}
                      />
                    </div>
                  ))}
                </div>
              ) : flowHistoryError ? (
                <Alert variant="warning" className="mb-0">
                  {flowHistoryError}
                </Alert>
              ) : flowHistoryEvents.length > 0 ? (
                <>
                  <div
                    className="timeline-summary-compact mb-3"
                    style={{
                      display: "flex",
                      flexWrap: "wrap",
                      gap: "0.5rem",
                      fontSize: "0.85rem",
                    }}
                  >
                    <span className="summary-stat">
                      <strong>{flowHistoryData?.total_events || flowHistoryEvents.length}</strong> flow event{(flowHistoryData?.total_events || flowHistoryEvents.length) !== 1 ? "s" : ""}
                    </span>
                    <span className="summary-stat">
                      <strong>{flowHistorySummary.listAdds}</strong> list additions
                    </span>
                    <span className="summary-stat">
                      <strong>{flowHistorySummary.stageChanges}</strong> stage changes
                    </span>
                    <span className="summary-stat">
                      <strong>{flowHistorySummary.recommendationEvents}</strong> recommendation updates
                    </span>
                  </div>

                  <Collapse in={flowHistoryExpanded}>
                    <div>
                      <div
                        className="flow-history-rail-shell"
                        style={{
                          marginBottom: "1rem",
                        }}
                      >
                        <div className="flow-history-rail">
                          <div className="flow-history-rail-track" />
                          <div className="flow-history-rail-scroll">
                            {flowHistoryEvents.map((event) => {
                              const isSelected = selectedFlowHistoryEvent?.id === event.id;
                              return (
                                <button
                                  key={event.id}
                                  type="button"
                                  className={`flow-history-node ${isSelected ? 'is-selected' : ''}`}
                                  onClick={() => {
                                    setSelectedFlowHistoryEventId((current) =>
                                      current === event.id ? null : event.id,
                                    );
                                    setFlowDetailExpanded(false);
                                  }}
                                  style={{
                                    ["--flow-accent" as any]: getFlowHistoryAccentColor(event.event_type, theme.isDark),
                                  }}
                                >
                                  <div className="flow-history-node-dot" />
                                  <div className="flow-history-node-date">
                                    {event.event_at
                                      ? new Date(event.event_at).toLocaleDateString("en-GB", {
                                          day: "2-digit",
                                          month: "short",
                                        })
                                      : "Unknown"}
                                  </div>
                                  <div className="flow-history-node-title">{event.title}</div>
                                  <div className="flow-history-node-meta">
                                    {getFlowHistoryEventLabel(event.event_type)}
                                  </div>
                                </button>
                              );
                            })}
                          </div>
                        </div>
                      </div>

                      {selectedFlowHistoryEvent ? (
                        <div
                          className="flow-history-detail-card"
                          style={{
                            ["--flow-accent" as any]: getFlowHistoryAccentColor(selectedFlowHistoryEvent.event_type, theme.isDark),
                          }}
                        >
                          <div className="flow-history-detail-header">
                            <div>
                              <div className="flow-history-detail-kicker">
                                <span
                                  className="badge"
                                  style={{
                                    fontSize: "0.72rem",
                                    fontWeight: 600,
                                    ...getFlowHistoryBadgeStyle(selectedFlowHistoryEvent.event_type, theme.isDark),
                                  }}
                                >
                                  {getFlowHistoryEventLabel(selectedFlowHistoryEvent.event_type)}
                                </span>
                              </div>
                              <h5 className="flow-history-detail-title mb-0">
                                {selectedFlowHistoryEvent.title}
                              </h5>
                            </div>
                            <div className="flow-history-detail-date">
                              {formatFlowHistoryTimestamp(selectedFlowHistoryEvent.event_at)}
                            </div>
                          </div>

                          <FlowHistoryCompactVisual event={selectedFlowHistoryEvent} isDark={theme.isDark} />

                          <button
                            type="button"
                            className="flow-history-expand-toggle"
                            onClick={() => setFlowDetailExpanded((current) => !current)}
                          >
                            {flowDetailExpanded ? "Hide full detail ▴" : "Show full detail ▾"}
                          </button>

                          {flowDetailExpanded && (
                            <div className="flow-history-detail-grid">
                              {getFlowHistorySnapshot(selectedFlowHistoryEvent) ? (
                                <div className="flow-history-detail-panel">
                                  <div className="flow-history-detail-label">Snapshot</div>
                                  <div className="flow-history-detail-value">
                                    {getFlowHistorySnapshot(selectedFlowHistoryEvent)}
                                  </div>
                                </div>
                              ) : null}
                              {getFlowHistoryContext(selectedFlowHistoryEvent) ? (
                                <div className="flow-history-detail-panel">
                                  <div className="flow-history-detail-label">Context</div>
                                  <div className="flow-history-detail-value">
                                    {getFlowHistoryContext(selectedFlowHistoryEvent)}
                                  </div>
                                </div>
                              ) : null}
                              {selectedFlowHistoryEvent.new_stage ? (
                                <div className="flow-history-detail-panel">
                                  <div className="flow-history-detail-label">Stage</div>
                                  <div className="flow-history-detail-value">
                                    <span
                                      className="badge"
                                      style={{
                                        backgroundColor: getStageBgColor(selectedFlowHistoryEvent.new_stage),
                                        color: getStageTextColor(selectedFlowHistoryEvent.new_stage),
                                        border: "1px solid rgba(0,0,0,0.08)",
                                        fontSize: "0.72rem",
                                        fontWeight: 600,
                                      }}
                                    >
                                      {selectedFlowHistoryEvent.new_stage}
                                    </span>
                                  </div>
                                </div>
                              ) : null}
                              {selectedFlowHistoryEvent.event_type === "recommendation_submitted" &&
                              selectedFlowHistoryEvent.recommended_position ? (
                                <div className="flow-history-detail-panel">
                                  <div className="flow-history-detail-label">Positions</div>
                                  <div className="flow-history-detail-value">
                                    {formatAgentDealTypes(selectedFlowHistoryEvent.recommended_position)}
                                  </div>
                                </div>
                              ) : null}
                              {selectedFlowHistoryEvent.event_type === "recommendation_submitted" &&
                              selectedFlowHistoryEvent.potential_deal_type ? (
                                <div className="flow-history-detail-panel">
                                  <div className="flow-history-detail-label">Deal Types</div>
                                  <div className="flow-history-detail-value">
                                    {formatAgentDealTypes(selectedFlowHistoryEvent.potential_deal_type)}
                                  </div>
                                </div>
                              ) : null}
                              {selectedFlowHistoryEvent.event_type === "recommendation_submitted" &&
                              selectedFlowHistoryEvent.transfer_fee ? (
                                <div className="flow-history-detail-panel">
                                  <div className="flow-history-detail-label">Asking Fee</div>
                                  <div className="flow-history-detail-value">
                                    {selectedFlowHistoryEvent.transfer_fee}
                                  </div>
                                </div>
                              ) : null}
                              {selectedFlowHistoryEvent.event_type === "recommendation_submitted" &&
                              selectedFlowHistoryEvent.expected_wages_per_week ? (
                                <div className="flow-history-detail-panel">
                                  <div className="flow-history-detail-label">Expected Wages</div>
                                  <div className="flow-history-detail-value">
                                    {formatFlowHistoryWage(selectedFlowHistoryEvent)}
                                  </div>
                                </div>
                              ) : null}
                              {selectedFlowHistoryEvent.event_type === "recommendation_submitted" &&
                              selectedFlowHistoryEvent.agreement_type ? (
                                <div className="flow-history-detail-panel">
                                  <div className="flow-history-detail-label">Agreement Type</div>
                                  <div className="flow-history-detail-value">
                                    {selectedFlowHistoryEvent.agreement_type}
                                  </div>
                                </div>
                              ) : null}
                              {selectedFlowHistoryEvent.event_type === "recommendation_submitted" &&
                              (selectedFlowHistoryEvent.confirmed_contract_expiry || selectedFlowHistoryEvent.contract_options) ? (
                                <div className="flow-history-detail-panel">
                                  <div className="flow-history-detail-label">Contract</div>
                                  <div className="flow-history-detail-value">
                                    {[
                                      selectedFlowHistoryEvent.confirmed_contract_expiry
                                        ? `Expires ${new Date(selectedFlowHistoryEvent.confirmed_contract_expiry).toLocaleDateString("en-GB")}`
                                        : null,
                                      selectedFlowHistoryEvent.contract_options,
                                    ]
                                      .filter(Boolean)
                                      .join(" · ")}
                                  </div>
                                </div>
                              ) : null}
                              {(selectedFlowHistoryEvent.event_type === "recommendation_note_added" ||
                                selectedFlowHistoryEvent.event_type === "recommendation_status_changed") &&
                              selectedFlowHistoryEvent.description ? (
                                <div className="flow-history-detail-panel">
                                  <div className="flow-history-detail-label">Note</div>
                                  <div
                                    className="flow-history-detail-value"
                                    style={{ whiteSpace: "pre-wrap" }}
                                  >
                                    {selectedFlowHistoryEvent.description}
                                  </div>
                                </div>
                              ) : null}
                            </div>
                          )}
                        </div>
                      ) : null}
                    </div>
                  </Collapse>
                </>
              ) : (
                <div className="empty-state-compact">
                  <p>No flow history available yet.</p>
                </div>
              )}
            </div>
          </div>
          )}

          {/* Scouting History Section - Full Width */}
          {showScoutingContent && (
          <div className="mb-4">
            {/* Recent Scouting History */}
            <div className="horizontal-timeline-section mb-4">
              <div className="d-flex justify-content-between align-items-center mb-3">
                <div className="d-flex align-items-center gap-2">
                  <h4 className="section-title mb-0 d-flex align-items-center gap-2">
                    <Calendar size={18} />
                    Scouting History
                  </h4>
                  <Button
                    variant="link"
                    size="sm"
                    onClick={() => setScoutingHistoryExpanded(!scoutingHistoryExpanded)}
                    style={{
                      textDecoration: "none",
                      color: "var(--color-text-muted)",
                      fontSize: "1.2rem",
                      padding: "0",
                    }}
                    title={scoutingHistoryExpanded ? "Collapse" : "Expand"}
                  >
                    {scoutingHistoryExpanded ? "▲" : "▼"}
                  </Button>
                </div>
                {scoutingHistoryExpanded && (
                  <div className="btn-group">
                    <Button
                      variant={viewMode === "cards" ? "secondary" : "outline-secondary"}
                      size="sm"
                      onClick={() => setViewMode("cards")}
                      style={
                        viewMode === "cards"
                          ? {
                              backgroundColor: "var(--color-text)",
                              borderColor: "var(--color-text)",
                              color: "var(--color-surface)",
                            }
                          : { color: "var(--color-text)", borderColor: "var(--color-text)" }
                      }
                    >
                      Cards
                    </Button>
                    <Button
                      variant={viewMode === "table" ? "secondary" : "outline-secondary"}
                      size="sm"
                      onClick={() => setViewMode("table")}
                      style={
                        viewMode === "table"
                          ? {
                              backgroundColor: "var(--color-text)",
                              borderColor: "var(--color-text)",
                              color: "var(--color-surface)",
                            }
                          : { color: "var(--color-text)", borderColor: "var(--color-text)" }
                      }
                    >
                      Table
                    </Button>
                  </div>
                )}
              </div>

          {scoutReportsLoading ? (
            <ShimmerLoading variant="card" count={4} />
          ) : scoutReportsData && scoutReportsData.reports.length > 0 ? (
            <>
              {/* Summary Stats - Always Visible */}
              <div className="timeline-summary-compact mb-3" style={{
                display: "flex",
                flexDirection: "column",
                gap: "0.4rem",
                fontSize: "0.85rem",
                backgroundColor: "var(--color-surface)",
                padding: "0.75rem",
                borderRadius: "6px",
                border: "1px solid var(--color-border)",
                textAlign: "center"
              }}>
                <div style={{ display: "flex", flexWrap: "wrap", gap: "0.5rem", justifyContent: "center" }}>
                  <span className="summary-stat">
                    <strong>{scoutReportsData.total_reports}</strong> reports
                  </span>
                  <span className="summary-stat">
                    <strong>
                      {
                        scoutReportsData.reports.filter(
                          (r) => r.overall_rating && r.overall_rating >= 7,
                        ).length
                      }
                    </strong>{" "}
                    high ratings (7+)
                  </span>
                  <span className="summary-stat">
                    <strong>
                      {
                        new Set(scoutReportsData.reports.map((r) => r.scout_name))
                          .size
                      }
                    </strong>{" "}
                    different scouts
                  </span>
                </div>

                {scoutReportsData.reports.length > 0 && (
                  <div style={{ display: "flex", flexWrap: "wrap", gap: "0.5rem", justifyContent: "center" }}>
                    <span className="summary-stat">
                      Latest Assessment: <strong>{new Date(scoutReportsData.reports[0].report_date).toLocaleDateString()}</strong>
                    </span>
                    {scoutReportsData.reports[0].overall_rating && (
                      <span className="summary-stat">
                        Latest Score:
                        <GradeChip
                          score={scoutReportsData.reports[0].overall_rating}
                          size="md"
                          className="ms-1"
                        />
                      </span>
                    )}
                    {(() => {
                      const positionCounts = scoutReportsData.reports
                        .filter(r => r.position_played)
                        .reduce((acc: { [key: string]: number }, r) => {
                          acc[r.position_played!] = (acc[r.position_played!] || 0) + 1;
                          return acc;
                        }, {});
                      const topPositions = Object.entries(positionCounts)
                        .sort((a, b) => b[1] - a[1])
                        .slice(0, 3)
                        .map(([pos, count]) => `${count} ${pos}`)
                        .join(", ");
                      return topPositions && (
                        <span className="summary-stat">
                          Positions: <strong>{topPositions}</strong>
                        </span>
                      );
                    })()}
                  </div>
                )}
              </div>

              {/* Collapsible Details Section */}
              <Collapse in={scoutingHistoryExpanded}>
                <div>
                  {/* Conditional Rendering: Table View or Cards View */}
                  {viewMode === "table" ? (
                /* TABLE VIEW */
                <div className="table-responsive">
                  <Table
                    responsive
                    hover
                    striped
                    className="table-compact table-sm"
                    style={{ textAlign: "center" }}
                  >
                    <thead className="table-dark">
                      <tr>
                        <th>Report Date</th>
                        <th>Scout</th>
                        <th>Type</th>
                        <th>Fixture Date</th>
                        <th>Fixture</th>
                        <th>Position</th>
                        <th>Score</th>
                        <th>Actions</th>
                      </tr>
                    </thead>
                    <tbody>
                      {scoutReportsData.reports.map((report) => (
                        <tr key={report.report_id}>
                          <td>
                            {report.report_date
                              ? new Date(report.report_date).toLocaleDateString()
                              : "N/A"}
                          </td>
                          <td>{report.scout_name || "N/A"}</td>
                          <td>
                            <div className="d-flex align-items-center justify-content-center gap-1">
                              {getReportTypeBadge(
                                report.report_type || "",
                                report.scouting_type || "",
                                report,
                              )}
                              {report.scouting_type && getScoutingTypeBadge(report.scouting_type)}
                              {report.is_archived && report.flag_category && (
                                <GradeLabelChip label={report.flag_category} size="sm" />
                              )}
                            </div>
                          </td>
                          <td>
                            {report.fixture_date
                              ? new Date(report.fixture_date).toLocaleDateString()
                              : report.game_date
                              ? new Date(report.game_date).toLocaleDateString()
                              : "N/A"}
                          </td>
                          <td>{report.fixture || "N/A"}</td>
                          <td>{report.position_played || "N/A"}</td>
                          <td>
                            <div className="d-flex align-items-center justify-content-center gap-1">
                              {report.overall_rating && (
                                <GradeChip
                                  score={report.overall_rating}
                                  isPotential={!!report.is_potential}
                                  size="md"
                                />
                              )}
                            </div>
                          </td>
                          <td>
                            <div
                              className="btn-group"
                              style={{ justifyContent: "center" }}
                            >
                              <Button
                                size="sm"
                                onClick={() => {
                                  if (
                                    report.report_type?.toLowerCase() === "intel" ||
                                    report.report_type?.toLowerCase() === "intel report"
                                  ) {
                                    setSelectedIntelId(report.report_id);
                                    setShowIntelModal(true);
                                  } else {
                                    handleOpenReportModal(report.report_id);
                                  }
                                }}
                                disabled={loadingReportId === report.report_id}
                                title="View Report"
                                className="btn-action-circle btn-action-view"
                              >
                                {loadingReportId === report.report_id ? (
                                  <Spinner as="span" animation="border" size="sm" />
                                ) : (
                                  <Eye size={13} />
                                )}
                              </Button>
                              {canShareReport(report) && (
                                <Button
                                  size="sm"
                                  onClick={() => openShareModal(report)}
                                  title="Generate shareable link"
                                  className="btn-action-circle ms-1"
                                >
                                  <Link2 size={13} />
                                </Button>
                              )}
                              {(canSeeAllReports || report.user_id === user?.id) && (
                                <>
                                  <Button
                                    size="sm"
                                    onClick={() => handleEditScoutReport(report.report_id)}
                                    title="Edit Report"
                                    className="btn-action-circle btn-action-edit ms-1"
                                  >
                                    <Pencil size={13} />
                                  </Button>
                                  <Button
                                    size="sm"
                                    onClick={() => handleDeleteScoutReport(report.report_id)}
                                    title="Delete Report"
                                    className="btn-action-circle btn-action-delete ms-1"
                                  >
                                    <Trash2 size={13} />
                                  </Button>
                                </>
                              )}
                            </div>
                          </td>
                        </tr>
                      ))}
                    </tbody>
                  </Table>
                </div>
                  ) : (
                    /* Report Cards - Fixed Height Scrollable Container */
                    <div style={{
                      maxHeight: "400px",
                      overflowY: "auto",
                      overflowX: "hidden",
                      paddingRight: "10px",
                      marginBottom: "1rem"
                    }}>
                      <Row>
                        {scoutReportsData.reports.map((report, index) => (
                          <Col
                            key={report.report_id}
                            className="mb-3"
                            xs={12}
                            sm={6}
                            md={4}
                            lg={3}
                            xl={2}
                            style={{
                              flex: window.innerWidth >= 1400 ? '0 0 20%' : undefined,
                              maxWidth: window.innerWidth >= 1400 ? '20%' : undefined
                            }}
                          >
                            <Card
                              className={`shadow-sm hover-card ${report.is_archived ? 'report-card-archived' : ''}`}
                              style={{ borderRadius: "8px", border: "1px solid var(--color-border)", height: "100%" }}
                            >
                      <Card.Body className="p-3">
                        {/* Top Row - 2 columns */}
                        <Row className="mb-3 pb-2 border-bottom">
                          {/* Left: Player Info */}
                          <Col xs={6}>
                            <div>
                              <div
                                className="fw-bold d-block mb-1"
                                style={{
                                  color: "var(--color-text)",
                                  fontSize: "1rem",
                                  textAlign: "left",
                                }}
                              >
                                {profile.player_name}
                              </div>
                              {report.report_type?.toLowerCase() !== "clips" && (
                                <small className="text-muted d-block">
                                  Position: {report.position_played || "N/A"}
                                </small>
                              )}
                              <small className="text-muted d-block">
                                Age:{" "}
                                {report.report_type?.toLowerCase() === "clips"
                                  ? ageAtDate(profile.birth_date, report.report_date) ??
                                    profile.age ??
                                    "N/A"
                                  : profile.age || "N/A"}
                              </small>
                            </div>
                          </Col>

                          {/* Right: Scout Info */}
                          <Col xs={6} className="text-end">
                            <div>
                              {report.is_archived && (
                                <span className="badge-archived d-block mb-1">ARCHIVED</span>
                              )}
                              <small className="text-muted d-block">
                                {report.scout_name}
                              </small>
                              <small className="text-muted d-block">
                                Report Date:{" "}
                                {new Date(report.report_date).toLocaleDateString()}
                              </small>
                            </div>
                          </Col>
                        </Row>

                        {/* Middle Row - fixture + score. Hidden for clips, which
                            have no fixture or score (avoids redundant N/A labels). */}
                        {report.report_type?.toLowerCase() !== "clips" && (
                        <Row className="mb-3 pb-2 border-bottom">
                          {/* Left: Fixture Info */}
                          <Col xs={6}>
                            <div>
                              {report.fixture_date && report.fixture_date !== "N/A" ? (
                                <>
                                  <small
                                    className="text-muted d-block mb-1"
                                    style={{ fontSize: "0.75rem", lineHeight: "1.2" }}
                                  >
                                    <span className="fw-semibold">Fixture Date:</span>{" "}
                                    {new Date(report.fixture_date).toLocaleDateString()}
                                  </small>
                                  {report.fixture && report.fixture !== "N/A" && (
                                    <small
                                      className="text-muted d-block"
                                      style={{ fontSize: "0.75rem", lineHeight: "1.2" }}
                                    >
                                      <span className="fw-semibold">Fixture:</span>{" "}
                                      {report.fixture}
                                    </small>
                                  )}
                                </>
                              ) : (
                                <>
                                  <small
                                    className="text-muted d-block mb-1"
                                    style={{ fontSize: "0.75rem", lineHeight: "1.2" }}
                                  >
                                    <span className="fw-semibold">Fixture Date:</span> N/A
                                  </small>
                                  <small
                                    className="text-muted d-block"
                                    style={{ fontSize: "0.75rem", lineHeight: "1.2" }}
                                  >
                                    <span className="fw-semibold">Fixture:</span> N/A
                                  </small>
                                </>
                              )}
                            </div>
                          </Col>

                          {/* Right: Score */}
                          <Col xs={6} className="text-end">
                            <div>
                              {report.is_archived && report.flag_category ? (
                                <>
                                  <GradeLabelChip label={report.flag_category} size="sm" className="d-block mb-1" />
                                  {report.summary && extractVSSScore(report.summary!) && (
                                    <span className="badge-vss d-block" style={{ fontSize: "0.7rem" }}>
                                      VSS Score: {extractVSSScore(report.summary)}/32
                                    </span>
                                  )}
                                </>
                              ) : (
                                report.overall_rating && (
                                  <>
                                    <small className="text-muted fw-semibold d-block">Score</small>
                                    <GradeChip
                                      score={report.overall_rating}
                                      isPotential={!!report.is_potential}
                                      size="md"
                                    />
                                  </>
                                )
                              )}
                            </div>
                          </Col>
                        </Row>
                        )}

                        {/* Bottom Row - Tags and Actions */}
                        <Row className="align-items-center">
                          {/* Left: Tags */}
                          <Col xs={6}>
                            <div className="d-flex align-items-center gap-1">
                              <small className="text-muted fw-semibold me-1">Tags:</small>
                              {getReportTypeBadge(
                                report.report_type || "",
                                report.scouting_type || "",
                                report,
                              )}
                              {report.scouting_type && (
                                <span className="ms-1">
                                  {getScoutingTypeBadge(report.scouting_type)}
                                </span>
                              )}
                            </div>
                          </Col>

                          {/* Right: Actions */}
                          <Col xs={6} className="text-end">
                            <div className="d-flex justify-content-end gap-1">
                              <Button
                                size="sm"
                                onClick={() => handleOpenReportModal(report.report_id)}
                                disabled={loadingReportId === report.report_id}
                                title="View Report"
                                className="btn-action-circle btn-action-view"
                              >
                                {loadingReportId === report.report_id ? (
                                  <Spinner as="span" animation="border" size="sm" />
                                ) : (
                                  <Eye size={13} />
                                )}
                              </Button>
                              {canShareReport(report) && (
                                <Button
                                  size="sm"
                                  onClick={() => openShareModal(report)}
                                  title="Generate shareable link"
                                  className="btn-action-circle"
                                >
                                  <Link2 size={13} />
                                </Button>
                              )}
                              {(canSeeAllReports || report.user_id === user?.id) && (
                                <>
                                  <Button
                                    size="sm"
                                    onClick={() => handleEditScoutReport(report.report_id)}
                                    title="Edit Report"
                                    className="btn-action-circle btn-action-edit"
                                  >
                                    <Pencil size={13} />
                                  </Button>
                                  <Button
                                    size="sm"
                                    onClick={() => handleDeleteScoutReport(report.report_id)}
                                    title="Delete Report"
                                    className="btn-action-circle btn-action-delete"
                                  >
                                    <Trash2 size={13} />
                                  </Button>
                                </>
                              )}
                            </div>
                          </Col>
                        </Row>
                      </Card.Body>
                    </Card>
                  </Col>
                ))}
                    </Row>
                    </div>
                  )}
                </div>
              </Collapse>
            </>
          ) : (
              <div className="empty-state-compact">
                <p>No scout reports available yet.</p>
              </div>
            )}
            </div>
          </div>
          )}

            {/* Player Intel Section */}
            {intelFeed.length > 0 ? (
              <div className="horizontal-timeline-section">
                <div className="d-flex justify-content-between align-items-center mb-3">
                  <div className="d-flex align-items-center gap-2">
                    <h4 className="section-title mb-0 d-flex align-items-center gap-2">
                      <ClipboardList size={18} />
                      Intel History
                    </h4>
                    <Button
                      variant="link"
                      size="sm"
                      onClick={() => setIntelExpanded(!intelExpanded)}
                      style={{
                        textDecoration: "none",
                        color: "var(--color-text-muted)",
                        fontSize: "1.2rem",
                        padding: "0",
                      }}
                      title={intelExpanded ? "Collapse" : "Expand"}
                    >
                      {intelExpanded ? "▲" : "▼"}
                    </Button>
                  </div>
                  {intelExpanded && (
                    <div className="btn-group">
                      <Button
                        variant={intelViewMode === "cards" ? "secondary" : "outline-secondary"}
                        size="sm"
                        onClick={() => setIntelViewMode("cards")}
                        style={
                          intelViewMode === "cards"
                            ? {
                                backgroundColor: "var(--color-text)",
                                borderColor: "var(--color-text)",
                                color: "var(--color-surface)",
                              }
                            : { color: "var(--color-text)", borderColor: "var(--color-text)" }
                        }
                      >
                        Cards
                      </Button>
                      <Button
                        variant={intelViewMode === "table" ? "secondary" : "outline-secondary"}
                        size="sm"
                        onClick={() => setIntelViewMode("table")}
                        style={
                          intelViewMode === "table"
                            ? {
                                backgroundColor: "var(--color-text)",
                                borderColor: "var(--color-text)",
                                color: "var(--color-surface)",
                              }
                            : { color: "var(--color-text)", borderColor: "var(--color-text)" }
                        }
                      >
                        Table
                      </Button>
                    </div>
                  )}
                </div>

            {/* Summary Stats - Always Visible */}
            <div className="timeline-summary-compact mb-3" style={{ display: "flex", flexWrap: "wrap", gap: "0.5rem", fontSize: "0.85rem" }}>
              <span className="summary-stat">
                <strong>{intelFeed.length}</strong> intel item{intelFeed.length !== 1 ? 's' : ''}
              </span>
              <span className="summary-stat">
                <strong>{(profile.agent_recommendations ?? []).length}</strong> agent{(profile.agent_recommendations ?? []).length !== 1 ? 's' : ''}
              </span>
              <span className="summary-stat">
                <strong>
                  {(profile.intel_reports ?? []).filter((intel: any) => ((intel.recommendation || intel.action_required || "").toLowerCase() === "discuss urgently")).length}
                </strong>{" "}
                urgent
              </span>
              <span className="summary-stat">
                <strong>
                  {new Set([
                    ...(profile.intel_reports ?? []).map((intel: any) => intel.contact_name).filter(Boolean),
                    ...(profile.agent_recommendations ?? []).map((agent: any) => agent.agent_name).filter(Boolean),
                  ]).size}
                </strong>{" "}
                different contacts
              </span>
            </div>

            {/* Collapsible Details Section */}
            <Collapse in={intelExpanded}>
              <div>
                {/* Conditional Rendering: Table View or Cards View */}
                {intelViewMode === "table" ? (
                  /* TABLE VIEW */
                  <div className="table-responsive">
                    <Table
                      responsive
                      hover
                      striped
                      className="table-compact table-sm"
                      style={{ textAlign: "center" }}
                    >
                      <thead className="table-dark">
                        <tr>
                          <th>Source</th>
                          <th>Report Date</th>
                          <th>Date of Information</th>
                          <th>User</th>
                          <th>Contact Name</th>
                          <th>Contact Organisation</th>
                          <th>Contract Expiry</th>
                          <th>Deal Types</th>
                          <th>Recommendation</th>
                          <th>Actions</th>
                        </tr>
                      </thead>
                      <tbody>
                        {intelFeed.map((item) => {
                          if (item.source === "agent") {
                            const agent = item.data;
                            return (
                              <tr
                                key={`agent-row-${agent.id}`}
                                className="intel-row--agent"
                              >
                                <td>
                                  <span className="intel-source-agent-pill" title="Submitted via agent portal">
                                    AGENT
                                  </span>
                                </td>
                                <td>{agentReportDate(agent)}</td>
                                <td>{agentSubmissionDate(agent)}</td>
                                <td>{agent.agent_name || "Unknown"}</td>
                                <td>{agent.agent_name || "—"}</td>
                                <td>{agent.agency || "—"}</td>
                                <td>
                                  {agent.confirmed_contract_expiry
                                    ? new Date(agent.confirmed_contract_expiry).toLocaleDateString("en-GB")
                                    : "—"}
                                </td>
                                <td>{formatAgentDealTypes(agent.potential_deal_type)}</td>
                                <td>
                                  <SubmissionStatusBadge status={agent.status} />
                                </td>
                                <td>
                                  <div className="btn-group" style={{ justifyContent: "center" }}>
                                    <Button
                                      size="sm"
                                      className="btn-action-circle btn-action-view"
                                      title="View Agent Recommendation"
                                      onClick={() => {
                                        setSelectedAgentRecommendation(agent);
                                        setShowAgentRecommendationModal(true);
                                      }}
                                    >
                                      <Eye size={13} />
                                    </Button>
                                  </div>
                                </td>
                              </tr>
                            );
                          }

                          const intel = item.data;
                          const intelReportId = getIntelReportId(intel);
                          const isActionLoading =
                            intelReportId !== null && loadingReportId === intelReportId;

                          return (
                            <tr key={intelReportId ?? `intel-report-${intel.created_at}-${intel.contact_name}`}>
                              <td>
                                <span className="text-muted intel-source-internal-label">Internal</span>
                              </td>
                              <td>
                                {formatIntelReportDate(intel)}
                              </td>
                              <td>
                                {formatIntelInformationDate(intel)}
                              </td>
                              <td>{intel.submitted_by || "Unknown"}</td>
                              <td>{intel.contact_name || "—"}</td>
                              <td>{intel.contact_organisation || "—"}</td>
                              <td>
                                {!isGeneralNoteIntel(intel) && intel.confirmed_contract_expiry
                                  ? new Date(
                                      intel.confirmed_contract_expiry,
                                    ).toLocaleDateString("en-GB")
                                  : "—"}
                              </td>
                              <td>
                                {isGeneralNoteIntel(intel) ? "—" : formatDealTypes(intel.potential_deal_types)}
                              </td>
                              <td>
                                {isGeneralNoteIntel(intel)
                                  ? "—"
                                  : getRecommendationBadge(intel.recommendation || intel.action_required)}
                              </td>
                              <td>
                                <div
                                  className="btn-group"
                                  style={{ justifyContent: "center" }}
                                >
                                  <Button
                                    size="sm"
                                    onClick={() => {
                                      if (intelReportId !== null) {
                                        setSelectedIntelId(intelReportId);
                                        setShowIntelModal(true);
                                      }
                                    }}
                                    disabled={intelReportId === null}
                                    title="View Intel Report"
                                    className="btn-action-circle btn-action-view"
                                  >
                                    <Eye size={13} />
                                  </Button>
                                  {canManageIntel && (
                                    <>
                                      <Button
                                        size="sm"
                                        onClick={() => intelReportId !== null && handleEditIntelReport(intelReportId)}
                                        disabled={intelReportId === null || isActionLoading}
                                        title="Edit"
                                        className="btn-action-circle btn-action-edit"
                                      >
                                        {isActionLoading ? (
                                          <Spinner as="span" animation="border" size="sm" />
                                        ) : (
                                          <Pencil size={13} />
                                        )}
                                      </Button>
                                      <Button
                                        size="sm"
                                        onClick={() => intelReportId !== null && handleDeleteIntelReport(intelReportId)}
                                        disabled={intelReportId === null}
                                        title="Delete"
                                        className="btn-action-circle btn-action-delete"
                                      >
                                        <Trash2 size={13} />
                                      </Button>
                                    </>
                                  )}
                                </div>
                              </td>
                            </tr>
                          );
                        })}
                      </tbody>
                    </Table>
                  </div>
                ) : (
                  /* CARDS VIEW - Fixed Height Scrollable Container */
                  <div style={{
                    maxHeight: "400px",
                    overflowY: "auto",
                    overflowX: "hidden",
                    paddingRight: "10px",
                    marginBottom: "1rem"
                  }}>
                      <Row>
                        {intelFeed.map((item) => {
                          if (item.source === "agent") {
                            const agent = item.data;
                            const dealTypeChips = (agent.potential_deal_type || "")
                              .split(",")
                              .map((part: string) => part.trim())
                              .filter(Boolean);
                            const positionChips = (agent.recommended_position || "")
                              .split(",")
                              .map((part: string) => part.trim())
                              .filter(Boolean);
                            const contractDate = agent.confirmed_contract_expiry
                              ? new Date(agent.confirmed_contract_expiry).toLocaleDateString("en-GB")
                              : null;
                            const headerDate = agent.submission_date
                              ? new Date(agent.submission_date).toLocaleDateString("en-GB", {
                                  day: "2-digit",
                                  month: "short",
                                  year: "numeric",
                                })
                              : agent.created_at
                                ? new Date(agent.created_at).toLocaleDateString("en-GB", {
                                    day: "2-digit",
                                    month: "short",
                                    year: "numeric",
                                  })
                                : null;
                            const expectedWagesLabel = agent.expected_wages_per_week
                              ? `${agent.expected_wages_currency ? `${agent.expected_wages_currency} ` : ""}${agent.expected_wages_per_week}`
                              : null;
                            const transferFeeLabel = agent.transfer_fee
                              ? (agent.transfer_fee_currency &&
                                 !String(agent.transfer_fee).toUpperCase().includes(agent.transfer_fee_currency.toUpperCase()))
                                  ? `${agent.transfer_fee_currency} ${agent.transfer_fee}`
                                  : String(agent.transfer_fee)
                              : null;

                            return (
                              <Col
                                key={`agent-card-${agent.id}`}
                                className="mb-4"
                                xs={12}
                                sm={6}
                                md={4}
                                lg={3}
                                xl={3}
                              >
                                <div className="agent-rec-card intel-card--agent h-100">
                                  <div className="agent-rec-card-strip">
                                    <span className="agent-rec-card-eyebrow">
                                      AGENT{headerDate ? <span className="agent-rec-card-eyebrow-divider"> · </span> : null}{headerDate}
                                    </span>
                                    <SubmissionStatusBadge status={agent.status} />
                                  </div>
                                  <div className="agent-rec-card-body">
                                    <div className="agent-rec-card-identity">
                                      <div className="agent-rec-card-name">
                                        {agent.agent_name || "Unknown agent"}
                                      </div>
                                      <div className="agent-rec-card-agency">
                                        {agent.agency || "No agency listed"}
                                      </div>
                                    </div>

                                    {(dealTypeChips.length > 0 || positionChips.length > 0) && (
                                      <div className="agent-rec-card-chips">
                                        {dealTypeChips.map((chip: string) => (
                                          <span key={`deal-${chip}`} className="agent-rec-card-chip agent-rec-card-chip--deal">
                                            {chip}
                                          </span>
                                        ))}
                                        {positionChips.slice(0, 3).map((chip: string) => (
                                          <span key={`pos-${chip}`} className="agent-rec-card-chip agent-rec-card-chip--position">
                                            {chip}
                                          </span>
                                        ))}
                                      </div>
                                    )}

                                    <dl className="agent-rec-card-meta">
                                      <div>
                                        <dt>Asking Fee</dt>
                                        <dd>{transferFeeLabel || "—"}</dd>
                                      </div>
                                      <div>
                                        <dt>Expected Wages</dt>
                                        <dd>{expectedWagesLabel || "—"}</dd>
                                      </div>
                                      <div>
                                        <dt>Contract</dt>
                                        <dd>{contractDate || "—"}</dd>
                                      </div>
                                    </dl>

                                    <div className="agent-rec-card-footer">
                                      <button
                                        type="button"
                                        className="agent-rec-card-view-btn"
                                        onClick={() => {
                                          setSelectedAgentRecommendation(agent);
                                          setShowAgentRecommendationModal(true);
                                        }}
                                      >
                                        View details →
                                      </button>
                                    </div>
                                  </div>
                                </div>
                              </Col>
                            );
                          }

                          const intel = item.data;
                          const intelReportId = getIntelReportId(intel);
                          const isActionLoading =
                            intelReportId !== null && loadingReportId === intelReportId;

                          return (
                            <Col
                              key={intelReportId ?? `intel-card-${intel.created_at}-${intel.contact_name}`}
                              className="mb-4"
                              xs={12}
                              sm={6}
                              md={4}
                              lg={3}
                              xl={2}
                              style={{
                                flex: window.innerWidth >= 1400 ? '0 0 20%' : undefined,
                                maxWidth: window.innerWidth >= 1400 ? '20%' : undefined
                              }}
                            >
                              <Card
                                className="h-100 shadow-sm hover-card"
                                style={{ borderRadius: "8px", border: "1px solid var(--color-border)" }}
                              >
                                <Card.Body className="p-3">
                                  <Row className="mb-3 pb-2 border-bottom">
                                    <Col xs={6}>
                                      <div>
                                        <div
                                          className="fw-bold d-block mb-1"
                                          style={{
                                            color: "var(--color-text)",
                                            fontSize: "1rem",
                                            textAlign: "left",
                                          }}
                                        >
                                          {intel.player_name || profile?.player_name || profile?.name || "N/A"}
                                        </div>
                                        <small className="text-muted d-block">
                                          {formatIntelType(intel.intel_type)}
                                        </small>
                                        <small className="text-muted d-block">
                                          Info Date: {formatIntelInformationDate(intel)}
                                        </small>
                                      </div>
                                    </Col>

                                    <Col xs={6} className="text-end">
                                      <div>
                                        <small className="text-muted d-block">
                                          {intel.submitted_by || "Unknown"}
                                        </small>
                                        <small className="text-muted d-block">
                                          Report Date: {formatIntelReportDate(intel)}
                                        </small>
                                      </div>
                                    </Col>
                                  </Row>

                                  <Row className="mb-3 pb-2 border-bottom">
                                    <Col xs={6}>
                                      <div>
                                        <small
                                          className="text-muted d-block mb-1"
                                          style={{ fontSize: "0.75rem", lineHeight: "1.2" }}
                                        >
                                          <span className="fw-semibold">Contact:</span>{" "}
                                          {intel.contact_name || "—"}
                                        </small>
                                        <small
                                          className="text-muted d-block"
                                          style={{ fontSize: "0.75rem", lineHeight: "1.2" }}
                                        >
                                          <span className="fw-semibold">Organisation:</span>{" "}
                                          {intel.contact_organisation || "—"}
                                        </small>
                                      </div>
                                    </Col>

                                    <Col xs={6} className="text-end">
                                      <div>
                                        <small className="text-muted fw-semibold d-block">
                                          {isGeneralNoteIntel(intel) ? "Type" : "Recommendation"}
                                        </small>
                                      {isGeneralNoteIntel(intel) ? (
                                          <small className="text-muted intel-card-nowrap">{formatIntelType(intel.intel_type)}</small>
                                      ) : (
                                        getRecommendationBadge(intel.recommendation || intel.action_required)
                                      )}
                                      </div>
                                    </Col>
                                  </Row>

                                  <Row className="align-items-center">
                                    <Col xs={6}>
                                      <IntelCardFacts report={intel} />
                                    </Col>

                                    <Col xs={6} className="text-end">
                                      <div className="d-flex justify-content-end gap-1">
                                      <Button
                                        size="sm"
                                        className="btn-action-circle btn-action-view"
                                        onClick={() => {
                                          if (intelReportId !== null) {
                                            setSelectedIntelId(intelReportId);
                                            setShowIntelModal(true);
                                          }
                                        }}
                                        disabled={intelReportId === null}
                                        title="View Report"
                                      >
                                        <Eye size={13} />
                                      </Button>
                                      {canManageIntel && (
                                        <>
                                          <Button
                                            size="sm"
                                            className="btn-action-circle btn-action-edit"
                                            title="Edit"
                                            onClick={() => intelReportId !== null && handleEditIntelReport(intelReportId)}
                                            disabled={intelReportId === null || isActionLoading}
                                          >
                                            {isActionLoading ? <Spinner as="span" animation="border" size="sm" /> : <Pencil size={13} />}
                                          </Button>
                                          <Button
                                            size="sm"
                                            className="btn-action-circle btn-action-delete"
                                            title="Delete"
                                            onClick={() => intelReportId !== null && handleDeleteIntelReport(intelReportId)}
                                            disabled={intelReportId === null}
                                          >
                                            <Trash2 size={13} />
                                          </Button>
                                        </>
                                      )}
                                      </div>
                                    </Col>
                                  </Row>
                                </Card.Body>
                              </Card>
                            </Col>
                          );
                        })}
                    </Row>
                  </div>
                  )}
                </div>
              </Collapse>
              </div>
            ) : (
              <div className="horizontal-timeline-section h-100">
                <h4 className="section-title mb-3 d-flex align-items-center gap-2">
                  <ClipboardList size={18} />
                  Intel History
                </h4>
                <div className="empty-state-compact">
                  <p>No intel reports available yet.</p>
                </div>
              </div>
            )}

          {/* Attribute Analysis Section - Full Width */}
          {showScoutingContent && (
          <div>
            <div className="horizontal-timeline-section h-100">
              <div className="radar-charts-section">
          <div className="radar-header mb-3">
            <h4
              className="section-title mb-0 d-inline-flex align-items-center gap-2"
              style={{ borderBottom: "2px solid var(--color-border)", paddingBottom: "0.5rem" }}
            >
              <BarChart3 size={18} />
              Attribute Analysis
            </h4>
          </div>

          {attributesLoading ? (
            <Row>
              <Col lg={12} className="mb-4">
                <div
                  style={{
                    height: "800px",
                    width: "100%",
                    display: "flex",
                    flexDirection: "column",
                    alignItems: "center",
                    justifyContent: "center",
                    gap: "1.5rem",
                  }}
                >
                  <div
                    className="shimmer-line"
                    style={{
                      width: "480px",
                      height: "480px",
                      borderRadius: "50%",
                    }}
                  />
                  <div className="d-flex gap-3">
                    {Array.from({ length: 4 }).map((_, idx) => (
                      <div
                        key={idx}
                        className="shimmer-line"
                        style={{ width: "110px", height: "16px" }}
                      />
                    ))}
                  </div>
                </div>
              </Col>
            </Row>
          ) : (
          (() => {
              const chartData = getPolarAreaChartData();
              const hasChartData = chartData && chartData.labels.length > 0;

              return (
                <>
                  {/* Chart and Tables Side by Side */}
                  <Row>
                    {/* Polar Chart - Left Side */}
                    <Col lg={attributeBreakdownExpanded ? 7 : 12} className="mb-4" style={{ position: "relative" }}>
                      <div
                        style={{
                          height: "800px",
                          width: "100%",
                          display: "flex",
                          alignItems: "center",
                          justifyContent: "center",
                        }}
                      >
                        {hasChartData ? (
                          (() => {
                            // Exact polar area chart options from PlayerReportModal
                            const polarAreaChartOptions: any = {
                              responsive: true,
                              maintainAspectRatio: false,
                              // Configure for better label alignment
                              rotation: 0, // Start at 3 o'clock position
                              circumference: 360, // Full circle
                              scales: {
                                r: {
                                  display: true,
                                  min: 0,
                                  max: 10,
                                  ticks: {
                                    display: true, // Show the radial axis numbers
                                    stepSize: 2,
                                    font: {
                                      size: 10,
                                    },
                                    color: theme.isDark ? "#F3F4F6" : "#212529",
                                    backdropColor: "transparent",
                                  },
                                  grid: {
                                    display: true, // Show the grid lines
                                    color: theme.isDark ? "rgba(255, 255, 255, 0.15)" : "rgba(0, 0, 0, 0.1)",
                                  },
                                  angleLines: {
                                    display: true, // Show the angle lines radiating from center
                                    color: theme.isDark ? "rgba(255, 255, 255, 0.15)" : "rgba(0, 0, 0, 0.1)",
                                  },
                                  pointLabels: {
                                    display: true,
                                    font: {
                                      size: 12, // Larger font for better readability
                                      weight: "bold",
                                    },
                                    color: theme.isDark ? "#F3F4F6" : "#212529",
                                    padding: 15, // Reduced padding for compact A4 layout
                                    centerPointLabels: true, // Center labels on their segments
                                    callback: function (value: any, index: number) {
                                      // Handle line wrapping for long labels
                                      if (Array.isArray(chartData.labels[index])) {
                                        return chartData.labels[index];
                                      }
                                      // Split long labels that are still strings
                                      if (
                                        typeof chartData.labels[index] === "string" &&
                                        chartData.labels[index].length > 12
                                      ) {
                                        const label = chartData.labels[index] as string;
                                        const words = label.split(" ");
                                        if (words.length > 2) {
                                          const midPoint = Math.ceil(words.length / 2);
                                          return [
                                            words.slice(0, midPoint).join(" "),
                                            words.slice(midPoint).join(" "),
                                          ];
                                        } else if (words.length === 2) {
                                          return words; // Return each word on separate line
                                        }
                                      }
                                      return chartData.labels[index];
                                    },
                                  },
                                },
                              },
                              plugins: {
                                legend: {
                                  position: "bottom",
                                  labels: {
                                    color: theme.isDark ? "#F3F4F6" : "#212529",
                                    generateLabels: () => {
                                      return [
                                        {
                                          text: "Physical/Psychological",
                                          fillStyle: "#009FB7",
                                          strokeStyle: "#009FB7",
                                          lineWidth: 2,
                                        },
                                        {
                                          text: "Attacking",
                                          fillStyle: "#9370DB",
                                          strokeStyle: "#9370DB",
                                          lineWidth: 2,
                                        },
                                        {
                                          text: "Defending",
                                          fillStyle: "#7FC8F8",
                                          strokeStyle: "#7FC8F8",
                                          lineWidth: 2,
                                        },
                                        {
                                          text: "Attribute not scored",
                                          fillStyle: "rgba(224, 224, 224, 0.5)",
                                          strokeStyle: "rgba(192, 192, 192, 0.8)",
                                          lineWidth: 2,
                                        },
                                      ];
                                    },
                                  },
                                },
                                datalabels: {
                                  color: "#ffffff",
                                  font: {
                                    weight: "bold",
                                    size: 12,
                                  },
                                  formatter: (value: any, context: any) => {
                                    // Show actual score (0) for zero-scored attributes, not display value (10)
                                    const actualValue =
                                      chartData.actualValues[context.dataIndex];
                                    return actualValue === 0 ? "N/A" : actualValue;
                                  },
                                },
                                tooltip: {
                                  callbacks: {
                                    label: (context: any) => {
                                      // Show actual score (0) for zero-scored attributes, not display value (10)
                                      const actualValue =
                                        chartData.actualValues[context.dataIndex];
                                      const levelDescription = getScoreLevel(actualValue);
                                      return actualValue === 0
                                        ? "N/A"
                                        : `${actualValue}: ${levelDescription}`;
                                    },
                                  },
                                },
                              },
                            };

                            return (
                              <div style={{ width: "750px", height: "750px" }}>
                                <PolarArea
                                  data={chartData}
                                  options={polarAreaChartOptions}
                                />
                              </div>
                            );
                          })()
                        ) : (
                          <div className="text-center py-4">
                            <p className="text-muted">
                              No attribute data available for the selected position(s).
                            </p>
                          </div>
                        )}
                      </div>

                      {/* Toggle Button for Attribute Breakdown */}
                      <Button
                        variant="outline-secondary"
                        size="sm"
                        onClick={() => setAttributeBreakdownExpanded(!attributeBreakdownExpanded)}
                        style={{
                          position: "absolute",
                          top: "10px",
                          right: "10px",
                          zIndex: 10,
                          borderRadius: "50%",
                          width: "40px",
                          height: "40px",
                          padding: 0,
                          display: "flex",
                          alignItems: "center",
                          justifyContent: "center"
                        }}
                        title={attributeBreakdownExpanded ? "Hide Breakdown" : "Show Breakdown"}
                      >
                        {attributeBreakdownExpanded ? "▶" : "◀"}
                      </Button>
                    </Col>

                    {/* Tables - Right Side */}
                    {attributeBreakdownExpanded && (
                      <Col lg={5}>
                      {/* Filters Section */}
                      <div className="mb-3">
                        <div className="d-flex align-items-center gap-2 flex-wrap">
                          {/* Multi-select Position Dropdown */}
                          <Dropdown>
                            <Dropdown.Toggle variant="outline-secondary" id="position-filter-dropdown" size="sm" style={{ minWidth: "150px", fontSize: "0.85rem" }}>
                              {selectedPositions.length === 0
                                ? "Positions"
                                : `${selectedPositions.length} selected`}
                            </Dropdown.Toggle>
                            <Dropdown.Menu style={{ maxHeight: "400px", overflowY: "auto" }}>
                              {positionCounts.map((posCount) => (
                                <Dropdown.Item
                                  key={posCount.position}
                                  as="div"
                                  onClick={(e) => {
                                    e.preventDefault();
                                    const newSelection = selectedPositions.includes(posCount.position)
                                      ? selectedPositions.filter(p => p !== posCount.position)
                                      : [...selectedPositions, posCount.position];
                                    handlePositionChange(newSelection);
                                  }}
                                  style={{ cursor: "pointer" }}
                                >
                                  <Form.Check
                                    type="checkbox"
                                    label={`${posCount.position} (${posCount.report_count})`}
                                    checked={selectedPositions.includes(posCount.position)}
                                    onChange={() => {}} // Handled by parent onClick
                                    style={{ pointerEvents: "none" }}
                                  />
                                </Dropdown.Item>
                              ))}
                            </Dropdown.Menu>
                          </Dropdown>

                          {/* Multi-select Reports Dropdown */}
                          <Dropdown>
                            <Dropdown.Toggle
                              variant="outline-secondary"
                              id="reports-filter-dropdown"
                              size="sm"
                              style={{ minWidth: "150px", fontSize: "0.85rem" }}
                              disabled={filteredReports.length === 0 && selectedPositions.length > 0}
                            >
                              {selectedReportIds.length === 0
                                ? "Reports"
                                : `${selectedReportIds.length} selected`}
                            </Dropdown.Toggle>
                            <Dropdown.Menu style={{ maxHeight: "400px", overflowY: "auto", minWidth: "300px" }}>
                              {(selectedPositions.length > 0 ? filteredReports : scoutReportsData?.reports || []).map((report) => (
                                <Dropdown.Item
                                  key={report.report_id}
                                  as="div"
                                  onClick={(e) => {
                                    e.preventDefault();
                                    const newSelection = selectedReportIds.includes(report.report_id)
                                      ? selectedReportIds.filter(id => id !== report.report_id)
                                      : [...selectedReportIds, report.report_id];
                                    handleReportSelection(newSelection);
                                  }}
                                  style={{ cursor: "pointer" }}
                                >
                                  <Form.Check
                                    type="checkbox"
                                    label={
                                      <span style={{ fontSize: "0.85rem" }}>
                                        {report.report_date} - {report.scout_name} - {report.position_played}
                                        {report.overall_rating && ` (${report.overall_rating}/10)`}
                                      </span>
                                    }
                                    checked={selectedReportIds.includes(report.report_id)}
                                    onChange={() => {}} // Handled by parent onClick
                                    style={{ pointerEvents: "none" }}
                                  />
                                </Dropdown.Item>
                              ))}
                              {(selectedPositions.length > 0 ? filteredReports : scoutReportsData?.reports || []).length === 0 && (
                                <Dropdown.Item disabled>No reports available</Dropdown.Item>
                              )}
                            </Dropdown.Menu>
                          </Dropdown>

                          {/* Clear Filters Button */}
                          {(selectedPositions.length > 0 || selectedReportIds.length > 0) && (
                            <Button
                              variant="outline-danger"
                              size="sm"
                              onClick={clearFilters}
                              style={{ fontSize: "0.85rem" }}
                            >
                              Clear
                            </Button>
                          )}
                        </div>
                      </div>

                      {/* Attribute Breakdown Card */}
                      <Card
                        className="shadow-sm mb-4"
                        style={{ borderRadius: "12px" }}
                      >
                        <Card.Header
                          style={{ backgroundColor: "var(--color-surface)", color: "var(--color-text)" }}
                        >
                          <h6 className="mb-0 d-flex align-items-center gap-2">
                            <ClipboardList size={15} />
                            Attribute Breakdown
                          </h6>
                        </Card.Header>
                        <Card.Body>
                            {hasChartData ? (
                              <>
                                {selectedReportIds.length > 0 && (
                                  <div className="alert alert-info mb-3" style={{ fontSize: "0.85rem", padding: "0.5rem" }}>
                                    <strong>Filtered View:</strong> Showing averages from {selectedReportIds.length} selected report(s)
                                  </div>
                                )}
                                <div className="attribute-breakdown">
                                  {chartData.labels.map((label, index) => {
                                    const filteredValue = chartData.actualValues[index];
                                    // Get overall average if we're showing filtered data
                                    const overallValue = selectedReportIds.length > 0 && positionAttributeScores[label]
                                      ? positionAttributeScores[label]
                                      : null;

                                    return (
                                      <div
                                        key={label}
                                        className="attribute-breakdown-item mb-2"
                                      >
                                        <div className="d-flex justify-content-between align-items-center">
                                          <span
                                            className="attribute-name"
                                            style={{ fontSize: "0.85rem", flex: 1 }}
                                          >
                                            {label}
                                          </span>
                                          <div className="d-flex gap-2 align-items-center">
                                            {selectedReportIds.length > 0 && overallValue !== null && (
                                              <span
                                                className="badge bg-secondary"
                                                style={{
                                                  fontSize: "0.7rem",
                                                  fontWeight: "normal",
                                                }}
                                                title="Overall average across all reports"
                                              >
                                                All: {overallValue === 0 ? "N/A" : `${overallValue.toFixed(2)}`}
                                              </span>
                                            )}
                                            <span
                                              className="badge"
                                              style={{
                                                backgroundColor:
                                                  chartData.datasets[0].backgroundColor[
                                                    index
                                                  ],
                                                color: "white !important",
                                                fontWeight: "bold",
                                                fontSize: "0.75rem",
                                                border: `2px solid ${chartData.datasets[0].borderColor[index]}`,
                                              }}
                                              title={selectedReportIds.length > 0 ? "Filtered average" : "Overall average"}
                                            >
                                              {filteredValue === 0
                                                ? "N/A"
                                                : `${filteredValue.toFixed(2)}/10`}
                                            </span>
                                          </div>
                                        </div>
                                      </div>
                                    );
                                  })}
                                </div>
                              </>
                            ) : (
                              <div className="text-center text-muted py-3">
                                No attribute data available for the selected position(s).
                              </div>
                            )}
                          </Card.Body>
                      </Card>
                    </Col>
                    )}
                  </Row>
                </>
              );
            })()
          )}
              </div>
            </div>
          </div>
          )}
        </div>
        </>
        )}
        </div>
      </Container>

      {/* Add Note Modal */}
      <Modal
        show={showAddNoteModal}
        onHide={() => setShowAddNoteModal(false)}
        className="clean-modal"
      >
        <Modal.Header closeButton>
          <Modal.Title>Add Note for {profile.player_name}</Modal.Title>
        </Modal.Header>
        <Modal.Body>
          <Form>
            <Form.Group className="mb-3">
              <Form.Label>Note Content</Form.Label>
              <Form.Control
                as="textarea"
                rows={4}
                value={newNote}
                onChange={(e) => setNewNote(e.target.value)}
                placeholder="Enter your note about this player..."
                className="clean-textarea"
              />
            </Form.Group>
            <Form.Group className="mb-3">
              <Form.Check
                type="checkbox"
                label="Private note (only visible to you)"
                checked={isPrivateNote}
                onChange={(e) => setIsPrivateNote(e.target.checked)}
              />
            </Form.Group>
          </Form>
        </Modal.Body>
        <Modal.Footer>
          <Button
            variant="outline-secondary"
            onClick={() => setShowAddNoteModal(false)}
          >
            Cancel
          </Button>
          <Button
            variant="dark"
            onClick={addNote}
            disabled={addingNote || !newNote.trim()}
          >
            {addingNote ? <Spinner animation="border" size="sm" /> : "Add Note"}
          </Button>
        </Modal.Footer>
      </Modal>

      {/* Report Modal */}
      <PlayerReportModal
        show={showReportModal}
        onHide={() => setShowReportModal(false)}
        report={selectedReport}
      />

      {/* Intel View Modal */}
      <IntelReportModal
        show={showIntelModal}
        onHide={() => setShowIntelModal(false)}
        intelId={selectedIntelId}
      />

      {/* Agent Recommendation View Modal */}
      <AgentRecommendationModal
        show={showAgentRecommendationModal}
        onHide={() => {
          setShowAgentRecommendationModal(false);
          setSelectedAgentRecommendation(null);
        }}
        recommendation={selectedAgentRecommendation}
        playerName={profile?.player_name ?? profile?.name ?? null}
      />

      {/* Intel Edit Modal */}
      <IntelModal
        show={showEditIntelModal}
        onHide={handleEditIntelModalHide}
        selectedPlayer={profile ? { player_id: profile.player_id, player_name: profile.player_name } : null}
        onIntelSubmitSuccess={() => {
          fetchPlayerProfile();
        }}
        editMode={editMode}
        reportId={editReportId}
        existingReportData={editReportData}
      />

      {/* Scout Report Edit Modal */}
      <ScoutingAssessmentModal
        show={showEditScoutModal}
        onHide={handleEditScoutModalHide}
        selectedPlayer={profile ? { player_id: profile.player_id, player_name: profile.player_name } : null}
        onAssessmentSubmitSuccess={() => {
          fetchPlayerProfile();
          fetchScoutReports();
        }}
        editMode={true}
        reportId={editScoutReportId}
        existingReportData={editScoutReportData}
      />

      {/* Delete Confirmation Modal */}
      <Modal show={showDeleteModal} onHide={() => setShowDeleteModal(false)}>
        <Modal.Header
          closeButton
          style={{ backgroundColor: "#000000", color: "white" }}
          className="modal-header-dark"
        >
          <Modal.Title>Confirm Delete</Modal.Title>
        </Modal.Header>
        <Modal.Body>
          Are you sure you want to delete this intel report? This action cannot
          be undone.
        </Modal.Body>
        <Modal.Footer>
          <Button variant="secondary" onClick={() => setShowDeleteModal(false)}>
            Cancel
          </Button>
          <Button
            variant="danger"
            onClick={confirmDeleteIntelReport}
            disabled={deleteLoading}
          >
            {deleteLoading ? (
              <Spinner animation="border" size="sm" />
            ) : (
              "Delete"
            )}
          </Button>
        </Modal.Footer>
      </Modal>

      {/* Delete Scout Report Confirmation Modal */}
      <Modal show={showDeleteScoutModal} onHide={() => setShowDeleteScoutModal(false)}>
        <Modal.Header
          closeButton
          style={{ backgroundColor: "#000000", color: "white" }}
          className="modal-header-dark"
        >
          <Modal.Title>Confirm Delete</Modal.Title>
        </Modal.Header>
        <Modal.Body>
          Are you sure you want to delete this scout report? This action cannot
          be undone.
        </Modal.Body>
        <Modal.Footer>
          <Button variant="secondary" onClick={() => setShowDeleteScoutModal(false)}>
            Cancel
          </Button>
          <Button
            variant="danger"
            onClick={confirmDeleteScoutReport}
            disabled={deleteScoutLoading}
          >
            {deleteScoutLoading ? (
              <Spinner animation="border" size="sm" />
            ) : (
              "Delete"
            )}
          </Button>
        </Modal.Footer>
      </Modal>

      {/* Share Link Modal */}
      {shareReportId && (
        <ShareLinkModal
          show={showShareModal}
          onHide={() => setShowShareModal(false)}
          reportId={shareReportId}
          kind={shareReportKind}
        />
      )}

      <style>{`
        .player-profile-page {
          min-height: 100vh;
          background: var(--color-background);
          padding: 1rem 0;
        }

        .error-container {
          display: flex;
          justify-content: center;
          padding: 2rem;
        }

        .clean-alert {
          border: none;
          border-radius: 12px;
          box-shadow: 0 2px 8px rgba(0,0,0,0.1);
          text-align: center;
          max-width: 400px;
        }

        .profile-header {
          background: var(--color-surface);
          border-radius: 16px;
          padding: 2rem 2rem 1.5rem;
          box-shadow: 0 2px 12px rgba(0,0,0,0.08);
          margin-bottom: 1.5rem;
        }

        .header-content {
          display: flex;
          justify-content: space-between;
          align-items: flex-start;
        }

        .player-info {
          flex: 1;
          min-width: 0;
        }

        .profile-score-strip {
          display: grid;
          gap: .75rem;
          min-width: 0;
        }

        .profile-score-strip:empty {
          display: none;
        }

        /* label above the score, so the band and source get the column's full width */
        .profile-score-strip > .info-row:has(.profile-score-line) {
          display: grid;
          grid-template-columns: minmax(0, 1fr);
          gap: .3rem;
        }

        /* score box, then its band and source stacked beside it: wraps instead of scrolling sideways */
        .profile-score-strip .profile-score-line {
          flex-wrap: nowrap;
          align-items: center;
        }

        .profile-score-strip .profile-score-line > :not(.profile-score-details) {
          flex: 0 0 auto;
        }

        .profile-score-strip .profile-score-details {
          display: flex;
          flex: 1 1 auto;
          flex-direction: column;
          align-items: flex-start;
          gap: 0;
          min-width: 0;
          white-space: normal;
          line-height: 1.25;
        }

        .profile-score-strip .profile-score-details .data-score-band {
          font-weight: 600;
        }

        .profile-score-strip .profile-score-details .data-score-context {
          font-size: .75rem;
        }

        .profile-score-strip .profile-score-details:focus-visible {
          outline: 2px solid var(--color-primary, #b91c1c);
          outline-offset: -2px;
        }

        .player-name-section {
          max-width: 600px;
        }

        .player-firstname {
          font-size: 1.1rem;
          color: var(--color-text-muted);
          font-weight: 400;
          text-transform: uppercase;
          letter-spacing: 1px;
        }

        .player-lastname {
          font-size: 2.8rem;
          font-weight: 700;
          color: var(--color-text);
          margin: -0.2rem 0 0.8rem 0;
          line-height: 1;
        }

        .player-meta {
          display: flex;
          flex-direction: column;
          align-items: flex-start;
          gap: 0.25rem;
          color: var(--color-text-muted);
          font-size: 0.95rem;
        }

        .club-badge {
          font-size: 1.2rem;
        }

        .club-name {
          font-weight: 500;
          color: var(--color-text);
        }

        .position-age {
          color: var(--color-text-muted);
        }

        .header-actions {
          display: flex;
          gap: 1rem;
        }

        .clean-btn {
          border: 1px solid var(--color-border);
          background: var(--color-surface);
          color: var(--color-text-muted);
          border-radius: 8px;
          font-size: 0.9rem;
          padding: 0.5rem 1rem;
        }

        .clean-btn:hover {
          background: var(--color-background);
          border-color: var(--color-border);
          color: var(--color-text);
        }

        /* Info Row Styles */
        .info-group {
          display: flex;
          flex-direction: column;
          gap: 0.75rem;
        }

        .info-row {
          display: grid;
          grid-template-columns: auto 1fr;
          gap: 1rem;
          align-items: center;
        }

        .info-row.align-items-start {
          align-items: start;
        }

        .info-label {
          font-size: 0.8rem;
          color: var(--color-text-muted);
          font-weight: 500;
          text-transform: uppercase;
          letter-spacing: 0.5px;
          white-space: nowrap;
        }

        .info-value {
          font-size: 0.95rem;
          color: var(--color-text);
          font-weight: 500;
        }

        /* Info Icon Styles */
        .info-icon {
          display: inline-flex;
          align-items: center;
          justify-content: center;
          width: 18px;
          height: 18px;
          font-size: 14px;
          color: var(--color-text-muted);
          cursor: pointer;
          transition: color 0.2s ease;
          user-select: none;
        }

        .info-icon:hover {
          color: var(--color-text);
        }

        /* Popover Styles */
        .status-popover {
          max-width: 320px;
        }

        .status-popover .popover-body {
          padding: 0.75rem;
        }

        .popover-list-item {
          margin-bottom: 0.75rem;
        }

        .popover-list-item:last-child {
          margin-bottom: 0;
        }

        .popover-list-header {
          font-size: 0.9rem;
          font-weight: 600;
          color: var(--color-text);
          margin-bottom: 0.25rem;
        }

        .popover-list-detail {
          font-size: 0.85rem;
          color: var(--color-text-muted);
          line-height: 1.5;
        }

        .popover-list-meta {
          font-size: 0.8rem;
          color: var(--color-text-muted);
          line-height: 1.5;
        }

        .attributes-legend {
          background: var(--color-background);
          border-radius: 12px;
          padding: 1rem 1.5rem;
          border-left: 4px solid #22c55e;
        }

        .legend-title {
          font-size: 1.1rem;
          font-weight: 600;
          color: var(--color-text);
          margin: 0 0 0.5rem 0;
        }

        .legend-text {
          font-size: 0.85rem;
          color: var(--color-text-muted);
          margin: 0;
          display: flex;
          align-items: center;
          gap: 0.5rem;
        }

        .attributes-loading {
          display: flex;
          justify-content: center;
          padding: 2rem;
        }

        .no-attributes-section {
          background: var(--color-surface);
          border-radius: 16px;
          padding: 2rem;
          box-shadow: 0 2px 8px rgba(0,0,0,0.05);
          margin-bottom: 1.5rem;
          border: 2px dashed var(--color-border);
          text-align: center;
        }

        .no-attributes-content h4 {
          color: var(--color-text);
          font-weight: 600;
          margin-bottom: 1rem;
        }

        .no-attributes-content p {
          color: var(--color-text-muted);
          margin-bottom: 0;
          line-height: 1.6;
        }

        .attribute-section {
          background: var(--color-surface);
          border-radius: 16px;
          padding: 1.5rem;
          box-shadow: 0 2px 8px rgba(0,0,0,0.05);
          margin-bottom: 1.5rem;
        }

        .section-title {
          font-size: 1.1rem;
          font-weight: 600;
          color: var(--color-text);
          margin-bottom: 1rem;
          border-bottom: 2px solid var(--color-border);
          padding-bottom: 0.4rem;
        }

        .attribute-grid {
          display: flex;
          flex-direction: column;
          gap: 0.6rem;
        }

        .dot-rating-row {
          display: flex;
          justify-content: space-between;
          align-items: center;
          padding: 0.2rem 0;
        }

        .attribute-label {
          font-weight: 500;
          color: var(--color-text);
          min-width: 150px;
          font-size: 0.9rem;
        }

        .dots-and-score {
          display: flex;
          align-items: center;
          gap: 0.75rem;
        }

        .dots-container {
          display: flex;
          gap: 3px;
        }

        .score-text {
          font-size: 0.8rem;
          color: var(--color-text-muted);
          font-weight: 500;
          min-width: 35px;
        }

        .dot {
          width: 8px;
          height: 8px;
          border-radius: 50%;
          border: 1px solid var(--color-border);
        }

        .dot.filled {
          background: #22c55e;
          border-color: #22c55e;
        }

        .dot.empty {
          background: var(--color-surface);
          border-color: var(--color-border);
        }


        .tabs-section {
          background: var(--color-surface);
          border-radius: 16px;
          padding: 0.5rem;
          box-shadow: 0 2px 8px rgba(0,0,0,0.05);
        }

        .clean-tabs .nav-link {
          background: transparent;
          border: none;
          color: var(--color-text-muted);
          font-weight: 500;
          padding: 1rem 2rem;
          border-radius: 12px;
          margin: 0 0.25rem;
        }

        .clean-tabs .nav-link.active {
          background: var(--color-background);
          color: var(--color-text);
          border: 1px solid var(--color-border);
        }

        .tab-content-wrapper {
          padding: 1.5rem;
        }

        .report-section {
          margin-bottom: 2rem;
        }

        .report-title {
          font-size: 1.2rem;
          font-weight: 600;
          color: var(--color-text);
          margin-bottom: 1.5rem;
        }

        .empty-state {
          text-align: center;
          color: var(--color-text-muted);
          padding: 2rem;
          background: var(--color-background);
          border-radius: 12px;
          font-style: italic;
        }

        .report-list {
          display: flex;
          flex-direction: column;
          gap: 1rem;
        }

        .report-card {
          background: var(--color-background);
          border-radius: 12px;
          padding: 1.5rem;
          border: 1px solid var(--color-border);
        }

        .report-header {
          display: flex;
          justify-content: space-between;
          align-items: flex-start;
          margin-bottom: 1rem;
        }

        .report-badges {
          display: flex;
          gap: 0.5rem;
        }

        .clean-badge {
          font-size: 0.75rem;
          border-radius: 6px;
          padding: 0.25rem 0.5rem;
        }

        .report-date {
          font-size: 0.8rem;
          color: var(--color-text-muted);
        }

        .report-summary {
          color: var(--color-text-muted);
          font-size: 0.9rem;
          line-height: 1.5;
          margin-bottom: 1rem;
        }

        .report-footer {
          display: flex;
          justify-content: space-between;
          align-items: center;
          margin-bottom: 1rem;
        }

        .report-scout {
          font-size: 0.8rem;
          color: var(--color-text-muted);
        }

        .report-scores {
          display: flex;
          gap: 0.5rem;
        }

        .score-badge {
          font-size: 0.7rem;
          border-radius: 6px;
        }

        .view-report-btn {
          font-size: 0.8rem;
          border-radius: 8px;
          padding: 0.4rem 1rem;
        }

        .contact-org {
          display: block;
          font-size: 0.8rem;
          color: var(--color-text-muted);
          font-weight: normal;
        }

        .transfer-fee {
          font-size: 0.8rem;
          color: var(--color-text-muted);
          font-weight: 500;
        }

        .data-table {
          background: var(--color-background);
          border-radius: 12px;
          padding: 2rem;
        }

        .clean-table {
          background: var(--color-surface);
          border-radius: 8px;
          overflow: hidden;
          box-shadow: 0 1px 3px rgba(0,0,0,0.1);
        }

        .clean-table th {
          background: var(--color-background);
          color: var(--color-text-muted);
          font-weight: 600;
          border: none;
          font-size: 0.85rem;
          text-transform: uppercase;
          letter-spacing: 0.5px;
          padding: 1rem 0.75rem;
        }

        .clean-table td {
          border: none;
          border-bottom: 1px solid var(--color-border);
          padding: 1rem 0.75rem;
          font-size: 0.9rem;
        }

        .summary-cell {
          max-width: 250px;
          overflow: hidden;
          text-overflow: ellipsis;
          white-space: nowrap;
        }

        .table-action-btn {
          font-size: 0.8rem;
          border-radius: 6px;
          padding: 0.25rem 0.75rem;
        }

        .notes-section {
          background: var(--color-background);
          border-radius: 12px;
          padding: 2rem;
        }

        .notes-header {
          display: flex;
          justify-content: space-between;
          align-items: center;
          margin-bottom: 2rem;
        }

        .add-note-btn {
          border-radius: 8px;
          font-size: 0.85rem;
          padding: 0.5rem 1rem;
        }

        .notes-list {
          display: flex;
          flex-direction: column;
          gap: 1rem;
        }

        .note-card {
          background: var(--color-surface);
          border-radius: 10px;
          padding: 1.5rem;
          box-shadow: 0 1px 3px rgba(0,0,0,0.1);
        }

        .note-header {
          display: flex;
          justify-content: space-between;
          align-items: flex-start;
          margin-bottom: 1rem;
        }

        .note-author {
          display: flex;
          align-items: center;
          gap: 0.5rem;
        }

        .private-badge {
          font-size: 0.7rem;
          border-radius: 4px;
        }

        .note-date {
          font-size: 0.8rem;
          color: var(--color-text-muted);
        }

        .note-content {
          color: var(--color-text-muted);
          font-size: 0.9rem;
          line-height: 1.6;
          margin: 0;
        }

        .clean-modal .modal-content {
          border: none;
          border-radius: 16px;
          box-shadow: 0 10px 40px rgba(0,0,0,0.15);
        }

        .clean-modal .modal-header {
          border-bottom: 1px solid var(--color-border);
          padding: 1.5rem 2rem 1rem;
        }

        .clean-modal .modal-body {
          padding: 2rem;
        }

        .clean-modal .modal-footer {
          border-top: 1px solid var(--color-border);
          padding: 1rem 2rem 1.5rem;
        }

        .clean-textarea {
          border: 1px solid var(--color-border);
          border-radius: 8px;
          font-size: 0.9rem;
        }

        .clean-textarea:focus {
          border-color: var(--color-text-muted);
          box-shadow: 0 0 0 2px rgba(102,102,102,0.1);
        }

        .badge.bg-gold {
          background: linear-gradient(135deg, #ffd700 0%, #ffed4e 100%) !important;
          color: #000 !important;
          font-weight: 600;
        }

        .badge.bg-silver {
          background: linear-gradient(135deg, #c0c0c0 0%, #e8e8e8 100%) !important;
          color: #000 !important;
          font-weight: 600;
        }

        @media (max-width: 768px) {
          .player-lastname {
            font-size: 2.5rem;
          }
          
          .attribute-label, .bar-label {
            min-width: 120px;
            font-size: 0.85rem;
          }
          
          .profile-header {
            padding: 2rem 1.5rem 1.5rem;
          }
          
          .header-content {
            flex-direction: column;
            gap: 1rem;
          }
          
          .clean-tabs .nav-link {
            padding: 0.75rem 1rem;
          }
        }
      `}</style>
    </div>
  );
};

export default PlayerProfilePage;
