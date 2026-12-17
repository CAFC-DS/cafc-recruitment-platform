import React, { useState } from 'react';
import { fireEvent, render, screen } from '@testing-library/react';
import '@testing-library/jest-dom';
import RecommendationForm from './RecommendationForm';
import { getInitialRecommendationFormValues } from '../../utils/agentRecommendationForm';

jest.mock('../../services/agentRecommendationsService', () => ({
  agentRecommendationsService: { searchPlayers: jest.fn() },
}));

function ResubmitForm({ positions = [] }: { positions?: string[] }) {
  const [values, setValues] = useState({
    ...getInitialRecommendationFormValues(),
    player_name: 'Example Player',
    player_date_of_birth: '2000-01-01',
    linked_universal_id: 'test-player',
    recommended_position: positions,
  });
  return <RecommendationForm
    mode="resubmit"
    values={values}
    profile={null}
    loading={false}
    onSubmit={(event) => event.preventDefault()}
    onChange={(field, value) => setValues((current) => ({ ...current, [field]: value }))}
  />;
}

test('resubmission allows a missing legacy position to be selected while identity stays fixed', () => {
  render(<ResubmitForm />);
  expect(screen.getByText('Recommended Position *')).toBeInTheDocument();
  fireEvent.click(screen.getByRole('button', { name: /Select recommended position/ }));
  fireEvent.click(screen.getByRole('button', { name: 'RB' }));
  expect(screen.getByRole('button', { name: /Recommended Position .*RB$/ })).toBeInTheDocument();
  expect(screen.getByText('Example Player')).toBeInTheDocument();
  expect(screen.queryByRole('button', { name: 'Change' })).not.toBeInTheDocument();
  expect(screen.queryByDisplayValue('Example Player')).not.toBeInTheDocument();
});

test('resubmission preserves existing positions and allows them to be updated', () => {
  render(<ResubmitForm positions={['RB']} />);
  fireEvent.click(screen.getByRole('button', { name: /Recommended Position .*RB$/ }));
  fireEvent.click(screen.getByRole('button', { name: 'LB' }));
  expect(screen.getByRole('button', { name: /RB, LB/ })).toBeInTheDocument();
  fireEvent.click(screen.getByRole('button', { name: /RB ✓/ }));
  expect(screen.getByRole('button', { name: /Recommended Position .*LB$/ })).toBeInTheDocument();
});

test('agent details and submission date at the top of the form are read-only', () => {
  const values = {
    ...getInitialRecommendationFormValues(),
    agent_name: 'Agent Smith',
    agency: 'Example Agency',
    agent_email: 'agent@example.com',
    agent_number: '+447700900000',
    submission_date: '2026-12-11',
  };
  render(<RecommendationForm
    values={values}
    profile={null}
    loading={false}
    onSubmit={(event) => event.preventDefault()}
    onChange={jest.fn()}
  />);
  for (const value of ['Agent Smith', 'Example Agency', 'agent@example.com', '+447700900000', '2026-12-11']) {
    expect(screen.getByDisplayValue(value)).toHaveAttribute('readonly');
  }
});

test('the contract field asks for existing options and keeps the original values', () => {
  render(<ResubmitForm />);
  expect(screen.getByText('Contract Options *')).toBeInTheDocument();
  const trigger = screen.getByRole('button', { name: /Select contract options/ });
  expect(trigger).toHaveAccessibleDescription(
    "Please select any options that are in the player's contract",
  );
  expect(screen.getByText("Please select any options that are in the player's contract").closest(".agent-rec-field-heading")?.nextElementSibling).toContainElement(trigger);
  fireEvent.click(trigger);
  expect(screen.getByRole('button', { name: 'None' })).toBeInTheDocument();
  fireEvent.click(screen.getByRole('button', { name: '+1 Club' }));
  expect(screen.getByRole('button', { name: /Contract Options .*\+1 Club$/ })).toBeInTheDocument();
});


test('player search and financial guidance sit between the label and its control', () => {
  render(<RecommendationForm
    values={getInitialRecommendationFormValues()}
    profile={null}
    loading={false}
    onSubmit={(event) => event.preventDefault()}
    onChange={jest.fn()}
  />);
  const fields = [
    ['Player Name *', /Enter a player's name and select them/],
    ['Transfer Fee (GBP)', /Enter a single value or range, for example 500000/],
    ['Wage Basis', /All financial amounts are recorded in GBP/],
    ['Current Wages (Per Week - P/W, GBP)', /Enter a single value or range, for example 12000/],
    ['Expected Wages (Per Week - P/W, GBP) *', /Enter a single value or range, for example 12000/],
  ] as const;
  for (const [title, description] of fields) {
    const heading = screen.getByText(title, { selector: 'label' }).parentElement!;
    const control = heading.nextElementSibling?.querySelector('input, [role="radiogroup"]');
    expect(control).toHaveAccessibleDescription(description);
    expect(heading.querySelector('label')?.nextElementSibling).toHaveTextContent(description);
  }
});
