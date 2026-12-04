import React from 'react';
import { render, screen, fireEvent, waitFor, act } from '@testing-library/react';
import App from '../App';

const adminUser = {
  id: 'a0000000-0000-0000-0000-000000000001',
  email: 'admin@scrapescout.com',
  role: 'admin',
  full_name: 'System Administrator',
};

const viewerUser = {
  id: 'a0000000-0000-0000-0000-000000000002',
  email: 'viewer@scrapescout.com',
  role: 'viewer',
  full_name: 'Project Viewer',
};

const sampleProjects = [
  {
    id: 'p-1',
    source_id: 'src-1',
    title: 'React & FastAPI Dashboard',
    description: 'Detailed scope for building an enterprise analytics dashboard with charts and auth.',
    project_type: 'Web',
    required_technologies: ['React', 'FastAPI'],
    client_name: 'Acme Studio',
    location: 'Remote',
    budget: '3000',
    currency: 'USD',
    deadline: '2026-12-20T00:00:00Z',
    original_url: 'https://example.com/p-1',
    category: 'Web Development',
    confidence_score: 0.91,
    is_duplicate: false,
  },
  {
    id: 'p-2',
    source_id: 'src-1',
    title: 'Quick Landing Page',
    description: 'Short brief',
    project_type: 'Web',
    required_technologies: [],
    client_name: null,
    location: null,
    budget: null,
    currency: null,
    deadline: null,
    original_url: 'https://example.com/p-2',
    category: 'Web Development',
    confidence_score: 0.55,
    is_duplicate: false,
  },
];

const settleAsyncUpdates = async () => {
  await act(async () => {
    await new Promise((resolve) => setTimeout(resolve, 350));
  });
};

beforeEach(() => {
  localStorage.clear();
  jest.clearAllMocks();
});

afterEach(() => {
  jest.restoreAllMocks();
});

describe('Qualified Leads & Score Explanations', () => {
  test('separates real classifier confidence_score from mock commercial fit score and explains factors', async () => {
    localStorage.setItem('scrapescout_token', 'admin-token');
    localStorage.setItem('scrapescout_user', JSON.stringify(adminUser));

    jest.spyOn(global, 'fetch').mockImplementation((url) => {
      const urlStr = String(url);
      if (urlStr.includes('/auth/me')) {
        return Promise.resolve({ ok: true, json: () => Promise.resolve(adminUser) });
      }
      if (urlStr.includes('/projects/search') || urlStr.endsWith('/projects')) {
        return Promise.resolve({ ok: true, json: () => Promise.resolve(sampleProjects) });
      }
      if (urlStr.includes('/sources')) {
        return Promise.resolve({
          ok: true,
          json: () => Promise.resolve([{ id: 'src-1', name: 'Truelancer', is_active: true }]),
        });
      }
      return Promise.resolve({ ok: true, json: () => Promise.resolve([]) });
    });

    render(<App />);

    fireEvent.click(await screen.findByRole('button', { name: /Qualified Leads/i }));

    expect(await screen.findByText('Demo / Mock Data — Pending Backend API')).toBeInTheDocument();
    expect((await screen.findAllByText('React & FastAPI Dashboard')).length).toBeGreaterThanOrEqual(1);
    expect(screen.getAllByText('0.91').length).toBeGreaterThanOrEqual(1);
    expect(screen.getAllByText(/Keyword Classifier Confidence/i).length).toBeGreaterThanOrEqual(1);
    expect(screen.getAllByText(/Commercial Fit Score/i).length).toBeGreaterThanOrEqual(1);
    expect(screen.getByText(/Budget Clarity \(Mock Rule\)/i)).toBeInTheDocument();
    expect(screen.getAllByRole('progressbar', { name: /Demo commercial fit score/i }).length).toBeGreaterThanOrEqual(1);

    fireEvent.change(screen.getByLabelText(/Search Leads/i), { target: { value: 'FastAPI' } });
    expect(screen.getAllByText('React & FastAPI Dashboard').length).toBeGreaterThanOrEqual(1);
    expect(screen.queryByText('Quick Landing Page')).not.toBeInTheDocument();
    fireEvent.change(screen.getByLabelText(/Search Leads/i), { target: { value: '' } });

    // Select second lead and save a local demo decision override
    const explainButtons = screen.getAllByRole('button', { name: /Explain Score/i });
    fireEvent.click(explainButtons[1]);

    fireEvent.change(screen.getByLabelText(/Demo Qualification Decision/i), {
      target: { value: 'disqualified' },
    });
    fireEvent.change(screen.getByLabelText(/Reviewer Notes/i), {
      target: { value: 'Missing budget and scope details.' },
    });
    fireEvent.click(screen.getByRole('button', { name: /Save Demo Decision/i }));

    await waitFor(() => {
      expect(screen.getByText('Disqualified (Mock Preview)').closest('.stat-card')).toHaveTextContent('1');
    });
    expect(screen.getByRole('status')).toHaveTextContent(/saved in this session only/i);

    await settleAsyncUpdates();
  });
});

describe('Team Assignments & Employee Availability Visibility', () => {
  test('loads real users for admin with Pending Backend API default availability and local assignment preview', async () => {
    localStorage.setItem('scrapescout_token', 'admin-token');
    localStorage.setItem('scrapescout_user', JSON.stringify(adminUser));

    jest.spyOn(global, 'fetch').mockImplementation((url) => {
      const urlStr = String(url);
      if (urlStr.includes('/auth/me')) {
        return Promise.resolve({ ok: true, json: () => Promise.resolve(adminUser) });
      }
      if (urlStr.endsWith('/users')) {
        return Promise.resolve({ ok: true, json: () => Promise.resolve([adminUser, viewerUser]) });
      }
      if (urlStr.includes('/projects/search') || urlStr.endsWith('/projects')) {
        return Promise.resolve({ ok: true, json: () => Promise.resolve(sampleProjects) });
      }
      return Promise.resolve({ ok: true, json: () => Promise.resolve([]) });
    });

    render(<App />);

    fireEvent.click(await screen.findByRole('button', { name: /Assignments/i }));

    expect(
      (await screen.findAllByText('Demo / Mock Data — Pending Backend API')).length
    ).toBeGreaterThanOrEqual(1);
    expect((await screen.findAllByText('Project Viewer')).length).toBeGreaterThanOrEqual(1);
    expect(screen.getAllByText('Pending Backend API (Unverified)').length).toBeGreaterThanOrEqual(2);

    // Assign first real project to Project Viewer in local demo state
    const assignSelect = screen.getByLabelText('Assign React & FastAPI Dashboard');
    fireEvent.change(assignSelect, { target: { value: viewerUser.id } });

    fireEvent.change(screen.getByLabelText(/Assignment status/i), { target: { value: 'Assigned' } });
    expect(screen.getByText('React & FastAPI Dashboard')).toBeInTheDocument();
    expect(screen.queryByText('Quick Landing Page')).not.toBeInTheDocument();
    fireEvent.change(screen.getByLabelText(/Assignment status/i), { target: { value: 'All' } });

    // Filter to Unassigned Only -> only second project remains
    fireEvent.change(screen.getByLabelText(/Filter by Assignee/i), {
      target: { value: 'Unassigned' },
    });
    expect(screen.queryByText('React & FastAPI Dashboard')).not.toBeInTheDocument();
    expect(screen.getByText('Quick Landing Page')).toBeInTheDocument();

    await settleAsyncUpdates();
  });

  test('shows placeholder slots for viewer without calling /users', async () => {
    localStorage.setItem('scrapescout_token', 'viewer-token');
    localStorage.setItem('scrapescout_user', JSON.stringify(viewerUser));

    const fetchSpy = jest.spyOn(global, 'fetch').mockImplementation((url) => {
      const urlStr = String(url);
      if (urlStr.includes('/auth/me')) {
        return Promise.resolve({ ok: true, json: () => Promise.resolve(viewerUser) });
      }
      if (urlStr.includes('/projects/search') || urlStr.endsWith('/projects')) {
        return Promise.resolve({ ok: true, json: () => Promise.resolve(sampleProjects) });
      }
      return Promise.resolve({ ok: true, json: () => Promise.resolve([]) });
    });

    render(<App />);

    fireEvent.click(await screen.findByRole('button', { name: /Assignments/i }));

    expect(
      (await screen.findAllByText(/Sample Assignee Slot A \(Demo Placeholder\)/i)).length
    ).toBeGreaterThanOrEqual(1);
    expect(
      screen.getByText((_, element) =>
        element.tagName === 'P' && element.textContent.includes('GET /users is Admin-only')
      )
    ).toBeInTheDocument();

    const usersCalls = fetchSpy.mock.calls.filter(([url]) => String(url).endsWith('/users'));
    expect(usersCalls).toHaveLength(0);
    await settleAsyncUpdates();
  });
});
