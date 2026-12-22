import { SlidersHorizontal, X } from "lucide-react";
import "./AdvancedFiltersDrawer.css";
import IntelFilterFields from "./IntelFilterFields";
import { EMPTY_INTEL_FILTERS, INTEL_DEAL_TYPES, formatIntelDate, intelFilterCount, intelFilterError, type IntelListFilters } from "../../utils/intelListFilters";
import { ALL_STAGES } from "../../constants/stages";
import { PLAYER_INFORMATION_RECOMMENDATIONS } from "../../constants/playerInformationRecommendations";
import { REFERENCE_RATINGS } from "../../constants/referenceRatings";
import { ESC_FILTER_OPTIONS, GBE_FILTER_OPTIONS, filterLabels } from "../eligibility/labels";
import React, { useEffect, useId, useState } from "react";
import { ActiveFilterBadge, ClearFiltersButton } from "../FilterHeaderControls";
import { Card, Collapse, Button, Row, Col, Form, Dropdown, Offcanvas } from "react-bootstrap";

export interface PlayerListFilters extends IntelListFilters {
  playerName: string;
  position: string;
  club: string;
  competition: string[];
  // Average performance score (1-10, decimals allowed) and data score ranges.
  minScore: string;
  maxScore: string;
  minDataScore: string;
  maxDataScore: string;
  // CAFC Style (IMPECT, 0-100), compared with the whole number shown.
  minStyleScore: string;
  maxStyleScore: string;
  // Physical score (CH scale, 100 = Championship average at his position), compared with the whole number shown.
  minPhysicalScore: string;
  maxPhysicalScore: string;
  minAge: string;
  maxAge: string;
  minReports: string;
  maxReports: string;
  stages: string[];
  archivedReasons: string[];
  initialReasons: string[];
  recencyMonths: string;
  // Date added to the list, YYYY-MM-DD (inclusive range).
  addedFrom?: string;
  addedTo?: string;
  // Display only: hide the favourite star / summer-transfer dot without removing players.
  showSummerTransfers?: boolean;
  showFavourites?: boolean;
  // GBE / ESC pill keys from FMDB, or "none" (no FMDB link) / "not_applicable" (ESC only). Lists only.
  gbeStatuses?: string[];
  escStatuses?: string[];
}

type ScoreKey = "minScore" | "maxScore" | "minDataScore" | "maxDataScore" | "minStyleScore" | "maxStyleScore"
  | "minPhysicalScore" | "maxPhysicalScore";
type ScoreLimits = { min?: number; max?: number; step: number; placeholder: string };

const SCORE_HINT = "Players without that score are hidden while its range is set.";

interface AdvancedFiltersProps {
  compact?: boolean;
  pitchView?: boolean;
  showFilters: boolean;
  setShowFilters: (show: boolean) => void;
  filters: PlayerListFilters;
  onFilterChange: (filters: Partial<PlayerListFilters>) => void;
  onClearFilters: () => void;
  showArchived: boolean;
  onShowArchivedChange: (show: boolean) => void;
  includeArchivedReports: boolean;
  onIncludeArchivedReportsChange: (include: boolean) => void;
  includeFlagReports: boolean;
  onIncludeFlagReportsChange: (include: boolean) => void;
  competitionOptions: string[];
  archivedReasonOptions: string[];
  initialReasonOptions: string[];
  stageCounts?: Partial<Record<string, number>>;
  /** Show the GBE and ESC status filters (Lists, whose rows carry FMDB eligibility). */
  showEligibilityFilters?: boolean;
}

const STAGE_OPTIONS = ALL_STAGES;

export const AdvancedFilters: React.FC<AdvancedFiltersProps> = ({
  compact = false,
  pitchView = false,
  showFilters,
  setShowFilters,
  filters: appliedFilters,
  onFilterChange: appliedOnFilterChange,
  showArchived: appliedShowArchived,
  onShowArchivedChange: appliedOnShowArchivedChange,
  includeArchivedReports: appliedIncludeArchivedReports,
  onIncludeArchivedReportsChange: appliedOnIncludeArchivedReportsChange,
  includeFlagReports: appliedIncludeFlagReports,
  onIncludeFlagReportsChange: appliedOnIncludeFlagReportsChange,
  onClearFilters: appliedOnClearFilters,
  competitionOptions,
  archivedReasonOptions,
  initialReasonOptions,
  stageCounts = {},
  showEligibilityFilters = false,
}) => {
  // Keep edits local until all filter selections are ready to apply.
  const [filters, setDraftFilters] = useState(appliedFilters);
  const [showArchived, onShowArchivedChange] = useState(appliedShowArchived);
  const [includeArchivedReports, onIncludeArchivedReportsChange] = useState(appliedIncludeArchivedReports);
  const [includeFlagReports, onIncludeFlagReportsChange] = useState(appliedIncludeFlagReports);
  const onFilterChange = (changes: Partial<PlayerListFilters>) => {
    setDraftFilters((previous) => ({ ...previous, ...changes }));
  };
  const onClearFilters = () => {
    setDraftFilters({
      playerName: "", position: "", club: "", competition: [],
      minScore: "", maxScore: "", minDataScore: "", maxDataScore: "", minStyleScore: "", maxStyleScore: "", minPhysicalScore: "", maxPhysicalScore: "", minAge: "", maxAge: "", minReports: "",
      maxReports: "", stages: [], archivedReasons: [], initialReasons: [],
      recencyMonths: "", addedFrom: "", addedTo: "", gbeStatuses: [], escStatuses: [],
      ...EMPTY_INTEL_FILTERS,
    });
    onShowArchivedChange(false);
    onIncludeArchivedReportsChange(false);
    onIncludeFlagReportsChange(false);
    if (compact) appliedOnClearFilters();
  };
  const clearAppliedFilters = () => {
    onClearFilters();
    appliedOnClearFilters();
    appliedOnShowArchivedChange(false);
    appliedOnIncludeArchivedReportsChange(false);
    appliedOnIncludeFlagReportsChange(false);
  };
  const intelError = intelFilterError(filters);
  const applyAllFilters = () => {
    if (intelError) return;
    appliedOnFilterChange({ ...filters });
    appliedOnShowArchivedChange(showArchived);
    appliedOnIncludeArchivedReportsChange(includeArchivedReports);
    appliedOnIncludeFlagReportsChange(includeFlagReports);
  };

  useEffect(() => { setDraftFilters(appliedFilters); }, [appliedFilters]);
  useEffect(() => { onShowArchivedChange(appliedShowArchived); }, [appliedShowArchived]);
  useEffect(() => { onIncludeArchivedReportsChange(appliedIncludeArchivedReports); }, [appliedIncludeArchivedReports]);
  useEffect(() => { onIncludeFlagReportsChange(appliedIncludeFlagReports); }, [appliedIncludeFlagReports]);
  const filterId = useId();
  const activeCount = [filters.playerName, filters.position, filters.club,
    filters.competition.length, filters.minScore || filters.maxScore, filters.minDataScore || filters.maxDataScore,
    filters.minStyleScore || filters.maxStyleScore,
    filters.minPhysicalScore || filters.maxPhysicalScore,
    filters.minAge || filters.maxAge, filters.minReports || filters.maxReports,
    filters.stages.length, filters.recencyMonths, filters.addedFrom || filters.addedTo, showArchived,
    filters.showSummerTransfers === false, filters.showFavourites === false,
    includeArchivedReports, includeFlagReports, filters.initialReasons.length, filters.archivedReasons.length,
    showEligibilityFilters && filters.gbeStatuses?.length, showEligibilityFilters && filters.escStatuses?.length].filter(Boolean).length + intelFilterCount(filters);
  const hasPendingChanges = JSON.stringify(filters) !== JSON.stringify(appliedFilters)
    || showArchived !== appliedShowArchived
    || includeArchivedReports !== appliedIncludeArchivedReports
    || includeFlagReports !== appliedIncludeFlagReports;
  const appliedFilterCount = [appliedFilters.playerName, appliedFilters.position, appliedFilters.club,
    appliedFilters.competition.length, appliedFilters.minScore || appliedFilters.maxScore,
    appliedFilters.minDataScore || appliedFilters.maxDataScore,
    appliedFilters.minStyleScore || appliedFilters.maxStyleScore,
    appliedFilters.minPhysicalScore || appliedFilters.maxPhysicalScore,
    appliedFilters.minAge || appliedFilters.maxAge, appliedFilters.minReports || appliedFilters.maxReports,
    appliedFilters.stages.length, appliedFilters.recencyMonths, appliedFilters.addedFrom || appliedFilters.addedTo, appliedShowArchived,
    appliedFilters.showSummerTransfers === false, appliedFilters.showFavourites === false,
    appliedIncludeArchivedReports, appliedIncludeFlagReports, appliedFilters.initialReasons.length,
    appliedFilters.archivedReasons.length, showEligibilityFilters && appliedFilters.gbeStatuses?.length,
    showEligibilityFilters && appliedFilters.escStatuses?.length].filter(Boolean).length + intelFilterCount(appliedFilters);
  const hasAppliedFilters = appliedFilterCount > 0;
  if (compact) {
    const chips: { label: string; clear: () => void }[] = [];
    const addChip = (label: string, clear: () => void) => chips.push({ label, clear });
    if (appliedFilters.playerName) addChip(`Name: ${appliedFilters.playerName}`, () => appliedOnFilterChange({ playerName: "" }));
    if (appliedFilters.position) addChip(`Position: ${appliedFilters.position}`, () => appliedOnFilterChange({ position: "" }));
    if (appliedFilters.club) addChip(`Club: ${appliedFilters.club}`, () => appliedOnFilterChange({ club: "" }));
    appliedFilters.competition.forEach(value => addChip(value, () => appliedOnFilterChange({ competition: appliedFilters.competition.filter(item => item !== value) })));
    if (appliedFilters.minAge || appliedFilters.maxAge) addChip(`Age ${appliedFilters.minAge || "Any"}–${appliedFilters.maxAge || "Any"}`, () => appliedOnFilterChange({ minAge: "", maxAge: "" }));
    if (appliedFilters.minScore || appliedFilters.maxScore) addChip(`Performance score ${appliedFilters.minScore || "Any"}–${appliedFilters.maxScore || "Any"}`, () => appliedOnFilterChange({ minScore: "", maxScore: "" }));
    if (appliedFilters.minDataScore || appliedFilters.maxDataScore) addChip(`Data score ${appliedFilters.minDataScore || "Any"}–${appliedFilters.maxDataScore || "Any"}`, () => appliedOnFilterChange({ minDataScore: "", maxDataScore: "" }));
    if (appliedFilters.minStyleScore || appliedFilters.maxStyleScore) addChip(`CAFC Style Score ${appliedFilters.minStyleScore || "Any"}–${appliedFilters.maxStyleScore || "Any"}`, () => appliedOnFilterChange({ minStyleScore: "", maxStyleScore: "" }));
    if (appliedFilters.minPhysicalScore || appliedFilters.maxPhysicalScore) addChip(`Physical ${appliedFilters.minPhysicalScore || "Any"}–${appliedFilters.maxPhysicalScore || "Any"}`, () => appliedOnFilterChange({ minPhysicalScore: "", maxPhysicalScore: "" }));
    if (appliedFilters.minReports || appliedFilters.maxReports) addChip(`Reports ${appliedFilters.minReports || "Any"}–${appliedFilters.maxReports || "Any"}`, () => appliedOnFilterChange({ minReports: "", maxReports: "" }));
    if (appliedFilters.recencyMonths) addChip(`Last ${appliedFilters.recencyMonths} months`, () => appliedOnFilterChange({ recencyMonths: "" }));
    const formatAdded = (d?: string) => d ? new Date(d + "T00:00:00").toLocaleDateString("en-GB", { day: "numeric", month: "short", year: "numeric" }) : "Any";
    if (appliedFilters.addedFrom || appliedFilters.addedTo) addChip(`Added ${formatAdded(appliedFilters.addedFrom)}–${formatAdded(appliedFilters.addedTo)}`, () => appliedOnFilterChange({ addedFrom: "", addedTo: "" }));
    if (appliedFilters.intelOnly) addChip("Has intel", () => appliedOnFilterChange({ intelOnly: false }));
    if (appliedFilters.intelDateFrom || appliedFilters.intelDateTo) addChip(
      `Intel date: ${formatIntelDate(appliedFilters.intelDateFrom) || "Any"}–${formatIntelDate(appliedFilters.intelDateTo) || "Any"}`,
      () => appliedOnFilterChange({ intelDateFrom: "", intelDateTo: "" })
    );
    if (appliedFilters.intelDealTypes?.length) addChip(
      `Intel deal: ${INTEL_DEAL_TYPES.filter(deal => appliedFilters.intelDealTypes?.includes(deal.value)).map(deal => deal.label).join(", ")}`,
      () => appliedOnFilterChange({ intelDealTypes: [] })
    );
    if (appliedFilters.intelReferenceRatings?.length) addChip(
      `Reference rating: ${REFERENCE_RATINGS.filter(rating => appliedFilters.intelReferenceRatings?.includes(rating)).join(", ")}`,
      () => appliedOnFilterChange({ intelReferenceRatings: [] })
    );
    if (appliedFilters.intelPlayerRecommendations?.length) addChip(
      `Player Information recommendation: ${PLAYER_INFORMATION_RECOMMENDATIONS.filter(
        option => appliedFilters.intelPlayerRecommendations?.includes(option.value)
      ).map(option => option.label).join(", ")}`,
      () => appliedOnFilterChange({ intelPlayerRecommendations: [] })
    );
    const formatGbp = (amount?: string) => amount ? `£${Number(amount).toLocaleString("en-GB")}` : "Any";
    if (appliedFilters.intelSalaryMin || appliedFilters.intelSalaryMax) addChip(
      `Intel salary: ${formatGbp(appliedFilters.intelSalaryMin)}–${formatGbp(appliedFilters.intelSalaryMax)} per week`,
      () => appliedOnFilterChange({ intelSalaryMin: "", intelSalaryMax: "" })
    );
    if (appliedFilters.intelFeeMin || appliedFilters.intelFeeMax) addChip(
      `Intel fee: ${formatGbp(appliedFilters.intelFeeMin)}–${formatGbp(appliedFilters.intelFeeMax)}`,
      () => appliedOnFilterChange({ intelFeeMin: "", intelFeeMax: "" })
    );
    if (!pitchView && appliedFilters.stages.length) addChip(appliedFilters.stages.join(", "), () => appliedOnFilterChange({ stages: [] }));
    if (appliedFilters.initialReasons.length) addChip(`Initial reasons: ${appliedFilters.initialReasons.join(", ")}`, () => appliedOnFilterChange({ initialReasons: [] }));
    if (!pitchView && appliedFilters.archivedReasons.length) addChip(`Archived reasons: ${appliedFilters.archivedReasons.join(", ")}`, () => appliedOnFilterChange({ archivedReasons: [] }));
    if (showEligibilityFilters && appliedFilters.gbeStatuses?.length) addChip(`GBE: ${filterLabels(GBE_FILTER_OPTIONS, appliedFilters.gbeStatuses).join(", ")}`, () => appliedOnFilterChange({ gbeStatuses: [] }));
    if (showEligibilityFilters && appliedFilters.escStatuses?.length) addChip(`ESC: ${filterLabels(ESC_FILTER_OPTIONS, appliedFilters.escStatuses).join(", ")}`, () => appliedOnFilterChange({ escStatuses: [] }));
    if (!pitchView && appliedShowArchived) addChip("Archived players", () => appliedOnShowArchivedChange(false));
    if (appliedFilters.showFavourites === false) addChip("Favourites hidden", () => appliedOnFilterChange({ showFavourites: true }));
    if (appliedFilters.showSummerTransfers === false) addChip("Summer transfers hidden", () => appliedOnFilterChange({ showSummerTransfers: true }));
    if (appliedIncludeArchivedReports) addChip("Archived reports", () => appliedOnIncludeArchivedReportsChange(false));
    if (appliedIncludeFlagReports) addChip("Flag reports", () => appliedOnIncludeFlagReportsChange(false));

    const scoreField = (label: string, minKey: ScoreKey, maxKey: ScoreKey, limits: ScoreLimits) => <fieldset className="filter-drawer__range"><legend>{label}</legend><div>{([minKey, maxKey] as const).map((key, index) => <label key={key}>{index ? "Maximum" : "Minimum"}<Form.Control type="number" {...limits} aria-label={`${index ? "Maximum" : "Minimum"} ${label.toLowerCase()}`} value={filters[key]} onChange={event => onFilterChange({ [key]: event.target.value })} /></label>)}</div></fieldset>;
    const textField = (label: string, key: "playerName" | "position" | "club") => <label className="filter-drawer__field">{label}<Form.Control type={key === "playerName" ? "search" : "text"} aria-label={label} value={filters[key]} placeholder={key === "playerName" ? "Search players by name…" : `Any ${label.toLowerCase()}`} onChange={event => onFilterChange({ [key]: event.target.value })} /></label>;
    const rangeField = (label: string, minKey: "minAge" | "minReports", maxKey: "maxAge" | "maxReports") => <fieldset className="filter-drawer__range"><legend>{label}</legend><div>{([minKey, maxKey] as const).map((key, index) => <label key={key}>{index ? "Maximum" : "Minimum"}<Form.Control type="number" min={minKey === "minAge" ? 16 : 0} max={minKey === "minAge" ? 50 : undefined} aria-label={`${index ? "Maximum" : "Minimum"} ${label === "Age" ? "age" : "report count"}`} placeholder="Any" value={filters[key]} onChange={event => onFilterChange({ [key]: event.target.value })} /></label>)}</div></fieldset>;
    const multiSelect = (label: string, key: "competition" | "stages" | "initialReasons" | "archivedReasons", options: readonly string[]) => <div className="filter-drawer__field"><span id={`${filterId}-${key}`}>{label}</span><Dropdown autoClose="outside"><Dropdown.Toggle variant="outline-secondary" aria-labelledby={`${filterId}-${key}`} className="w-100 text-start">{filters[key].length ? `${filters[key].length} selected` : "Any"}</Dropdown.Toggle><Dropdown.Menu className="filter-drawer__menu">{options.length ? options.map((value, index) => <Form.Check key={value} id={`${filterId}-${key}-${index}`} label={key === "stages" ? `${value} (${stageCounts[value] ?? 0})` : value} checked={filters[key].includes(value)} onChange={event => onFilterChange({ [key]: event.target.checked ? [...filters[key], value] : filters[key].filter(item => item !== value) })} />) : <p className="mb-0">No options available</p>}</Dropdown.Menu></Dropdown></div>;
    const statusSelect = (label: string, key: "gbeStatuses" | "escStatuses", options: { value: string; label: string }[]) => {
      const chosen = filters[key] ?? [];
      return <div className="filter-drawer__field"><span id={`${filterId}-${key}`}>{label}</span><Dropdown autoClose="outside"><Dropdown.Toggle variant="outline-secondary" aria-labelledby={`${filterId}-${key}`} className="w-100 text-start">{chosen.length ? `${chosen.length} selected` : "Any"}</Dropdown.Toggle><Dropdown.Menu className="filter-drawer__menu">{options.map((option, index) => <Form.Check key={option.value} id={`${filterId}-${key}-${index}`} label={option.label} checked={chosen.includes(option.value)} onChange={event => onFilterChange({ [key]: event.target.checked ? [...chosen, option.value] : chosen.filter(item => item !== option.value) })} />)}</Dropdown.Menu></Dropdown></div>;
    };
    return <>
      <div className="filter-launcher">
        <Button variant="outline-secondary" onClick={() => setShowFilters(true)} aria-expanded={showFilters} aria-controls={filterId}><SlidersHorizontal size={16} aria-hidden="true" />Filters{chips.length ? ` (${chips.length})` : ""}</Button>
        {hasPendingChanges && <span className="filter-launcher__pending">Unapplied changes</span>}
        {chips.length > 0 && <div className="filter-launcher__chips" aria-label="Applied filters">{chips.map(chip => <button type="button" key={chip.label} title={chip.label} aria-label={`Remove filter ${chip.label}`} onClick={chip.clear}>{chip.label}<X size={13} aria-hidden="true" /></button>)}<button type="button" className="filter-launcher__reset" onClick={onClearFilters}>Reset all</button></div>}
      </div>
      <Offcanvas show={showFilters} onHide={() => setShowFilters(false)} placement="end" className="filter-drawer" aria-labelledby={`${filterId}-title`}>
        <Offcanvas.Header closeButton><div><Offcanvas.Title id={`${filterId}-title`}>Filters</Offcanvas.Title><p>Refine the selected lists</p></div></Offcanvas.Header>
        <Form id={filterId} className="filter-drawer__form" onSubmit={event => { event.preventDefault(); if (!intelError) { applyAllFilters(); setShowFilters(false); } }}>
          <Offcanvas.Body>
            <section aria-labelledby={`${filterId}-player`}><h3 id={`${filterId}-player`}>Player</h3>
              {textField("Player name", "playerName")}
              <div className="filter-drawer__pair">{textField("Position", "position")}{textField("Club", "club")}</div>
              {multiSelect("Competition", "competition", competitionOptions)}
              {rangeField("Age", "minAge", "maxAge")}
            </section>
            <section aria-labelledby={`${filterId}-scores`}><h3 id={`${filterId}-scores`}>Scores</h3>
              {scoreField("Performance score", "minScore", "maxScore", { min: 1, max: 10, step: 0.1, placeholder: "Any" })}
              {scoreField("Data score", "minDataScore", "maxDataScore", { step: 1, placeholder: "Any" })}
              {scoreField("CAFC Style Score", "minStyleScore", "maxStyleScore", { min: 0, max: 100, step: 1, placeholder: "Any" })}
              {scoreField("Physical", "minPhysicalScore", "maxPhysicalScore", { step: 1, placeholder: "Any" })}
              <p className="filter-drawer__hint">{SCORE_HINT}</p>
            </section>
            <section aria-labelledby={`${filterId}-reports`}><h3 id={`${filterId}-reports`}>Reports</h3>
              {rangeField("Report count", "minReports", "maxReports")}
              <label className="filter-drawer__field">Last reported<Form.Select aria-label="Last reported" value={filters.recencyMonths} onChange={event => onFilterChange({ recencyMonths: event.target.value })}><option value="">Any time</option>{[1,3,6,12].map(months => <option key={months} value={months}>Last {months} {months === 1 ? "month" : "months"}</option>)}</Form.Select></label>
            </section>
            {showEligibilityFilters && <section aria-labelledby={`${filterId}-eligibility`}><h3 id={`${filterId}-eligibility`}>Eligibility</h3>
              {statusSelect("GBE status", "gbeStatuses", GBE_FILTER_OPTIONS)}
              {statusSelect("ESC status", "escStatuses", ESC_FILTER_OPTIONS)}
              <p className="filter-drawer__hint">From FMDB. No data: the player has no FMDB record linked.</p>
            </section>}
            <IntelFilterFields filters={filters} onChange={onFilterChange} />
            <section aria-labelledby={`${filterId}-recruitment`}><h3 id={`${filterId}-recruitment`}>Recruitment</h3>
              <fieldset className="filter-drawer__range"><legend>Date added to list</legend><div>{(["addedFrom", "addedTo"] as const).map((key, index) => <label key={key}>{index ? "To" : "From"}<Form.Control type="date" aria-label={`Date added ${index ? "to" : "from"}`} value={filters[key] ?? ""} min={index ? filters.addedFrom || undefined : undefined} max={index ? undefined : filters.addedTo || undefined} onChange={event => onFilterChange({ [key]: event.target.value })} /></label>)}</div></fieldset>
              {multiSelect("Initial reasons", "initialReasons", initialReasonOptions)}
              {!pitchView && <>{multiSelect("Stages", "stages", STAGE_OPTIONS)}{multiSelect("Archived reasons", "archivedReasons", archivedReasonOptions)}<Form.Check id={`${filterId}-archived`} label="Include archived players" checked={showArchived} onChange={event => onShowArchivedChange(event.target.checked)} /></>}
              <Form.Check id={`${filterId}-archived-reports`} label="Include archived reports in counts" checked={includeArchivedReports} onChange={event => onIncludeArchivedReportsChange(event.target.checked)} />
              <Form.Check id={`${filterId}-flag-reports`} label="Include flag reports in counts" checked={includeFlagReports} onChange={event => onIncludeFlagReportsChange(event.target.checked)} />
              {pitchView && <p className="filter-drawer__hint">Choose stages above the pitch. Archived players are excluded.</p>}
            </section>
            <section aria-labelledby={`${filterId}-display`}><h3 id={`${filterId}-display`}>Display</h3>
              <p className="filter-drawer__hint">Hides the marker only; players stay in the list.</p>
              <Form.Check type="switch" id={`${filterId}-show-favourites`} label="Show favourites" checked={filters.showFavourites !== false} onChange={event => onFilterChange({ showFavourites: event.target.checked })} />
              <Form.Check type="switch" id={`${filterId}-show-summer-transfers`} label="Show summer transfers" checked={filters.showSummerTransfers !== false} onChange={event => onFilterChange({ showSummerTransfers: event.target.checked })} />
            </section>
          </Offcanvas.Body>
          <footer className="filter-drawer__footer">{intelError && <p className="text-danger" role="alert">{intelError}</p>}<p role="status" aria-live="polite">{hasPendingChanges ? "Changes ready to apply" : "Adjust filters, then apply"}</p><div><Button type="submit" variant="primary" disabled={!!intelError}>Apply filters</Button><Button type="button" variant="outline-secondary" disabled={!activeCount && !hasAppliedFilters && !hasPendingChanges} onClick={onClearFilters}>Reset filters</Button></div></footer>
        </Form>
      </Offcanvas>
    </>;
  }
  return (
    <Card as="form" className={`mb-3${compact ? " list-filters--compact" : ""}`} onSubmit={(event: React.FormEvent) => { event.preventDefault(); if (hasPendingChanges) applyAllFilters(); }}>
      <Card.Header style={compact ? undefined : { backgroundColor: "#000000", color: "white" }}>
        <div className="d-flex justify-content-between align-items-center gap-3 flex-wrap">
          {compact ? (
            <Form.Control
              className="list-filters__search"
              type="search"
              aria-label="Search players by name"
              placeholder="Search players by name…"
              value={filters.playerName}
              onChange={(e) => onFilterChange({ playerName: e.target.value })}
            />
          ) : <h6 className="mb-0 text-white">🔍 Advanced Filters<ActiveFilterBadge count={appliedFilterCount} /></h6>}
          <div className="d-flex align-items-center gap-3 ms-auto text-nowrap">
          {!compact && <ClearFiltersButton count={appliedFilterCount} onClear={clearAppliedFilters} />}
          <Button
            type="button"
            variant="outline-secondary"
            size="sm"
            onClick={() => setShowFilters(!showFilters)}
            aria-expanded={showFilters}
            aria-controls={filterId}
            style={compact ? undefined : { color: "white", borderColor: "white" }}
          >
            {compact ? (showFilters ? "Close filters" : `Filters${activeCount ? ` (${activeCount})` : ""}`) : (showFilters ? "▲ Hide Filters" : "▼ Show Filters")}
          </Button>
          </div>
        </div>
      </Card.Header>
      <Collapse in={showFilters}>
        <Card.Body id={filterId} className="filter-section-improved">
          {/* Row 1: Player Name, Position, Club, Competition */}
          <Row className="mb-3">
            {!compact && <Col md={2}>
              <Form.Group>
                <Form.Label className="small fw-bold">Player Name</Form.Label>
                <Form.Control
                  size="sm"
                  type="text"
                  aria-label="Player name"
                  placeholder="Enter player name"
                  value={filters.playerName}
                  onChange={(e) => onFilterChange({ playerName: e.target.value })}
                />
              </Form.Group>
            </Col>}
            <Col md={2}>
              <Form.Group>
                <Form.Label className="small fw-bold">Position</Form.Label>
                <Form.Control
                  size="sm"
                  type="text"
                  aria-label="Position"
                  placeholder="e.g. GK, CM, ST"
                  value={filters.position}
                  onChange={(e) => onFilterChange({ position: e.target.value })}
                />
              </Form.Group>
            </Col>
            <Col md={3}>
              <Form.Group>
                <Form.Label className="small fw-bold">Club</Form.Label>
                <Form.Control
                  size="sm"
                  type="text"
                  aria-label="Club"
                  placeholder="Enter club name"
                  value={filters.club}
                  onChange={(e) => onFilterChange({ club: e.target.value })}
                />
              </Form.Group>
            </Col>
            <Col md={5}>
              <Form.Group>
                <Form.Label className="small fw-bold">Competition</Form.Label>
                <Dropdown autoClose="outside">
                  <Dropdown.Toggle
                    variant="outline-secondary"
                    size="sm"
                    className="w-100 text-start"
                  >
                    {filters.competition.length > 0
                      ? `${filters.competition.length} competition${filters.competition.length > 1 ? "s" : ""} selected`
                      : "All competitions"}
                  </Dropdown.Toggle>
                  <Dropdown.Menu popperConfig={{ strategy: "fixed" }}
                    className="p-2"
                    style={{ minWidth: "320px", maxHeight: "280px", overflowY: "auto" }}
                  >
                    {competitionOptions.map((competition) => (
                      <div key={competition} className="px-2 py-1">
                        <Form.Check
                          type="checkbox"
                          id={`competition-${competition}`}
                          label={competition}
                          checked={filters.competition.includes(competition)}
                          onChange={(e) => {
                            if (e.target.checked) {
                              onFilterChange({
                                competition: [...filters.competition, competition],
                              });
                            } else {
                              onFilterChange({
                                competition: filters.competition.filter((item) => item !== competition),
                              });
                            }
                          }}
                        />
                      </div>
                    ))}
                  </Dropdown.Menu>
                </Dropdown>
              </Form.Group>
            </Col>
          </Row>

          {/* Row 2: Performance, Data and CAFC Style scores; then Age Range, Last Reported */}
          <Row className="mb-3">
            <Col md={4}>
              <Form.Group>
                <Form.Label className="small fw-bold">Performance Score</Form.Label>
                <div className="range-inputs">
                  <Form.Control size="sm" type="number" min={1} max={10} step={0.1} aria-label="Minimum performance score" placeholder="Min" value={filters.minScore} onChange={e => onFilterChange({ minScore: e.target.value })} />
                  <span className="range-separator">to</span>
                  <Form.Control size="sm" type="number" min={1} max={10} step={0.1} aria-label="Maximum performance score" placeholder="Max" value={filters.maxScore} onChange={e => onFilterChange({ maxScore: e.target.value })} />
                </div>
              </Form.Group>
            </Col>
            <Col md={4}>
              <Form.Group>
                <Form.Label className="small fw-bold">Data Score</Form.Label>
                <div className="range-inputs">
                  <Form.Control size="sm" type="number" step={1} aria-label="Minimum data score" placeholder="Min" value={filters.minDataScore} onChange={e => onFilterChange({ minDataScore: e.target.value })} />
                  <span className="range-separator">to</span>
                  <Form.Control size="sm" type="number" step={1} aria-label="Maximum data score" placeholder="Max" value={filters.maxDataScore} onChange={e => onFilterChange({ maxDataScore: e.target.value })} />
                </div>
              </Form.Group>
            </Col>
            <Col md={4}>
              <Form.Group>
                <Form.Label className="small fw-bold" title="Style fit to the Charlton brief, 0–100">CAFC Style Score</Form.Label>
                <div className="range-inputs">
                  <Form.Control size="sm" type="number" min={0} max={100} step={1} aria-label="Minimum cafc style score" placeholder="Min" value={filters.minStyleScore} onChange={e => onFilterChange({ minStyleScore: e.target.value })} />
                  <span className="range-separator">to</span>
                  <Form.Control size="sm" type="number" min={0} max={100} step={1} aria-label="Maximum cafc style score" placeholder="Max" value={filters.maxStyleScore} onChange={e => onFilterChange({ maxStyleScore: e.target.value })} />
                </div>
              </Form.Group>
            </Col>
            <Col md={4}>
              <Form.Group>
                <Form.Label className="small fw-bold" title="Physical score: 100 is the average Championship player at his position">Physical</Form.Label>
                <div className="range-inputs">
                  <Form.Control size="sm" type="number" step={1} aria-label="Minimum physical" placeholder="Min" value={filters.minPhysicalScore} onChange={e => onFilterChange({ minPhysicalScore: e.target.value })} />
                  <span className="range-separator">to</span>
                  <Form.Control size="sm" type="number" step={1} aria-label="Maximum physical" placeholder="Max" value={filters.maxPhysicalScore} onChange={e => onFilterChange({ maxPhysicalScore: e.target.value })} />
                </div>
              </Form.Group>
            </Col>
            <Col md={4}>
              <Form.Group>
                <Form.Label className="small fw-bold">Age Range</Form.Label>
                <div className="range-inputs">
                  <Form.Control
                    size="sm"
                    type="number"
                    aria-label="Minimum age" placeholder="Min"
                    value={filters.minAge}
                    onChange={(e) => onFilterChange({ minAge: e.target.value })}
                    min="16"
                    max="50"
                    style={{ width: "80px" }}
                  />
                  <span className="range-separator">to</span>
                  <Form.Control
                    size="sm"
                    type="number"
                    aria-label="Maximum age" placeholder="Max"
                    value={filters.maxAge}
                    onChange={(e) => onFilterChange({ maxAge: e.target.value })}
                    min="16"
                    max="50"
                    style={{ width: "80px" }}
                  />
                </div>
              </Form.Group>
            </Col>
            <Col md={4}>
              <Form.Group>
                <Form.Label className="small fw-bold">Last Reported</Form.Label>
                <Form.Select
                  aria-label="Last reported"
                  size="sm"
                  value={filters.recencyMonths}
                  onChange={(e) => onFilterChange({ recencyMonths: e.target.value })}
                >
                  <option value="">All Time</option>
                  <option value="1">Last 1 Month</option>
                  <option value="3">Last 3 Months</option>
                  <option value="6">Last 6 Months</option>
                  <option value="12">Last 12 Months</option>
                </Form.Select>
              </Form.Group>
            </Col>
          </Row>

          {/* Row 3: Stage Filter, Report Count, Show Archived */}
          <Row className="mb-3">
            {!pitchView && <Col md={4}>
              <Form.Group>
                <Form.Label className="small fw-bold">Stage Filter</Form.Label>
                <Dropdown autoClose="outside">
                  <Dropdown.Toggle
                    variant="outline-secondary"
                    size="sm"
                    className="w-100 text-start"
                  >
                    {filters.stages.length > 0
                      ? `${filters.stages.length} stage${filters.stages.length > 1 ? "s" : ""} selected`
                      : "All stages"}
                  </Dropdown.Toggle>
                  <Dropdown.Menu popperConfig={{ strategy: "fixed" }}
                    className="p-2"
                    style={{ minWidth: "200px" }}
                  >
                    {STAGE_OPTIONS.map((stage) => (
                      <div key={stage} className="px-2 py-1">
                        <Form.Check
                          type="checkbox"
                          id={`stage-${stage}`}
                          label={`${stage} (${stageCounts[stage] ?? 0})`}
                          checked={filters.stages.includes(stage)}
                          onChange={(e) => {
                            if (e.target.checked) {
                              onFilterChange({
                                stages: [...filters.stages, stage],
                              });
                            } else {
                              onFilterChange({
                                stages: filters.stages.filter((s) => s !== stage),
                              });
                            }
                          }}
                        />
                      </div>
                    ))}
                  </Dropdown.Menu>
                </Dropdown>
              </Form.Group>
            </Col>}
            <Col md={4}>
              <Form.Group>
                <Form.Label className="small fw-bold">Report Count</Form.Label>
                <div className="range-inputs">
                  <Form.Control
                    size="sm"
                    type="number"
                    aria-label="Minimum report count" placeholder="Min"
                    value={filters.minReports}
                    onChange={(e) => onFilterChange({ minReports: e.target.value })}
                    min="0"
                    style={{ width: "80px" }}
                  />
                  <span className="range-separator">to</span>
                  <Form.Control
                    size="sm"
                    type="number"
                    aria-label="Maximum report count" placeholder="Max"
                    value={filters.maxReports}
                    onChange={(e) => onFilterChange({ maxReports: e.target.value })}
                    min="0"
                    style={{ width: "80px" }}
                  />
                </div>
              </Form.Group>
            </Col>
            <Col md={4}>
              <Form.Group>
                <Form.Label className="small fw-bold">Include Options</Form.Label>
                <Dropdown autoClose="outside">
                  <Dropdown.Toggle
                    aria-label="Include options"
                    variant="outline-secondary"
                    size="sm"
                    className="w-100 text-start"
                  >
                    {[showArchived && "Archived players", includeArchivedReports && "Archived reports", includeFlagReports && "Flag reports"].filter(Boolean).join(", ") || "None selected"}
                  </Dropdown.Toggle>
                  <Dropdown.Menu popperConfig={{ strategy: "fixed" }}
                    className="p-2"
                    style={{ minWidth: "250px" }}
                  >
                    <div className="px-2 py-1">
                      <Form.Check
                        type="checkbox"
                        id="show-archived-checkbox"
                        label="Include archived players"
                        checked={showArchived}
                        disabled={pitchView}
                        onChange={(e) => onShowArchivedChange(e.target.checked)}
                      />
                    </div>
                    <div className="px-2 py-1">
                      <Form.Check
                        type="checkbox"
                        id="include-archived-reports-checkbox"
                        label="Include archived reports in counts"
                        checked={includeArchivedReports}
                        onChange={(e) => onIncludeArchivedReportsChange(e.target.checked)}
                      />
                    </div>
                    <div className="px-2 py-1">
                      <Form.Check
                        type="checkbox"
                        id="include-flag-reports-checkbox"
                        label="Include flag reports in counts"
                        checked={includeFlagReports}
                        onChange={(e) => onIncludeFlagReportsChange(e.target.checked)}
                      />
                    </div>
                    <Dropdown.Divider />
                    <div className="px-2 py-1">
                      <Form.Check type="switch" id={`${filterId}-show-favourites`} label="Show favourites" checked={filters.showFavourites !== false} onChange={event => onFilterChange({ showFavourites: event.target.checked })} />
                    </div>
                    <div className="px-2 py-1">
                      <Form.Check type="switch" id={`${filterId}-show-summer-transfers`} label="Show summer transfers" checked={filters.showSummerTransfers !== false} onChange={event => onFilterChange({ showSummerTransfers: event.target.checked })} />
                    </div>
                  </Dropdown.Menu>
                </Dropdown>
              </Form.Group>
            </Col>
          </Row>

{pitchView && <p className="small text-muted mb-0">Use the stage controls above the pitch. Archived players are excluded.</p>}
          {/* Row 4: Initial Reason, Archived Reason */}
          <Row className="mb-3">
            <Col md={4}>
              <Form.Group>
                <Form.Label className="small fw-bold">Initial Reason</Form.Label>
                <Dropdown autoClose="outside">
                  <Dropdown.Toggle
                    variant="outline-secondary"
                    size="sm"
                    className="w-100 text-start"
                  >
                    {filters.initialReasons.length > 0
                      ? `${filters.initialReasons.length} reason${filters.initialReasons.length > 1 ? "s" : ""} selected`
                      : "All reasons"}
                  </Dropdown.Toggle>
                  <Dropdown.Menu popperConfig={{ strategy: "fixed" }}
                    className="p-2"
                    style={{ minWidth: "280px", maxHeight: "280px", overflowY: "auto" }}
                  >
                    {initialReasonOptions.map((reason) => (
                      <div key={reason} className="px-2 py-1">
                        <Form.Check
                          type="checkbox"
                          id={`initial-reason-${reason}`}
                          label={reason}
                          checked={filters.initialReasons.includes(reason)}
                          onChange={(e) => {
                            if (e.target.checked) {
                              onFilterChange({
                                initialReasons: [...filters.initialReasons, reason],
                              });
                            } else {
                              onFilterChange({
                                initialReasons: filters.initialReasons.filter((r) => r !== reason),
                              });
                            }
                          }}
                        />
                      </div>
                    ))}
                  </Dropdown.Menu>
                </Dropdown>
              </Form.Group>
            </Col>
            <Col md={4}>
              <Form.Group>
                <Form.Label className="small fw-bold">Archived Reason</Form.Label>
                <Dropdown autoClose="outside">
                  <Dropdown.Toggle
                    variant="outline-secondary"
                    size="sm"
                    className="w-100 text-start"
                  >
                    {filters.archivedReasons.length > 0
                      ? `${filters.archivedReasons.length} reason${filters.archivedReasons.length > 1 ? "s" : ""} selected`
                      : "All reasons"}
                  </Dropdown.Toggle>
                  <Dropdown.Menu popperConfig={{ strategy: "fixed" }}
                    className="p-2"
                    style={{ minWidth: "280px", maxHeight: "280px", overflowY: "auto" }}
                  >
                    {archivedReasonOptions.map((reason) => (
                      <div key={reason} className="px-2 py-1">
                        <Form.Check
                          type="checkbox"
                          id={`archived-reason-${reason}`}
                          label={reason}
                          checked={filters.archivedReasons.includes(reason)}
                          onChange={(e) => {
                            if (e.target.checked) {
                              onFilterChange({
                                archivedReasons: [...filters.archivedReasons, reason],
                              });
                            } else {
                              onFilterChange({
                                archivedReasons: filters.archivedReasons.filter((r) => r !== reason),
                              });
                            }
                          }}
                        />
                      </div>
                    ))}
                  </Dropdown.Menu>
                </Dropdown>
              </Form.Group>
            </Col>
          </Row>

          <IntelFilterFields filters={filters} onChange={onFilterChange} />
          {intelError && <p className="text-danger small" role="alert">{intelError}</p>}

          {/* Apply or reset pending filter selections */}
          {!compact && <Row className="mb-3">
            <Col md={4} className="d-flex align-items-end">
              <Button variant="primary" size="sm" className="w-100" onClick={applyAllFilters} disabled={!!intelError}>
                Apply All
              </Button>
            </Col>
            <Col md={4}>
              <Form.Group>
                <Form.Label
                  className="small fw-bold"
                  style={{ visibility: "hidden" }}
                >
                  Placeholder
                </Form.Label>
                <Button
                  variant="outline-secondary"
                  size="sm"
                  onClick={onClearFilters}
                  className="w-100"
                >
                  {compact ? "Clear all filters" : "🔄 Clear All Filters"}
                </Button>
              </Form.Group>
            </Col>
          </Row>}
        </Card.Body>
      </Collapse>
      {compact && <div className="list-filters__actions">
        <p role="status" aria-live="polite">{hasPendingChanges ? "Changes not applied" : hasAppliedFilters ? "Filters applied" : "No filters applied"}</p>
        <div>
          <Button type="submit" size="sm" variant="primary" disabled={!hasPendingChanges}>Apply filters</Button>
          <Button type="button" size="sm" variant="outline-secondary" disabled={!activeCount && !hasAppliedFilters && !hasPendingChanges} onClick={onClearFilters}>Reset filters</Button>
        </div>
        <small>Press Enter or Apply filters to update results.</small>
      </div>}
    </Card>
  );
};
