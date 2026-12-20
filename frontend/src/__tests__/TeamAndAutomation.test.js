import React from 'react';
import { fireEvent, render, screen } from '@testing-library/react';
import TeamPage from '../pages/TeamPage';
import AutomationSettingsPage from '../pages/AutomationSettingsPage';

const admin = { id: 'admin-1', role: 'admin', email: 'admin@example.test' };
const viewer = { id: 'viewer-1', role: 'viewer', email: 'viewer@example.test' };
const member = {
  id: 'member-1', email: 'employee@example.test', role: 'employee',
  full_name: 'Synthetic Employee', is_active: true, created_at: '2026-12-01T00:00:00Z',
};
const membership = {
  organization_id: 'org-synthetic', role: 'admin',
  managed_team_ids: ['team-a'], member_team_ids: ['team-a'],
  accessible_teams: [{ team_id: 'team-a', scope: 'organization' }],
};
const teamDirectory = { teams: [], memberships: [], writes_enabled: false };

describe('Persistent Team page', () => {
  test('loads organization-scoped membership and admin directory with supported invitation actions', async () => {
    const api = { get: jest.fn(async (path) => {
      if (path === '/teams/my-membership') return membership;
      if (path === '/teams/memberships') return [{ membership_id: 'membership-1', user_id: 'employee-1', ...member, status: 'active' }];
      if (path === '/teams/manage') return teamDirectory;
      if (path === '/teams/invitations' || path === '/teams/workforce') return [];
      throw new Error(`Unexpected endpoint: ${path}`);
    }) };
    render(<TeamPage api={api} currentUser={admin} formatTimestamp={(value) => value || '—'} />);

    expect(await screen.findByText('Organization access')).toBeInTheDocument();
    expect(screen.queryByText('org-synthetic')).not.toBeInTheDocument();
    expect(screen.getByText('Authorized team · organization')).toBeInTheDocument();
    expect(screen.getByText('employee@example.test')).toBeInTheDocument();
    expect(screen.getByText('employee')).toBeInTheDocument();
    expect(screen.getByRole('status')).toHaveTextContent(/team creation and assignment are paused until the reviewed database migration is installed/i);
    expect(screen.getByRole('button', { name: /create invitation/i })).toBeInTheDocument();
    expect(screen.getByLabelText(/role for employee@example.test/i)).toBeInTheDocument();
  });

  test('surfaces malformed directory data and retains the last successful directory', async () => {
    let memberCalls = 0;
    const api = {
      get: jest.fn(async (path) => {
        if (path === '/teams/my-membership') return membership;
        if (path === '/teams/memberships') {
          memberCalls += 1;
          return memberCalls === 1 ? [{ membership_id: 'membership-1', user_id: 'employee-1', ...member, status: 'active' }] : { items: [member] };
        }
        if (path === '/teams/manage') return teamDirectory;
        if (path === '/teams/invitations' || path === '/teams/workforce') return [];
        throw new Error(`Unexpected endpoint: ${path}`);
      }),
    };
    render(<TeamPage api={api} currentUser={admin} />);

    expect(await screen.findByText('employee@example.test')).toBeInTheDocument();
    fireEvent.click(screen.getByRole('button', { name: 'Refresh' }));
    expect(await screen.findByRole('alert')).toHaveTextContent('Organization directory response was invalid.');
    expect(screen.getByText('employee@example.test')).toBeInTheDocument();
  });

  test('viewer sees read-only scope without directory or membership requests', async () => {
    const api = { get: jest.fn() };
    render(<TeamPage api={api} currentUser={viewer} />);

    expect(await screen.findByRole('status')).toHaveTextContent(/read-only organization access/i);
    expect(api.get).not.toHaveBeenCalled();
    expect(screen.queryByRole('button', { name: /invite|add member|register/i })).not.toBeInTheDocument();
  });

  test('shows backend permission errors instead of inventing a directory', async () => {
    const api = {
      get: jest.fn(async (path) => {
        if (path === '/teams/memberships') throw new Error('Administrator access required.');
        if (path === '/teams/my-membership') return membership;
        if (path === '/teams/invitations' || path === '/teams/workforce') return [];
        throw new Error(`Unexpected endpoint: ${path}`);
      }),
    };
    render(<TeamPage api={api} currentUser={admin} />);

    expect(await screen.findByRole('alert')).toHaveTextContent('Administrator access required.');
    expect(screen.queryByText('employee@example.test')).not.toBeInTheDocument();
  });
});

describe('Production automation availability', () => {
  test('reports actual automation gates and exposes the backend-gated discovery controls', async () => {
    const api = {
      get: jest.fn(async (path) => path.endsWith('/status') ? ({
        global_state: { engine_enabled: false, emergency_stopped: false },
        settings: { enabled: false, paused: false, version: 0, daily_execution_budget: 0 },
        jobs: [], worker_enabled: false, action_persistence_enabled: false,
        workflow_persistence_enabled: false, can_manage: true,
      }) : ({ runs: [], history: [] })),
      put: jest.fn().mockResolvedValue({}), post: jest.fn(), patch: jest.fn(), delete: jest.fn(),
    };
    const { container } = render(<AutomationSettingsPage api={api} currentUser={admin} demoMode={false} />);

    expect(screen.getByTestId('production-automation-status')).toHaveTextContent(/Truelancer discovery/i);
    expect(screen.getByTestId('production-automation-status')).toHaveTextContent(/authorized bounded public retrieval through ScraperAPI/i);
    expect(screen.getByRole('button', { name: /Fetch and save listings/i })).toBeDisabled();
    expect(screen.getByTestId('production-automation-status')).toHaveTextContent(/Scheduled agent workflows/i);
    expect(screen.getByTestId('production-automation-status')).toHaveTextContent(/External outreach.*Dispatch disabled/i);
    expect(screen.getByTestId('production-automation-status')).toHaveTextContent(/Qualification rules.*versioned company criteria/i);
    expect(screen.getByTestId('production-automation-status')).toHaveTextContent(/Recurring discovery is not running/i);
    expect(screen.getByTestId('production-automation-status')).not.toHaveTextContent(/awaits marketplace permission/i);
    expect(screen.getByRole('note')).toHaveTextContent(/unattended scheduling remain independently gated/i);
    expect(await screen.findByRole('button', { name: 'Save organization policy' })).toBeInTheDocument();
    expect(container.querySelectorAll('button').length).toBeGreaterThan(0);
    expect(api.get).toHaveBeenCalledWith('/agent/automation/status');
    expect(api.post).not.toHaveBeenCalled();
    expect(api.patch).not.toHaveBeenCalled();
    expect(api.delete).not.toHaveBeenCalled();
  });

  test('submits bounded technology and currency-aware budget filters to the authorized fetch handler', async () => {
    const api = {
      get: jest.fn(async (path) => path.endsWith('/status') ? ({
        global_state: { engine_enabled: false, emergency_stopped: false },
        settings: { enabled: false, paused: false, version: 0, daily_execution_budget: 0 },
        jobs: [], worker_enabled: false, action_persistence_enabled: false,
        workflow_persistence_enabled: false, can_manage: true,
      }) : ({ runs: [], history: [] })),
      put: jest.fn().mockResolvedValue({}), post: jest.fn(), patch: jest.fn(), delete: jest.fn(),
    };
    const onManualFetch = jest.fn();
    render(<AutomationSettingsPage api={api} currentUser={admin} demoMode={false}
      liveDiscoveryEnabled liveDiscoveryMaxPages={2} onManualFetch={onManualFetch} />);

    expect(screen.getByTestId('production-automation-status')).toHaveTextContent(/One-shot ready/i);
    expect(screen.getByTestId('production-automation-status')).toHaveTextContent(/Recurring discovery is not running/i);
    fireEvent.change(screen.getByLabelText('Technology'), { target: { value: 'React' } });
    fireEvent.change(screen.getByLabelText('Minimum budget'), { target: { value: '50000' } });
    fireEvent.change(screen.getByLabelText('Currency'), { target: { value: 'INR' } });
    fireEvent.change(screen.getByLabelText(/Pages/), { target: { value: '2' } });
    fireEvent.click(screen.getByRole('button', { name: /Fetch and save listings/i }));

    expect(onManualFetch).toHaveBeenCalledWith({
      query: 'public freelance listings', max_pages: 2, technology: 'React',
      minimum_budget: 50000, maximum_budget: null, budget_currency: 'INR',
    });
  });
});
