import React from 'react';
import { fireEvent, render, screen, waitFor } from '@testing-library/react';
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
      if (status === 'approved') return response(extras.approvedProjects ?? [approvedOpportunity]);
      if (status === 'pending') return response([{ ...approvedOpportunity, id: 'synthetic-pending', qualifying_status: 'pending', qualification_score: null }]);
      return response([]);
    }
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
    expect(screen.getByText('Synthetic React and FastAPI project').closest('article')).toHaveTextContent(/pending.*score unavailable/);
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
