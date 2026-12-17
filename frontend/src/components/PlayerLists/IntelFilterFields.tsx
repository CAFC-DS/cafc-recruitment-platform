import React, { useId } from "react";
import { Dropdown, Form } from "react-bootstrap";
import { IntelListFilters, INTEL_DEAL_TYPES } from "../../utils/intelListFilters";

type AmountKey = "intelSalaryMin" | "intelSalaryMax" | "intelFeeMin" | "intelFeeMax";

interface Props {
  filters: IntelListFilters;
  onChange: (changes: IntelListFilters) => void;
}

export default function IntelFilterFields({ filters, onChange }: Props) {
  const id = useId();
  const deals = filters.intelDealTypes ?? [];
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
      <div className="filter-drawer__field">
        <span id={`${id}-deal-type`}>Deal type</span>
        <Dropdown autoClose="outside">
          <Dropdown.Toggle variant="outline-secondary" className="w-100 text-start"
            aria-labelledby={`${id}-deal-type`}>
            {deals.length ? `${deals.length} selected` : "Any"}
          </Dropdown.Toggle>
          <Dropdown.Menu className="filter-drawer__menu">
            {INTEL_DEAL_TYPES.map(({ value, label }) => (
              <Form.Check key={value} id={`${id}-deal-${value}`} label={label}
                checked={deals.includes(value)}
                onChange={event => onChange({ intelDealTypes: event.target.checked
                  ? [...deals, value] : deals.filter(deal => deal !== value) })} />
            ))}
          </Dropdown.Menu>
        </Dropdown>
      </div>
      {moneyRange("Salary (£ per week)", "intelSalaryMin", "intelSalaryMax")}
      {moneyRange("Transfer fee (£)", "intelFeeMin", "intelFeeMax")}
      <p className="filter-drawer__hint">Salary matches current or expected wages. All criteria must match the same report or recommendation.</p>
    </section>
  );
}
