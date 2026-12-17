import React, { useEffect, useId, useState } from 'react';
import {
  AgentPlayerSearchResult,
  AgentProfile,
  DuplicatePlayerCandidate,
  RecommendationFormValues,
  WageBasis,
} from '../../types/recommendations';
import { agentRecommendationsService } from '../../services/agentRecommendationsService';
import {
  AGREEMENT_TYPE_OPTIONS,
  CONTRACT_OPTION_OPTIONS,
  POTENTIAL_DEAL_OPTIONS,
} from '../../utils/agentRecommendationForm';

interface RecommendationFormProps {
  values: RecommendationFormValues;
  profile: AgentProfile | null;
  onChange: (field: keyof RecommendationFormValues, value: string | string[] | boolean | null) => void;
  onSubmit: (event: React.FormEvent) => void;
  loading: boolean;
  error?: string | null;
  mode?: 'create' | 'edit' | 'resubmit';
  initialManualPlayerEntry?: boolean;
  initialSelectedPlayerLabel?: string;
  // Populated by the parent page when a manual-entry submit/update is
  // rejected with the backend's possible_duplicate_player 409. Rendering and
  // wiring of the two resolution actions lives here so the interstitial sits
  // directly alongside the manual-entry fields it concerns.
  duplicateCandidates?: DuplicatePlayerCandidate[] | null;
  onLinkDuplicateCandidate?: (candidate: DuplicatePlayerCandidate) => void;
  onConfirmNewPlayer?: () => void;
}

const formatCandidateDob = (iso?: string | null) => {
  if (!iso) return null;
  const parsed = new Date(iso);
  if (Number.isNaN(parsed.getTime())) return iso;
  return parsed.toLocaleDateString('en-GB');
};

const DuplicateCandidateInterstitial: React.FC<{
  candidates: DuplicatePlayerCandidate[];
  loading: boolean;
  onLink: (candidate: DuplicatePlayerCandidate) => void;
  onConfirmNewPlayer: () => void;
}> = ({ candidates, loading, onLink, onConfirmNewPlayer }) => {
  const containerRef = React.useRef<HTMLDivElement | null>(null);

  useEffect(() => {
    // The interstitial renders mid-form, well below the fold on most
    // viewports. Without this, a 409 response just re-enables the submit
    // button with no visible change — exactly the dead-end this feature is
    // meant to avoid. Scroll it into view whenever a fresh candidate list
    // arrives.
    containerRef.current?.scrollIntoView({ behavior: 'smooth', block: 'center' });
  }, [candidates]);

  return (
  <div ref={containerRef} className="agent-portal-card agent-duplicate-interstitial" style={{ marginBottom: '1.5rem' }}>
    <div className="agent-portal-card-body">
      <div className="agent-portal-section-title">Possible existing player match</div>
      <div className="agent-portal-section-copy" style={{ marginTop: '0.35rem' }}>
        The player details you entered look similar to {candidates.length > 1 ? 'players' : 'a player'} already
        in the system. Link to an existing player below, or confirm this is a genuinely new player.
      </div>
      <div className="agent-portal-review-stack" style={{ marginTop: '1rem' }}>
        {candidates.map((candidate) => {
          const metaParts = [candidate.squad_name, candidate.position, formatCandidateDob(candidate.date_of_birth)]
            .filter(Boolean);
          return (
            <div
              key={candidate.universal_id}
              className="agent-portal-info-card agent-portal-inline-actions"
              style={{ justifyContent: 'space-between' }}
            >
              <div>
                <div className="agent-player-selected-name" style={{ fontWeight: 700 }}>{candidate.player_name}</div>
                {metaParts.length > 0 ? (
                  <div className="agent-portal-meta" style={{ marginTop: '0.2rem' }}>{metaParts.join(' · ')}</div>
                ) : null}
              </div>
              <button
                type="button"
                className="agent-portal-button-secondary"
                disabled={loading}
                onClick={() => onLink(candidate)}
              >
                Link to this player instead
              </button>
            </div>
          );
        })}
      </div>
      <div className="agent-portal-inline-actions" style={{ justifyContent: 'flex-end', marginTop: '1.25rem' }}>
        <button
          type="button"
          className="agent-auth-button"
          disabled={loading}
          onClick={onConfirmNewPlayer}
        >
          No, this is a new player
        </button>
      </div>
    </div>
  </div>
  );
};

const WAGE_BASIS_OPTIONS: WageBasis[] = ['Gross', 'Net'];

const RECOMMENDED_POSITION_OPTIONS = [
  'GK',
  'RB',
  'RWB',
  'RCB(3)',
  'RCB(2)',
  'CCB(3)',
  'LCB(2)',
  'LCB(3)',
  'LWB',
  'LB',
  'DM',
  'CM',
  'RAM',
  'AM',
  'LAM',
  'RW',
  'LW',
  'Target Man CF',
  'In Behind CF',
] as const;

interface MultiSelectDropdownProps<T extends string> {
  label: string;
  values: T[];
  options: readonly T[];
  placeholder: string;
  helpText?: string;
  onChange: (values: T[]) => void;
}

const validateWageInput = (value: string) => {
  // Allow only digits and hyphens for banding (e.g., 12000-20000)
  return value.replace(/[^\d-]/g, '');
};

type FieldIds = { controlId: string; labelId: string; helpId?: string };

function RecommendationField({label, helpText, children, className = ''}: {
  label: string;
  helpText?: string;
  children: (ids: FieldIds) => React.ReactNode;
  className?: string;
}) {
  const id = useId();
  const helpId = helpText ? `${id}-help` : undefined;
  const labelId = `${id}-label`;
  return (
    <div className={`agent-rec-field ${className}`.trim()}>
      <div className="agent-rec-field-heading">
        <label className="agent-portal-label" id={labelId} htmlFor={id}>{label}</label>
        {helpText && <p className="agent-portal-meta agent-rec-field-help" id={helpId}>{helpText}</p>}
      </div>
      <div className="agent-rec-field-control">{children({ controlId: id, labelId, helpId })}</div>
    </div>
  );
}

const WageInputGroup: React.FC<{
  label: string;
  required?: boolean;
  value: string;
  onValueChange: (value: string) => void;
}> = ({ label, required = false, value, onValueChange }) => (
  <RecommendationField
    label={label + (required ? ' *' : '')}
    helpText="Enter a single value or range, for example 12000 or 12000-20000."
  >
    {({ controlId, helpId }) => (
      <input
        id={controlId}
        aria-describedby={helpId}
        className="agent-portal-input"
        inputMode="numeric"
        value={value}
        onChange={(event) => onValueChange(validateWageInput(event.target.value))}
        required={required}
      />
    )}
  </RecommendationField>
);

const WageBasisToggle: React.FC<{
  value: WageBasis;
  onChange: (value: WageBasis) => void;
}> = ({ value, onChange }) => (
  <RecommendationField
    label="Wage Basis"
    className="full-span"
    helpText="Applies to both current and expected wages. Use Gross unless the figures are quoted as Net. All financial amounts are recorded in GBP."
  >
    {({ controlId, labelId, helpId }) => (
      <div id={controlId} className="agent-wage-basis-toggle" role="radiogroup" aria-labelledby={labelId} aria-describedby={helpId}>
        {WAGE_BASIS_OPTIONS.map((option) => (
          <button
            key={option}
            type="button"
            className={`agent-wage-basis-option${value === option ? ' active' : ''}`}
            onClick={() => onChange(option)}
            role="radio"
            aria-checked={value === option}
          >
            {option}
          </button>
        ))}
      </div>
    )}
  </RecommendationField>
);

function MultiSelectDropdown<T extends string>({
  label,
  values,
  options,
  placeholder,
  helpText,
  onChange,
}: MultiSelectDropdownProps<T>) {
  const [open, setOpen] = useState(false);
  return (
    <RecommendationField label={label} helpText={helpText}>
      {({ controlId, labelId, helpId }) => (
        <div className="agent-select-root">
          <button
            type="button"
            className={`agent-select-trigger${open ? ' open' : ''}`}
            id={controlId}
            aria-labelledby={`${labelId} ${controlId}-value`}
            aria-describedby={helpId}
            aria-expanded={open}
            onClick={() => setOpen((current) => !current)}
            onBlur={() => window.setTimeout(() => setOpen(false), 120)}
          >
            <span id={`${controlId}-value`}>{values.length > 0 ? values.join(', ') : placeholder}</span>
            <span className="agent-select-chevron" aria-hidden="true">▾</span>
          </button>
          {open ? (
            <div className="agent-select-menu">
              {options.map((option) => {
                const isActive = values.includes(option);
                return (
                  <button
                    type="button"
                    key={option}
                    className={`agent-select-option${isActive ? ' active' : ''}`}
                    onMouseDown={(event) => event.preventDefault()}
                    onClick={() => {
                      if (isActive) {
                        onChange(values.filter((value) => value !== option));
                      } else {
                        onChange([...values, option]);
                      }
                    }}
                  >
                    <span>{option}</span>
                    <span className="agent-select-check">{isActive ? '✓' : ''}</span>
                  </button>
                );
              })}
            </div>
          ) : null}
        </div>
      )}
    </RecommendationField>
  );
}

const formatDob = (iso?: string | null) => {
  if (!iso) return '';
  const parsed = new Date(iso);
  if (Number.isNaN(parsed.getTime())) return iso;
  return parsed.toLocaleDateString('en-GB');
};

const PlayerSearchOption: React.FC<{
  result: AgentPlayerSearchResult;
  active: boolean;
  onSelect: (result: AgentPlayerSearchResult) => void;
  variant?: 'suggestion';
}> = ({ result, active, onSelect, variant }) => {
  const metaParts = [result.squad_name, result.position, formatDob(result.date_of_birth)].filter(Boolean);
  const classes = [
    'agent-player-search-option',
    variant === 'suggestion' ? 'agent-player-search-suggestion' : '',
    active ? 'active' : '',
  ]
    .filter(Boolean)
    .join(' ');
  return (
    <button
      type="button"
      className={classes}
      onMouseDown={(event) => event.preventDefault()}
      onClick={() => onSelect(result)}
    >
      <div className="agent-player-search-option-text">
        <div className="agent-player-search-option-name">{result.name}</div>
        {metaParts.length > 0 ? (
          <div className="agent-player-search-option-meta">{metaParts.join(' · ')}</div>
        ) : null}
      </div>
    </button>
  );
};

const RecommendationForm: React.FC<RecommendationFormProps> = ({
  values,
  profile,
  onChange,
  onSubmit,
  loading,
  error,
  mode = 'create',
  initialManualPlayerEntry = false,
  initialSelectedPlayerLabel,
  duplicateCandidates,
  onLinkDuplicateCandidate,
  onConfirmNewPlayer,
}) => {
  const [isManualPlayerEntry, setIsManualPlayerEntry] = useState(initialManualPlayerEntry);
  const [playerSearchQuery, setPlayerSearchQuery] = useState(initialSelectedPlayerLabel || values.player_name || '');
  const [selectedPlayerLabel, setSelectedPlayerLabel] = useState(
    !initialManualPlayerEntry ? (initialSelectedPlayerLabel || values.player_name || '') : '',
  );
  const [searchResults, setSearchResults] = useState<AgentPlayerSearchResult[]>([]);
  const [searchSuggestions, setSearchSuggestions] = useState<AgentPlayerSearchResult[]>([]);
  const [searchOpen, setSearchOpen] = useState(false);
  const [searchLoading, setSearchLoading] = useState(false);
  const [hasCompletedSearch, setHasCompletedSearch] = useState(initialManualPlayerEntry || !!initialSelectedPlayerLabel);
  const [activeSuggestionIndex, setActiveSuggestionIndex] = useState(-1);
  // Transient — only populated when the agent commits a selection during this
  // mount. On edit-mode rehydration we don't have squad/position to display
  // and gracefully fall back to "linked" copy.
  const [selectedPlayerSnapshot, setSelectedPlayerSnapshot] = useState<{
    squad_name?: string | null;
    position?: string | null;
  } | null>(null);
  const playerInputRef = React.useRef<HTMLInputElement | null>(null);
  const combinedSuggestionList = [...searchResults, ...searchSuggestions];
  const hasSelectedPlayer = !isManualPlayerEntry && !!selectedPlayerLabel;
  const wageBasis = values.wage_basis || values.expected_wages_basis || values.current_wages_basis || 'Gross';
  const isEditMode = mode === 'edit';
  const isResubmitMode = mode === 'resubmit';
  const updateWageBasis = (nextBasis: WageBasis) => {
    onChange('wage_basis', nextBasis);
    onChange('current_wages_basis', nextBasis);
    onChange('expected_wages_basis', nextBasis);
  };

  useEffect(() => {
    // Hydrate from the parent's *initial* values only. We deliberately do NOT
    // depend on values.player_name here — that would re-arm selectedPlayerLabel
    // every time the typing handler updates the parent's form state, making the
    // "selected" card flash green after the first keystroke.
    setIsManualPlayerEntry(initialManualPlayerEntry);
    setPlayerSearchQuery(initialSelectedPlayerLabel || values.player_name || '');
    setSelectedPlayerLabel(!initialManualPlayerEntry ? (initialSelectedPlayerLabel || values.player_name || '') : '');
    // eslint-disable-next-line react-hooks/exhaustive-deps
  }, [initialManualPlayerEntry, initialSelectedPlayerLabel]);

  useEffect(() => {
    const hasCommittedSelection = !isManualPlayerEntry
      && !!selectedPlayerLabel
      && playerSearchQuery.trim() === selectedPlayerLabel.trim();

    if (isManualPlayerEntry || hasCommittedSelection || playerSearchQuery.trim().length < 2) {
      setSearchResults([]);
      setSearchSuggestions([]);
      setSearchOpen(false);
      setSearchLoading(false);
      return;
    }

    let cancelled = false;
    const timeout = window.setTimeout(async () => {
      try {
        setSearchLoading(true);
        const response = await agentRecommendationsService.searchPlayers(playerSearchQuery.trim(), 10);
        if (!cancelled) {
          setSearchResults(response.results || []);
          setSearchSuggestions(response.suggestions || []);
          setSearchOpen(true);
          setActiveSuggestionIndex(-1);
        }
      } catch (searchError) {
        console.error(searchError);
        if (!cancelled) {
          setSearchResults([]);
          setSearchSuggestions([]);
          setSearchOpen(false);
        }
      } finally {
        if (!cancelled) {
          setSearchLoading(false);
          setHasCompletedSearch(true);
        }
      }
    }, 250);

    return () => {
      cancelled = true;
      window.clearTimeout(timeout);
    };
  }, [isManualPlayerEntry, playerSearchQuery]);

  const selectSuggestion = (result: AgentPlayerSearchResult) => {
    setPlayerSearchQuery(result.label);
    setSelectedPlayerLabel(result.label);
    setSelectedPlayerSnapshot({ squad_name: result.squad_name, position: result.position });
    onChange('player_name', result.name);
    onChange('player_date_of_birth', result.date_of_birth || '');
    onChange('linked_universal_id', result.universal_id ?? null);
    onChange('player_manual_entry', false);
    onChange('player_manual_squad', '');
    setSearchResults([]);
    setSearchSuggestions([]);
    setSearchOpen(false);
    setActiveSuggestionIndex(-1);
  };

  const handleChangeSelectedPlayer = () => {
    setSelectedPlayerLabel('');
    setSelectedPlayerSnapshot(null);
    setPlayerSearchQuery('');
    onChange('player_name', '');
    onChange('player_date_of_birth', '');
    onChange('linked_universal_id', null);
    // Re-focus the search input after the next render so the agent can start
    // typing immediately.
    window.setTimeout(() => playerInputRef.current?.focus(), 0);
  };

  const handlePlayerInputKeyDown = (event: React.KeyboardEvent<HTMLInputElement>) => {
    if (!searchOpen || combinedSuggestionList.length === 0) return;

    if (event.key === 'ArrowDown') {
      event.preventDefault();
      setActiveSuggestionIndex((prev) => Math.min(prev + 1, combinedSuggestionList.length - 1));
      return;
    }

    if (event.key === 'ArrowUp') {
      event.preventDefault();
      setActiveSuggestionIndex((prev) => Math.max(prev - 1, 0));
      return;
    }

    if (event.key === 'Enter' && activeSuggestionIndex >= 0) {
      event.preventDefault();
      const choice = combinedSuggestionList[activeSuggestionIndex];
      if (choice) {
        selectSuggestion(choice);
      }
      return;
    }

    if (event.key === 'Escape') {
      setSearchOpen(false);
      setActiveSuggestionIndex(-1);
    }
  };

  return (
    <form onSubmit={onSubmit} className="agent-portal-card">
      <div className="agent-portal-card-body">
        <div className="agent-portal-inline-actions" style={{ justifyContent: 'space-between', marginBottom: '1.5rem' }}>
          <div>
            <div className="agent-portal-section-title">Recommendation Intake</div>
            <div className="agent-portal-section-copy">
              {isResubmitMode ? 'Update the player’s details for a new review and explain what has changed.' : isEditMode
                ? 'Update your submitted player and deal information while it is still awaiting review.'
                : 'Submit structured player and deal information into the Charlton workflow. Edits stay available while the submission status remains Submitted.'}
            </div>
            <div className="agent-portal-meta" style={{ marginTop: '0.5rem', fontWeight: 600 }}>
              * Required fields
            </div>
          </div>
          <div className="agent-portal-surface-muted" style={{ maxWidth: 360 }}>
            Registered as {profile?.firstname || profile?.agent_name || 'Agent'}. Contact details and the submission date are set from your account and can't be changed.
          </div>
        </div>

        <div className="agent-portal-form-grid agent-portal-form-grid-4 agent-rec-aligned-grid" style={{ marginBottom: '1.5rem' }}>
          <RecommendationField label="Agent Name">
            {({ controlId }) => (
              <input id={controlId} className="agent-portal-input" value={values.agent_name} readOnly />
            )}
          </RecommendationField>
          <RecommendationField label="Agency">
            {({ controlId }) => (
              <input id={controlId} className="agent-portal-input" value={values.agency} readOnly />
            )}
          </RecommendationField>
          <RecommendationField label="Agent Email">
            {({ controlId }) => (
              <input id={controlId} className="agent-portal-input" value={values.agent_email} readOnly />
            )}
          </RecommendationField>
          <RecommendationField label="Agent Number">
            {({ controlId }) => (
              <input id={controlId} className="agent-portal-input" value={values.agent_number} readOnly />
            )}
          </RecommendationField>
        </div>

        <div className="agent-portal-form-grid agent-rec-aligned-grid" style={{ marginBottom: '1.75rem' }}>
          <RecommendationField label="Date">
            {({ controlId }) => (
              <input id={controlId} type="date" className="agent-portal-input" value={values.submission_date} readOnly />
            )}
          </RecommendationField>
        </div>

        {duplicateCandidates && duplicateCandidates.length > 0 && onLinkDuplicateCandidate && onConfirmNewPlayer ? (
          <DuplicateCandidateInterstitial
            candidates={duplicateCandidates}
            loading={loading}
            onLink={onLinkDuplicateCandidate}
            onConfirmNewPlayer={onConfirmNewPlayer}
          />
        ) : null}

        <div className="agent-portal-section-title">Player Details</div>
        <div className="agent-portal-form-grid agent-rec-aligned-grid" style={{ marginTop: '0.75rem' }}>
          <div className="full-span">
            {/* Manual entry is rehydration-only: edits of recommendations
                submitted before player creation was restricted to staff.
                New submissions must link a player from the search. */}
            {isResubmitMode ? (
              <div className="agent-portal-form-grid agent-rec-aligned-grid">
                <RecommendationField label="Player Name" helpText="Player identity is fixed for this resubmission.">
                  {({ controlId }) => (
                    <div id={controlId} className="agent-player-selected-card">
                      <div>
                        <strong>{values.player_name}</strong>
                        <div>{formatDob(values.player_date_of_birth)}</div>
                      </div>
                    </div>
                  )}
                </RecommendationField>
                <MultiSelectDropdown
                  label="Recommended Position *"
                  values={values.recommended_position}
                  options={RECOMMENDED_POSITION_OPTIONS}
                  placeholder="Select recommended position"
                  onChange={(nextValues) => onChange('recommended_position', nextValues)}
                />
              </div>
            ) : isManualPlayerEntry ? (
              <div className="agent-portal-form-grid agent-rec-aligned-grid">
                <RecommendationField label="Player Name *">
                  {({ controlId }) => (
                    <input id={controlId}
                      className="agent-portal-input"
                      value={values.player_name}
                      onChange={(event) => {
                        onChange('player_name', event.target.value);
                        // Guards against a narrow but real race: if a prior
                        // "link to this player instead" resubmit failed
                        // (network blip) after setting linked_universal_id,
                        // the agent is still looking at these manual-entry
                        // fields (this component's local isManualPlayerEntry
                        // doesn't get resynced from that resubmit). Editing
                        // the name here must not let a stale linked_universal_id
                        // ride along to a mismatched candidate — clearing it
                        // forces the backend's duplicate gate to re-run
                        // against the edited value instead of blindly reusing
                        // the old link.
                        if (values.linked_universal_id) {
                          onChange('linked_universal_id', null);
                        }
                      }}
                      required
                    />
                  )}
                </RecommendationField>
                <MultiSelectDropdown
                  label="Recommended Position *"
                  values={values.recommended_position}
                  options={RECOMMENDED_POSITION_OPTIONS}
                  placeholder="Select recommended position"
                  onChange={(nextValues) => onChange('recommended_position', nextValues)}
                />
                <RecommendationField label="Date of Birth *">
                  {({ controlId }) => (
                    <input id={controlId}
                      type="date"
                      className="agent-portal-input"
                      value={values.player_date_of_birth || ''}
                      onChange={(event) => {
                        onChange('player_date_of_birth', event.target.value);
                        // See comment on the Player Name field above.
                        if (values.linked_universal_id) {
                          onChange('linked_universal_id', null);
                        }
                      }}
                      required
                    />
                  )}
                </RecommendationField>
                <RecommendationField label="Club / Squad" helpText="Optional — helps us avoid duplicate records">
                  {({ controlId, helpId }) => (
                    <input id={controlId}
                      aria-describedby={helpId}
                      className="agent-portal-input"
                      value={values.player_manual_squad || ''}
                      onChange={(event) => {
                        onChange('player_manual_squad', event.target.value);
                        // See comment on the Player Name field above.
                        if (values.linked_universal_id) {
                          onChange('linked_universal_id', null);
                        }
                      }}
                    />
                  )}
                </RecommendationField>
              </div>
            ) : (
              <div onBlur={() => window.setTimeout(() => setSearchOpen(false), 120)}>
                <div className="agent-portal-form-grid agent-rec-aligned-grid">
                  <RecommendationField
                    label="Player Name *"
                    helpText={hasSelectedPlayer ? undefined : "Enter a player's name and select them from the list. If the player is not listed, contact the recruitment team to have them added."}
                  >
                    {({ controlId, helpId }) => (
                      <div className="agent-player-search-root">
                        {hasSelectedPlayer ? (
                          <div className="agent-player-selected-card" role="status">
                            <div className="agent-player-selected-icon" aria-hidden="true">✓</div>
                            <div className="agent-player-selected-text">
                              <div className="agent-player-selected-name">{values.player_name}</div>
                              <div className="agent-player-selected-meta">
                                {(() => {
                                  const parts = [
                                    selectedPlayerSnapshot?.squad_name,
                                    selectedPlayerSnapshot?.position,
                                    formatDob(values.player_date_of_birth),
                                  ].filter(Boolean);
                                  return parts.length > 0 ? parts.join(' · ') : 'Player linked from database';
                                })()}
                              </div>
                            </div>
                            <button
                              type="button"
                              className="agent-player-selected-change"
                              onClick={handleChangeSelectedPlayer}
                            >
                              Change
                            </button>
                          </div>
                        ) : (
                          <input
                            id={controlId}
                            aria-describedby={helpId}
                            ref={playerInputRef}
                            className="agent-portal-input"
                            value={playerSearchQuery}
                            onChange={(event) => {
                              const nextQuery = event.target.value;
                              setPlayerSearchQuery(nextQuery);
                              setSelectedPlayerLabel('');
                              setSelectedPlayerSnapshot(null);
                              onChange('player_name', nextQuery);
                              onChange('player_date_of_birth', '');
                              onChange('linked_universal_id', null);
                            }}
                            onFocus={() => {
                              if (searchResults.length > 0) {
                                setSearchOpen(true);
                              }
                            }}
                            onKeyDown={handlePlayerInputKeyDown}
                            placeholder="Start typing player name"
                            required
                          />
                        )}
                        {!hasSelectedPlayer && searchLoading ? (
                          <div className="agent-portal-meta" style={{ marginTop: '0.35rem', display: 'inline-flex', alignItems: 'center', gap: '0.4rem' }}>
                            <span className="spinner-border spinner-border-sm" role="status" aria-hidden="true" />
                            Loading player suggestions...
                          </div>
                        ) : null}
                        {!hasSelectedPlayer && searchOpen ? (
                          <div className="agent-player-search-menu">
                            {searchLoading ? (
                              <div className="agent-player-search-option">
                                <span className="spinner-border spinner-border-sm me-2" role="status" aria-hidden="true" />
                                Searching...
                              </div>
                            ) : searchResults.length === 0 && searchSuggestions.length === 0 ? (
                              <div className="agent-player-search-option">No players found. Contact the recruitment team to have the player added.</div>
                            ) : (
                              <>
                                {searchResults.map((result, index) => (
                                  <PlayerSearchOption
                                    key={`result-${result.name}-${result.date_of_birth || 'unknown'}-${index}`}
                                    result={result}
                                    active={index === activeSuggestionIndex}
                                    onSelect={selectSuggestion}
                                  />
                                ))}
                                {searchSuggestions.length > 0 ? (
                                  <>
                                    <div className="agent-player-search-divider">
                                      {searchResults.length === 0 ? (
                                        <>
                                          No exact match for <strong>{playerSearchQuery.trim()}</strong> — did you mean…?
                                        </>
                                      ) : (
                                        'Did you mean…'
                                      )}
                                    </div>
                                    {searchSuggestions.map((result, index) => {
                                      const combinedIndex = searchResults.length + index;
                                      return (
                                        <PlayerSearchOption
                                          key={`suggestion-${result.name}-${result.date_of_birth || 'unknown'}-${index}`}
                                          result={result}
                                          active={combinedIndex === activeSuggestionIndex}
                                          onSelect={selectSuggestion}
                                          variant="suggestion"
                                        />
                                      );
                                    })}
                                  </>
                                ) : null}
                              </>
                            )}
                          </div>
                        ) : null}
                      </div>
                    )}
                  </RecommendationField>
                  <MultiSelectDropdown
                    label="Recommended Position *"
                    values={values.recommended_position}
                    options={RECOMMENDED_POSITION_OPTIONS}
                    placeholder="Select recommended position"
                    onChange={(nextValues) => onChange('recommended_position', nextValues)}
                  />
                </div>
              </div>
            )}
          </div>

          <RecommendationField label="Transfermarkt Link *">
            {({ controlId }) => (
              <input id={controlId}
                className="agent-portal-input"
                value={values.transfermarkt_link}
                onChange={(event) => onChange('transfermarkt_link', event.target.value)}
                required
              />
            )}
          </RecommendationField>
          <MultiSelectDropdown
            label="Agreement Type *"
            values={values.agreement_type}
            options={AGREEMENT_TYPE_OPTIONS}
            placeholder="Select agreement type"
            onChange={(nextValues) => onChange('agreement_type', nextValues)}
          />
          <RecommendationField label="Confirmed Contract Expiry *">
            {({ controlId }) => (
              <input id={controlId}
                type="date"
                className="agent-portal-input"
                value={values.confirmed_contract_expiry}
                onChange={(event) => onChange('confirmed_contract_expiry', event.target.value)}
                required
              />
            )}
          </RecommendationField>
          <MultiSelectDropdown
            label="Contract Options *"
            values={values.contract_options}
            options={CONTRACT_OPTION_OPTIONS}
            placeholder="Select contract options"
            helpText="Please select any options that are in the player's contract"
            onChange={(nextValues) => onChange('contract_options', nextValues)}
          />
          <MultiSelectDropdown
            label="Potential Deal Type *"
            values={values.potential_deal_type}
            options={POTENTIAL_DEAL_OPTIONS}
            placeholder="Select deal types"
            onChange={(nextValues) => onChange('potential_deal_type', nextValues)}
          />
          <RecommendationField
            label="Transfer Fee (GBP)"
            helpText="Enter a single value or range, for example 500000 or 500000-750000. Required only when potential deal type includes Permanent Transfer."
          >
            {({ controlId, helpId }) => (
              <input
                id={controlId}
                aria-describedby={helpId}
                className="agent-portal-input"
                inputMode="numeric"
                value={values.transfer_fee}
                onChange={(event) => onChange('transfer_fee', validateWageInput(event.target.value))}
              />
            )}
          </RecommendationField>
          <WageBasisToggle value={wageBasis} onChange={updateWageBasis} />
          <div className="full-span agent-wage-values-row agent-rec-aligned-grid">
            <WageInputGroup
              label="Current Wages (Per Week - P/W, GBP)"
              value={values.current_wages_per_week}
              onValueChange={(nextValue) => onChange('current_wages_per_week', nextValue)}
            />
            <WageInputGroup
              label="Expected Wages (Per Week - P/W, GBP)"
              required
              value={values.expected_wages_per_week}
              onValueChange={(nextValue) => onChange('expected_wages_per_week', nextValue)}
            />
          </div>
          <RecommendationField label="Additional Information" className="full-span">
            {({ controlId }) => (
              <textarea
                id={controlId}
                className="agent-portal-textarea"
                value={values.additional_information}
                onChange={(event) => onChange('additional_information', event.target.value)}
              />
            )}
          </RecommendationField>
        </div>

        {error ? <div className="agent-portal-banner" style={{ marginTop: '1.5rem' }}>{error}</div> : null}

        <div className="agent-portal-inline-actions" style={{ justifyContent: 'space-between', marginTop: '1.75rem' }}>
          <div className="agent-portal-meta">
            File uploads and automated email notifications are disabled in this test release.
          </div>
          <button type="submit" disabled={loading} className="agent-auth-button" style={{ minWidth: 220 }}>
            {loading ? (isEditMode ? 'Saving...' : 'Submitting...') : (isResubmitMode ? 'Resubmit with new details' : isEditMode ? 'Save Changes' : 'Submit Recommendation')}
          </button>
        </div>
      </div>
    </form>
  );
};

export default RecommendationForm;
