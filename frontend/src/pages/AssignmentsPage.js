import React, { useCallback, useEffect, useMemo, useState } from 'react';
import { EmptyState, LoadingState, StatusBanner } from '../components/FeedbackStates';
import ReadableRecord from '../components/ReadableRecord';
import useBusinessDataRefresh from '../hooks/useBusinessDataRefresh';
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
function DemoAssignmentsPage({
  api,
  isAdmin,
  currentUser,
  canManageAssignments = false,
  projects,
  projectLoadStatus = 'success',
  projectLoadError = '',
  onRetryProjectLoad,
  formatField,
  onInspectProject,
  demoMode = false,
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
  const [apiAssignments, setApiAssignments] = useState([]);
  const [apiAssignmentsLoading, setApiAssignmentsLoading] = useState(false);
  const [apiAssignmentsError, setApiAssignmentsError] = useState('');
  const [apiBusy, setApiBusy] = useState(false);

  const loadApiAssignments = useCallback(async () => {
    if (!demoMode) return;
    setApiAssignmentsLoading(true);
    setApiAssignmentsError('');
    try {
      const response = await api.get('/assignments?current_only=true');
      setApiAssignments(expectArrayResponse({ assignments: response?.assignments }, '/assignments'));
    } catch (err) {
      setApiAssignmentsError(err.message || 'Assignment service unavailable.');
    } finally {
      setApiAssignmentsLoading(false);
    }
  }, [api, demoMode]);

  useEffect(() => { loadApiAssignments(); }, [loadApiAssignments]);

  const loadDirectoryUsers = useCallback(async () => {
    if (!isAdmin || demoMode) {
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
  }, [api, demoMode, isAdmin]);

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

  if (demoMode) {
    const createSyntheticAssignment = async () => {
      if (!isAdmin || apiBusy) return;
      setApiBusy(true);
      setApiAssignmentsError('');
      try {
        await api.post('/assignments/demo-opportunity-1/assign', {
          assignee_id: '70000000-0000-0000-0000-000000000007',
          reason: 'Explicit synthetic local demonstration assignment',
        });
        await loadApiAssignments();
      } catch (err) {
        setApiAssignmentsError(err.message || 'Assignment was not created.');
      } finally { setApiBusy(false); }
    };
    return <section className="panel" aria-label="API-backed synthetic assignments">
      <div className="panel-header"><h2 className="panel-title">Assignments</h2><span className="badge badge-info">Synthetic API</span></div>
      <p role="note">Records below come from the isolated tenant-scoped API. Demo data only; no production assignment is changed.</p>
      <StatusBanner type="error" message={apiAssignmentsError} />
      {apiAssignmentsLoading ? <LoadingState message="Loading assignments..." /> : apiAssignments.length ? <div className="business-record-list">
        {apiAssignments.map((item) => <article className="business-record" key={item.id}>
          <strong>{item.project_id}</strong><span>{item.status} · {item.assigned_to || 'Queued'}</span>
          <button type="button" className="secondary-btn" onClick={async () => {
            try { const history = await api.get(`/assignments/${encodeURIComponent(item.project_id)}/history`); setApiAssignmentsError(`History contains ${history.history?.length || 0} event(s).`); }
            catch (err) { setApiAssignmentsError(err.message || 'History unavailable.'); }
          }}>Load history</button>
        </article>)}
      </div> : <EmptyState message="No assignment records exist yet." />}
      {isAdmin ? <button type="button" className="primary-btn" onClick={createSyntheticAssignment} disabled={apiBusy}>
        {apiBusy ? 'Assigning...' : 'Assign synthetic opportunity'}
      </button> : <p role="note">Assignment mutation is unavailable for this role in the demo.</p>}
      <button type="button" className="secondary-btn" onClick={loadApiAssignments} disabled={apiAssignmentsLoading}>Refresh assignments</button>
    </section>;
  }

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

function PersistentAssignmentsPage({ api, currentUser, canManage, onInspectProject, onAskAssistant }) {
  const [assignments, setAssignments] = useState([]);
  const [projects, setProjects] = useState([]);
  const [workforce, setWorkforce] = useState([]);
  const [workforceError, setWorkforceError] = useState('');
  const [loading, setLoading] = useState(true);
  const [busyId, setBusyId] = useState('');
  const [error, setError] = useState('');
  const [notice, setNotice] = useState('');
  const [assignees, setAssignees] = useState({});
  const [history, setHistory] = useState(null);
  const [recommendations, setRecommendations] = useState({});
  const [recommendationBusy, setRecommendationBusy] = useState('');

  const refresh = useCallback(async () => {
    setLoading(true); setError('');
    try {
      const canReadWorkforce = ['admin', 'team_manager'].includes(currentUser?.role);
      const [assignmentResult, projectResult, workforceResult] = await Promise.all([
        api.get('/assignments?current_only=true&limit=200'),
        api.get('/projects/search?qualifying_status=approved&limit=100'),
        canReadWorkforce ? api.get('/teams/workforce').catch(() => null) : Promise.resolve(null),
      ]);
      if (!Array.isArray(assignmentResult?.assignments)) {
        throw new Error('Unexpected response from /assignments: expected an assignments array.');
      }
      if (!Array.isArray(projectResult)) {
        throw new Error('Unexpected response from approved opportunity search: expected an array.');
      }
      setAssignments(assignmentResult.assignments);
      setProjects(projectResult);
      if (!canReadWorkforce) {
        setWorkforce([]);
        setWorkforceError('Employee availability is not available for this role.');
      } else if (Array.isArray(workforceResult)) {
        setWorkforce(workforceResult);
        setWorkforceError('');
      } else {
        setWorkforce([]);
        setWorkforceError('The authorized employee roster is unavailable. Refresh before reassignment.');
      }
    } catch (requestError) {
      setAssignments([]); setProjects([]);
      setError(requestError?.message || 'Persistent assignment data is unavailable.');
    } finally { setLoading(false); }
  }, [api, currentUser?.role]);

  useEffect(() => { refresh(); }, [refresh]);
  useBusinessDataRefresh(refresh, ['assignments', 'team', 'projects', 'qualified', 'dashboard']);
  const assignmentByProject = useMemo(() => new Map(assignments.map((item) => [String(item.project_id), item])), [assignments]);
  const workforceById = useMemo(() => new Map(workforce.map((employee) => [String(employee.user_id), employee])), [workforce]);
  const eligibleForManualAssignment = workforce.filter((employee) => (
    employee.availability === 'available'
    && Number.isFinite(Number(employee.capacity))
    && Number.isFinite(Number(employee.current_workload))
    && Number(employee.capacity) > Number(employee.current_workload)
    && employee.is_active !== false
  ));
  const mutate = async (projectId, action, payload) => {
    setBusyId(projectId); setError(''); setNotice('');
    try {
      const result = await api.post(action, payload);
      setNotice(result?.status === 'queued' || result?.assigned_to == null
        ? 'No eligible employee was available. The opportunity remains in the shared assignment queue.'
        : 'Assignment was saved with backend authorization and history checks.');
      await refresh();
    } catch (requestError) {
      setError(requestError?.message || 'Assignment was not changed.');
    } finally { setBusyId(''); }
  };

  const loadRecommendations = async (project) => {
    setRecommendationBusy(project.id); setError('');
    try {
      const result = await api.get(`/assignments/${encodeURIComponent(project.id)}/recommendations`);
      setRecommendations((current) => ({ ...current, [project.id]: result }));
    } catch (requestError) {
      setError(requestError?.message || 'Employee recommendations are unavailable for this opportunity.');
    } finally { setRecommendationBusy(''); }
  };

  return <div className="page-stack" data-testid="persistent-assignments">
    <section className="panel">
      <div className="panel-header"><div><h2 className="panel-title">Opportunity Assignments</h2><p className="muted-text">Only commercially approved opportunities are eligible. Team availability and capacity are enforced by the assignment service.</p></div><button type="button" className="secondary-btn" onClick={refresh} disabled={loading || Boolean(busyId)}>Refresh</button></div>
      <StatusBanner type="error" message={error} /><StatusBanner type="success" message={notice} />
      {loading ? <LoadingState message="Loading assignments and qualified opportunities..." /> : projects.length === 0 ? <div className="assignment-empty-state">
        <EmptyState message="No approved opportunities are ready for assignment." />
        <p className="muted-text">Review qualification decisions to see whether any opportunities are approved.</p>
        <a className="secondary-btn" href="/projects/qualified">Review Qualified Leads</a>
      </div> : <div className="business-record-list">
        {projects.map((project) => {
          const assignment = assignmentByProject.get(String(project.id));
          const assigned = Boolean(assignment?.assigned_to);
          const owner = assignment?.assigned_to ? workforceById.get(String(assignment.assigned_to)) : null;
          const eligibleManager = ['admin', 'team_manager'].includes(currentUser?.role);
          return <article className="business-record" key={project.id}>
            <div><strong>{project.title || 'Untitled opportunity'}</strong><p className="muted-text">{project.qualifying_status} · {project.qualification_score == null ? 'score unavailable' : `${project.qualification_score}/100`}</p><span>{assigned ? `Owner: ${owner?.full_name || 'Assigned employee'}` : assignment?.status === 'queued' ? 'In shared queue' : 'Unassigned'}</span></div>
            <div className="business-module-actions">
              <button type="button" className="secondary-btn" onClick={() => onInspectProject?.(project)}>Details</button>
              {currentUser?.role !== 'viewer' && <button type="button" className="secondary-btn" onClick={() => onAskAssistant?.(`Recommend suitable employees for the opportunity "${project.title || project.id}" using only verified skills, availability, capacity, and workload. Do not assign anyone unless the existing organization policy authorizes it.`)}>Ask AI</button>}
              {eligibleManager && <button type="button" className="secondary-btn" disabled={recommendationBusy === project.id || Boolean(busyId)} onClick={() => loadRecommendations(project)}>
                {recommendationBusy === project.id ? 'Checking fit…' : recommendations[project.id] ? 'Refresh recommendations' : 'Recommend employee'}
              </button>}
              {eligibleManager && !assigned && <button type="button" className="primary-btn" disabled={Boolean(busyId)} onClick={() => mutate(project.id, `/assignments/auto-assign/${encodeURIComponent(project.id)}`, { reason: 'Automatic round-robin from assignment workspace' })}>{busyId === project.id ? 'Assigning…' : 'Auto-assign'}</button>}
              {eligibleManager && !assigned && <>
                <label className="sr-only" htmlFor={`new-assignee-${project.id}`}>Assign {project.title || 'opportunity'} to an available employee</label>
                <select id={`new-assignee-${project.id}`} value={assignees[project.id] || ''} disabled={Boolean(busyId) || Boolean(workforceError) || eligibleForManualAssignment.length === 0} onChange={(event) => setAssignees((current) => ({ ...current, [project.id]: event.target.value }))}>
                  <option value="">Choose an available employee</option>
                  {eligibleForManualAssignment.map((employee) => <option key={employee.user_id} value={employee.user_id}>{employee.full_name || 'Employee'} · {employee.current_workload}/{employee.capacity} assigned</option>)}
                </select>
                <button type="button" className="secondary-btn" disabled={Boolean(busyId) || Boolean(workforceError) || !(assignees[project.id] || '').trim()} onClick={() => mutate(project.id, `/assignments/${encodeURIComponent(project.id)}/assign`, { assignee_id: assignees[project.id].trim(), reason: 'Authorized manual assignment from assignment workspace' })}>Assign selected</button>
              </>}
              {isAdminRole(currentUser?.role) && assigned && <>
                <label className="sr-only" htmlFor={`assignee-${project.id}`}>New responsible employee</label>
                <select id={`assignee-${project.id}`} aria-label={`New responsible employee for ${project.title || 'opportunity'}`} value={assignees[project.id] || ''} disabled={Boolean(busyId) || Boolean(workforceError) || eligibleForManualAssignment.length === 0} onChange={(event) => setAssignees((current) => ({ ...current, [project.id]: event.target.value }))}>
                  <option value="">Choose an available employee</option>
                  {eligibleForManualAssignment.map((employee) => <option key={employee.user_id} value={employee.user_id}>{employee.full_name || 'Employee'} · {employee.current_workload}/{employee.capacity} assigned</option>)}
                </select>
                <button type="button" className="secondary-btn" disabled={Boolean(busyId) || Boolean(workforceError) || !(assignees[project.id] || '').trim()} onClick={() => mutate(project.id, `/assignments/${encodeURIComponent(project.id)}/reassign`, { new_assignee_id: assignees[project.id].trim(), reason: 'Authorized Admin reassignment' })}>Reassign</button>
                {workforceError && <span className="muted-text" role="status">{workforceError}</span>}
                {!workforceError && eligibleForManualAssignment.length === 0 && <span className="muted-text" role="status">No employee with verified availability and remaining capacity is available for reassignment.</span>}
              </>}
              {assignment && <button type="button" className="secondary-btn" onClick={async () => { try { setHistory(await api.get(`/assignments/${encodeURIComponent(project.id)}/history`)); } catch (e) { setError(e?.message || 'Assignment history unavailable.'); } }}>History</button>}
            </div>
            {assignment?.assigned_to && eligibleManager && <AssignmentCollaborators
              project={project}
              assignment={assignment}
              workforce={workforce}
              busy={busyId === `collaborator:${project.id}`}
              onChange={async (method, url, payload) => {
                setBusyId(`collaborator:${project.id}`); setError(''); setNotice('');
                try {
                  await api[method](url, payload);
                  setNotice('Assignment collaborators were updated and recorded.');
                  await refresh();
                } catch (requestError) {
                  setError(requestError?.message || 'Collaborators were not changed.');
                } finally { setBusyId(''); }
              }}
            />}
            {recommendations[project.id] && <section className="assignment-recommendations" aria-label={`Employee recommendations for ${project.title || 'opportunity'}`}>
              <h3>Employee recommendations</h3>
              <p className="muted-text">{recommendations[project.id].explanation}</p>
              {recommendations[project.id].required_skills?.length > 0
                ? <p><strong>Recorded project requirements:</strong> {recommendations[project.id].required_skills.join(', ')}</p>
                : <p className="muted-text">No verified project skills are recorded; skill fit is unknown.</p>}
              {recommendations[project.id].candidates?.length > 0
                ? <ul className="assignment-recommendation-list">{recommendations[project.id].candidates.map((candidate) => <li key={candidate.employee_id}>
                  <strong>{candidate.employee_name}</strong>
                  <span>{candidate.availability.replaceAll('_', ' ')} · workload {candidate.current_workload}/{candidate.capacity}</span>
                  <span>Skill fit: {candidate.skill_fit.replaceAll('_', ' ')}</span>
                  {candidate.matched_skills?.length > 0 && <span>Matched: {candidate.matched_skills.join(', ')}</span>}
                  {candidate.missing_skills?.length > 0 && <span>Not verified: {candidate.missing_skills.join(', ')}</span>}
                  <span>{candidate.explanation}</span>
                </li>)}</ul>
                : <p className="muted-text">No employee is currently eligible for this opportunity.</p>}
            </section>}
          </article>;
        })}
      </div>}
      {history && <section aria-label="Assignment history"><h3>Assignment history</h3><ReadableRecord value={history} /></section>}
      <p className="muted-text">No availability is inferred in this screen. If no eligible, active employee has capacity, the backend leaves the opportunity unassigned.</p>
    </section>
  </div>;
}

function AssignmentCollaborators({ project, assignment, workforce, busy, onChange }) {
  const [selectedUserId, setSelectedUserId] = useState('');
  const collaboratorIds = Array.isArray(assignment.collaborator_ids) ? assignment.collaborator_ids : [];
  const ownerId = String(assignment.assigned_to);
  const candidates = workforce.filter((employee) => (
    employee.user_id && String(employee.user_id) !== ownerId
    && !collaboratorIds.some((id) => String(id) === String(employee.user_id))
    && employee.is_active !== false && employee.availability === 'available'
  ));
  const nameFor = (id) => workforce.find((employee) => String(employee.user_id) === String(id))?.full_name || 'Organization teammate';
  return <section className="assignment-collaborators" aria-label={`Collaboration for ${project.title || 'opportunity'}`}>
    <div><strong>Collaborators</strong><p className="muted-text">Responsible ownership stays with one employee; collaborators provide additional support.</p></div>
    {collaboratorIds.length ? <ul className="assignment-collaborator-list">{collaboratorIds.map((id) => <li key={id}>
      <span>{nameFor(id)}</span><button type="button" className="secondary-btn" disabled={busy} onClick={() => onChange('del', `/assignments/${encodeURIComponent(project.id)}/collaborators/${encodeURIComponent(id)}`)}>Remove</button>
    </li>)}</ul> : <p className="muted-text">No collaborators added.</p>}
    {candidates.length ? <div className="team-row-actions">
      <label className="sr-only" htmlFor={`collaborator-${project.id}`}>Add collaborator to {project.title || 'opportunity'}</label>
      <select id={`collaborator-${project.id}`} value={selectedUserId} disabled={busy} onChange={(event) => setSelectedUserId(event.target.value)}>
        <option value="">Choose an available teammate</option>{candidates.map((employee) => <option key={employee.user_id} value={employee.user_id}>{employee.full_name || 'Teammate'} · {employee.current_workload}/{employee.capacity}</option>)}
      </select>
      <button type="button" className="secondary-btn" disabled={busy || !selectedUserId} onClick={() => onChange('post', `/assignments/${encodeURIComponent(project.id)}/collaborators`, { user_id: selectedUserId })}>{busy ? 'Saving…' : 'Add collaborator'}</button>
    </div> : <p className="muted-text">No additional available teammates are listed.</p>}
  </section>;
}

function isAdminRole(role) { return role === 'admin'; }

export default function AssignmentsPage(props) {
  if (props.demoMode === false) {
    return <PersistentAssignmentsPage api={props.api} currentUser={props.currentUser} canManage={props.canManageAssignments} onInspectProject={props.onInspectProject} onAskAssistant={props.onAskAssistant} />;
  }
  return <DemoAssignmentsPage {...props} />;
}
