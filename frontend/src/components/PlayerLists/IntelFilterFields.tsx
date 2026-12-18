import React, { useId } from "react";
import { Dropdown, Form } from "react-bootstrap";
import { IntelListFilters, INTEL_DEAL_TYPES } from "../../utils/intelListFilters";
import { PLAYER_INFORMATION_RECOMMENDATIONS } from "../../constants/playerInformationRecommendations";
import { REFERENCE_RATINGS } from "../../constants/referenceRatings";

type AmountKey = "intelSalaryMin" | "intelSalaryMax" | "intelFeeMin" | "intelFeeMax";

interface Props {
  filters: IntelListFilters;
  onChange: (changes: IntelListFilters) => void;
}

export default function IntelFilterFields({ filters, onChange }: Props) {
  const id = useId();
  const multiSelect = (
    key: "intelDealTypes" | "intelReferenceRatings" | "intelPlayerRecommendations",
    label: string,
    options: readonly { value: string; label: string }[],
  ) => {
    const selected = filters[key] ?? [];
    return (
      <div className="filter-drawer__field">
        <span id={`${id}-${key}`}>{label}</span>
        <Dropdown autoClose="outside">
          <Dropdown.Toggle variant="outline-secondary" className="w-100 text-start"
            aria-labelledby={`${id}-${key}`}>
            {selected.length ? `${selected.length} selected` : "Any"}
          </Dropdown.Toggle>
          <Dropdown.Menu className="filter-drawer__menu">
            {options.map(({ value, label }, index) => (
              <Form.Check key={value} id={`${id}-${key}-${index}`} label={label}
                checked={selected.includes(value)}
                onChange={event => onChange({ [key]: event.target.checked
                  ? [...selected, value] : selected.filter(item => item !== value) })} />
            ))}
          </Dropdown.Menu>
        </Dropdown>
      </div>
    );
  };
  const moneyRange = (label: string, min: AmountKey, max: AmountKey) => (
    <fieldset className="filter-drawer__range">
      <legend>{label}</legend>
      <div>
        {([min, max] as const).map((key, index) => {
          const bound = index ? "Maximum" : "Minimum";
          return (
            <label key={key}>{bound}
              <Form.Control type="number" inputMode="decimal" min={0} step="0.01"
                aria-label={`${bound} ${label.toLowerCase()}`} placeholder="Any"
                value={filters[key] ?? ""} onChange={event => onChange({ [key]: event.target.value })} />
            </label>
          );
        })}
      </div>
    </fieldset>
  );

  return (
    <section className="list-intel-filters" aria-labelledby={`${id}-heading`} aria-describedby={`${id}-sources`}>
      <h3 id={`${id}-heading`}>Intel</h3>
      <p id={`${id}-sources`} className="filter-drawer__hint">Includes Club Intel and linked Agent Recs.</p>
      <Form.Check id={`${id}-only`} label="Only show players with intel"
        checked={filters.intelOnly === true}
        onChange={event => onChange({ intelOnly: event.target.checked })} />
      <fieldset className="filter-drawer__range">
        <legend>Intel date</legend>
        <div>
          <label>From
            <Form.Control type="date" aria-label="Intel date from" value={filters.intelDateFrom ?? ""}
              onChange={event => onChange({ intelDateFrom: event.target.value })} />
          </label>
          <label>To
            <Form.Control type="date" aria-label="Intel date to" value={filters.intelDateTo ?? ""}
              onChange={event => onChange({ intelDateTo: event.target.value })} />
          </label>
        </div>
      </fieldset>
      {multiSelect("intelReferenceRatings", "Reference rating", REFERENCE_RATINGS.map(rating => ({
        value: rating, label: rating,
      })))}
      <p className="filter-drawer__hint">Matches Reference Forms within the selected intel dates.</p>
      {multiSelect("intelPlayerRecommendations", "Player Information recommendation", PLAYER_INFORMATION_RECOMMENDATIONS)}
      <p className="filter-drawer__hint">Matches Player Information reports within the selected intel dates.</p>
      {multiSelect("intelDealTypes", "Deal type", INTEL_DEAL_TYPES)}
      {moneyRange("Salary (£ per week)", "intelSalaryMin", "intelSalaryMax")}
      {moneyRange("Transfer fee (£)", "intelFeeMin", "intelFeeMax")}
      <p className="filter-drawer__hint">Salary matches current or expected wages. Deal, salary and fee criteria must match the same intel report or Agent Rec.</p>
    </section>
  );
}
