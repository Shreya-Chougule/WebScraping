import React from 'react';
import { fireEvent, render, screen, waitFor, within } from '@testing-library/react';
import App from '../App';

const adminUser = {
  id: 'a0000000-0000-0000-0000-000000000001',
  email: 'admin@scrapescout.test',
  role: 'admin',
  full_name: 'Synthetic Admin',
};

const viewerUser = {
  id: 'a0000000-0000-0000-0000-000000000002',
  email: 'viewer@scrapescout.test',
  role: 'viewer',
  full_name: 'Synthetic Viewer',
};

const approvedOpportunity = {
  id: 'synthetic-opportunity-1',
  title: 'Synthetic React and FastAPI project',
  description: 'An approved synthetic project used to verify persistent assignments.',
  qualifying_status: 'approved',
  qualification_score: 84,
};

function response(body, ok = true) {
  return Promise.resolve({ ok, status: ok ? 200 : 403, json: () => Promise.resolve(body) });
}

function setupFetch(user, extras = {}) {
  localStorage.setItem('scrapescout_token', 'synthetic-test-token');
  localStorage.setItem('scrapescout_user', JSON.stringify(user));
  return jest.spyOn(global, 'fetch').mockImplementation((url, options = {}) => {
    const parsed = new URL(String(url), 'http://localhost');
    const { pathname, searchParams } = parsed;
    if (pathname.endsWith('/auth/me')) return response(user);
    if (pathname.endsWith('/projects/search')) {
      const status = searchParams.get('qualifying_status');
      const approvedRows = typeof extras.approvedProjects === 'function' ? extras.approvedProjects() : extras.approvedProjects;
      const pendingRows = typeof extras.pendingProjects === 'function' ? extras.pendingProjects() : extras.pendingProjects;
      if (status === 'approved') return response(approvedRows ?? [approvedOpportunity]);
      if (status === 'pending') return response(pendingRows ?? [{ ...approvedOpportunity, id: 'synthetic-pending', qualifying_status: 'pending', qualification_score: null }]);
      return response([]);
    }
    if (pathname.includes('/qualification/evaluate')) {
      const associationId = pathname.split('/')[3];
      const payload = JSON.parse(options.body || '{}');
      return response(extras.onQualificationEvaluate?.(associationId, payload) || {
        qualification_persisted: true,
        evaluation: { qualification: { status: 'pending' } },
      });
    }
    if (pathname.includes('/qualification/manual-approve')) {
      const associationId = pathname.split('/')[3];
      return response(extras.onManualApprove?.(associationId, JSON.parse(options.body || '{}')) || { qualification_persisted: false });
    }
    if (pathname.includes('/qualification/history')) {
      return response(extras.onQualificationHistory?.(pathname.split('/')[3]) || { items: [] });
    }
    if (pathname.endsWith('/platforms/capabilities')) return response({ platforms: [], outcome_reporting_available: false });
    if (pathname.endsWith('/platforms/qualification/config')) {
      if (options.method === 'PUT') {
        const payload = JSON.parse(options.body);
        extras.onQualificationConfigSave?.(payload);
        return response({ configuration: {
          enabled: payload.enabled,
          version: payload.expected_version + 1,
          mandatory_eligibility_rules: payload.mandatory_eligibility_rules,
          commercial_scoring_weights: payload.commercial_scoring_weights,
        } });
      }
      return response(extras.qualificationConfigResponse || { configuration: { enabled: false, version: 2 } });
    }
    if (pathname.endsWith('/analytics/dashboard')) return response({ total_projects: 0 });
    if (pathname.endsWith('/analytics/daily-opportunities')) return response({ total_projects: 0, projects: [] });
    if (pathname.endsWith('/notifications')) return response({ notifications: [], unread_count: 0, total: 0 });
    if (pathname.endsWith('/schedules/status')) return response({ scheduler_enabled: false, running: false, default_timezone: 'UTC' });
    if (pathname.endsWith('/assignments') && options.method !== 'POST') return response({ assignments: extras.assignments || [] });
    if (pathname.includes('/assignments/auto-assign/')) return response({ status: 'queued', assigned_to: null });
    return response(extras[pathname] ?? []);
  });
}

const navigateToProjectPage = async (label) => {
  fireEvent.click(await screen.findByRole('button', { name: /^Projects$/i }));
  const cardLabels = { 'Qualified leads': 'Qualified Leads', Assignments: 'Assignments' };
  fireEvent.click(await screen.findByRole('button', { name: new RegExp(`^Open ${cardLabels[label] || label}$`, 'i') }));
};

beforeEach(() => {
  localStorage.clear();
  jest.clearAllMocks();
  window.history.replaceState({}, '', '/');
});

afterEach(() => jest.restoreAllMocks());

describe('Persistent qualification and assignment screens', () => {
  test('loads persisted qualification states and does not evaluate without enabled configuration', async () => {
    const fetchSpy = setupFetch(adminUser);
    render(<App />);
    await navigateToProjectPage('Qualified leads');

    expect(await screen.findByTestId('persistent-qualified-leads')).toBeInTheDocument();
    expect(await screen.findByText('Synthetic React and FastAPI project')).toBeInTheDocument();
    expect(screen.getByText('Synthetic React and FastAPI project').closest('article')).toHaveTextContent(/approved.*84\/100/);
    expect(screen.getByText(/No enabled rubric is active/)).toBeInTheDocument();
    expect(screen.getByRole('button', { name: 'Evaluate' })).toBeDisabled();
    expect(screen.queryByText(/Commercial Fit Score|Mock Rule|Demo decision/i)).not.toBeInTheDocument();

    fireEvent.change(screen.getByLabelText('Qualification status'), { target: { value: 'pending' } });
    expect(await screen.findByText('Synthetic React and FastAPI project')).toBeInTheDocument();
    expect(screen.getByText('Synthetic React and FastAPI project').closest('article')).toHaveTextContent(/Qualification: pending.*Score: unavailable/);
    const calls = fetchSpy.mock.calls.map(([url]) => String(url));
    expect(calls.some((url) => url.includes('/projects/search?qualifying_status=approved'))).toBe(true);
    expect(calls.some((url) => url.includes('/projects/search?qualifying_status=pending'))).toBe(true);
    expect(calls.some((url) => url.includes('/platforms/qualification/config'))).toBe(true);
    expect(calls.some((url) => url.includes('/qualification/evaluate'))).toBe(false);
  });

  test('Admin edits organization qualification criteria through the versioned backend contract', async () => {
    let savedPayload = null;
    const fetchSpy = setupFetch(adminUser, {
      qualificationConfigResponse: { configuration: null, configuration_write_available: true },
      onQualificationConfigSave: (payload) => { savedPayload = payload; },
    });
    render(<App />);
    await navigateToProjectPage('Qualified leads');

    fireEvent.click(await screen.findByRole('button', { name: 'Configure criteria' }));
    fireEvent.click(screen.getByLabelText('Website and web application development'));
    fireEvent.change(screen.getByLabelText('Minimum qualification score'), { target: { value: '72' } });
    fireEvent.click(screen.getByLabelText('Enable this qualification rubric for this organization'));
    fireEvent.click(screen.getByRole('button', { name: 'Save criteria' }));

    await waitFor(() => expect(savedPayload).not.toBeNull());
    expect(savedPayload.expected_version).toBe(0);
    expect(savedPayload.enabled).toBe(true);
    expect(savedPayload.mandatory_eligibility_rules.allowed_services).not.toContain('web_development');
    expect(savedPayload.mandatory_eligibility_rules.minimum_qualification_score).toBe(72);
    expect(savedPayload.mandatory_eligibility_rules.reject_expired).toBe(true);
    expect(savedPayload.commercial_scoring_weights).toEqual({
      service_fit: 25, technology_fit: 15, commercial_potential: 20,
      client_quality: 15, market_potential: 10, engagement_potential: 10, feasibility: 5,
    });
    expect(fetchSpy.mock.calls.some(([url, options]) =>
      String(url).endsWith('/platforms/qualification/config') && options.method === 'PUT'
    )).toBe(true);
    expect(await screen.findByText(/Qualification criteria saved as version 1 and enabled/i)).toBeInTheDocument();
  });

  test('Admin evaluates loaded pending opportunities through the persistent API and reports actual outcomes', async () => {
    const evaluationCalls = [];
    const fetchSpy = setupFetch(adminUser, {
      pendingProjects: [
        { ...approvedOpportunity, id: 'pending-one', title: 'Pending one', qualifying_status: 'pending', qualification_score: null },
        { ...approvedOpportunity, id: 'pending-two', title: 'Pending two', qualifying_status: 'pending', qualification_score: null },
      ],
      qualificationConfigResponse: {
        configuration: { enabled: true, version: 2, mandatory_eligibility_rules: {}, commercial_scoring_weights: {} },
        configuration_write_available: true,
      },
      onQualificationEvaluate: (associationId, payload) => {
        evaluationCalls.push({ associationId, payload });
        return {
          qualification_persisted: true,
          evaluation: { qualification: { status: associationId === 'pending-one' ? 'approved' : 'pending' } },
        };
      },
    });
    render(<App />);
    await navigateToProjectPage('Qualified leads');

    const evaluateButton = await screen.findByRole('button', { name: 'Evaluate pending (2)' });
    fireEvent.click(evaluateButton);
    expect(await screen.findByText(/Persisted evaluations: 2\. Outcomes: 1 approved, 0 rejected, 1 pending review\./)).toBeInTheDocument();
    expect(evaluationCalls.map(({ associationId }) => associationId)).toEqual(['pending-one', 'pending-two']);
    expect(evaluationCalls.every(({ payload }) => payload.idempotency_key)).toBe(true);
    expect(evaluationCalls[0].payload.idempotency_key).not.toBe(evaluationCalls[1].payload.idempotency_key);
    expect(fetchSpy.mock.calls.filter(([url, options]) => String(url).includes('/qualification/evaluate') && options.method === 'POST')).toHaveLength(2);
  });

  test('Admin manually approves an eligible pending opportunity without creating a score and sees persisted history', async () => {
    let approved = false;
    let manualPayload = null;
    const opportunity = {
      ...approvedOpportunity,
      id: 'manual-pending',
      title: 'Synthetic eligible opportunity with missing commercial evidence',
      description: 'Build an authorized synthetic service with documented scope but missing client history.',
      qualifying_status: 'pending',
      eligibility_status: 'eligible',
      qualification_score: null,
      qualification_method: 'automated',
      workflow_status: 'open',
      required_technologies: ['React'],
      manual_approval_reason: null,
    };
    const fetchSpy = setupFetch(adminUser, {
      approvedProjects: () => approved ? [{ ...opportunity, qualifying_status: 'approved', qualification_method: 'manual', manual_approval_reason: manualPayload?.justification, manual_approved_by: adminUser.id, manual_approved_at: '2026-12-25T09:00:00Z' }] : [],
      pendingProjects: () => approved ? [] : [opportunity],
      qualificationConfigResponse: { configuration: { enabled: true, version: 2 }, configuration_write_available: true, manual_approval_available: true },
      onManualApprove: (associationId, payload) => {
        manualPayload = payload;
        approved = true;
        return {
          qualification_persisted: true,
          association: { ...opportunity, id: associationId, qualifying_status: 'approved', qualification_method: 'manual', qualification_score: null, manual_approval_reason: payload.justification, manual_approved_by: adminUser.id, manual_approved_at: '2026-12-25T09:00:00Z' },
        };
      },
      onQualificationHistory: () => ({ items: [{
        id: 'manual-history-1', action: 'qualified', actor_id: adminUser.id, created_at: '2026-12-25T09:00:00Z',
        after_state: { qualification_method: 'manual', qualification_score: null, manual_approval_reason: manualPayload?.justification },
      }] }),
    });
    render(<App />);
    await navigateToProjectPage('Qualified leads');
    fireEvent.change(await screen.findByLabelText('Qualification status'), { target: { value: 'pending' } });
    fireEvent.click(await screen.findByRole('button', { name: 'Approve manually' }));
    const dialog = await screen.findByRole('dialog', { name: 'Approve manually' });
    expect(within(dialog).getByText(/missing criteria/i)).toBeInTheDocument();
    expect(await within(dialog).findByText(/No criterion-level commercial evidence has been saved/)).toBeInTheDocument();
    fireEvent.change(within(dialog).getByLabelText(/Business justification/i), {
      target: { value: 'The documented service scope fits our capability; Admin accepts the unknown client history for review.' },
    });
    fireEvent.click(within(dialog).getByLabelText(/I confirm this eligible, open opportunity/i));
    fireEvent.click(within(dialog).getByRole('button', { name: 'Confirm approval' }));

    await waitFor(() => expect(manualPayload).not.toBeNull());
    expect(manualPayload.confirmed).toBe(true);
    expect(manualPayload.idempotency_key).toBeTruthy();
    expect(manualPayload.justification).toMatch(/documented service scope/);
    expect(await screen.findByText(/Manually Approved\. The decision and rationale were saved/)).toBeInTheDocument();
    expect(await screen.findByText('Manually Approved')).toBeInTheDocument();
    expect(await screen.findByRole('button', { name: 'Team Assignments' })).toBeInTheDocument();
    expect(await screen.findByText(/Rationale: The documented service scope/)).toBeInTheDocument();
    expect(fetchSpy.mock.calls.some(([url, options]) => String(url).includes('/qualification/manual-approve') && options.method === 'POST')).toBe(true);
  });

  test('opportunity-level Ask AI opens the shared assistant with a reviewable grounded instruction', async () => {
    setupFetch(adminUser, {
      qualificationConfigResponse: { configuration: { enabled: true, version: 2 }, configuration_write_available: true },
    });
    render(<App />);
    await navigateToProjectPage('Qualified leads');
    fireEvent.click(await screen.findByRole('button', { name: 'Ask AI' }));

    const message = await screen.findByLabelText('Message the assistant');
    await waitFor(() => expect(message.value).toContain('Synthetic React and FastAPI project'));
    expect(message.value).toContain('persist through the authorized qualification service');
    expect(screen.getByRole('button', { name: 'Send message' })).toBeEnabled();
    expect(screen.queryByText(/workflow completed/i)).not.toBeInTheDocument();
  });

  test('Admin auto-assignment uses the persistent round-robin endpoint and reports queue state truthfully', async () => {
    const fetchSpy = setupFetch(adminUser);
    render(<App />);
    await navigateToProjectPage('Assignments');

    expect(await screen.findByTestId('persistent-assignments')).toBeInTheDocument();
    expect(await screen.findByText(approvedOpportunity.title)).toBeInTheDocument();
    fireEvent.click(screen.getByRole('button', { name: 'Auto-assign' }));

    await waitFor(() => expect(fetchSpy.mock.calls.some(([url, options]) =>
      String(url).includes('/assignments/auto-assign/synthetic-opportunity-1') && options.method === 'POST'
    )).toBe(true));
    expect(await screen.findByText(/shared assignment queue/)).toBeInTheDocument();
    expect(fetchSpy.mock.calls.some(([url]) => String(url).endsWith('/users'))).toBe(false);
  });

  test('Admin can inspect scoped, evidence-based employee recommendations without changing assignment state', async () => {
    const recommendation = {
      opportunity_id: approvedOpportunity.id,
      required_skills: ['React', 'FastAPI'],
      status: 'recommended',
      explanation: 'Employees with verified skills and remaining capacity are listed.',
      candidates: [{ employee_id: 'synthetic-employee-1', employee_name: 'Synthetic Employee',
        availability: 'available', current_workload: 1, capacity: 4, skill_fit: 'matched',
        matched_skills: ['React', 'FastAPI'], missing_skills: [],
        explanation: 'Verified profile covers all recorded project requirements.' }],
    };
    const fetchSpy = setupFetch(adminUser, {
      '/assignments/synthetic-opportunity-1/recommendations': recommendation,
      '/teams/workforce': [{ user_id: 'synthetic-employee-1', full_name: 'Synthetic Employee', availability: 'available', capacity: 4, current_workload: 1, is_active: true }],
    });
    render(<App />);
    await navigateToProjectPage('Assignments');
    fireEvent.click(await screen.findByRole('button', { name: 'Recommend employee' }));
    expect(await screen.findByText('Verified profile covers all recorded project requirements.')).toBeInTheDocument();
    expect(screen.getByText(/Matched: React, FastAPI/)).toBeInTheDocument();
    expect(screen.getByText(/workload 1\/4/)).toBeInTheDocument();
    expect(fetchSpy.mock.calls.some(([url, options]) =>
      String(url).endsWith('/assignments/synthetic-opportunity-1/recommendations') && (!options.method || options.method === 'GET')
    )).toBe(true);
    expect(fetchSpy.mock.calls.some(([, options]) => options.method === 'POST')).toBe(false);
  });

  test('Admin can add an available organization teammate as a collaborator through the persistent API', async () => {
    const fetchSpy = setupFetch(adminUser, {
      assignments: [{ project_id: 'synthetic-opportunity-1', assigned_to: 'synthetic-owner', status: 'active', collaborator_ids: [] }],
      '/teams/workforce': [
        { user_id: 'synthetic-owner', full_name: 'Responsible owner', availability: 'available', capacity: 4, current_workload: 1, is_active: true },
        { user_id: 'synthetic-collaborator', full_name: 'Available teammate', availability: 'available', capacity: 4, current_workload: 1, is_active: true },
      ],
    });
    render(<App />);
    await navigateToProjectPage('Assignments');

    fireEvent.change(await screen.findByLabelText('Add collaborator to Synthetic React and FastAPI project'), {
      target: { value: 'synthetic-collaborator' },
    });
    fireEvent.click(screen.getByRole('button', { name: 'Add collaborator' }));
    await waitFor(() => expect(fetchSpy.mock.calls.some(([url, options]) => (
      String(url).endsWith('/assignments/synthetic-opportunity-1/collaborators')
      && options.method === 'POST'
      && JSON.parse(options.body).user_id === 'synthetic-collaborator'
    ))).toBe(true));
  });

  test('empty assignment state links to qualification review without fabricating work', async () => {
    setupFetch(adminUser, { approvedProjects: [] });
    render(<App />);
    await navigateToProjectPage('Assignments');
    expect(await screen.findByText('No approved opportunities are ready for assignment.')).toBeInTheDocument();
    expect(screen.getByRole('link', { name: 'Review Qualified Leads' })).toHaveAttribute('href', '/projects/qualified');
    expect(screen.queryByRole('button', { name: 'Auto-assign' })).not.toBeInTheDocument();
  });

  test('Viewer sees persisted assignment data without write controls or member directory access', async () => {
    const fetchSpy = setupFetch(viewerUser);
    render(<App />);
    await navigateToProjectPage('Assignments');

    expect(await screen.findByTestId('persistent-assignments')).toBeInTheDocument();
    expect(await screen.findByText(approvedOpportunity.title)).toBeInTheDocument();
    expect(screen.queryByRole('button', { name: 'Auto-assign' })).not.toBeInTheDocument();
    expect(screen.queryByPlaceholderText('Member UUID')).not.toBeInTheDocument();
    expect(screen.queryByText(/Sample Assignee Slot/i)).not.toBeInTheDocument();
    expect(fetchSpy.mock.calls.some(([url]) => String(url).endsWith('/users'))).toBe(false);
  });
});
