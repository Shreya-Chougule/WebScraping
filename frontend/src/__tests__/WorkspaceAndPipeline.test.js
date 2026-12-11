import React from 'react';
import { fireEvent, render, screen, waitFor } from '@testing-library/react';
import WorkspaceLandingPage from '../pages/WorkspaceLandingPage';
import BusinessModulePage from '../pages/BusinessModulePage';

test('Project Workspace cards are keyboard-operable buttons and navigate to the selected module', () => {
  const onNavigate = jest.fn();
  const visiblePageIds = new Set(['all-projects', 'discovered', 'qualified', 'assignments', 'communications', 'followups', 'deals', 'proposals', 'sources', 'activity']);
  render(<WorkspaceLandingPage kind="projects" onNavigate={onNavigate} visiblePageIds={visiblePageIds} counts={{ 'all-projects': '12 loaded' }} />);
  const allProjects = screen.getByRole('button', { name: 'Open Discovery & All Projects' });
  expect(allProjects).toHaveTextContent('12 loaded');
  fireEvent.click(screen.getByRole('button', { name: 'Open Deal Pipeline' }));
  expect(onNavigate).toHaveBeenCalledWith('deals');
});

test('Deal Pipeline renders backend-defined stages and uses the authorized next-stage route', async () => {
  const deal = { id: 'deal-1', project_id: 'opportunity-1', contact_id: 'contact-1', title: 'Synthetic Web Application', status: 'open', stage: 'NEW', owner_user_id: 'user-admin', next_action: 'Review scope' };
  const stageOrder = ['NEW', 'CONTACTED', 'INTERESTED', 'QUALIFIED', 'DISCOVERY', 'PROPOSAL_IN_PROGRESS', 'NEGOTIATION'];
  const pipeline = { open_stage_order: stageOrder, stages: [...stageOrder.map((stage) => ({ stage, category: 'open' })), { stage: 'WON', category: 'closed' }, { stage: 'LOST', category: 'closed' }, { stage: 'ON_HOLD', category: 'paused' }] };
  const api = {
    get: jest.fn(async (path) => {
      if (path === '/deals') return { deals: [deal], total: 1 };
      if (path === '/contacts') return { contacts: [] };
      if (path === '/deals/pipeline/stages') return pipeline;
      if (path.startsWith('/projects/search')) return [];
      if (path === '/users') return [{ id: 'user-admin', full_name: 'Synthetic Admin' }];
      return {};
    }),
    patch: jest.fn(async (_path, payload) => ({ ...deal, stage: payload.stage })),
    post: jest.fn(async () => ({})),
  };
  render(<BusinessModulePage module="deals" api={api} currentUser={{ id: 'user-admin', role: 'admin' }} demoMode={false} />);

  expect(await screen.findByRole('region', { name: 'Deal pipeline board' })).toBeInTheDocument();
  expect(screen.getByRole('region', { name: 'New stage' })).toBeInTheDocument();
  expect(screen.getByRole('region', { name: 'On Hold stage' })).toBeInTheDocument();
  expect(screen.getByRole('button', { name: 'Advance Synthetic Web Application to Contacted' })).toBeInTheDocument();
  fireEvent.click(screen.getByRole('button', { name: 'Advance Synthetic Web Application to Contacted' }));
  await waitFor(() => expect(api.patch).toHaveBeenCalledWith('/deals/deal-1/stage', { stage: 'CONTACTED' }));
  expect(api.get).toHaveBeenCalledWith('/deals/pipeline/stages');
});
