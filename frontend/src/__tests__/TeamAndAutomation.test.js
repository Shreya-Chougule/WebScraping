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

    expect(await screen.findByText('org-synthetic')).toBeInTheDocument();
    expect(screen.getByText('team-a · organization')).toBeInTheDocument();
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
  test('reports restricted capabilities and exposes no production mutation controls', () => {
    const api = { get: jest.fn(), post: jest.fn(), patch: jest.fn(), delete: jest.fn() };
    const { container } = render(<AutomationSettingsPage api={api} currentUser={admin} demoMode={false} />);

    expect(screen.getByTestId('production-automation-status')).toHaveTextContent(/Truelancer discovery/i);
    expect(screen.getByTestId('production-automation-status')).toHaveTextContent(/ScraperAPI technical support is confirmed/i);
    expect(screen.getByTestId('production-automation-status')).toHaveTextContent(/marketplace permission.*pending/i);
    expect(screen.getByTestId('production-automation-status')).toHaveTextContent(/Scheduler.*Execution disabled/i);
    expect(screen.getByTestId('production-automation-status')).toHaveTextContent(/External outreach.*Dispatch disabled/i);
    expect(screen.getByTestId('production-automation-status')).toHaveTextContent(/Qualification writes/i);
    expect(screen.getByRole('note')).toHaveTextContent(/remain unavailable/i);
    expect(container.querySelectorAll('button')).toHaveLength(0);
    expect(api.get).not.toHaveBeenCalled();
    expect(api.post).not.toHaveBeenCalled();
    expect(api.patch).not.toHaveBeenCalled();
    expect(api.delete).not.toHaveBeenCalled();
  });
});
