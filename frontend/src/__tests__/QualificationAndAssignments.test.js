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
      if (status === 'approved') return response([approvedOpportunity]);
      if (status === 'pending') return response([{ ...approvedOpportunity, id: 'synthetic-pending', qualifying_status: 'pending', qualification_score: null }]);
      return response([]);
    }
    if (pathname.endsWith('/platforms/qualification/config')) {
      return response({ configuration: { enabled: false, version: 2 } });
    }
    if (pathname.endsWith('/analytics/dashboard')) return response({ total_projects: 0 });
    if (pathname.endsWith('/analytics/daily-opportunities')) return response({ total_projects: 0, projects: [] });
    if (pathname.endsWith('/notifications')) return response({ notifications: [], unread_count: 0, total: 0 });
    if (pathname.endsWith('/schedules/status')) return response({ scheduler_enabled: false, running: false, default_timezone: 'UTC' });
    if (pathname.endsWith('/assignments') && options.method !== 'POST') return response({ assignments: [] });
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
    expect(screen.getByText(/No enabled organization qualification configuration is available/)).toBeInTheDocument();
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
