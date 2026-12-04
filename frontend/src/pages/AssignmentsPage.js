import React, { useCallback, useEffect, useMemo, useState } from 'react';
import { EmptyState, LoadingState, StatusBanner } from '../components/FeedbackStates';
import KeyboardScrollableTable from '../components/KeyboardScrollableTable';
import { expectArrayResponse } from '../services/responseValidation';
import {
  AVAILABILITY_STATUS_OPTIONS,
  MOCK_ASSIGNMENTS_LABEL,
  buildTeamRoster,
} from '../mocks/assignmentsMock';

/**
 * Team Assignment & Employee Availability Visibility page.
 * - Uses real GET /users (Admin only) and real backend `projects`.
 * - Availability statuses and project assignments use isolated mock state
 *   labeled "Demo / Mock Data — Pending Backend API" until /employees & /assignments exist.
 */
export default function AssignmentsPage({
  api,
  isAdmin,
  projects,
  projectLoadStatus = 'success',
  projectLoadError = '',
  onRetryProjectLoad,
  formatField,
  onInspectProject,
}) {
  const [realUsers, setRealUsers] = useState([]);
  const [usersLoading, setUsersLoading] = useState(false);
  const [usersError, setUsersError] = useState('');

  // Local demo-only state (not persisted to backend yet)
  const [availabilityOverrides, setAvailabilityOverrides] = useState({});
  const [projectAssignments, setProjectAssignments] = useState({});
  const [assigneeFilter, setAssigneeFilter] = useState('All');
  const [assignmentStatusFilter, setAssignmentStatusFilter] = useState('All');
  const [projectSearch, setProjectSearch] = useState('');
  const [availabilityFilter, setAvailabilityFilter] = useState('All');

  const loadDirectoryUsers = useCallback(async () => {
    if (!isAdmin) {
      setRealUsers([]);
      setUsersError('');
      return;
    }

    setUsersLoading(true);
    setUsersError('');
    try {
      const data = await api.get('/users');
      setRealUsers(expectArrayResponse(data, '/users'));
    } catch (err) {
      console.error('Error loading users for assignment roster:', err);
      setUsersError(err.message || 'Unable to load team users.');
    } finally {
      setUsersLoading(false);
    }
  }, [api, isAdmin]);

  useEffect(() => {
    loadDirectoryUsers();
  }, [loadDirectoryUsers]);

  const roster = useMemo(
    () =>
      buildTeamRoster({
        isAdmin,
        realUsers,
        availabilityOverrides,
      }),
    [isAdmin, realUsers, availabilityOverrides]
  );

  const memberById = useMemo(() => {
    const map = {};
    roster.forEach((m) => {
      map[m.id] = m;
    });
    return map;
  }, [roster]);

  const assignmentCounts = useMemo(() => {
    const counts = {};
    Object.values(projectAssignments).forEach((memberId) => {
      if (memberId) {
        counts[memberId] = (counts[memberId] || 0) + 1;
      }
    });
    return counts;
  }, [projectAssignments]);

  const filteredProjects = useMemo(() => {
    const list = Array.isArray(projects) ? projects : [];
    const query = projectSearch.trim().toLowerCase();
    return list.filter((project) => {
      const assignedId = projectAssignments[project.id];
      if (assigneeFilter === 'Unassigned' && assignedId) return false;
      if (assigneeFilter !== 'All' && assigneeFilter !== 'Unassigned' && assignedId !== assigneeFilter) return false;
      if (assignmentStatusFilter === 'Assigned' && !assignedId) return false;
      if (assignmentStatusFilter === 'Unassigned' && assignedId) return false;
      return !query || [project.title, project.client_name, project.category, project.location]
        .filter(Boolean).join(' ').toLowerCase().includes(query);
    });
  }, [projects, assigneeFilter, assignmentStatusFilter, projectAssignments, projectSearch]);
  const projectDataAvailable = projectLoadStatus === 'success' || (Array.isArray(projects) && projects.length > 0);

  const visibleRoster = useMemo(() => roster.filter((member) =>
    availabilityFilter === 'All' || member.availabilityStatus === availabilityFilter
  ), [roster, availabilityFilter]);

  const handleAvailabilityPreviewChange = (memberId, nextStatus) => {
    setAvailabilityOverrides((prev) => ({
      ...prev,
      [memberId]: nextStatus,
    }));
  };

  const handleAssignProject = (projectId, memberId) => {
    setProjectAssignments((prev) => {
      const next = { ...prev };
      if (!memberId) {
        delete next[projectId];
      } else {
        next[projectId] = memberId;
      }
      return next;
    });
  };

  return (
    <div className="page-stack">
      <section className="panel" aria-label="Assignments Mock Notice">
        <div className="panel-header" style={{ marginBottom: 8 }}>
          <h3 className="panel-title">
            Employee Availability &amp; Lead Assignment Visibility
          </h3>
          <span className="badge badge-warning">{MOCK_ASSIGNMENTS_LABEL}</span>
        </div>
        <p className="muted-text">
          {isAdmin ? (
            <>
              Team identities below are loaded from the real <code>GET /users</code> directory,
              while availability statuses and lead assignments are temporary client-side demo
              state until <code>/employees</code> and <code>/assignments</code> endpoints exist.
            </>
          ) : (
            <>
              Viewer Access: <code>GET /users</code> is Admin-only, so sample placeholder slots
              are shown for UI preview. Availability and assignment persistence require backend{' '}
              <code>/employees</code> and <code>/assignments</code> APIs.
            </>
          )}
        </p>
      </section>

      <StatusBanner
        type="error"
        message={usersError ? `${usersError}${realUsers.length ? ' Previously loaded users are retained and may be stale.' : ''}` : ''}
        onDismiss={() => setUsersError('')}
      />

      {projectLoadStatus === 'loading' && projectDataAvailable && (
        <p className="muted-text" role="status">Refreshing the complete project list; currently showing previously loaded data.</p>
      )}
      {projectLoadStatus === 'error' && (
        <section className="panel" aria-label="Full project list status">
          <StatusBanner
            type="error"
            message={projectDataAvailable
              ? `${projectLoadError} Showing previously loaded project data, which may be stale.`
              : projectLoadError}
          />
          <button type="button" className="secondary-btn" onClick={onRetryProjectLoad}>
            Retry full project list
          </button>
        </section>
      )}

      {/* Roster & Availability Panel */}
      <section className="panel" aria-label="Team Availability Roster">
        <div className="panel-header">
          <h3 className="panel-title">
            Team Availability Roster
            <span className="count-badge">{roster.length}</span>
          </h3>
          <span className="badge badge-warning">{MOCK_ASSIGNMENTS_LABEL}</span>
        </div>

        <div className="form-group" style={{ maxWidth: 360 }}>
          <label htmlFor="availabilityFilter">Roster availability filter (Demo)</label>
          <select id="availabilityFilter" value={availabilityFilter} onChange={(e) => setAvailabilityFilter(e.target.value)}>
            <option value="All">All availability states</option>
            {AVAILABILITY_STATUS_OPTIONS.map((option) => <option key={option.value} value={option.value}>{option.label}</option>)}
          </select>
        </div>

        {usersLoading ? (
          <LoadingState message="Loading team roster..." />
        ) : (
          <div className="sources-cards-grid">
            {visibleRoster.map((member) => (
              <article className="source-card" key={member.id}>
                <div className="panel-header" style={{ marginBottom: 0 }}>
                  <strong>{member.full_name}</strong>
                  <span className={`badge ${member.availabilityMeta.badgeClass}`}>
                    {member.availabilityMeta.label}
                  </span>
                </div>
                <p className="muted-text" style={{ fontSize: '0.82rem' }}>
                  {member.email} · Role: {member.role}
                </p>
                <div className="project-meta-list">
                  <p>
                    <strong>Demo Assigned Leads:</strong> {assignmentCounts[member.id] || 0}
                  </p>
                </div>
                <div className="form-group" style={{ marginBottom: 0 }}>
                  <label htmlFor={`avail-${member.id}`}>
                    Preview Availability (Demo Only)
                  </label>
                  <select
                    id={`avail-${member.id}`}
                    value={member.availabilityStatus}
                    onChange={(e) =>
                      handleAvailabilityPreviewChange(member.id, e.target.value)
                    }
                  >
                    {AVAILABILITY_STATUS_OPTIONS.map((opt) => (
                      <option key={opt.value} value={opt.value}>
                        {opt.label}
                      </option>
                    ))}
                  </select>
                </div>
              </article>
            ))}
            {visibleRoster.length === 0 && <EmptyState message="No team members match this availability filter." actionLabel="Show All" onAction={() => setAvailabilityFilter('All')} />}
          </div>
        )}
      </section>

      {/* Project Assignment Visibility Table */}
      <section className="panel" aria-label="Project Assignment Visibility">
        <div className="panel-header">
          <h3 className="panel-title">
            Opportunity Assignment Visibility
            <span className="count-badge">{projectDataAvailable ? filteredProjects.length : '—'}</span>
          </h3>

          <span className="badge badge-warning">Assignments are demo-only</span>
        </div>

        <div className="filters-grid-advanced" style={{ marginBottom: 16 }}>
          <div className="form-group">
            <label htmlFor="assignmentSearch">Search opportunities</label>
            <input id="assignmentSearch" value={projectSearch} onChange={(e) => setProjectSearch(e.target.value)} placeholder="Title, client, category, location..." />
          </div>
          <div className="form-group">
            <label htmlFor="assignmentStatusFilter">Assignment status (Demo)</label>
            <select id="assignmentStatusFilter" value={assignmentStatusFilter} onChange={(e) => setAssignmentStatusFilter(e.target.value)}>
              <option>All</option><option>Assigned</option><option>Unassigned</option>
            </select>
          </div>
          <div className="form-group">
            <label htmlFor="assigneeFilterSelect">Filter by assignee (Demo)</label>
            <select id="assigneeFilterSelect" value={assigneeFilter} onChange={(e) => setAssigneeFilter(e.target.value)}>
              <option value="All">All assignees</option><option value="Unassigned">Unassigned only</option>
              {roster.map((member) => <option key={member.id} value={member.id}>{member.full_name}</option>)}
            </select>
          </div>
        </div>

        {(projectLoadStatus === 'not_loaded' || projectLoadStatus === 'loading') && filteredProjects.length === 0 ? (
          <LoadingState message="Loading project opportunities..." />
        ) : projectLoadStatus === 'error' && filteredProjects.length === 0 ? null : !projectDataAvailable ? (
          <LoadingState message="Loading project opportunities..." />
        ) : filteredProjects.length === 0 ? (
          <EmptyState
            message="No opportunities match this assignment filter."
            actionLabel={assigneeFilter !== 'All' || assignmentStatusFilter !== 'All' || projectSearch ? 'Reset Filters' : undefined}
            onAction={assigneeFilter !== 'All' || assignmentStatusFilter !== 'All' || projectSearch ? () => { setAssigneeFilter('All'); setAssignmentStatusFilter('All'); setProjectSearch(''); } : undefined}
          />
        ) : (
          <KeyboardScrollableTable label="Project assignments table; horizontally scroll to view all columns">
            <table className="data-table">
              <thead>
                <tr>
                  <th scope="col">Opportunity (Real)</th>
                  <th scope="col">Type / Category</th>
                  <th scope="col">Assigned Owner (Demo Mock)</th>
                  <th scope="col">Actions</th>
                </tr>
              </thead>
              <tbody>
                {filteredProjects.map((project) => {
                  const assignedId = projectAssignments[project.id] || '';
                  const assignedMember = assignedId ? memberById[assignedId] : null;

                  return (
                    <tr key={project.id}>
                      <td>
                        <strong>{formatField(project.title)}</strong>
                        <p className="muted-text" style={{ fontSize: '0.78rem' }}>
                          {formatField(project.client_name)}
                        </p>
                      </td>
                      <td>
                        {formatField(project.project_type)} · {formatField(project.category)}
                      </td>
                      <td>
                        <div style={{ display: 'flex', flexDirection: 'column', gap: 6 }}>
                          <select
                            aria-label={`Assign ${project.title}`}
                            value={assignedId}
                            onChange={(e) =>
                              handleAssignProject(project.id, e.target.value)
                            }
                          >
                            <option value="">Unassigned</option>
                            {roster.map((member) => (
                              <option key={member.id} value={member.id}>
                                {member.full_name}
                              </option>
                            ))}
                          </select>
                          <span className="muted-text" style={{ fontSize: '0.74rem' }}>
                            {assignedMember
                              ? `${assignedMember.availabilityMeta.label}`
                              : 'No owner assigned (Demo)'}
                          </span>
                        </div>
                      </td>
                      <td>
                        {typeof onInspectProject === 'function' && (
                          <button
                            type="button"
                            className="secondary-btn"
                            onClick={() => onInspectProject(project)}
                          >
                            Details
                          </button>
                        )}
                      </td>
                    </tr>
                  );
                })}
              </tbody>
            </table>
          </KeyboardScrollableTable>
        )}
      </section>
    </div>
  );
}
