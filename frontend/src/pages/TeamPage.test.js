import React from 'react';
import { fireEvent, render, screen, waitFor, within } from '@testing-library/react';
import TeamPage from './TeamPage';

function adminApi() {
  return {
    get: jest.fn(async (path) => {
      if (path === '/teams/my-membership') return { organization_id: 'org-a', role: 'admin', managed_team_ids: [], member_team_ids: [], accessible_teams: [] };
      if (path === '/teams/memberships') return [{ membership_id: 'mem-1', user_id: 'user-1', email: 'employee@example.test', full_name: 'Employee', role: 'employee', status: 'active' }];
      if (path === '/teams/invitations') return [];
      if (path === '/teams/workforce') return [{ user_id: 'user-1', email: 'employee@example.test', full_name: 'Employee', availability: 'unavailable', capacity: 4, current_workload: 2 }];
      if (path === '/teams/manage') return { teams: [], memberships: [], writes_enabled: false };
      throw new Error(`Unexpected GET ${path}`);
    }),
    post: jest.fn(async () => ({ id: 'invite-1', invitation_token: 'a'.repeat(43) })),
    patch: jest.fn(async () => ({ membership_id: 'mem-1', role: 'team_manager', status: 'active' })),
    put: jest.fn(async () => ({ user_id: 'user-1', availability: 'available', capacity: 5, current_workload: 2 })),
    delete: jest.fn(async () => ({ status: 'revoked' })),
  };
}

test('Admin can create a manual invitation without an email-send action', async () => {
  const api = adminApi();
  render(<TeamPage api={api} currentUser={{ role: 'admin' }} formatTimestamp={() => 'date'} />);

  fireEvent.change(await screen.findByLabelText('Email address'), { target: { value: 'new@example.test' } });
  expect(screen.queryByRole('option', { name: 'Team Manager' })).not.toBeInTheDocument();
  fireEvent.change(screen.getByLabelText('Organization role'), { target: { value: 'viewer' } });
  fireEvent.click(screen.getByRole('button', { name: 'Create invitation' }));

  await waitFor(() => expect(api.post).toHaveBeenCalledWith('/teams/invitations', {
    email: 'new@example.test', role: 'viewer',
  }));
  expect(await screen.findByText(/email delivery was not confirmed/i)).toBeInTheDocument();
  expect(screen.getByLabelText('One-time invitation link')).toHaveValue(`${window.location.origin}/#invite=${'a'.repeat(43)}`);
});

function persistentTeamApi({ teamManagerInvitationsEnabled = false, multiAdminEnabled = false, invitationEmailAvailable = false } = {}) {
  const directory = {
    teams: [{ id: 'team-1', name: 'Engineering', status: 'active' }],
    memberships: [],
    writes_enabled: true,
    team_manager_invitations_enabled: teamManagerInvitationsEnabled,
    multi_admin_enabled: multiAdminEnabled,
    invitation_email_available: invitationEmailAvailable,
  };
  const member = { membership_id: 'membership-1', user_id: 'user-1', email: 'employee@example.test', full_name: 'Employee', role: 'employee', status: 'active' };
  return {
    get: jest.fn(async (path) => {
      if (path === '/teams/my-membership') return { organization_id: 'org-1', role: 'admin', managed_team_ids: [], member_team_ids: [], accessible_teams: [] };
      if (path === '/teams/memberships') return [member];
      if (path === '/teams/invitations' || path === '/teams/workforce') return [];
      if (path === '/teams/manage') return directory;
      throw new Error(`Unexpected GET ${path}`);
    }),
    post: jest.fn(async (path) => {
      if (path === '/teams/teams') return { team_id: 'team-2', name: 'Research', status: 'active' };
      return { id: 'invite-1', invitation_token: 'a'.repeat(43) };
    }),
    put: jest.fn(async (_path, body) => ({ status: body.status })),
    patch: jest.fn(async () => ({})),
    delete: jest.fn(async () => ({})),
  };
}

test('Admin can issue a Team Manager invitation bound to a selected active team when enabled', async () => {
  const api = persistentTeamApi({ teamManagerInvitationsEnabled: true });
  render(<TeamPage api={api} currentUser={{ role: 'admin' }} formatTimestamp={() => 'date'} />);

  fireEvent.change(await screen.findByLabelText('Email address'), { target: { value: 'manager@example.test' } });
  fireEvent.change(screen.getByLabelText('Organization role'), { target: { value: 'team_manager' } });
  fireEvent.change(await screen.findByLabelText('Managed team'), { target: { value: 'team-1' } });
  fireEvent.click(screen.getByRole('button', { name: 'Create invitation' }));

  await waitFor(() => expect(api.post).toHaveBeenCalledWith('/teams/invitations', {
    email: 'manager@example.test', role: 'team_manager', team_id: 'team-1',
  }));
  expect(await screen.findByText(/email delivery was not confirmed/i)).toBeInTheDocument();
});

test('Admin role invitation is available only when the backend advertises reviewed multi-Admin support', async () => {
  const api = persistentTeamApi({ multiAdminEnabled: true });
  render(<TeamPage api={api} currentUser={{ role: 'admin' }} />);
  fireEvent.change(await screen.findByLabelText('Email address'), { target: { value: 'admin@example.test' } });
  const role = screen.getByLabelText('Organization role');
  expect(within(role).getByRole('option', { name: 'Admin' })).toBeInTheDocument();
  fireEvent.change(role, { target: { value: 'admin' } });
  fireEvent.click(screen.getByRole('button', { name: 'Create invitation' }));
  await waitFor(() => expect(api.post).toHaveBeenCalledWith('/teams/invitations', {
    email: 'admin@example.test', role: 'admin',
  }));
});

test('Admin role changes are exposed only after migration capability confirmation', async () => {
  const api = persistentTeamApi({ multiAdminEnabled: true });
  const member = { membership_id: 'membership-1', user_id: 'user-1', email: 'employee@example.test', full_name: 'Employee', role: 'employee', status: 'active' };
  api.get.mockImplementation(async (path) => {
    if (path === '/teams/my-membership') return { organization_id: 'org-1', role: 'admin', managed_team_ids: [], member_team_ids: [], accessible_teams: [] };
    if (path === '/teams/memberships') return [member];
    if (path === '/teams/invitations' || path === '/teams/workforce') return [];
    if (path === '/teams/manage') return { teams: [], memberships: [], writes_enabled: false, multi_admin_enabled: true };
    throw new Error(`Unexpected GET ${path}`);
  });
  render(<TeamPage api={api} currentUser={{ role: 'admin' }} />);
  const role = await screen.findByLabelText('Role for employee@example.test');
  expect(within(role).getByRole('option', { name: 'Admin' })).toBeInTheDocument();
  fireEvent.change(role, { target: { value: 'admin' } });
  fireEvent.click(within(role.closest('tr')).getByRole('button', { name: 'Save' }));
  await waitFor(() => expect(api.patch).toHaveBeenCalledWith('/teams/memberships/membership-1', {
    role: 'admin', status: 'active',
  }));
});

test('Admin can change a non-Admin membership only to a role with supported access', async () => {
  const api = adminApi();
  render(<TeamPage api={api} currentUser={{ role: 'admin' }} formatTimestamp={() => 'date'} />);

  const role = await screen.findByLabelText('Role for employee@example.test');
  expect(within(role).queryByRole('option', { name: 'Team Manager' })).not.toBeInTheDocument();
  fireEvent.change(role, { target: { value: 'viewer' } });
  fireEvent.click(within(role.closest('tr')).getByRole('button', { name: 'Save' }));

  await waitFor(() => expect(api.patch).toHaveBeenCalledWith('/teams/memberships/mem-1', {
    role: 'viewer', status: 'active',
  }));
});

test('Admin can update availability and capacity without lowering below current workload', async () => {
  const api = adminApi();
  render(<TeamPage api={api} currentUser={{ role: 'admin' }} />);
  fireEvent.change(await screen.findByLabelText('Availability for employee@example.test'), { target: { value: 'available' } });
  fireEvent.change(screen.getByLabelText('Capacity for employee@example.test'), { target: { value: '5' } });
  const capacityInput = screen.getByLabelText('Capacity for employee@example.test');
  fireEvent.click(within(capacityInput.closest('tr')).getByRole('button', { name: 'Save' }));
  await waitFor(() => expect(api.put).toHaveBeenCalledWith('/teams/workforce/user-1', { availability: 'available', capacity: 5 }));
});

test('Admin can update verified skills through the migration-gated workforce API', async () => {
  const api = adminApi();
  api.get.mockImplementation(async (path) => {
    if (path === '/teams/my-membership') return { organization_id: 'org-a', role: 'admin', managed_team_ids: [], member_team_ids: [], accessible_teams: [] };
    if (path === '/teams/memberships') return [{ membership_id: 'mem-1', user_id: 'user-1', email: 'employee@example.test', full_name: 'Employee', role: 'employee', status: 'active' }];
    if (path === '/teams/invitations') return [];
    if (path === '/teams/workforce') return [{ user_id: 'user-1', email: 'employee@example.test', full_name: 'Employee', availability: 'available', capacity: 4, current_workload: 1, skills: ['Python'], skills_enabled: true }];
    if (path === '/teams/manage') return { teams: [], memberships: [], writes_enabled: false };
    throw new Error(`Unexpected GET ${path}`);
  });

  render(<TeamPage api={api} currentUser={{ role: 'admin' }} />);
  expect(await screen.findByText('Python', { selector: '.skill-tag' })).toBeInTheDocument();
  expect(screen.getByRole('progressbar', { name: 'Workload for Employee' })).toHaveAttribute('max', '4');
  expect(screen.getByText('1 of 4 assignments')).toBeInTheDocument();
  const input = await screen.findByLabelText('Comma-separated verified skills for employee@example.test');
  fireEvent.change(input, { target: { value: 'Python, React' } });
  fireEvent.click(screen.getByRole('button', { name: 'Save skills' }));
  await waitFor(() => expect(api.put).toHaveBeenCalledWith('/teams/workforce/user-1', {
    availability: 'available', capacity: 4, skills: ['Python', 'React'],
  }));
  expect(await screen.findByText(/availability, capacity and verified skills updated/i)).toBeInTheDocument();
});

test('Team Manager receives only the managed-team workforce view and can update an employee profile', async () => {
  const api = adminApi();
  api.get.mockImplementation(async (path) => {
    if (path === '/teams/my-membership') return { organization_id: 'org-a', role: 'team_manager', managed_team_ids: ['team-a'], member_team_ids: [], accessible_teams: [] };
    if (path === '/teams/workforce') return [{ user_id: 'employee-a', email: 'a@example.test', full_name: 'Employee A', availability: 'available', capacity: 3, current_workload: 1, skills: ['React'], skills_enabled: true }];
    throw new Error(`Unexpected GET ${path}`);
  });
  render(<TeamPage api={api} currentUser={{ role: 'team_manager' }} />);

  expect(await screen.findByText(/Only active employees in your managed teams are returned/i)).toBeInTheDocument();
  expect(await screen.findByText('Employee A')).toBeInTheDocument();
  expect(api.get).not.toHaveBeenCalledWith('/teams/memberships');
  expect(api.get).not.toHaveBeenCalledWith('/teams/invitations');
  fireEvent.change(screen.getByLabelText('Availability for a@example.test'), { target: { value: 'unavailable' } });
  expect(screen.getByLabelText('Availability for a@example.test')).toHaveValue('unavailable');
  expect(screen.getByRole('button', { name: 'Save' })).toBeEnabled();
  fireEvent.click(screen.getByRole('button', { name: 'Save' }));
  await waitFor(() => expect(api.put).toHaveBeenCalledWith('/teams/workforce/employee-a', { availability: 'unavailable', capacity: 3 }));
});

test('Viewer sees read-only membership scope and no organization mutation controls', async () => {
  const api = adminApi();
  render(<TeamPage api={api} currentUser={{ role: 'viewer' }} />);

  expect(await screen.findByText(/Viewer accounts have read-only organization access/i)).toBeInTheDocument();
  expect(screen.queryByRole('button', { name: 'Create invitation' })).not.toBeInTheDocument();
  expect(api.get).not.toHaveBeenCalledWith('/teams/memberships');
  expect(api.get).not.toHaveBeenCalledWith('/teams/invitations');
});

test('Admin can create a persistent organization team and sees the confirmed result', async () => {
  const api = persistentTeamApi();
  render(<TeamPage api={api} currentUser={{ role: 'admin' }} />);
  fireEvent.change(await screen.findByLabelText('Team name'), { target: { value: 'Research' } });
  fireEvent.click(screen.getByRole('button', { name: 'Create team' }));
  await waitFor(() => expect(api.post).toHaveBeenCalledWith('/teams/teams', { name: 'Research' }));
  expect(await screen.findByText('Team Research is ready.')).toBeInTheDocument();
});

test('Admin can assign an eligible organization member to a persistent team', async () => {
  const api = persistentTeamApi();
  render(<TeamPage api={api} currentUser={{ role: 'admin' }} />);
  const memberPicker = await screen.findByLabelText('Member for Engineering');
  fireEvent.change(memberPicker, { target: { value: 'user-1' } });
  fireEvent.click(screen.getByRole('button', { name: 'Assign' }));
  await waitFor(() => expect(api.put).toHaveBeenCalledWith(
    '/teams/teams/team-1/members/user-1', { status: 'active' },
  ));
});
