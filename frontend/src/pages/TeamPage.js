import React, { useCallback, useEffect, useMemo, useState } from 'react';
import useBusinessDataRefresh from '../hooks/useBusinessDataRefresh';
import { EmptyState, LoadingState, StatusBanner } from '../components/FeedbackStates';
import KeyboardScrollableTable from '../components/KeyboardScrollableTable';
import { expectArrayResponse } from '../services/responseValidation';

/**
 * Isolated local-demo view. Production account management uses persistent
 * organization-scoped endpoints in PersistentTeamWorkspace below.
 */
function DemoTeamPage({ api, isAdmin, formatTimestamp, demoMode = false }) {
  const [users, setUsers] = useState([]);
  const [loading, setLoading] = useState(false);
  const [error, setError] = useState('');
  const [successMessage, setSuccessMessage] = useState('');
  const [searchQuery, setSearchQuery] = useState('');
  const [roleFilter, setRoleFilter] = useState('all');
  const [createFormOpen, setCreateFormOpen] = useState(false);
  const [creating, setCreating] = useState(false);
  const [formError, setFormError] = useState('');
  const [newFullName, setNewFullName] = useState('');
  const [newEmail, setNewEmail] = useState('');
  const [newPassword, setNewPassword] = useState('');
  const [confirmPassword, setConfirmPassword] = useState('');
  const [editingUserId, setEditingUserId] = useState('');
  const [draftRole, setDraftRole] = useState('viewer');
  const [membership, setMembership] = useState(null);
  const [teamAccess, setTeamAccess] = useState('');

  const loadUsers = useCallback(async () => {
    if (demoMode) {
      setLoading(true);
      setError('');
      try {
        setMembership(await api.get('/teams/my-membership'));
        return true;
      } catch (err) {
        setError(err.message || 'Team membership is unavailable.');
        return false;
      } finally {
        setLoading(false);
      }
    }
    if (!isAdmin) {
      setUsers([]);
      setError('');
      return false;
    }

    setLoading(true);
    setError('');
    try {
      const data = await api.get('/users');
      setUsers(expectArrayResponse(data, '/users'));
      return true;
    } catch (err) {
      console.error('Error fetching team users:', err);
      setError(err.message || 'Unable to load team users.');
      return false;
    } finally {
      setLoading(false);
    }
  }, [api, isAdmin, demoMode]);

  useEffect(() => {
    loadUsers();
  }, [loadUsers]);

  const filteredUsers = useMemo(() => {
    const normalizedQuery = searchQuery.trim().toLowerCase();
    return users.filter((user) => {
      const matchesRole = roleFilter === 'all' || (user.role || 'viewer').toLowerCase() === roleFilter;
      if (!matchesRole) return false;
      if (!normalizedQuery) return true;
      return [user.full_name, user.email, user.role]
        .some((value) => String(value || '').toLowerCase().includes(normalizedQuery));
    });
  }, [users, searchQuery, roleFilter]);

  if (demoMode) {
    return <section className="panel" aria-label="Synthetic team membership">
      <div className="panel-header"><h2 className="panel-title">Team Membership</h2><span className="badge badge-info">Local demo</span></div>
      <StatusBanner type="error" message={error} />
      {loading ? <LoadingState message="Loading verified synthetic membership..." /> : membership ? <>
        <p>Organization access: <strong>Verified for this signed-in account</strong></p>
        <p>Role: <strong>{membership.role}</strong></p>
        <p>Managed teams: {membership.managed_team_ids?.length || 'None'}</p>
        <p>Member teams: {membership.member_team_ids?.length || 'None'}</p>
        <p>Organization teams: {membership.organization_team_ids?.length || 'None'}</p>
        {membership.accessible_teams.map((team) => <div key={team.team_id} className="business-record">
          <strong>Authorized team scope</strong><span>{team.scope.replaceAll('_', ' ')}</span>
          <button type="button" className="secondary-btn" onClick={async () => {
            try { const result = await api.get(`/teams/access-check/${encodeURIComponent(team.team_id)}`); setTeamAccess(`Access allowed (${result.scope}).`); }
            catch (err) { setTeamAccess(err.message || 'Access denied.'); }
          }}>Check access</button>
        </div>)}
        {teamAccess && <p role="status">{teamAccess}</p>}
        <p role="note">The local demo team view is read-only. Persistent membership controls are available only in the authenticated application.</p>
      </> : <p role="status">No membership returned.</p>}
    </section>;
  }

  const handleCreateUser = async (event) => {
    event.preventDefault();
    setFormError('');
    setSuccessMessage('');

    if (newPassword !== confirmPassword) {
      setFormError('Passwords do not match.');
      return;
    }

    setCreating(true);
    try {
      const result = await api.post('/auth/register', {
        full_name: newFullName.trim() || undefined,
        email: newEmail.trim(),
        password: newPassword,
      }, { token: '', skipAuthErrorHandler: true });

      const createdEmail = result?.user?.email || newEmail.trim();
      setSuccessMessage(`${createdEmail} was registered with the viewer role.`);
      setNewFullName('');
      setNewEmail('');
      setNewPassword('');
      setConfirmPassword('');
      setCreateFormOpen(false);
      await loadUsers();
    } catch (err) {
      console.error('Error creating team member:', err);
      setFormError(err.message || 'Unable to create this team member.');
    } finally {
      setCreating(false);
    }
  };

  if (!isAdmin) {
    return (
      <section className="panel" aria-label="Team access restricted">
        <div className="panel-header">
          <h3 className="panel-title">Team Management</h3>
          <span className="badge badge-info">Admin Only</span>
        </div>
        <div className="error-banner" role="alert">
          <span>
            Permission required: Administrator privileges are required to view system users
            and team roles. You are currently signed in with Viewer access.
          </span>
        </div>
        <p className="muted-text" style={{ marginTop: 12 }}>
          Contact an administrator if you need elevated permissions to review user accounts.
        </p>
      </section>
    );
  }

  return (
    <section className="panel team-management" aria-label="Team Management">
      <div className="panel-header team-heading">
        <div>
          <h3 className="panel-title">
            Team Members
            <span className="count-badge">{filteredUsers.length}</span>
          </h3>
          <p className="muted-text">
            Directory from <code>GET /users</code>. Account status is not included in the current API response.
          </p>
        </div>
        <div className="team-header-actions">
          <button
            type="button"
            className="secondary-btn"
            onClick={() => {
              setSuccessMessage('');
              loadUsers();
            }}
            disabled={loading}
          >
            {loading ? 'Refreshing...' : 'Refresh Users'}
          </button>
          <button
            type="button"
            className="primary-btn"
            onClick={() => {
              setCreateFormOpen((open) => !open);
              setFormError('');
              setSuccessMessage('');
            }}
          >
            {createFormOpen ? 'Cancel' : 'Add Team Member'}
          </button>
        </div>
      </div>

      <StatusBanner
        type="error"
        message={error ? `${error}${users.length ? ' Previously loaded users are retained and may be stale.' : ''}` : ''}
        onDismiss={() => setError('')}
      />
      <StatusBanner
        type="success"
        message={successMessage}
        onDismiss={() => setSuccessMessage('')}
      />

      {createFormOpen && (
        <form className="team-create-form" onSubmit={handleCreateUser}>
          <div className="team-form-heading">
            <div>
              <h4>Create Team Member</h4>
              <p className="muted-text">The current registration API creates accounts with the viewer role.</p>
            </div>
          </div>
          <StatusBanner type="error" message={formError} />
          <div className="team-form-grid">
            <div className="form-group">
              <label htmlFor="team-new-name">Name</label>
              <input
                id="team-new-name"
                autoComplete="name"
                value={newFullName}
                onChange={(event) => setNewFullName(event.target.value)}
                placeholder="Full name"
              />
            </div>
            <div className="form-group">
              <label htmlFor="team-new-email">Email</label>
              <input
                id="team-new-email"
                type="email"
                autoComplete="email"
                required
                value={newEmail}
                onChange={(event) => setNewEmail(event.target.value)}
                placeholder="name@example.com"
              />
            </div>
            <div className="form-group">
              <label htmlFor="team-new-password">Set password</label>
              <input
                id="team-new-password"
                type="password"
                autoComplete="new-password"
                minLength={6}
                required
                value={newPassword}
                onChange={(event) => setNewPassword(event.target.value)}
              />
            </div>
            <div className="form-group">
              <label htmlFor="team-confirm-password">Confirm password</label>
              <input
                id="team-confirm-password"
                type="password"
                autoComplete="new-password"
                minLength={6}
                required
                value={confirmPassword}
                onChange={(event) => setConfirmPassword(event.target.value)}
              />
            </div>
          </div>
          <div className="team-form-actions">
            <button type="submit" className="primary-btn" disabled={creating}>
              {creating ? 'Creating...' : 'Create Viewer Account'}
            </button>
          </div>
        </form>
      )}

      <div className="team-filters">
        <div className="form-group">
          <label htmlFor="teamUserSearch">Search team members</label>
          <input
            id="teamUserSearch"
            type="search"
            placeholder="Search by name or email..."
            value={searchQuery}
            onChange={(event) => setSearchQuery(event.target.value)}
          />
        </div>
        <div className="form-group">
          <label htmlFor="teamRoleFilter">Filter by role</label>
          <select
            id="teamRoleFilter"
            value={roleFilter}
            onChange={(event) => setRoleFilter(event.target.value)}
          >
            <option value="all">All roles</option>
            <option value="admin">Admin</option>
            <option value="viewer">Viewer</option>
          </select>
        </div>
      </div>

      {loading && users.length === 0 ? (
        <LoadingState message="Loading team members..." />
      ) : error && users.length === 0 ? null : filteredUsers.length === 0 ? (
        <EmptyState
          message={users.length === 0 ? 'No user accounts were returned by the server.' : 'No team members match these filters.'}
          actionLabel={searchQuery || roleFilter !== 'all' ? 'Clear Filters' : undefined}
          onAction={searchQuery || roleFilter !== 'all' ? () => {
            setSearchQuery('');
            setRoleFilter('all');
          } : undefined}
        />
      ) : (
        <KeyboardScrollableTable className="data-table-wrap team-table-wrap" label="Team accounts table; horizontally scroll to view all columns">
          <table className="data-table team-table">
            <thead>
              <tr>
                <th scope="col">Name</th>
                <th scope="col">Email</th>
                <th scope="col">Role</th>
                <th scope="col">Account Status</th>
                <th scope="col">Created</th>
                <th scope="col">Management</th>
              </tr>
            </thead>
            <tbody>
              {filteredUsers.map((user) => {
                const roleVal = (user.role || 'viewer').toLowerCase();
                const hasAccountStatus = typeof user.is_active === 'boolean';
                const statusLabel = hasAccountStatus ? (user.is_active ? 'Active' : 'Inactive') : 'Not provided';
                return (
                  <React.Fragment key={user.id || user.email}>
                    <tr>
                      <td>{user.full_name || 'Not specified'}</td>
                      <td>{user.email}</td>
                      <td><span className={`role-badge ${roleVal}`}>{roleVal}</span></td>
                      <td>
                        <span className={`badge ${hasAccountStatus ? (user.is_active ? 'badge-success' : 'badge-neutral') : 'badge-neutral'}`}>
                          {statusLabel}
                        </span>
                      </td>
                      <td>{formatTimestamp(user.created_at)}</td>
                      <td>
                        <div className="team-row-actions">
                          <button
                            type="button"
                            className="secondary-btn"
                            aria-label={`Edit role for ${user.email}`}
                            onClick={() => {
                              setEditingUserId((current) => current === user.id ? '' : user.id);
                              setDraftRole(roleVal);
                            }}
                          >
                            {editingUserId === user.id ? 'Close role editor' : 'Edit role'}
                          </button>
                          <button
                            type="button"
                            className="secondary-btn"
                            disabled
                            title="The backend does not provide an account status update endpoint."
                            aria-label={`Activate ${user.email} unavailable`}
                          >
                            Activate
                          </button>
                          <button
                            type="button"
                            className="secondary-btn"
                            disabled
                            title="The backend does not provide an account status update endpoint."
                            aria-label={`Deactivate ${user.email} unavailable`}
                          >
                            Deactivate
                          </button>
                        </div>
                      </td>
                    </tr>
                    {editingUserId === user.id && (
                      <tr className="team-role-editor-row">
                        <td colSpan="6">
                          <div className="team-role-editor">
                            <label htmlFor={`role-${user.id}`}>Role for {user.email}</label>
                            <select
                              id={`role-${user.id}`}
                              value={draftRole}
                              onChange={(event) => setDraftRole(event.target.value)}
                            >
                              <option value="admin">Admin</option>
                              <option value="viewer">Viewer</option>
                            </select>
                            <button type="button" className="primary-btn" disabled title="The backend does not provide a role update endpoint.">
                              Save role unavailable
                            </button>
                            <p className="muted-text">Role changes cannot be saved: the backend currently exposes only <code>GET /users</code>.</p>
                          </div>
                        </td>
                      </tr>
                    )}
                  </React.Fragment>
                );
              })}
            </tbody>
          </table>
        </KeyboardScrollableTable>
      )}
    </section>
  );
}

function PersistentTeamWorkspace({ api, currentUser, formatTimestamp }) {
  const [membership, setMembership] = useState(null);
  const [members, setMembers] = useState([]);
  const [invitations, setInvitations] = useState([]);
  const [workforce, setWorkforce] = useState([]);
  const [teams, setTeams] = useState([]);
  const [teamAssignments, setTeamAssignments] = useState([]);
  const [teamWritesEnabled, setTeamWritesEnabled] = useState(false);
  const [teamManagerInvitationsEnabled, setTeamManagerInvitationsEnabled] = useState(false);
  const [multiAdminEnabled, setMultiAdminEnabled] = useState(false);
  const [invitationEmailAvailable, setInvitationEmailAvailable] = useState(false);
  const [teamSelections, setTeamSelections] = useState({});
  const [loading, setLoading] = useState(true);
  const [busyId, setBusyId] = useState('');
  const [error, setError] = useState('');
  const [notice, setNotice] = useState('');
  const [inviteEmail, setInviteEmail] = useState('');
  const [inviteRole, setInviteRole] = useState('employee');
  const [inviteTeamId, setInviteTeamId] = useState('');
  const [inviteLink, setInviteLink] = useState('');
  const [teamName, setTeamName] = useState('');
  const admin = currentUser?.role === 'admin';
  const teamManager = currentUser?.role === 'team_manager';
  const canManageWorkforce = admin || teamManager;

  const refresh = useCallback(async () => {
    setLoading(true); setError('');
    try {
      const memberResult = currentUser?.role === 'viewer' ? null : await api.get('/teams/my-membership');
      if (memberResult && (typeof memberResult !== 'object' || Array.isArray(memberResult))) {
        throw new Error('Organization membership response was invalid.');
      }
      let nextMembers = [];
      let nextInvitations = [];
      let nextWorkforce = [];
      let nextTeams = [];
      let nextTeamAssignments = [];
      let nextTeamWritesEnabled = false;
      let nextTeamManagerInvitationsEnabled = false;
      let nextMultiAdminEnabled = false;
      let nextInvitationEmailAvailable = false;
      if (admin) {
        const [membershipRows, invitationRows, workforceRows, teamDirectory] = await Promise.all([
          api.get('/teams/memberships'),
          api.get('/teams/invitations'),
          api.get('/teams/workforce'),
          api.get('/teams/manage'),
        ]);
        if (!Array.isArray(membershipRows) || !Array.isArray(invitationRows) || !Array.isArray(workforceRows)
            || !teamDirectory || !Array.isArray(teamDirectory.teams) || !Array.isArray(teamDirectory.memberships)) {
          throw new Error('Organization directory response was invalid.');
        }
        nextMembers = membershipRows;
        nextInvitations = invitationRows;
        nextWorkforce = workforceRows;
        nextTeams = teamDirectory.teams;
        nextTeamAssignments = teamDirectory.memberships;
        nextTeamWritesEnabled = teamDirectory.writes_enabled === true;
        nextTeamManagerInvitationsEnabled = teamDirectory.team_manager_invitations_enabled === true;
        nextMultiAdminEnabled = teamDirectory.multi_admin_enabled === true;
        nextInvitationEmailAvailable = teamDirectory.invitation_email_available === true;
      } else if (teamManager) {
        const workforceRows = await api.get('/teams/workforce');
        if (!Array.isArray(workforceRows)) throw new Error('Managed-team workforce response was invalid.');
        nextWorkforce = workforceRows;
      }
      setMembership(memberResult);
      setMembers(nextMembers);
      setInvitations(nextInvitations);
      setWorkforce(nextWorkforce);
      setTeams(nextTeams);
      setTeamAssignments(nextTeamAssignments);
      setTeamWritesEnabled(nextTeamWritesEnabled);
      setTeamManagerInvitationsEnabled(nextTeamManagerInvitationsEnabled);
      setMultiAdminEnabled(nextMultiAdminEnabled);
      setInvitationEmailAvailable(nextInvitationEmailAvailable);
    } catch (requestError) {
      setError(requestError?.message || 'Organization membership is unavailable.');
    } finally { setLoading(false); }
  }, [api, admin, teamManager, currentUser?.role]);

  useEffect(() => { refresh(); }, [refresh]);
  useBusinessDataRefresh(refresh, ['team', 'assignments', 'dashboard']);

  const createInvitation = async (event) => {
    event.preventDefault();
    setBusyId('new-invitation'); setError(''); setNotice(''); setInviteLink('');
    try {
      const result = await api.post('/teams/invitations', {
        email: inviteEmail.trim(), role: inviteRole,
        ...(inviteRole === 'team_manager' ? { team_id: inviteTeamId } : {}),
      });
      if (!result?.invitation_token || !result?.id) throw new Error('The server did not return a usable invitation link.');
      setInviteLink(`${window.location.origin}/#invite=${encodeURIComponent(result.invitation_token)}`);
      setInviteEmail('');
      setInviteTeamId('');
      setNotice(result.delivery === 'accepted'
        ? 'The invitation email was accepted by the provider. Inbox delivery is not yet confirmed. The one-time link is also available as a fallback.'
        : 'The invitation was created, but email delivery was not confirmed. Copy the one-time link and share it privately.');
      await refresh();
    } catch (requestError) {
      setError(requestError?.message || 'The invitation could not be created.');
    } finally { setBusyId(''); }
  };

  const retryInvitationEmail = async (invitation) => {
    setBusyId(invitation.id); setError(''); setNotice(''); setInviteLink('');
    try {
      const result = await api.post(`/teams/invitations/${encodeURIComponent(invitation.id)}/retry-email`);
      if (!result?.invitation_token || !result?.id) throw new Error('The server did not confirm the invitation retry.');
      setInviteLink(`${window.location.origin}/#invite=${encodeURIComponent(result.invitation_token)}`);
      setNotice(result.delivery === 'accepted'
        ? 'The replacement invitation email was accepted by the provider. Inbox delivery is not yet confirmed.'
        : 'Email delivery was not confirmed. Copy the replacement one-time link; the previous link has been invalidated.');
      await refresh();
    } catch (requestError) {
      setError(requestError?.message || 'Invitation email could not be retried.');
    } finally { setBusyId(''); }
  };

  const updateMembership = async (member, role, status) => {
    setBusyId(member.membership_id); setError(''); setNotice('');
    try {
      await api.patch(`/teams/memberships/${encodeURIComponent(member.membership_id)}`, { role, status });
      setNotice('Membership updated.');
      await refresh();
    } catch (requestError) {
      setError(requestError?.message || 'The membership could not be updated.');
    } finally { setBusyId(''); }
  };

  const revokeInvitation = async (invitation) => {
    setBusyId(invitation.id); setError(''); setNotice('');
    try {
      await api.delete(`/teams/invitations/${encodeURIComponent(invitation.id)}`);
      setNotice('Invitation revoked.');
      await refresh();
    } catch (requestError) {
      setError(requestError?.message || 'The invitation could not be revoked.');
    } finally { setBusyId(''); }
  };

  const updateWorkforce = async (employee, availability, capacity, skills) => {
    setBusyId(employee.user_id); setError(''); setNotice('');
    try {
      await api.put(`/teams/workforce/${encodeURIComponent(employee.user_id)}`, {
        availability, capacity, ...(skills === undefined ? {} : { skills }),
      });
      setNotice(skills === undefined
        ? 'Availability and capacity updated.'
        : 'Availability, capacity and verified skills updated.');
      await refresh();
    } catch (requestError) {
      setError(requestError?.message || 'Availability and capacity could not be updated.');
    } finally { setBusyId(''); }
  };

  const createTeam = async (event) => {
    event.preventDefault(); setBusyId('new-team'); setError(''); setNotice('');
    try {
      const result = await api.post('/teams/teams', { name: teamName.trim() });
      if (!result?.team_id) throw new Error('The server did not confirm team creation.');
      setTeamName(''); setNotice(`Team ${result.name || 'created'} is ready.`); await refresh();
    } catch (requestError) {
      setError(requestError?.message || 'The team could not be created.');
    } finally { setBusyId(''); }
  };

  const setTeamMemberStatus = async (teamId, userId, status) => {
    const key = `${teamId}:${userId}`; setBusyId(key); setError(''); setNotice('');
    try {
      await api.put(`/teams/teams/${encodeURIComponent(teamId)}/members/${encodeURIComponent(userId)}`, { status });
      setNotice(status === 'active' ? 'Member assigned to the team.' : 'Team assignment removed.'); await refresh();
    } catch (requestError) {
      setError(requestError?.message || 'The team assignment could not be updated.');
    } finally { setBusyId(''); }
  };

  return <div className="page-stack" data-testid="persistent-team-workspace">
    <section className="panel">
      <div className="panel-header"><div><h2 className="panel-title">Organization and Teams</h2><p className="muted-text">Membership scope is derived from the authenticated organization.</p></div><button type="button" className="secondary-btn" onClick={refresh} disabled={loading}>Refresh</button></div>
      <StatusBanner type="error" message={error} />
      <StatusBanner type="success" message={notice} />
      {loading ? <LoadingState message="Loading organization membership..." /> : currentUser?.role === 'viewer' ? <p role="status">Viewer accounts have read-only organization access and no team management scope.</p> : membership ? <>
        <dl><dt>Organization access</dt><dd>Verified</dd><dt>Role</dt><dd>{membership.role.replace('_', ' ')}</dd><dt>Managed teams</dt><dd>{membership.managed_team_ids?.length || 0}</dd><dt>Member teams</dt><dd>{membership.member_team_ids?.length || 0}</dd></dl>
        <h3>Accessible teams</h3>{membership.accessible_teams?.length ? <ul>{membership.accessible_teams.map((team) => <li key={`${team.team_id}-${team.scope}`}>{teams.find((item) => item.id === team.team_id)?.name || 'Authorized team'} · {team.scope.replaceAll('_', ' ')}</li>)}</ul> : <p className="muted-text">No team relationship is assigned to this membership.</p>}
      </> : null}
    </section>
    {admin && <>
      <section className="panel" aria-label="Create and manage teams">
        <h3 className="panel-title">Teams</h3>
        <p className="muted-text">Teams and assignments are organization-scoped. Only active Employees and Team Managers can be assigned; the backend derives the team role from their verified membership.</p>
        {!teamWritesEnabled && <p role="status" className="muted-text">Team creation and assignment are paused until the reviewed database migration is installed.</p>}
        {teamWritesEnabled && <>
        <form className="team-create-form" onSubmit={createTeam}>
          <div className="form-group"><label htmlFor="organization-team-name">Team name</label><input id="organization-team-name" value={teamName} onChange={(event) => setTeamName(event.target.value)} maxLength={100} minLength={1} required /></div>
          <button type="submit" className="primary-btn" disabled={Boolean(busyId) || !teamName.trim()}>{busyId === 'new-team' ? 'Creating team...' : 'Create team'}</button>
        </form>
        </>}
        {loading ? <LoadingState message="Loading teams and assignments..." /> : teams.length === 0 ? <EmptyState message="No teams have been created for this organization." /> : <div className="table-scroll">
          <table className="data-table"><thead><tr><th>Team</th><th>Members</th><th>Add or restore assignment</th></tr></thead><tbody>
            {teams.map((team) => {
              const assigned = teamAssignments.filter((item) => item.team_id === team.id);
              const eligible = members.filter((member) => member.status === 'active' && ['employee', 'team_manager'].includes(member.role));
              const activeIds = new Set(assigned.filter((item) => item.status === 'active').map((item) => item.user_id));
              const available = eligible.filter((member) => !activeIds.has(member.user_id));
              return <tr key={team.id}>
                <td><strong>{team.name}</strong><div className="muted-text">{team.status}</div></td>
                <td>{assigned.length ? <ul>{assigned.map((item) => {
                  const person = members.find((member) => member.user_id === item.user_id);
                  return <li key={item.id}>{person?.full_name || person?.email || 'Organization member'} · {item.role} · {item.status}
                    {item.status === 'active' && teamWritesEnabled && <button type="button" className="secondary-btn" disabled={Boolean(busyId)} onClick={() => setTeamMemberStatus(team.id, item.user_id, 'inactive')}>Remove</button>}
                  </li>;
                })}</ul> : <span className="muted-text">No member assignments.</span>}</td>
                <td>{!teamWritesEnabled ? <span className="muted-text">Assignment changes are paused.</span> : team.status !== 'active' ? <span className="muted-text">Inactive teams cannot receive assignments.</span> : available.length ? <div className="team-row-actions">
                  <label className="sr-only" htmlFor={`team-member-${team.id}`}>Member for {team.name}</label>
                  <select id={`team-member-${team.id}`} value={teamSelections[team.id] || ''} onChange={(event) => setTeamSelections((current) => ({ ...current, [team.id]: event.target.value }))}>
                    <option value="">Select a member</option>{available.map((person) => <option key={person.user_id} value={person.user_id}>{person.full_name || person.email || 'Organization member'} ({person.role.replace('_', ' ')})</option>)}
                  </select>
                  <button type="button" className="secondary-btn" disabled={!teamSelections[team.id] || Boolean(busyId)} onClick={() => setTeamMemberStatus(team.id, teamSelections[team.id], 'active')}>{busyId === `${team.id}:${teamSelections[team.id]}` ? 'Saving...' : 'Assign'}</button>
                </div> : <span className="muted-text">No unassigned active Employees or Team Managers.</span>}</td>
              </tr>;
            })}
          </tbody></table>
        </div>}
      </section>
      <section className="panel" aria-label="Invite a team member">
        <h3 className="panel-title">Invite a member</h3>
        <p className="muted-text">Creates a seven-day invitation. The invited person must use a confirmed Supabase account with the matching email. If approved email delivery is unavailable, copy the one-time link and share it privately. Team Manager invitations are bound to one active team during acceptance.{!invitationEmailAvailable && ' Email delivery is currently unavailable or disabled.'}</p>
        <form className="team-create-form" onSubmit={createInvitation}>
          <div className="team-form-grid">
            <div className="form-group"><label htmlFor="team-invite-email">Email address</label><input id="team-invite-email" type="email" autoComplete="email" required maxLength={254} value={inviteEmail} onChange={(event) => setInviteEmail(event.target.value)} /></div>
            <div className="form-group"><label htmlFor="team-invite-role">Organization role</label><select id="team-invite-role" value={inviteRole} onChange={(event) => { const nextRole = event.target.value; setInviteRole(nextRole); if (nextRole === 'team_manager' && !inviteTeamId) setInviteTeamId(teams.find((team) => team.status === 'active')?.id || ''); }}><option value="employee">Employee</option>{teamManagerInvitationsEnabled && <option value="team_manager">Team Manager</option>}{multiAdminEnabled && <option value="admin">Admin</option>}<option value="viewer">Viewer</option></select></div>
          </div>
          {inviteRole === 'team_manager' && <div className="form-group"><label htmlFor="team-invite-team">Managed team</label><select id="team-invite-team" required value={inviteTeamId} onChange={(event) => setInviteTeamId(event.target.value)}><option value="">Choose an active team</option>{teams.filter((team) => team.status === 'active').map((team) => <option key={team.id} value={team.id}>{team.name}</option>)}</select></div>}
          <button type="submit" className="primary-btn" disabled={Boolean(busyId)}>{busyId === 'new-invitation' ? 'Creating invitation...' : 'Create invitation'}</button>
        </form>
        {inviteLink && <div className="form-group"><label htmlFor="team-invite-link">One-time invitation link</label><textarea id="team-invite-link" readOnly rows={3} value={inviteLink} onFocus={(event) => event.target.select()} /><button type="button" className="secondary-btn" onClick={async () => { try { await navigator.clipboard.writeText(inviteLink); setNotice('Invitation link copied.'); } catch { setNotice('Select and copy the invitation link above.'); } }}>Copy invitation link</button></div>}
      </section>
      <section className="panel" aria-label="Organization member directory">
        <h3 className="panel-title">Organization members</h3>
        {!multiAdminEnabled && <p className="muted-text">Admin promotion, demotion and suspension controls become available after the reviewed multi-Admin migration is activated.</p>}
        {loading ? <LoadingState message="Loading organization members..." /> : members.length === 0 ? <EmptyState message="No membership records were returned." /> : <div className="table-scroll"><table className="data-table"><thead><tr><th>Name</th><th>Email</th><th>Role</th><th>Status</th><th>Membership actions</th></tr></thead><tbody>{members.map((member) => <tr key={member.membership_id}><td>{member.full_name || 'Not specified'}</td><td>{member.email || 'Auth profile unavailable'}</td><td>{member.role.replace('_', ' ')}</td><td>{member.status}</td><td>{member.role === 'admin' && !multiAdminEnabled ? <span className="muted-text">Admin changes are protected until the reviewed migration is activated.</span> : <MembershipControls member={member} busy={busyId === member.membership_id} allowAdmin={multiAdminEnabled} onSave={updateMembership} />}</td></tr>)}</tbody></table></div>}
      </section>
      <section className="panel" aria-label="Organization invitations">
        <h3 className="panel-title">Invitations</h3>
        {invitations.length === 0 ? <p className="muted-text">No invitations are available.</p> : <div className="table-scroll"><table className="data-table"><thead><tr><th>Email</th><th>Role</th><th>Status</th><th>Email delivery</th><th>Expires</th><th>Action</th></tr></thead><tbody>{invitations.map((invitation) => <tr key={invitation.id}><td>{invitation.email}</td><td>{invitation.role.replace('_', ' ')}</td><td>{invitation.status}</td><td>{invitation.email_delivery_status || 'manual copy'}{invitation.email_delivery_attempts > 0 && <div className="muted-text">Attempts: {invitation.email_delivery_attempts}</div>}</td><td>{formatTimestamp?.(invitation.expires_at)}</td><td>{invitation.status === 'pending' && <div className="team-row-actions">{invitation.email_delivery_status === 'failed' && invitationEmailAvailable && <button type="button" className="secondary-btn" disabled={Boolean(busyId)} onClick={() => retryInvitationEmail(invitation)}>{busyId === invitation.id ? 'Retrying...' : 'Retry email'}</button>}<button type="button" className="secondary-btn" disabled={Boolean(busyId)} onClick={() => revokeInvitation(invitation)}>{busyId === invitation.id ? 'Revoking...' : 'Revoke'}</button></div>}</td></tr>)}</tbody></table></div>}
      </section>
    </>}
    {canManageWorkforce && <section className="panel" aria-label="Employee availability and workload">
      <h3 className="panel-title">{teamManager ? 'Managed-team employee capacity' : 'Employee availability and capacity'}</h3>
      {teamManager && <p className="muted-text">Only active employees in your managed teams are returned. The server enforces this scope.</p>}
      {workforce.length === 0 ? <p className="muted-text">No active employees are available to configure in this scope.</p> : <div className="table-scroll"><table className="data-table"><thead><tr><th>Employee</th><th>Availability</th><th>Workload</th><th>Verified skills</th><th>Action</th></tr></thead><tbody>{workforce.map((employee) => <tr key={employee.user_id}><td>{employee.full_name || employee.email || 'Organization employee'}</td><td><span className={`badge ${employee.availability === 'available' ? 'badge-success' : 'badge-neutral'}`}>{employee.availability.replaceAll('_', ' ')}</span></td><td><WorkloadIndicator employee={employee} /></td><td>{employee.skills_enabled
        ? <WorkforceSkillEditor employee={employee} busy={busyId === employee.user_id} onSave={updateWorkforce} />
        : <span className="muted-text">Unavailable until the reviewed skill-profile migration is activated.</span>}</td><td><WorkforceControls employee={employee} busy={busyId === employee.user_id} onSave={updateWorkforce} /></td></tr>)}</tbody></table></div>}
    </section>}
  </div>;
}

function MembershipControls({ member, busy, allowAdmin = false, onSave }) {
  const [role, setRole] = useState(member.role);
  const [status, setStatus] = useState(member.status);
  useEffect(() => { setRole(member.role); setStatus(member.status); }, [member.role, member.status]);
  const changed = role !== member.role || status !== member.status;
  return <div className="team-row-actions">
    <label className="sr-only" htmlFor={`member-role-${member.membership_id}`}>Role for {member.email || member.user_id}</label>
    <select id={`member-role-${member.membership_id}`} value={role} onChange={(event) => setRole(event.target.value)}><option value="employee">Employee</option>{member.role === 'team_manager' && <option value="team_manager">Team Manager</option>}{allowAdmin && <option value="admin">Admin</option>}<option value="viewer">Viewer</option></select>
    <label className="sr-only" htmlFor={`member-status-${member.membership_id}`}>Status for {member.email || member.user_id}</label>
    <select id={`member-status-${member.membership_id}`} value={status} onChange={(event) => setStatus(event.target.value)}><option value="active">Active</option><option value="inactive">Inactive</option><option value="suspended">Suspended</option></select>
    <button type="button" className="secondary-btn" disabled={busy || !changed} onClick={() => onSave(member, role, status)}>{busy ? 'Saving...' : 'Save'}</button>
  </div>;
}

function WorkforceControls({ employee, busy, onSave }) {
  const [availability, setAvailability] = useState(employee.availability);
  const [capacity, setCapacity] = useState(String(employee.capacity));
  useEffect(() => { setAvailability(employee.availability); setCapacity(String(employee.capacity)); }, [employee.availability, employee.capacity]);
  const parsedCapacity = Number(capacity);
  const changed = availability !== employee.availability || parsedCapacity !== employee.capacity;
  return <div className="team-row-actions">
    <label className="sr-only" htmlFor={`availability-${employee.user_id}`}>Availability for {employee.email || employee.user_id}</label>
    <select id={`availability-${employee.user_id}`} value={availability} onChange={(event) => setAvailability(event.target.value)}><option value="available">Available</option><option value="unavailable">Unavailable</option></select>
    <label className="sr-only" htmlFor={`capacity-${employee.user_id}`}>Capacity for {employee.email || employee.user_id}</label>
    <input id={`capacity-${employee.user_id}`} type="number" min="0" step="1" value={capacity} onChange={(event) => setCapacity(event.target.value)} />
    <button type="button" className="secondary-btn" disabled={busy || !changed || !Number.isInteger(parsedCapacity) || parsedCapacity < employee.current_workload} onClick={() => onSave(employee, availability, parsedCapacity)}>{busy ? 'Saving...' : 'Save'}</button>
  </div>;
}

function WorkforceSkillEditor({ employee, busy, onSave }) {
  const currentSkills = Array.isArray(employee.skills) ? employee.skills : [];
  const [skillsText, setSkillsText] = useState(currentSkills.join(', '));
  const [dirty, setDirty] = useState(false);
  useEffect(() => {
    setSkillsText(currentSkills.join(', '));
    setDirty(false);
  // Employee payload refresh is the source of truth after a successful save.
  // eslint-disable-next-line react-hooks/exhaustive-deps
  }, [employee.skills, employee.user_id]);
  const onSubmit = (event) => {
    event.preventDefault();
    const skills = skillsText.split(',').map((value) => value.trim()).filter(Boolean);
    onSave(employee, employee.availability, employee.capacity, skills);
  };
  return <form className="workforce-skill-editor" onSubmit={onSubmit}>
    {employee.skills === null ? <span className="muted-text">No verified skill profile</span> : currentSkills.length
      ? <div className="skill-tag-list" aria-label="Verified employee skills">{currentSkills.map((skill) => <span className="skill-tag" key={skill}>{skill}</span>)}</div>
      : <span className="muted-text">Profile verified; no skills recorded</span>}
    <label className="sr-only" htmlFor={`employee-skills-${employee.user_id}`}>Comma-separated verified skills for {employee.email || employee.user_id}</label>
    <input id={`employee-skills-${employee.user_id}`} value={skillsText} maxLength={1900}
      placeholder={employee.skills === null ? 'No verified profile recorded' : 'e.g. Python, React'}
      onChange={(event) => { setSkillsText(event.target.value); setDirty(true); }} />
    <small className="muted-text">{employee.skills === null ? 'Skills unknown until recorded.' : 'Verified employee evidence.'}</small>
    <button type="submit" className="secondary-btn" disabled={busy || !dirty}>{busy ? 'Saving...' : 'Save skills'}</button>
  </form>;
}

function WorkloadIndicator({ employee }) {
  const capacity = Math.max(0, Number(employee.capacity) || 0);
  const workload = Math.max(0, Number(employee.current_workload) || 0);
  const progressMax = Math.max(capacity, workload, 1);
  return <div className="workload-indicator">
    <progress aria-label={`Workload for ${employee.full_name || employee.email || 'employee'}`} max={progressMax} value={Math.min(workload, progressMax)} />
    <span>{workload} of {capacity} assignments</span>
    {capacity <= workload ? <span className="badge badge-warning">At capacity</span> : <span className="badge badge-success">Capacity available</span>}
  </div>;
}
export default function TeamPage(props) {
  if (props.demoMode) return <DemoTeamPage {...props} />;
  return <PersistentTeamWorkspace api={props.api} currentUser={props.currentUser} formatTimestamp={props.formatTimestamp} />;
}
