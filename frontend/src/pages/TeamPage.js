import React, { useCallback, useEffect, useMemo, useState } from 'react';
import { EmptyState, LoadingState, StatusBanner } from '../components/FeedbackStates';
import KeyboardScrollableTable from '../components/KeyboardScrollableTable';
import { expectArrayResponse } from '../services/responseValidation';

/**
 * Admin-only team directory. Mutations are limited to POST /auth/register;
 * role and account-status controls stay disabled until the backend supports them.
 */
export default function TeamPage({ api, isAdmin, formatTimestamp }) {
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

  const loadUsers = useCallback(async () => {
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
  }, [api, isAdmin]);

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
