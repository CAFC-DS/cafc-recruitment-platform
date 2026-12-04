import { mapRecommendationToFormValues } from './agentRecommendationForm';
import { Recommendation } from '../types/recommendations';

const baseRecommendation = {
  id: 601,
  agent_name: 'Example Agent',
  player_name: 'Example Player',
} as unknown as Recommendation;

test('drops retired agreement types so a resubmission is not stuck with them', () => {
  // e.g. recommendation 601 was saved before the agreement types changed
  const values = mapRecommendationToFormValues({
    ...baseRecommendation,
    agreement_type: 'Player Agreement/Mandate',
  });
  expect(values.agreement_type).toEqual([]);
});

test('keeps current agreement types and drops only the retired ones', () => {
  const values = mapRecommendationToFormValues({
    ...baseRecommendation,
    agreement_type: 'Player Agreement/Mandate,Club Mandate,Mandate (Player)',
  });
  expect(values.agreement_type).toEqual(['Mandate (Player)']);
});

test('drops contract options and deal types that are no longer offered', () => {
  const values = mapRecommendationToFormValues({
    ...baseRecommendation,
    contract_options: '+1 Club,Old Option',
    potential_deal_type: 'Loan,Old Deal',
  });
  expect(values.contract_options).toEqual(['+1 Club']);
  expect(values.potential_deal_type).toEqual(['Loan']);
});
