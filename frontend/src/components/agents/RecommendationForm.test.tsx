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
  expect(screen.getByRole('button', { name: /RB.*▾/ })).toBeInTheDocument();
  expect(screen.getByText('Example Player')).toBeInTheDocument();
  expect(screen.queryByRole('button', { name: 'Change' })).not.toBeInTheDocument();
  expect(screen.queryByDisplayValue('Example Player')).not.toBeInTheDocument();
});

test('resubmission preserves existing positions and allows them to be updated', () => {
  render(<ResubmitForm positions={['RB']} />);
  fireEvent.click(screen.getByRole('button', { name: /RB.*▾/ }));
  fireEvent.click(screen.getByRole('button', { name: 'LB' }));
  expect(screen.getByRole('button', { name: /RB, LB/ })).toBeInTheDocument();
  fireEvent.click(screen.getByRole('button', { name: /RB ✓/ }));
  expect(screen.getByRole('button', { name: /LB.*▾/ })).toBeInTheDocument();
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
  expect(screen.getByText('Options in the player’s current contract *')).toBeInTheDocument();
  const trigger = screen.getByRole('button', { name: /Select current contract options/ });
  expect(trigger).toHaveAccessibleDescription(
    'Only select options already in the player’s current contract, not terms for a new deal. Choose None if there are no options.',
  );
  fireEvent.click(trigger);
  expect(screen.getByRole('button', { name: 'None' })).toBeInTheDocument();
  fireEvent.click(screen.getByRole('button', { name: '+1 Club' }));
  expect(screen.getByRole('button', { name: /\+1 Club.*▾/ })).toBeInTheDocument();
});
