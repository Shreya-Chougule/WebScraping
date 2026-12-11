import React from 'react';
import { fireEvent, render, screen, waitFor } from '@testing-library/react';
import DiscoveredIntakePage from './DiscoveredIntakePage';

const rows = [
  {
    id: 'intake-relevant', is_private_intake: true, is_assignable: false,
    company_relevance: { status: 'relevant', reasons: ['Service match.'] },
    eligibility_status: 'not_evaluated', qualification_status: 'not_evaluated',
    payload: { title: 'Build a web application', description: 'Develop a booking app.', source_name: 'Truelancer', project_type: 'Web', budget: '1200', currency: 'USD', required_technologies: ['React'], original_url: 'https://www.truelancer.com/freelance-project/test-1' },
  },
  {
    id: 'intake-irrelevant', is_private_intake: true, is_assignable: false,
    company_relevance: { status: 'irrelevant', reasons: ['Academic assignment.'] },
    eligibility_status: 'not_evaluated', qualification_status: 'not_evaluated',
    payload: { title: 'PhD thesis assistance', description: 'Help with a thesis assignment.', source_key: 'truelancer', project_type: 'Other', required_technologies: [] },
  },
  {
    id: 'intake-pending', is_private_intake: true, is_assignable: false,
    company_relevance: { status: 'pending', reasons: ['Evidence is unclear.'] },
    eligibility_status: 'not_evaluated', qualification_status: 'not_evaluated',
    payload: { title: 'Python specialist', description: 'More project details to follow.', source_name: 'Truelancer', project_type: 'Other', required_technologies: ['Python'] },
  },
];

test('lists private intakes and filters relevance independently from qualification', async () => {
  const api = { get: jest.fn().mockResolvedValue({ items: rows }) };
  render(<DiscoveredIntakePage api={api} />);

  expect(await screen.findByText('Build a web application')).toBeInTheDocument();
  expect(screen.getByText('PhD thesis assistance')).toBeInTheDocument();
  expect(screen.getByText('Python specialist')).toBeInTheDocument();
  expect(screen.getAllByText('Not evaluated').filter((element) => element.tagName === 'DD')).toHaveLength(6);
  expect(screen.getAllByText('Private review intake · not assignable')).toHaveLength(3);

  fireEvent.change(screen.getByLabelText('Company relevance'), { target: { value: 'irrelevant' } });
  expect(screen.getByText('PhD thesis assistance')).toBeInTheDocument();
  expect(screen.queryByText('Build a web application')).not.toBeInTheDocument();
  expect(screen.queryByText('Python specialist')).not.toBeInTheDocument();
  expect(api.get).toHaveBeenCalledWith('/platforms/intakes');
});

test('demo mode does not call the persistent intake API', async () => {
  const api = { get: jest.fn() };
  render(<DiscoveredIntakePage api={api} demoMode />);
  await waitFor(() => expect(screen.getByText(/isolated from persistent organization intake/i)).toBeInTheDocument());
  expect(api.get).not.toHaveBeenCalled();
});

test('Admin manual intake uses the organization-scoped API and confirms persisted IDs', async () => {
  const api = {
    get: jest.fn().mockResolvedValue({ items: [rows[0]] }),
    post: jest.fn().mockResolvedValue({ manual_intake_ids: ['intake-new'], skipped_invalid: 0, review_status: 'pending_review' }),
  };
  render(<DiscoveredIntakePage api={api} currentUser={{ role: 'admin' }} />);
  fireEvent.change(await screen.findByLabelText('Project title'), { target: { value: 'Manual listing' } });
  fireEvent.change(screen.getByLabelText('Original listing URL'), { target: { value: 'https://www.truelancer.com/freelance-project/manual-listing' } });
  fireEvent.change(screen.getByLabelText('Description'), { target: { value: 'A synthetic listing for manual intake testing.' } });
  fireEvent.click(screen.getByRole('button', { name: 'Save to private review' }));

  expect(await screen.findByRole('status')).toHaveTextContent('1 listing persisted to private review intake');
  expect(api.post).toHaveBeenCalledWith('/platforms/truelancer/manual-ingest', {
    opportunities: [{ title: 'Manual listing', original_url: 'https://www.truelancer.com/freelance-project/manual-listing', description: 'A synthetic listing for manual intake testing.' }],
  });
  expect(api.get).toHaveBeenCalledTimes(2);
});
