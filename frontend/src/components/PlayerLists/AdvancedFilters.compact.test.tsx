import React from 'react';
import { render, screen, fireEvent } from '@testing-library/react';
import '@testing-library/jest-dom';
import { AdvancedFilters, PlayerListFilters } from './AdvancedFilters';
const filters: PlayerListFilters = { playerName: '', position: '', club: '', competition: [], minScore: '', maxScore: '', minDataScore: '', maxDataScore: '', minStyleScore: '', maxStyleScore: '', minPhysicalScore: '', maxPhysicalScore: '', minAge: '', maxAge: '', minReports: '', maxReports: '', stages: [], archivedReasons: [], initialReasons: [], recencyMonths: '' };
beforeEach(() => {
  Object.defineProperty(window, 'matchMedia', { writable: true, value: jest.fn().mockImplementation(query => ({ matches: false, media: query, onchange: null, addListener: jest.fn(), removeListener: jest.fn(), addEventListener: jest.fn(), removeEventListener: jest.fn(), dispatchEvent: jest.fn() })) });
});
beforeEach(() => jest.clearAllMocks());
const props = { compact: true, showFilters: true, setShowFilters: jest.fn(), filters, onFilterChange: jest.fn(), onClearFilters: jest.fn(), showArchived: false, onShowArchivedChange: jest.fn(), includeArchivedReports: false, onIncludeArchivedReportsChange: jest.fn(), includeFlagReports: false, onIncludeFlagReportsChange: jest.fn(), competitionOptions: [], archivedReasonOptions: [], initialReasonOptions: [] };
test('compact filters provide one search and one reset with an explicit score range', () => {
  render(<AdvancedFilters {...props} />);
  expect(screen.getAllByRole('searchbox')).toHaveLength(1);
  expect(screen.queryByPlaceholderText('Enter player name')).not.toBeInTheDocument();
  expect(screen.getAllByRole('button', {name:'Reset filters'})).toHaveLength(1);
  expect(screen.getByRole('button', {name:'Reset filters'})).toBeDisabled();
  fireEvent.change(screen.getByLabelText('Minimum performance score'), {target:{value:'6.5'}});
  expect(props.onFilterChange).not.toHaveBeenCalled();
  fireEvent.click(screen.getByRole('button', {name:'Apply filters'}));
  expect(props.onFilterChange).toHaveBeenCalledWith({...filters, minScore:'6.5'});
});
test('pitch filters defer stages to the pitch and show active criteria when collapsed', () => {
  render(<AdvancedFilters {...props} pitchView showFilters={false} filters={{...filters, club:'Charlton'}} />);
  expect(screen.getByRole('button', {name:'Filters (1)'})).toHaveAttribute('aria-expanded','false');
  expect(screen.queryByText('Stage Filter')).not.toBeInTheDocument();
});


test('Enter applies a draft and reset stays available when applied fields are cleared', () => {
  const onClearFilters = jest.fn();
  render(<AdvancedFilters {...props} filters={{...filters, club:'Charlton'}} onClearFilters={onClearFilters} />);
  expect(screen.getByRole('button', {name:'Apply filters'})).toBeEnabled();
  fireEvent.change(screen.getByLabelText('Club'), {target:{value:''}});
  expect(screen.getByRole('status')).toHaveTextContent('Changes ready to apply');
  expect(screen.getByRole('button', {name:'Reset filters'})).toBeEnabled();
  fireEvent.submit(screen.getByLabelText('Club').closest('form')!);
  expect(props.onFilterChange).toHaveBeenCalledWith(filters);
  fireEvent.click(screen.getByRole('button', {name:'Reset filters'}));
  expect(onClearFilters).toHaveBeenCalledTimes(1);
});


test('applied chips remove a single criterion without clearing the others', () => {
  render(<AdvancedFilters {...props} showFilters={false} filters={{...filters, club:'Charlton', minAge:'18'}} />);
  fireEvent.click(screen.getByRole('button', { name:'Remove filter Club: Charlton' }));
  expect(props.onFilterChange).toHaveBeenCalledWith({club:''});
  expect(screen.getByRole('button', { name:'Remove filter Age 18–Any' })).toBeInTheDocument();
});

test('drawer Apply closes the editor and keeps staged criteria together', () => {
  render(<AdvancedFilters {...props} />);
  expect(screen.getByRole('dialog')).toHaveAccessibleName('Filters');
  fireEvent.change(screen.getByLabelText('Club'), {target:{value:'Charlton'}});
  fireEvent.change(screen.getByLabelText('Minimum age'), {target:{value:'18'}});
  expect(props.onFilterChange).not.toHaveBeenCalled();
  fireEvent.click(screen.getByRole('button', {name:'Apply filters'}));
  expect(props.onFilterChange).toHaveBeenCalledWith({...filters,club:'Charlton',minAge:'18'});
  expect(props.setShowFilters).toHaveBeenCalledWith(false);
});


test('display switches start on and apply together with other filters', () => {
  render(<AdvancedFilters {...props} />);
  expect(screen.getByLabelText('Show favourites')).toBeChecked();
  expect(screen.getByLabelText('Show summer transfers')).toBeChecked();
  fireEvent.click(screen.getByLabelText('Show favourites'));
  fireEvent.click(screen.getByLabelText('Show summer transfers'));
  expect(props.onFilterChange).not.toHaveBeenCalled();
  fireEvent.click(screen.getByRole('button', {name:'Apply filters'}));
  expect(props.onFilterChange).toHaveBeenCalledWith({...filters,showFavourites:false,showSummerTransfers:false});
});

test('reset turns the display switches back on and hidden-marker chips can be removed', () => {
  const view = render(<AdvancedFilters {...props} filters={{...filters,showFavourites:false,showSummerTransfers:false}} />);
  fireEvent.click(screen.getByRole('button', {name:'Reset filters'}));
  expect(screen.getByLabelText('Show favourites')).toBeChecked();
  expect(screen.getByLabelText('Show summer transfers')).toBeChecked();
  view.unmount();
  render(<AdvancedFilters {...props} showFilters={false} filters={{...filters,showFavourites:false,showSummerTransfers:false}} />);
  fireEvent.click(screen.getByRole('button', {name:'Remove filter Favourites hidden'}));
  expect(props.onFilterChange).toHaveBeenCalledWith({showFavourites:true});
  fireEvent.click(screen.getByRole('button', {name:'Remove filter Summer transfers hidden'}));
  expect(props.onFilterChange).toHaveBeenCalledWith({showSummerTransfers:true});
});

test('the score ranges accept decimals and a data score, and show as removable filters', () => {
  const onFilterChange = jest.fn();
  render(<AdvancedFilters {...props} onFilterChange={onFilterChange} showFilters filters={{...filters, minScore:'6.5', maxScore:'8.2', minDataScore:'100'}} />);
  expect(screen.getByLabelText('Minimum performance score')).toHaveAttribute('step','0.1');
  expect(screen.getByLabelText('Maximum performance score')).toHaveAttribute('max','10');
  expect(screen.getByLabelText('Minimum data score')).toHaveValue(100);
  fireEvent.click(screen.getByRole('button', {name:'Remove filter Performance score 6.5–8.2'}));
  expect(onFilterChange).toHaveBeenCalledWith({minScore:'', maxScore:''});
  fireEvent.click(screen.getByRole('button', {name:'Remove filter Data score 100–Any'}));
  expect(onFilterChange).toHaveBeenCalledWith({minDataScore:'', maxDataScore:''});
});

test('the CAFC Style range sits with the scores on its 0–100 scale and shows as a removable filter', () => {
  const onFilterChange = jest.fn();
  const { unmount } = render(<AdvancedFilters {...props} onFilterChange={onFilterChange} showFilters filters={{...filters, minStyleScore:'60', maxStyleScore:'85'}} />);
  expect(screen.getByLabelText('Minimum cafc style score')).toHaveValue(60);
  expect(screen.getByLabelText('Minimum cafc style score')).toHaveAttribute('min','0');
  expect(screen.getByLabelText('Maximum cafc style score')).toHaveAttribute('max','100');
  expect(screen.getByRole('button', {name:'Filters (1)'})).toBeInTheDocument();
  fireEvent.click(screen.getByRole('button', {name:'Remove filter CAFC Style Score 60–85'}));
  expect(onFilterChange).toHaveBeenCalledWith({minStyleScore:'', maxStyleScore:''});
  unmount();
  const apply = jest.fn();
  render(<AdvancedFilters {...props} onFilterChange={apply} />);
  fireEvent.change(screen.getByLabelText('Maximum cafc style score'), {target:{value:'40'}});
  fireEvent.click(screen.getByRole('button', {name:'Apply filters'}));
  expect(apply).toHaveBeenCalledWith({...filters, maxStyleScore:'40'});
});

test('the full filter panel has the CAFC Style range beside the data score', () => {
  const onFilterChange = jest.fn();
  render(<AdvancedFilters {...props} compact={false} onFilterChange={onFilterChange} />);
  expect(screen.getByText('CAFC Style Score')).toBeInTheDocument();
  expect(screen.getByLabelText('Minimum cafc style score')).toHaveAttribute('max','100');
});

test('Intel criteria stay in the drawer draft until applied and show independent chips', () => {
  const { rerender } = render(<AdvancedFilters {...props} />);
  expect(screen.getByText('Includes Club Intel and linked Agent Recs.')).toBeInTheDocument();
  fireEvent.click(screen.getByRole('checkbox', { name: 'Only show players with intel' }));
  fireEvent.change(screen.getByLabelText('Intel date from'), { target: { value: '01/01/2026' } });
  fireEvent.change(screen.getByLabelText('Intel date to'), { target: { value: '31/03/2026' } });
  fireEvent.click(screen.getByRole('button', { name: 'Deal type' }));
  fireEvent.click(screen.getByRole('checkbox', { name: 'Loan with option' }));
  fireEvent.change(screen.getByLabelText('Minimum salary (£ per week)'), { target: { value: '0' } });
  fireEvent.change(screen.getByLabelText('Maximum salary (£ per week)'), { target: { value: '7500' } });
  fireEvent.change(screen.getByLabelText('Minimum transfer fee (£)'), { target: { value: '500000' } });
  fireEvent.change(screen.getByLabelText('Maximum transfer fee (£)'), { target: { value: '1500000' } });
  expect(props.onFilterChange).not.toHaveBeenCalled();
  fireEvent.click(screen.getByRole('button', { name: 'Apply filters' }));
  const applied = props.onFilterChange.mock.calls[0][0];
  expect(applied).toMatchObject({ intelOnly: true, intelDateFrom: '01/01/2026', intelDateTo: '31/03/2026',
    intelDealTypes: ['loan_with_option'], intelSalaryMin: '0', intelSalaryMax: '7500',
    intelFeeMin: '500000', intelFeeMax: '1500000' });
  rerender(<AdvancedFilters {...props} filters={applied} showFilters={false} />);
  expect(screen.getByRole('button', { name: 'Filters (5)' })).toBeInTheDocument();
  fireEvent.click(screen.getByRole('button', { name: /Remove filter Intel fee/ }));
  expect(props.onFilterChange).toHaveBeenLastCalledWith({ intelFeeMin: '', intelFeeMax: '' });
});

test('Intel ranges reject reversed values and reset clears the Intel draft', () => {
  render(<AdvancedFilters {...props} />);
  fireEvent.change(screen.getByLabelText('Intel date from'), { target: { value: '31/03/2026' } });
  fireEvent.change(screen.getByLabelText('Intel date to'), { target: { value: '01/01/2026' } });
  expect(screen.getByRole('alert')).toHaveTextContent('From must be on or before To');
  expect(screen.getByRole('button', { name: 'Apply filters' })).toBeDisabled();
  fireEvent.click(screen.getByRole('button', { name: 'Reset filters' }));
  expect(screen.getByLabelText('Intel date from')).toHaveValue('');
  expect(screen.getByLabelText('Intel date to')).toHaveValue('');
  expect(screen.getByRole('button', { name: 'Apply filters' })).toBeEnabled();
  expect(props.onClearFilters).toHaveBeenCalled();
});

test('Reference rating uses the form choices and applies a removable multi-select', () => {
  const { rerender } = render(<AdvancedFilters {...props} />);
  fireEvent.click(screen.getByRole('button', { name: 'Reference rating' }));
  for (const name of ['Extremely Positive', 'Positive', 'Mixed', 'Negative', 'Extremely Negative']) {
    expect(screen.getByRole('checkbox', { name })).toBeInTheDocument();
  }
  fireEvent.click(screen.getByRole('checkbox', { name: 'Extremely Positive' }));
  fireEvent.click(screen.getByRole('checkbox', { name: 'Positive' }));
  fireEvent.click(screen.getByRole('button', { name: 'Reference rating' }));
  expect(props.onFilterChange).not.toHaveBeenCalled();
  fireEvent.click(screen.getByRole('button', { name: 'Apply filters' }));
  const applied = props.onFilterChange.mock.calls[0][0];
  expect(applied.intelReferenceRatings).toEqual(['Extremely Positive', 'Positive']);
  rerender(<AdvancedFilters {...props} filters={applied} showFilters={false} />);
  expect(screen.getByRole('button', { name: 'Filters (1)' })).toBeInTheDocument();
  fireEvent.click(screen.getByRole('button', { name: 'Remove filter Reference rating: Extremely Positive, Positive' }));
  expect(props.onFilterChange).toHaveBeenLastCalledWith({ intelReferenceRatings: [] });
});

test('Player Information recommendations are a separate removable multi-select', () => {
  const { rerender } = render(<AdvancedFilters {...props} filters={{...filters, intelReferenceRatings: ['Positive']}} />);
  fireEvent.click(screen.getByRole('button', { name: 'Player Information recommendation' }));
  for (const name of ['Beyond Us', 'Unavailable', 'Discuss Urgently', 'Monitor', 'No Action']) {
    expect(screen.getByRole('checkbox', { name })).toBeInTheDocument();
  }
  fireEvent.click(screen.getByRole('checkbox', { name: 'Discuss Urgently' }));
  fireEvent.click(screen.getByRole('checkbox', { name: 'Monitor' }));
  fireEvent.click(screen.getByRole('button', { name: 'Player Information recommendation' }));
  expect(props.onFilterChange).not.toHaveBeenCalled();
  fireEvent.click(screen.getByRole('button', { name: 'Apply filters' }));
  const applied = props.onFilterChange.mock.calls[0][0];
  expect(applied).toMatchObject({ intelPlayerRecommendations: ['discuss urgently', 'monitor'], intelReferenceRatings: ['Positive'] });
  rerender(<AdvancedFilters {...props} filters={applied} showFilters={false} />);
  expect(screen.getByRole('button', { name: 'Filters (2)' })).toBeInTheDocument();
  fireEvent.click(screen.getByRole('button', { name: 'Remove filter Player Information recommendation: Discuss Urgently, Monitor' }));
  expect(props.onFilterChange).toHaveBeenLastCalledWith({ intelPlayerRecommendations: [] });
});

test('Intel date displays day first for saved filters, new dates, and applied chips', () => {
  const { rerender } = render(<AdvancedFilters {...props} filters={{...filters, intelDateFrom: '2026-12-05'}} />);
  expect(screen.getByLabelText('Intel date from')).toHaveValue('05/12/2026');
  for (const label of ['Intel date from', 'Intel date to']) {
    expect(screen.getByLabelText(label)).toHaveAttribute('placeholder', 'dd/mm/yyyy');
  }
  fireEvent.change(screen.getByLabelText('Intel date to'), { target: { value: '31/02/2027' } });
  expect(screen.getByRole('alert')).toHaveTextContent('valid To date as DD/MM/YYYY');
  expect(screen.getByRole('button', { name: 'Apply filters' })).toBeDisabled();
  fireEvent.change(screen.getByLabelText('Intel date to'), { target: { value: '03/01/2027' } });
  fireEvent.click(screen.getByRole('button', { name: 'Apply filters' }));
  const applied = props.onFilterChange.mock.calls[0][0];
  rerender(<AdvancedFilters {...props} filters={applied} showFilters={false} />);
  expect(screen.getByRole('button', { name: 'Remove filter Intel date: 05/12/2026–03/01/2027' })).toBeInTheDocument();
});

test('the physical range sits with the scores and shows as a removable filter', () => {
  const onFilterChange = jest.fn();
  const { unmount } = render(<AdvancedFilters {...props} onFilterChange={onFilterChange} showFilters filters={{...filters, minPhysicalScore:'100', maxPhysicalScore:'115'}} />);
  expect(screen.getByLabelText('Minimum physical')).toHaveValue(100);
  expect(screen.getByRole('button', {name:'Filters (1)'})).toBeInTheDocument();
  fireEvent.click(screen.getByRole('button', {name:'Remove filter Physical 100–115'}));
  expect(onFilterChange).toHaveBeenCalledWith({minPhysicalScore:'', maxPhysicalScore:''});
  unmount();
  const apply = jest.fn();
  render(<AdvancedFilters {...props} onFilterChange={apply} />);
  fireEvent.change(screen.getByLabelText('Minimum physical'), {target:{value:'108'}});
  fireEvent.click(screen.getByRole('button', {name:'Apply filters'}));
  expect(apply).toHaveBeenCalledWith({...filters, minPhysicalScore:'108'});
});

test('the full filter panel has the physical range beside CAFC Style', () => {
  render(<AdvancedFilters {...props} compact={false} onFilterChange={jest.fn()} />);
  expect(screen.getByText('Physical')).toBeInTheDocument();
  expect(screen.getByLabelText('Maximum physical')).toBeInTheDocument();
});
