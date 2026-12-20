import React from 'react';
import { render, screen, fireEvent, waitFor, act, within } from '@testing-library/react';
import App from './App';

const mockUser = {
  id: 'a0000000-0000-0000-0000-000000000001',
  email: 'admin@scrapescout.com',
  role: 'admin',
  full_name: 'System Administrator',
};

const mockProject = {
  id: 'p0000000-0000-0000-0000-000000000001',
  title: 'Full Stack React Application',
  description: 'Build a dashboard with React and FastAPI',
  project_type: 'Web',
  required_technologies: ['React', 'FastAPI', 'Python'],
  client_name: 'Acme Corp',
  location: 'Remote',
  budget: '1500',
  currency: 'USD',
  posted_date: '2026-11-10T10:00:00Z',
  deadline: '2026-12-01T00:00:00Z',
  original_url: 'https://example.com/project/1',
  category: 'Web Development',
  confidence_score: 0.95,
  qualifying_status: 'approved',
  qualification_score: 82,
  is_duplicate: false,
  created_at: '2026-11-10T10:00:00Z',
};

const mockAnalytics = {
  total_projects: 42,
  projects_today: 5,
  projects_by_type: { Web: 30, App: 8, Both: 4 },
  scraping_runs: { total: 10, successful: 9, failed: 1, running: 0 },
  projects_by_source: [{ source_name: 'Truelancer', project_count: 42 }],
};

const mockNotification = {
  id: 'n0000000-0000-0000-0000-000000000001',
  title: 'New High Priority Lead',
  message: 'Discovered high-budget full-stack project.',
  type: 'high_priority',
  is_read: false,
  created_at: new Date().toISOString(),
};

beforeEach(() => {
  localStorage.clear();
  jest.clearAllMocks();
  window.history.replaceState({}, '', '/');
});

afterEach(() => {
  jest.restoreAllMocks();
});

const settleAsyncAppUpdates = async () => {
  await act(async () => {
    // App initialization includes a debounced project refresh after auth succeeds.
    await new Promise((resolve) => setTimeout(resolve, 350));
  });
};

const navigateToProjectPage = async (label) => {
  fireEvent.click(await screen.findByRole('button', { name: /^Projects$/i }));
  const cardLabels = {
    'Sources & keywords': 'Sources & Platforms',
    'Scraping activity': 'Scraping Activity',
    'Qualified leads': 'Qualified Leads',
    'Discovery & all projects': 'Discovery & All Projects',
  };
  fireEvent.click(await screen.findByRole('button', { name: new RegExp(`^Open ${cardLabels[label] || label}$`, 'i') }));
};

const navigateToSettingsPage = async (label) => {
  const primaryNav = screen.getByRole('navigation', { name: /Primary navigation/i });
  fireEvent.click(within(primaryNav).getByRole('button', { name: /^Settings$/i }));
  const cardLabels = { Scheduler: 'Scheduler Configuration', 'Account & appearance': 'Account Management' };
  fireEvent.click(await screen.findByRole('button', { name: new RegExp(`^Open ${cardLabels[label] || label}$`, 'i') }));
};

test('renders invitation-only sign-in without public registration', () => {
  render(<App />);

  expect(screen.getByRole('heading', { name: /ScrapeScout/i })).toBeInTheDocument();
  expect(screen.queryByRole('button', { name: /Register|Create Account/i })).not.toBeInTheDocument();
  expect(screen.getByPlaceholderText(/Email address/i)).toBeInTheDocument();
  expect(screen.getByPlaceholderText(/Password/i)).toBeInTheDocument();
  expect(screen.getByLabelText(/Email address/i)).toHaveAttribute('autoComplete', 'email');
  expect(screen.getByLabelText(/^Password$/i)).toHaveAttribute('autoComplete', 'current-password');
  expect(screen.getByText(/Access is invitation-only/i)).toBeInTheDocument();
  expect(screen.getByRole('button', { name: /Access Workspace/i })).toBeInTheDocument();
});

test('login accepts a one-time invitation token from the cleaned fragment', async () => {
  const invitationToken = 'z'.repeat(43);
  window.history.replaceState({}, '', `/#invite=${invitationToken}`);
  const requests = [];
  jest.spyOn(global, 'fetch').mockImplementation((url, options = {}) => {
    if (String(url).includes('/auth/login')) {
      requests.push(JSON.parse(options.body));
      return Promise.resolve({ ok: true, json: () => Promise.resolve({ access_token: 'invite-auth-token', user: mockUser }) });
    }
    return Promise.resolve({ ok: false, status: 503, json: () => Promise.resolve({ detail: 'Unavailable' }) });
  });

  render(<App />);
  expect(await screen.findByText(/Invitation link detected/i)).toBeInTheDocument();
  fireEvent.change(screen.getByLabelText(/Email address/i), { target: { value: mockUser.email } });
  fireEvent.change(screen.getByLabelText(/^Password$/i), { target: { value: 'safe-test-password' } });
  fireEvent.click(screen.getByRole('button', { name: /Access Workspace/i }));

  await waitFor(() => expect(requests).toHaveLength(1));
  expect(requests[0]).toMatchObject({ email: mockUser.email, invitation_token: invitationToken });
  expect(window.location.hash).toBe('');
});

test('does not render account creation fields or registration controls', () => {
  render(<App />);

  expect(screen.queryByLabelText(/Full name/i)).not.toBeInTheDocument();
  expect(screen.queryByPlaceholderText(/Full Name/i)).not.toBeInTheDocument();
  expect(screen.queryByRole('button', { name: /Create Account|Register/i })).not.toBeInTheDocument();
  expect(screen.getByRole('button', { name: /Access Workspace/i })).toBeInTheDocument();
});

test('displays authentication error on invalid credentials', async () => {
  jest.spyOn(global, 'fetch').mockImplementation((url) => {
    if (String(url).includes('/auth/login')) {
      return Promise.resolve({
        ok: false,
        status: 401,
        json: () => Promise.resolve({ detail: 'Invalid email or password.' }),
      });
    }
    return Promise.reject(new Error('Unknown url'));
  });

  render(<App />);

  fireEvent.change(screen.getByPlaceholderText(/Email address/i), {
    target: { value: 'user@example.com' },
  });
  fireEvent.change(screen.getByPlaceholderText(/Password/i), {
    target: { value: 'wrongpassword' },
  });

  fireEvent.click(screen.getByRole('button', { name: /Access Workspace/i }));

  await waitFor(() => {
    expect(screen.getByRole('alert')).toHaveTextContent(/Invalid email or password/i);
  });
});

test('authenticates successfully and renders dashboard with stats and projects', async () => {
  jest.spyOn(global, 'fetch').mockImplementation((url) => {
    const urlStr = String(url);
    if (urlStr.includes('/auth/login')) {
      return Promise.resolve({
        ok: true,
        json: () => Promise.resolve({
          access_token: 'fake-jwt-token-123',
          token_type: 'bearer',
          user: mockUser,
        }),
      });
    }
    if (urlStr.includes('/analytics/dashboard')) {
      return Promise.resolve({
        ok: true,
        json: () => Promise.resolve(mockAnalytics),
      });
    }
    if (urlStr.includes('/projects/search') || urlStr.endsWith('/projects')) {
      return Promise.resolve({
        ok: true,
        json: () => Promise.resolve([mockProject]),
      });
    }
    if (urlStr.includes('/sources')) {
      return Promise.resolve({
        ok: true,
        json: () => Promise.resolve([{ id: 's1', name: 'Truelancer' }]),
      });
    }
    if (urlStr.includes('/analytics/daily-opportunities')) {
      return Promise.resolve({
        ok: true,
        json: () => Promise.resolve({
          title: "Today's Project Opportunities",
          total_projects: 1,
          timezone: 'Asia/Kolkata',
          projects: [mockProject],
        }),
      });
    }
    if (urlStr.includes('/notifications')) {
      return Promise.resolve({
        ok: true,
        json: () => Promise.resolve({
          notifications: [mockNotification],
          unread_count: 1,
          total: 1,
        }),
      });
    }
    return Promise.resolve({ ok: true, json: () => Promise.resolve([]) });
  });

  render(<App />);

  fireEvent.change(screen.getByPlaceholderText(/Email address/i), {
    target: { value: 'admin@scrapescout.com' },
  });
  fireEvent.change(screen.getByPlaceholderText(/Password/i), {
    target: { value: 'Admin@123' },
  });

  fireEvent.click(screen.getByRole('button', { name: /Access Workspace/i }));

  await waitFor(() => {
    expect(screen.getByText(/System Administrator/i)).toBeInTheDocument();
  });

  expect(screen.getAllByText(/admin/i).length).toBeGreaterThanOrEqual(1);
  expect(screen.getByText(/Total Projects/i)).toBeInTheDocument();
  expect(screen.getByText(/Web Projects/i)).toBeInTheDocument();
  expect(screen.getAllByText('Full Stack React Application').length).toBeGreaterThanOrEqual(1);
  expect(screen.getAllByText(/Build a dashboard with React and FastAPI/i).length).toBeGreaterThanOrEqual(1);
  expect(screen.getByRole('button', { name: /^Dashboard$/i })).toHaveAttribute('aria-current', 'page');
  const menuToggle = screen.getByRole('button', { name: /Toggle navigation menu/i });
  fireEvent.click(menuToggle);
  expect(menuToggle).toHaveAttribute('aria-expanded', 'true');
  expect(screen.getByRole('button', { name: /^Dashboard$/i })).toHaveFocus();
  expect(document.querySelector('.main-workspace').inert).toBe(true);
  fireEvent.keyDown(document, { key: 'Escape' });
  expect(menuToggle).toHaveAttribute('aria-expanded', 'false');
  expect(document.activeElement).toBe(menuToggle);
  await settleAsyncAppUpdates();
});

test('renders advanced search and filter controls and allows resetting', async () => {
  localStorage.setItem('scrapescout_token', 'mock-token');
  localStorage.setItem('scrapescout_user', JSON.stringify(mockUser));

  jest.spyOn(global, 'fetch').mockImplementation((url) => {
    const urlStr = String(url);
    if (urlStr.includes('/auth/me')) {
      return Promise.resolve({ ok: true, json: () => Promise.resolve(mockUser) });
    }
    if (urlStr.includes('/projects/search') || urlStr.endsWith('/projects')) {
      return Promise.resolve({ ok: true, json: () => Promise.resolve([mockProject]) });
    }
    if (urlStr.includes('/analytics/dashboard')) {
      return Promise.resolve({ ok: true, json: () => Promise.resolve(mockAnalytics) });
    }
    if (urlStr.includes('/analytics/daily-opportunities')) {
      return Promise.resolve({
        ok: true,
        json: () => Promise.resolve({ total_projects: 0, projects: [] }),
      });
    }
    return Promise.resolve({ ok: true, json: () => Promise.resolve([]) });
  });

  render(<App />);

  await waitFor(() => {
    expect(screen.getAllByRole('button', { name: /Projects/i }).length).toBeGreaterThanOrEqual(1);
  });
  await navigateToProjectPage('Discovery & all projects');

  await waitFor(() => {
    expect(screen.getByPlaceholderText(/Search keyword/i)).toBeInTheDocument();
  });

  const searchInput = screen.getByPlaceholderText(/Search keyword/i);
  fireEvent.change(searchInput, { target: { value: 'FastAPI' } });
  expect(searchInput.value).toBe('FastAPI');

  expect(screen.getByLabelText(/Project Type/i)).toBeInTheDocument();
  expect(screen.getByLabelText(/Category/i)).toBeInTheDocument();
  expect(screen.getByLabelText(/Technology/i)).toBeInTheDocument();
  expect(screen.getByLabelText(/Location/i)).toBeInTheDocument();
  expect(screen.getByLabelText(/Posted From/i)).toBeInTheDocument();
  expect(screen.getByLabelText(/Posted To/i)).toBeInTheDocument();

  const clearBtn = screen.getByRole('button', { name: /Clear Filters/i });
  fireEvent.click(clearBtn);

  expect(searchInput.value).toBe('');
  await settleAsyncAppUpdates();
});

test('renders export controls for CSV and Excel', async () => {
  localStorage.setItem('scrapescout_token', 'mock-token');
  localStorage.setItem('scrapescout_user', JSON.stringify(mockUser));

  jest.spyOn(global, 'fetch').mockImplementation((url) => {
    const urlStr = String(url);
    if (urlStr.includes('/auth/me')) {
      return Promise.resolve({ ok: true, json: () => Promise.resolve(mockUser) });
    }
    if (urlStr.includes('/projects/export')) {
      return Promise.resolve({
        ok: true,
        blob: () => Promise.resolve(new Blob(['id,title\n1,Test'], { type: 'text/csv' })),
      });
    }
    return Promise.resolve({ ok: true, json: () => Promise.resolve([]) });
  });

  global.URL.createObjectURL = jest.fn(() => 'blob:mock-url');
  global.URL.revokeObjectURL = jest.fn();
  jest.spyOn(HTMLAnchorElement.prototype, 'click').mockImplementation(() => {});

  render(<App />);

  const exportsNavBtn = await screen.findByRole('button', { name: /Exports/i });
  fireEvent.click(exportsNavBtn);

  await waitFor(() => {
    expect(screen.getByRole('button', { name: /Export CSV/i })).toBeInTheDocument();
  });

  const exportExcelBtn = screen.getByRole('button', { name: /Export Excel/i });
  expect(exportExcelBtn).toBeInTheDocument();

  const exportCsvBtn = screen.getByRole('button', { name: /Export CSV/i });
  fireEvent.click(exportCsvBtn);

  await waitFor(() => {
    expect(global.URL.createObjectURL).toHaveBeenCalled();
  });
  await settleAsyncAppUpdates();
});

test('renders notifications panel and marks notification as read', async () => {
  localStorage.setItem('scrapescout_token', 'mock-token');
  localStorage.setItem('scrapescout_user', JSON.stringify(mockUser));

  jest.spyOn(global, 'fetch').mockImplementation((url, opts) => {
    const urlStr = String(url);
    if (urlStr.includes('/auth/me')) {
      return Promise.resolve({ ok: true, json: () => Promise.resolve(mockUser) });
    }
    if (urlStr.endsWith('/notifications')) {
      return Promise.resolve({
        ok: true,
        json: () => Promise.resolve({
          notifications: [mockNotification],
          unread_count: 1,
          total: 1,
        }),
      });
    }
    if (urlStr.includes('/notifications/') && urlStr.endsWith('/read')) {
      return Promise.resolve({
        ok: true,
        json: () => Promise.resolve({ status: 'success', id: mockNotification.id }),
      });
    }
    return Promise.resolve({ ok: true, json: () => Promise.resolve([]) });
  });

  render(<App />);

  await waitFor(() => {
    expect(screen.getByRole('button', { name: /View notifications/i })).toBeInTheDocument();
  });

  expect(await screen.findByText('1')).toBeInTheDocument();
  fireEvent.click(screen.getByRole('button', { name: /View notifications/i }));

  expect(screen.getByText('New High Priority Lead')).toBeInTheDocument();
  expect(screen.getByText(/Discovered high-budget full-stack project/i)).toBeInTheDocument();

  const markReadBtn = screen.getByRole('button', { name: /Mark read/i });
  fireEvent.click(markReadBtn);

  await waitFor(() => {
    expect(screen.queryByRole('button', { name: /Mark read/i })).not.toBeInTheDocument();
  });
  await settleAsyncAppUpdates();
});

test('handles sign out and returns to login screen', async () => {
  localStorage.setItem('scrapescout_token', 'mock-token');
  localStorage.setItem('scrapescout_user', JSON.stringify(mockUser));

  jest.spyOn(global, 'fetch').mockImplementation((url) => {
    const urlStr = String(url);
    if (urlStr.includes('/auth/me')) {
      return Promise.resolve({ ok: true, json: () => Promise.resolve(mockUser) });
    }
    if (urlStr.includes('/auth/logout')) {
      return Promise.resolve({ ok: true, json: () => Promise.resolve({ message: 'Logged out' }) });
    }
    return Promise.resolve({ ok: true, json: () => Promise.resolve([]) });
  });

  render(<App />);

  await waitFor(() => {
    expect(screen.getByRole('button', { name: /Sign Out/i })).toBeInTheDocument();
  });

  fireEvent.click(screen.getByRole('button', { name: /Sign Out/i }));

  await waitFor(() => {
    expect(screen.getByRole('button', { name: /Access Workspace/i })).toBeInTheDocument();
  });

  expect(localStorage.getItem('scrapescout_token')).toBeNull();
  await settleAsyncAppUpdates();
});

test('enforces role-based delete action between admin and viewer', async () => {
  const viewerUser = {
    id: 'v0000000-0000-0000-0000-000000000001',
    email: 'viewer@scrapescout.com',
    role: 'viewer',
    full_name: 'Project Viewer',
  };

  localStorage.setItem('scrapescout_token', 'mock-viewer-token');
  localStorage.setItem('scrapescout_user', JSON.stringify(viewerUser));

  jest.spyOn(global, 'fetch').mockImplementation((url) => {
    const urlStr = String(url);
    if (urlStr.includes('/auth/me')) {
      return Promise.resolve({ ok: true, json: () => Promise.resolve(viewerUser) });
    }
    if (urlStr.includes('/projects/search') || urlStr.endsWith('/projects')) {
      return Promise.resolve({ ok: true, json: () => Promise.resolve([mockProject]) });
    }
    return Promise.resolve({ ok: true, json: () => Promise.resolve([]) });
  });

  render(<App />);

  await waitFor(() => {
    expect(screen.getByText('Project Viewer')).toBeInTheDocument();
  });

  await waitFor(() => {
    expect(screen.getByText(/Read-only access/i)).toBeInTheDocument();
  });
  expect(screen.queryByRole('button', { name: /Delete/i })).not.toBeInTheDocument();
  await settleAsyncAppUpdates();
});

test('keeps six primary sections and opens existing modules from the card workspaces', async () => {
  localStorage.setItem('scrapescout_token', 'mock-token');
  localStorage.setItem('scrapescout_user', JSON.stringify(mockUser));

  jest.spyOn(global, 'fetch').mockImplementation((url) => {
    const urlStr = String(url);
    if (urlStr.includes('/auth/me')) {
      return Promise.resolve({ ok: true, json: () => Promise.resolve(mockUser) });
    }
    if (urlStr.includes('/sources')) {
      return Promise.resolve({
        ok: true,
        json: () => Promise.resolve([
          { id: 's1', name: 'Truelancer', base_url: 'https://www.truelancer.com', is_active: true },
        ]),
      });
    }
    if (urlStr.includes('/platforms/capabilities')) {
      return Promise.resolve({ ok: true, json: () => Promise.resolve({
        capabilities_evaluated: ['discover_opportunities'],
        total_platforms: 1,
        platforms: [{ platform_key: 'truelancer', display_name: 'Truelancer', base_url: 'https://www.truelancer.com', integration_status: 'connected', capabilities: { discover_opportunities: 'authorized_provider' }, compliance: { allows_automated_discovery: true }, automated_discovery_available: true, automated_discovery_max_pages: 3, automated_discovery_requires_admin: true, automated_discovery_reason: null }],
      }) });
    }
    if (urlStr.includes('/scraping-runs')) {
      return Promise.resolve({
        ok: true,
        json: () => Promise.resolve([
          {
            id: 'r1',
            source_id: 's1',
            status: 'SUCCESS',
            records_found: 4,
            started_at: '2026-11-26T10:00:00Z',
            completed_at: '2026-11-26T10:01:00Z',
            error_log: null,
          },
        ]),
      });
    }
    if (urlStr.includes('/analytics/dashboard')) {
      return Promise.resolve({ ok: true, json: () => Promise.resolve(mockAnalytics) });
    }
    return Promise.resolve({ ok: true, json: () => Promise.resolve([]) });
  });

  render(<App />);

  const primaryNav = screen.getByRole('navigation', { name: /Primary navigation/i });
  expect(within(primaryNav).getAllByRole('button')).toHaveLength(6);
  expect(within(primaryNav).getAllByRole('button').map((button) => button.textContent.trim())).toEqual([
    'Dashboard', 'Projects', 'AI Assistant', 'Exports', 'Notifications', 'Settings',
  ]);
  await navigateToProjectPage('Sources & keywords');
  expect(await screen.findByText(/Platform Integrations & Capabilities/i)).toBeInTheDocument();
  expect(screen.getByText('ScraperAPI ready')).toBeInTheDocument();
  expect(screen.getByRole('button', { name: 'Fetch from Truelancer' })).toBeEnabled();
  expect(screen.getByText(/Planned Freelance Sources/i)).toBeInTheDocument();
  expect(screen.getByText('PeoplePerHour')).toBeInTheDocument();
  expect(screen.getAllByText(/Planned · Not Connected/i).length).toBe(4);

  await navigateToProjectPage('Scraping activity');
  expect(await screen.findByRole('heading', { name: /Scraping Run History/i })).toBeInTheDocument();
  expect(await screen.findByRole('status')).toHaveTextContent(/discovery status is shown by the backend capability response/i);
  expect(screen.queryByText(/Truelancer discovery is disabled by server configuration/i)).not.toBeInTheDocument();
  expect(screen.queryByText('SUCCESS')).not.toBeInTheDocument();

  fireEvent.click(screen.getByRole('button', { name: /^Settings$/i }));
  fireEvent.click(await screen.findByRole('button', { name: /^Open Account Management$/i }));
  expect(await screen.findByText(/Appearance & Theme/i)).toBeInTheDocument();
  expect(screen.getAllByText(/System Administrator/i).length).toBeGreaterThanOrEqual(2);
  await settleAsyncAppUpdates();
});

test('collapses the sidebar without nested scroll navigation and opens workspace cards', async () => {
  renderAuthenticatedAppWithFetch((url) => Promise.resolve(emptyWorkspaceResponse(url)));
  const collapseButton = await screen.findByRole('button', { name: 'Collapse sidebar' });
  fireEvent.click(collapseButton);

  expect(screen.getByRole('button', { name: 'Dashboard' })).toHaveAttribute('title', 'Dashboard');
  fireEvent.click(screen.getByRole('button', { name: 'Projects' }));

  expect(await screen.findByRole('heading', { name: 'Project Workspace' })).toBeInTheDocument();
  expect(screen.queryByRole('navigation', { name: 'Projects workspace' })).not.toBeInTheDocument();
  expect(screen.getByRole('button', { name: /Open Discovery & All Projects/i })).toBeInTheDocument();
  expect(screen.getByRole('button', { name: 'Collapse sidebar' })).toBeInTheDocument();
  expect(document.querySelector('.sidebar')).not.toHaveClass('collapsed');
});

test('supports direct module URLs and browser history page synchronization', async () => {
  window.history.replaceState({}, '', '/projects/deals');
  renderAuthenticatedAppWithFetch((url) => Promise.resolve(emptyWorkspaceResponse(url)));
  expect(await screen.findByRole('heading', { level: 1, name: 'Deal Pipeline' })).toBeInTheDocument();

  window.history.pushState({ page: 'projects' }, '', '/projects');
  fireEvent.popState(window);
  expect(await screen.findByRole('heading', { name: 'Project Workspace' })).toBeInTheDocument();

  window.history.pushState({ page: 'deals' }, '', '/projects/deals');
  fireEvent.popState(window);
  expect(await screen.findByRole('heading', { level: 1, name: 'Deal Pipeline' })).toBeInTheDocument();
});

test('toggles light and dark theme and persists preference in localStorage', async () => {
  localStorage.setItem('scrapescout_token', 'mock-token');
  localStorage.setItem('scrapescout_user', JSON.stringify(mockUser));
  localStorage.setItem('scrapescout_theme', 'light');

  jest.spyOn(global, 'fetch').mockImplementation((url) => {
    const urlStr = String(url);
    if (urlStr.includes('/auth/me')) {
      return Promise.resolve({ ok: true, json: () => Promise.resolve(mockUser) });
    }
    return Promise.resolve({ ok: true, json: () => Promise.resolve([]) });
  });

  render(<App />);

  expect(await screen.findByText(mockUser.full_name)).toBeInTheDocument();
  const themeToggle = await screen.findByRole('button', {
    name: /Toggle color theme/i,
  });

  expect(themeToggle).toHaveTextContent(/Dark/);
  expect(localStorage.getItem('scrapescout_theme')).toBe('light');

  fireEvent.click(themeToggle);

  await waitFor(() => {
    expect(themeToggle).toHaveTextContent(/Light/);
  });
  expect(localStorage.getItem('scrapescout_theme')).toBe('dark');

  fireEvent.click(themeToggle);

  await waitFor(() => {
    expect(themeToggle).toHaveTextContent(/Dark/);
  });
  expect(localStorage.getItem('scrapescout_theme')).toBe('light');
  await settleAsyncAppUpdates();
});

test('keeps Truelancer discovery disabled when backend capability configuration is off', async () => {
  localStorage.setItem('scrapescout_token', 'mock-token');
  localStorage.setItem('scrapescout_user', JSON.stringify(mockUser));

  const discoveryRequests = [];

  jest.spyOn(global, 'fetch').mockImplementation((url, opts) => {
    const urlStr = String(url);
    if (urlStr.includes('/auth/me')) {
      return Promise.resolve({ ok: true, json: () => Promise.resolve(mockUser) });
    }
    if (urlStr.includes('/platforms/truelancer/discover') && opts?.method === 'POST') discoveryRequests.push(urlStr);
    if (urlStr.includes('/analytics/dashboard')) {
      return Promise.resolve({ ok: true, json: () => Promise.resolve(mockAnalytics) });
    }
    return Promise.resolve({ ok: true, json: () => Promise.resolve([]) });
  });

  render(<App />);

  const fetchBtn = await screen.findByRole('button', { name: /Fetch from Truelancer \(disabled\)/i });
  expect(fetchBtn).toBeDisabled();
  expect(fetchBtn.getAttribute('title')).toMatch(/server configuration/i);
  fireEvent.click(fetchBtn);
  expect(discoveryRequests).toHaveLength(0);
  expect(screen.queryByLabelText(/Manual fetch summary/i)).not.toBeInTheDocument();
  await settleAsyncAppUpdates();
});

test('uses the backend discovery capability and reports partial persistence without claiming success', async () => {
  let dashboardCalls = 0;
  let discoveryPayload = null;
  const fetchSpy = renderAuthenticatedAppWithFetch((url, options = {}) => {
    const path = String(url);
    if (path.includes('/auth/me')) return Promise.resolve(jsonResponse(mockUser));
    if (path.includes('/platforms/capabilities')) return Promise.resolve(jsonResponse({
      total_platforms: 1,
      capabilities_evaluated: ['discover_opportunities'],
      platforms: [{
        platform_key: 'truelancer', display_name: 'Truelancer', base_url: 'https://www.truelancer.com',
        integration_status: 'connected', capabilities: { discover_opportunities: 'authorized_provider' },
        compliance: { allows_automated_discovery: true }, automated_discovery_available: true,
        automated_discovery_max_pages: 3, automated_discovery_requires_admin: true,
        automated_discovery_reason: null,
      }],
    }));
    if (path.includes('/platforms/truelancer/discover') && options.method === 'POST') {
      discoveryPayload = JSON.parse(options.body);
      return Promise.resolve(jsonResponse({
        run_status: 'partial_success', records_examined: 3, records_extracted: 2,
        records_persistence_succeeded: 1, records_persistence_failed: 1,
        records_matching_filters: 1, records_skipped_duplicate_in_batch: 0,
        warnings: ['One valid listing could not be saved.'],
      }));
    }
    if (path.includes('/analytics/dashboard')) {
      dashboardCalls += 1;
      return Promise.resolve(jsonResponse(mockAnalytics));
    }
    return Promise.resolve(emptyWorkspaceResponse(url));
  });

  await navigateToProjectPage('Sources & keywords');
  const button = await screen.findByRole('button', { name: 'Fetch from Truelancer' });
  expect(button).toBeEnabled();
  fireEvent.click(button);

  expect(await screen.findByRole('alert')).toHaveTextContent(/finished with partial_success status/i);
  expect(screen.getByRole('alert')).toHaveTextContent(/1 valid listing persisted or safely reused/i);
  expect(screen.getByRole('alert')).toHaveTextContent(/1 persistence failures/i);
  expect(screen.queryByText(/Truelancer discovery finished:/i)).not.toBeInTheDocument();
  expect(discoveryPayload).toMatchObject({ max_pages: 1, query: 'public freelance listings' });
  await waitFor(() => expect(dashboardCalls).toBeGreaterThanOrEqual(2));
  await navigateToProjectPage('Private Discovery Intake');
  expect(fetchSpy.mock.calls.some(([url]) => String(url).includes('/platforms/intakes'))).toBe(true);
  await settleAsyncAppUpdates();
});

test('reports automatic eligibility, promotion, saved evaluation and preserved history counts', async () => {
  const fetchSpy = renderAuthenticatedAppWithFetch((url, options = {}) => {
    const path = String(url);
    if (path.includes('/auth/me')) return Promise.resolve(jsonResponse(mockUser));
    if (path.includes('/platforms/capabilities')) return Promise.resolve(jsonResponse({
      total_platforms: 1,
      capabilities_evaluated: ['discover_opportunities'],
      platforms: [{
        platform_key: 'truelancer', display_name: 'Truelancer', base_url: 'https://www.truelancer.com',
        integration_status: 'connected', capabilities: { discover_opportunities: 'authorized_provider' },
        compliance: { allows_automated_discovery: true }, automated_discovery_available: true,
        automated_discovery_max_pages: 3, automated_discovery_requires_admin: true,
        automated_discovery_reason: null,
      }],
    }));
    if (path.includes('/platforms/truelancer/discover') && options.method === 'POST') {
      return Promise.resolve(jsonResponse({
        run_status: 'success', records_examined: 15, records_extracted: 14,
        records_persistence_succeeded: 14, records_persistence_failed: 0,
        records_matching_filters: 14, records_skipped_duplicate_in_batch: 0,
        records_eligibility_eligible: 3, records_eligibility_pending: 9,
        records_eligibility_ineligible: 2, records_qualification_approved: 0,
        records_qualification_pending: 12, records_qualification_rejected: 2,
        records_automatically_promoted: 3, records_qualification_persisted: 0,
        records_qualification_existing_preserved: 3,
        records_qualification_persistence_failed: 0,
        automatic_qualification_available: true,
      }));
    }
    if (path.includes('/analytics/dashboard')) return Promise.resolve(jsonResponse(mockAnalytics));
    return Promise.resolve(emptyWorkspaceResponse(url));
  });

  await navigateToProjectPage('Sources & keywords');
  fireEvent.click(await screen.findByRole('button', { name: 'Fetch from Truelancer' }));

  const successMessages = await screen.findAllByText(/Truelancer discovery finished:/i);
  expect(successMessages[0]).toHaveTextContent(/3 eligible/i);
  expect(successMessages[0]).toHaveTextContent(/3 existing evaluations preserved/i);
  const summary = screen.getAllByLabelText('Manual fetch summary').find((node) => (
    within(node).queryByText('Automatic promotions')
  ));
  expect(summary).toBeDefined();
  expect(within(summary).getByText('Automatic promotions')).toBeInTheDocument();
  expect(within(summary).getByText('Evaluations saved')).toBeInTheDocument();
  expect(within(summary).getByText('Existing evaluations preserved')).toBeInTheDocument();
  expect(within(summary).getByText('Qualification write failures')).toBeInTheDocument();
  await waitFor(() => expect(fetchSpy.mock.calls.some(([url]) => String(url).includes('/analytics/dashboard'))).toBe(true));
  await settleAsyncAppUpdates();
});

test('distinguishes a partial run warning from listing persistence failures', async () => {
  renderAuthenticatedAppWithFetch((url, options = {}) => {
    const path = String(url);
    if (path.includes('/auth/me')) return Promise.resolve(jsonResponse(mockUser));
    if (path.includes('/platforms/capabilities')) return Promise.resolve(jsonResponse({
      total_platforms: 1,
      capabilities_evaluated: ['discover_opportunities'],
      platforms: [{
        platform_key: 'truelancer', display_name: 'Truelancer', base_url: 'https://www.truelancer.com',
        integration_status: 'connected', capabilities: { discover_opportunities: 'authorized_provider' },
        compliance: { allows_automated_discovery: true }, automated_discovery_available: true,
        automated_discovery_max_pages: 3, automated_discovery_requires_admin: true,
        automated_discovery_reason: null,
      }],
    }));
    if (path.includes('/platforms/truelancer/discover') && options.method === 'POST') {
      return Promise.resolve(jsonResponse({
        run_status: 'partial_success', records_examined: 2, records_extracted: 2,
        records_persistence_succeeded: 2, records_persistence_failed: 0,
        records_matching_filters: 2, records_skipped_duplicate_in_batch: 0,
        records_eligibility_eligible: 0, records_eligibility_pending: 2,
        records_eligibility_ineligible: 0, records_qualification_approved: 0,
        records_qualification_pending: 2, records_qualification_rejected: 0,
        records_automatically_promoted: 0, records_qualification_persisted: 0,
        records_qualification_existing_preserved: 0,
        records_qualification_persistence_failed: 0,
        automatic_qualification_available: false,
        automatic_qualification_unavailable_reason: 'Synthetic disabled-gate test.',
        warnings: ['Synthetic outcome ledger warning.'],
      }));
    }
    if (path.includes('/analytics/dashboard')) return Promise.resolve(jsonResponse(mockAnalytics));
    return Promise.resolve(emptyWorkspaceResponse(url));
  });

  await navigateToProjectPage('Sources & keywords');
  fireEvent.click(await screen.findByRole('button', { name: 'Fetch from Truelancer' }));

  const alert = await screen.findByRole('alert');
  expect(alert).toHaveTextContent(/finished with partial_success status/i);
  expect(alert).toHaveTextContent(/No listing persistence failures were reported/i);
  expect(alert).toHaveTextContent(/1 additional run warning needs review/i);
  expect(alert).not.toHaveTextContent(/0 persistence failures were reported/i);
  await settleAsyncAppUpdates();
});

test('hides manual Truelancer fetch from an authenticated non-admin viewer', async () => {
  const viewerUser = {
    id: 'v0000000-0000-0000-0000-000000000001',
    email: 'viewer@scrapescout.com',
    role: 'viewer',
    full_name: 'Project Viewer',
  };
  localStorage.setItem('scrapescout_token', 'mock-viewer-token');
  localStorage.setItem('scrapescout_user', JSON.stringify(viewerUser));

  jest.spyOn(global, 'fetch').mockImplementation((url) => {
    const urlStr = String(url);
    if (urlStr.includes('/auth/me')) {
      return Promise.resolve({ ok: true, json: () => Promise.resolve(viewerUser) });
    }
    if (urlStr.includes('/analytics/dashboard')) {
      return Promise.resolve({ ok: true, json: () => Promise.resolve(mockAnalytics) });
    }
    return Promise.resolve({ ok: true, json: () => Promise.resolve([]) });
  });

  render(<App />);

  expect(await screen.findByRole('heading', { name: 'Dashboard Overview' })).toBeInTheDocument();
  expect(screen.queryByRole('button', { name: /Fetch from Truelancer/i })).not.toBeInTheDocument();
  await settleAsyncAppUpdates();
});

test('Scheduler stores organization preferences while keeping execution disabled', async () => {
  localStorage.setItem('scrapescout_token', 'mock-token');
  localStorage.setItem('scrapescout_user', JSON.stringify(mockUser));
  let stored = null;
  let updatePayload = null;
  jest.spyOn(global, 'fetch').mockImplementation((url, opts = {}) => {
    const path = String(url);
    if (path.includes('/auth/me')) return Promise.resolve(jsonResponse(mockUser));
    if (path.endsWith('/schedule-config') && opts.method === 'PUT') {
      updatePayload = JSON.parse(opts.body);
      stored = { organization_id: 'org-test', timezone_name: updatePayload.timezone_name,
        configuration: { frequency: updatePayload.frequency, time_of_day: updatePayload.time_of_day,
          weekdays: updatePayload.weekdays, max_pages: updatePayload.max_pages } };
      return Promise.resolve(jsonResponse({ schedule_configuration: stored, execution_enabled: false }));
    }
    if (path.endsWith('/schedule-config')) return Promise.resolve(jsonResponse({ schedule_configuration: stored, execution_enabled: false }));
    if (path.includes('/analytics/dashboard')) return Promise.resolve(jsonResponse({ ...mockAnalytics, upcoming_schedules: [] }));
    return Promise.resolve(emptyWorkspaceResponse(url));
  });

  render(<App />);
  await navigateToSettingsPage('Scheduler');
  expect(await screen.findByTestId('schedule-configuration-page')).toBeInTheDocument();
  expect(screen.getByText('Execution disabled')).toBeInTheDocument();
  fireEvent.change(await screen.findByLabelText('Frequency preference'), { target: { value: 'monthly' } });
  fireEvent.change(screen.getByLabelText('Preferred local time'), { target: { value: '10:30' } });
  fireEvent.change(screen.getByLabelText('Maximum pages per future run'), { target: { value: '2' } });
  fireEvent.click(screen.getByRole('button', { name: 'Save preferences' }));

  expect(await screen.findByRole('status')).toHaveTextContent('Schedule preferences saved. No scheduled job was enabled or executed.');
  expect(updatePayload).toMatchObject({ timezone_name: 'Asia/Kolkata', frequency: 'monthly', time_of_day: '10:30', weekdays: [], max_pages: 2 });
  expect(updatePayload.idempotency_key).toBeTruthy();
  await settleAsyncAppUpdates();
});

test('Scheduler configuration retry recovers after an initial API error', async () => {
  localStorage.setItem('scrapescout_token', 'mock-token');
  localStorage.setItem('scrapescout_user', JSON.stringify(mockUser));
  let calls = 0;
  jest.spyOn(global, 'fetch').mockImplementation((url) => {
    const path = String(url);
    if (path.includes('/auth/me')) return Promise.resolve(jsonResponse(mockUser));
    if (path.endsWith('/schedule-config')) {
      calls += 1;
      return Promise.resolve(calls === 1
        ? jsonResponse({ detail: 'Schedule preferences unavailable.' }, 503)
        : jsonResponse({ schedule_configuration: null, execution_enabled: false }));
    }
    return Promise.resolve(emptyWorkspaceResponse(url));
  });

  render(<App />);
  await navigateToSettingsPage('Scheduler');
  expect(await screen.findByRole('alert')).toHaveTextContent('Schedule preferences unavailable.');
  expect(screen.getByRole('button', { name: 'Save preferences' })).toBeDisabled();
  fireEvent.click(screen.getByRole('button', { name: 'Refresh' }));
  expect(await screen.findByRole('button', { name: 'Save preferences' })).toBeEnabled();
  expect(calls).toBe(2);
});

test('disables schedule preference writes when persistent configuration is unavailable', async () => {
  localStorage.setItem('scrapescout_token', 'mock-token');
  localStorage.setItem('scrapescout_user', JSON.stringify(mockUser));

  const fetchSpy = jest.spyOn(global, 'fetch').mockImplementation((url, opts = {}) => {
    const urlStr = String(url);
    const method = (opts.method || 'GET').toUpperCase();
    if (urlStr.includes('/auth/me')) {
      return Promise.resolve({ ok: true, json: () => Promise.resolve(mockUser) });
    }
    if (urlStr.endsWith('/schedule-config') && method === 'GET') {
      return Promise.resolve({
        ok: false,
        status: 503,
        json: () => Promise.resolve({ detail: 'Schedule configuration unavailable.' }),
      });
    }
    if (urlStr.includes('/platforms/capabilities')) {
      return Promise.resolve({ ok: true, json: () => Promise.resolve({
        platforms: [{ platform_key: 'truelancer', display_name: 'Truelancer', base_url: 'https://www.truelancer.com', integration_status: 'manual_fallback', capabilities: { discover_opportunities: 'manual_only' } }],
      }) });
    }
    return Promise.resolve({ ok: true, json: () => Promise.resolve([]) });
  });

  render(<App />);
  await navigateToSettingsPage('Scheduler');

  await navigateToSettingsPage('Scheduler');
  expect(await screen.findByRole('alert')).toHaveTextContent('Schedule configuration unavailable.');
  expect(screen.getByRole('button', { name: 'Save preferences' })).toBeDisabled();

  const scheduleMutations = fetchSpy.mock.calls.filter(([url, opts = {}]) => {
    const path = String(url);
    const method = (opts.method || 'GET').toUpperCase();
    return path.includes('/schedule-config') && method !== 'GET';
  });
  expect(scheduleMutations).toHaveLength(0);
});

test('handles 401 expired session by signing out and showing session expired error', async () => {
  localStorage.setItem('scrapescout_token', 'expired-token');
  localStorage.setItem('scrapescout_user', JSON.stringify(mockUser));

  jest.spyOn(global, 'fetch').mockImplementation((url) => {
    const urlStr = String(url);
    if (urlStr.includes('/auth/me')) {
      return Promise.resolve({
        ok: false,
        status: 401,
        json: () => Promise.resolve({ detail: 'Authentication token has expired.' }),
      });
    }
    return Promise.resolve({ ok: true, json: () => Promise.resolve([]) });
  });

  render(<App />);

  await waitFor(() => {
    expect(screen.getByRole('button', { name: /Access Workspace/i })).toBeInTheDocument();
  });
  expect(screen.getByRole('alert')).toHaveTextContent(/session has expired/i);
  expect(localStorage.getItem('scrapescout_token')).toBeNull();
});

test('displays 403 permission error cleanly when backend rejects unauthorized action', async () => {
  localStorage.setItem('scrapescout_token', 'mock-token');
  localStorage.setItem('scrapescout_user', JSON.stringify(mockUser));

  jest.spyOn(global, 'fetch').mockImplementation((url, opts) => {
    const urlStr = String(url);
    if (urlStr.includes('/auth/me')) {
      return Promise.resolve({ ok: true, json: () => Promise.resolve(mockUser) });
    }
    if (urlStr.includes('/projects/') && opts?.method === 'DELETE') {
      return Promise.resolve({
        ok: false,
        status: 403,
        json: () => Promise.resolve({ detail: 'Administrator access required.' }),
      });
    }
    if (urlStr.includes('/projects/search') || urlStr.endsWith('/projects')) {
      return Promise.resolve({ ok: true, json: () => Promise.resolve([mockProject]) });
    }
    if (urlStr.includes('/analytics/dashboard')) {
      return Promise.resolve({ ok: true, json: () => Promise.resolve(mockAnalytics) });
    }
    if (urlStr.includes('/analytics/daily-opportunities')) {
      return Promise.resolve({
        ok: true,
        json: () => Promise.resolve({ total_projects: 0, projects: [] }),
      });
    }
    return Promise.resolve({ ok: true, json: () => Promise.resolve([]) });
  });

  jest.spyOn(window, 'confirm').mockReturnValue(true);

  render(<App />);

  const deleteBtns = await screen.findAllByRole('button', { name: /^Delete$/i });
  await settleAsyncAppUpdates();
  fireEvent.click(deleteBtns[0]);

  await waitFor(() => {
    expect(screen.getByRole('alert')).toHaveTextContent(/Administrator access required/i);
  });
  await settleAsyncAppUpdates();
});

test('maps backend projects_by_type.Mobile to App Projects dashboard stat card', async () => {
  localStorage.setItem('scrapescout_token', 'mock-token');
  localStorage.setItem('scrapescout_user', JSON.stringify(mockUser));

  jest.spyOn(global, 'fetch').mockImplementation((url) => {
    const urlStr = String(url);
    if (urlStr.includes('/auth/me')) {
      return Promise.resolve({ ok: true, json: () => Promise.resolve(mockUser) });
    }
    if (urlStr.includes('/analytics/dashboard')) {
      return Promise.resolve({
        ok: true,
        json: () => Promise.resolve({
          ...mockAnalytics,
          projects_by_type: { Web: 19, Mobile: 11, Both: 3, Unspecified: 1 },
        }),
      });
    }
    return Promise.resolve({ ok: true, json: () => Promise.resolve([]) });
  });

  render(<App />);

  await waitFor(() => {
    expect(screen.getByText('App Projects').closest('.stat-card')).toHaveTextContent('11');
  });
  await settleAsyncAppUpdates();
});

test('allows viewing all daily opportunities beyond the initial six', async () => {
  localStorage.setItem('scrapescout_token', 'mock-token');
  localStorage.setItem('scrapescout_user', JSON.stringify(mockUser));
  const dailyProjects = Array.from({ length: 8 }, (_, index) => ({
    ...mockProject,
    id: `daily-${index + 1}`,
    title: `Daily Opportunity ${index + 1}`,
  }));

  jest.spyOn(global, 'fetch').mockImplementation((url) => {
    const urlStr = String(url);
    if (urlStr.includes('/auth/me')) {
      return Promise.resolve({ ok: true, json: () => Promise.resolve(mockUser) });
    }
    if (urlStr.includes('/analytics/daily-opportunities')) {
      return Promise.resolve({
        ok: true,
        json: () => Promise.resolve({
          title: 'Daily Project Opportunities',
          total_projects: dailyProjects.length,
          timezone: 'Asia/Kolkata',
          projects: dailyProjects,
        }),
      });
    }
    if (urlStr.includes('/analytics/dashboard')) {
      return Promise.resolve({ ok: true, json: () => Promise.resolve(mockAnalytics) });
    }
    if (urlStr.includes('/projects/search') || urlStr.endsWith('/projects')) {
      return Promise.resolve({ ok: true, json: () => Promise.resolve([]) });
    }
    return Promise.resolve({ ok: true, json: () => Promise.resolve([]) });
  });

  render(<App />);

  expect(await screen.findByText('Daily Opportunity 6')).toBeInTheDocument();
  expect(screen.queryByText('Daily Opportunity 7')).not.toBeInTheDocument();
  fireEvent.click(screen.getByRole('button', { name: /View all 8 opportunities/i }));
  expect(screen.getByText('Daily Opportunity 7')).toBeInTheDocument();
  expect(screen.getByText('Daily Opportunity 8')).toBeInTheDocument();
});

const renderAuthenticatedAppWithFetch = (fetchImplementation) => {
  localStorage.setItem('scrapescout_token', 'mock-token');
  localStorage.setItem('scrapescout_user', JSON.stringify(mockUser));
  const fetchSpy = jest.spyOn(global, 'fetch').mockImplementation(fetchImplementation);
  render(<App />);
  return fetchSpy;
};

const jsonResponse = (data, status = 200) => ({
  ok: status >= 200 && status < 300,
  status,
  json: () => Promise.resolve(data),
});

const emptyWorkspaceResponse = (url) => {
  const urlString = String(url);
  if (urlString.includes('/auth/me')) return jsonResponse(mockUser);
  if (urlString.includes('/notifications')) return jsonResponse({ notifications: [], unread_count: 0, total: 0 });
  if (urlString.includes('/assignments')) return jsonResponse({ assignments: [], total: 0 });
  if (urlString.includes('/chat/conversations')) return jsonResponse({ conversations: [] });
  if (urlString.includes('/teams/my-membership')) return jsonResponse({ organization_id: 'org-test', role: mockUser.role, managed_team_ids: [], member_team_ids: [], accessible_teams: [] });
  if (urlString.includes('/platforms/capabilities')) return jsonResponse({
    platforms: [], total_platforms: 0, capabilities_evaluated: ['discover_opportunities'],
  });
  if (urlString.includes('/schedules/status')) return jsonResponse({ scheduler_enabled: false, running: false, default_timezone: 'Asia/Kolkata' });
  if (urlString.includes('/analytics/dashboard')) return jsonResponse({
    total_projects: 0,
    projects_by_source: [],
    scraping_runs: { total: 0, successful: 0, failed: 0, running: 0 },
  });
  if (urlString.includes('/analytics/daily-opportunities')) return jsonResponse({ projects: [], total_projects: 0 });
  return jsonResponse([]);
};

test('shows true empty states after sources, analytics, runs, and projects load successfully empty', async () => {
  const fetchSpy = renderAuthenticatedAppWithFetch((url) => Promise.resolve(emptyWorkspaceResponse(url)));

  await navigateToProjectPage('Sources & keywords');
  expect(await screen.findByText('No active sources are currently configured.')).toBeInTheDocument();

  await navigateToProjectPage('Scraping activity');
  expect(await screen.findByText(/Organization-scoped scraping run history is not available/i)).toBeInTheDocument();
  expect(fetchSpy.mock.calls.some(([url]) => String(url).includes('/scraping-runs'))).toBe(false);

  await navigateToProjectPage('Discovery & all projects');
  expect(await screen.findByText('No project opportunities match the active search and filter criteria.')).toBeInTheDocument();

  fireEvent.click(screen.getByRole('button', { name: /^Dashboard$/i }));
  expect(await screen.findByText('No active source statistics are available.')).toBeInTheDocument();
});

test('shows a sources error instead of an empty state and retries successfully', async () => {
  let sourceCalls = 0;
  renderAuthenticatedAppWithFetch((url) => {
    if (String(url).includes('/platforms/capabilities')) {
      sourceCalls += 1;
      return Promise.resolve(sourceCalls === 1
        ? jsonResponse({ detail: 'Sources service unavailable.' }, 503)
        : jsonResponse({ platforms: [], total_platforms: 0, capabilities_evaluated: ['discover_opportunities'] }));
    }
    return Promise.resolve(emptyWorkspaceResponse(url));
  });

  await navigateToProjectPage('Sources & keywords');
  expect(await screen.findByText('Sources service unavailable.')).toBeInTheDocument();
  expect(screen.queryByText('No active sources are currently configured.')).not.toBeInTheDocument();
  fireEvent.click(screen.getByRole('button', { name: 'Retry sources' }));
  expect(await screen.findByText('No active sources are currently configured.')).toBeInTheDocument();
  expect(sourceCalls).toBe(2);
});

test('shows an analytics error instead of zero-valued empty statistics and retries successfully', async () => {
  let analyticsCalls = 0;
  renderAuthenticatedAppWithFetch((url) => {
    if (String(url).includes('/analytics/dashboard')) {
      analyticsCalls += 1;
      return Promise.resolve(analyticsCalls === 1
        ? jsonResponse({ detail: 'Analytics service unavailable.' }, 503)
        : jsonResponse({ total_projects: 0, projects_by_source: [], scraping_runs: {} }));
    }
    return Promise.resolve(emptyWorkspaceResponse(url));
  });

  expect(await screen.findByText('Analytics service unavailable.')).toBeInTheDocument();
  fireEvent.click(within(screen.getByLabelText('Dashboard analytics error'))
    .getByRole('button', { name: 'Retry analytics' }));
  expect(await screen.findByText('No active source statistics are available.')).toBeInTheDocument();
  expect(analyticsCalls).toBe(2);
});

test('rejects a malformed successful analytics response and retries with valid data', async () => {
  let analyticsCalls = 0;
  renderAuthenticatedAppWithFetch((url) => {
    if (String(url).includes('/analytics/dashboard')) {
      analyticsCalls += 1;
      return Promise.resolve(analyticsCalls === 1
        ? jsonResponse({ detail: 'Unexpected payload.' })
        : jsonResponse(mockAnalytics));
    }
    return Promise.resolve(emptyWorkspaceResponse(url));
  });

  expect(await screen.findByText(/expected a non-negative total_projects and valid analytics fields/i))
    .toBeInTheDocument();
  fireEvent.click(within(screen.getByLabelText('Dashboard analytics error'))
    .getByRole('button', { name: 'Retry analytics' }));
  expect(await within(screen.getByLabelText('Dashboard statistics')).findByText('42'))
    .toBeInTheDocument();
  expect(analyticsCalls).toBe(2);
});

test('explains that integrated scraping run history is gated without calling the global endpoint', async () => {
  let runCalls = 0;
  renderAuthenticatedAppWithFetch((url) => {
    if (String(url).includes('/scraping-runs')) {
      runCalls += 1;
      return Promise.resolve(runCalls === 1
        ? jsonResponse({ detail: 'Run history unavailable.' }, 503)
        : jsonResponse([]));
    }
    return Promise.resolve(emptyWorkspaceResponse(url));
  });

  await navigateToProjectPage('Scraping activity');
  expect(await screen.findByText(/Organization-scoped scraping run history is not available/i)).toBeInTheDocument();
  expect(screen.queryByText('No scraping runs have been recorded yet.')).not.toBeInTheDocument();
  expect(screen.queryByRole('button', { name: 'Retry run history' })).not.toBeInTheDocument();
  expect(runCalls).toBe(0);
});

test('shows a projects error instead of an empty state and retries successfully', async () => {
  let projectCalls = 0;
  renderAuthenticatedAppWithFetch((url) => {
    if (String(url).includes('/projects/search')) {
      projectCalls += 1;
      return Promise.resolve(projectCalls === 1
        ? jsonResponse({ detail: 'Project search unavailable.' }, 503)
        : jsonResponse([]));
    }
    return Promise.resolve(emptyWorkspaceResponse(url));
  });

  await navigateToProjectPage('Discovery & all projects');
  expect(await screen.findByText('Project search unavailable.')).toBeInTheDocument();
  expect(screen.queryByText('No project opportunities match the active search and filter criteria.')).not.toBeInTheDocument();
  fireEvent.click(screen.getByRole('button', { name: 'Retry projects' }));
  expect(await screen.findByText('No project opportunities match the active search and filter criteria.')).toBeInTheDocument();
  expect(projectCalls).toBe(2);
});

test('Qualified Leads and Assignments read the current organization-scoped API contracts', async () => {
  renderAuthenticatedAppWithFetch((url) => {
    const path = String(url);
    if (path.includes('/assignments?')) return Promise.resolve(jsonResponse({ assignments: [] }));
    if (path.includes('/platforms/qualification/config')) return Promise.resolve(jsonResponse({ configuration: null }));
    if (path.includes('/projects/search')) return Promise.resolve(jsonResponse([]));
    return Promise.resolve(emptyWorkspaceResponse(url));
  });

  await navigateToProjectPage('Qualified leads');
  expect(await screen.findByText('No approved opportunities are available yet.')).toBeInTheDocument();

  await navigateToProjectPage('Assignments');
  expect(await screen.findByText('No approved opportunities are ready for assignment.')).toBeInTheDocument();
});

test('qualified opportunity search errors are visible and refresh retries the persistent endpoint', async () => {
  let approvedCalls = 0;
  renderAuthenticatedAppWithFetch((url) => {
    const path = String(url);
    if (path.includes('/projects/search?qualifying_status=approved')) {
      approvedCalls += 1;
      return Promise.resolve(approvedCalls === 1
        ? jsonResponse({ detail: 'Approved opportunity search unavailable.' }, 503)
        : jsonResponse([mockProject]));
    }
    if (path.includes('/projects/search')) return Promise.resolve(jsonResponse([]));
    if (path.includes('/platforms/qualification/config')) return Promise.resolve(jsonResponse({ configuration: null }));
    return Promise.resolve(emptyWorkspaceResponse(url));
  });

  await navigateToProjectPage('Qualified leads');
  expect(await screen.findByRole('alert')).toHaveTextContent('Approved opportunity search unavailable.');
  fireEvent.click(screen.getByRole('button', { name: 'Refresh' }));
  expect(await screen.findByText(mockProject.title)).toBeInTheDocument();
  expect(approvedCalls).toBe(2);
});

test('qualified opportunities show loading until the scoped search completes', async () => {
  let resolveApproved;
  const approvedRequest = new Promise((resolve) => { resolveApproved = resolve; });
  renderAuthenticatedAppWithFetch((url) => {
    const path = String(url);
    if (path.includes('/projects/search?qualifying_status=approved')) return approvedRequest;
    if (path.includes('/projects/search')) return Promise.resolve(jsonResponse([]));
    if (path.includes('/platforms/qualification/config')) return Promise.resolve(jsonResponse({ configuration: null }));
    return Promise.resolve(emptyWorkspaceResponse(url));
  });

  await navigateToProjectPage('Qualified leads');
  expect(screen.getByText('Loading organization opportunities...')).toBeInTheDocument();
  expect(screen.queryByText(mockProject.title)).not.toBeInTheDocument();
  resolveApproved(jsonResponse([mockProject]));
  expect(await screen.findByText(mockProject.title)).toBeInTheDocument();
});

test('disabled Truelancer discovery makes no live request', async () => {
  const requests = [];
  renderAuthenticatedAppWithFetch((url, options = {}) => {
    requests.push({ url: String(url), method: (options.method || 'GET').toUpperCase() });
    return Promise.resolve(emptyWorkspaceResponse(url));
  });

  const fetchButton = await screen.findByRole('button', { name: /Fetch from Truelancer \(disabled\)/i });
  expect(fetchButton).toBeDisabled();
  fireEvent.click(fetchButton);
  expect(requests.some(({ url }) => url.includes('/platforms/truelancer/discover') || url.includes('/scrape/truelancer/manual'))).toBe(false);
});

test('malformed project search responses are surfaced on qualification and project screens', async () => {
  renderAuthenticatedAppWithFetch((url) => {
    if (String(url).includes('/projects/search')) return Promise.resolve(jsonResponse({ items: [mockProject] }));
    if (String(url).includes('/platforms/qualification/config')) return Promise.resolve(jsonResponse({ configuration: null }));
    return Promise.resolve(emptyWorkspaceResponse(url));
  });

  await navigateToProjectPage('Qualified leads');
  expect(await screen.findByRole('alert')).toHaveTextContent('Unexpected response from /projects/search: expected an array.');
  expect(screen.queryByText(mockProject.title)).not.toBeInTheDocument();

  await navigateToProjectPage('Discovery & all projects');
  expect(await screen.findByRole('alert')).toHaveTextContent('Unexpected response from /projects/search: expected an array.');
});
test('project search pagination continues to use limit 50 and offsets 0 then 50', async () => {
  const pageOne = Array.from({ length: 50 }, (_, index) => ({
    ...mockProject,
    id: `page-${index + 1}`,
    title: `Pagination Project ${index + 1}`,
  }));
  const searchUrls = [];
  renderAuthenticatedAppWithFetch((url) => {
    const path = String(url);
    if (path.includes('/projects/search')) {
      searchUrls.push(path);
      const parsed = new URL(path);
      return Promise.resolve(jsonResponse(parsed.searchParams.get('offset') === '0' ? pageOne : []));
    }
    return Promise.resolve(emptyWorkspaceResponse(url));
  });

  await navigateToProjectPage('Discovery & all projects');
  expect(await screen.findByText('Pagination Project 1')).toBeInTheDocument();
  expect(screen.getByRole('button', { name: /Load More Projects/i })).toBeInTheDocument();
  fireEvent.click(screen.getByRole('button', { name: /Load More Projects/i }));
  await waitFor(() => expect(screen.queryByRole('button', { name: /Load More Projects/i })).not.toBeInTheDocument());

  const projectQueries = searchUrls.map((searchUrl) => new URL(searchUrl).searchParams);
  expect(projectQueries.some((query) => query.get('limit') === '50' && query.get('offset') === '0')).toBe(true);
  expect(projectQueries.some((query) => query.get('limit') === '50' && query.get('offset') === '50')).toBe(true);
}, 15000);

test('mobile navigation restores focus on backdrop close and focuses the selected page heading', async () => {
  renderAuthenticatedAppWithFetch((url) => Promise.resolve(emptyWorkspaceResponse(url)));
  const toggle = await screen.findByRole('button', { name: /Toggle navigation menu/i });
  fireEvent.click(toggle);
  expect(screen.getByRole('button', { name: /^Dashboard$/i })).toHaveFocus();
  fireEvent.click(screen.getByRole('button', { name: /Close navigation menu/i }));
  expect(toggle).toHaveFocus();
  expect(document.querySelector('.main-workspace').inert).toBe(false);

  fireEvent.click(toggle);
  fireEvent.click(screen.getByRole('button', { name: /^Projects$/i }));
  expect(screen.getByRole('heading', { name: /Project Workspace/i })).toHaveFocus();
  expect(screen.getByRole('button', { name: /^Projects$/i })).toHaveAttribute('aria-current', 'page');

  fireEvent.click(toggle);
  const originalWidth = Object.getOwnPropertyDescriptor(window, 'innerWidth');
  Object.defineProperty(window, 'innerWidth', { configurable: true, value: 1200 });
  fireEvent.resize(window);
  expect(toggle).toHaveAttribute('aria-expanded', 'false');
  expect(document.querySelector('.main-workspace').inert).toBe(false);
  expect(screen.getByRole('heading', { name: /Project Workspace/i })).toHaveFocus();
  Object.defineProperty(window, 'innerWidth', originalWidth);
});

test('integrated scraping activity does not call the gated global run-history endpoint', async () => {
  const fetchSpy = renderAuthenticatedAppWithFetch((url) => Promise.resolve(emptyWorkspaceResponse(url)));
  await navigateToProjectPage('Scraping activity');
  expect(await screen.findByText(/Organization-scoped scraping run history is not available/i)).toBeInTheDocument();
  expect(screen.queryByRole('button', { name: /Refresh Runs/i })).not.toBeInTheDocument();
  expect(screen.queryByRole('button', { name: /Load More Runs/i })).not.toBeInTheDocument();
  expect(fetchSpy.mock.calls.some(([url]) => String(url).includes('/scraping-runs'))).toBe(false);
  expect(fetchSpy.mock.calls.some(([url]) => String(url).includes('/schedules/status'))).toBe(false);
  expect(fetchSpy.mock.calls.some(([url]) => String(url).endsWith('/schedules'))).toBe(false);
});

test('platform outcome ranking is shown only when the backend reports its organization ledger enabled', async () => {
  const fetchSpy = renderAuthenticatedAppWithFetch((url) => {
    const path = String(url);
    if (path.includes('/platforms/capabilities')) return Promise.resolve(jsonResponse({
      total_platforms: 1,
      capabilities_evaluated: [],
      outcome_reporting_available: true,
      platforms: [{
        platform_key: 'truelancer', display_name: 'Truelancer', base_url: 'https://www.truelancer.com',
        integration_status: 'manual_fallback', capabilities: { discover_opportunities: 'manual_only' },
        compliance: { allows_automated_discovery: false },
      }],
    }));
    if (path.includes('/platforms/performance')) return Promise.resolve(jsonResponse({
      ranking_basis: 'dynamic_business_outcomes',
      platforms: [{
        rank: 1, platform_key: 'truelancer', display_name: 'Truelancer', opportunities_discovered: 4,
        qualified_opportunities: 2, client_replies: 1, proposals_submitted: 1,
        won_deals: 1, business_value_score: 39,
      }],
    }));
    return Promise.resolve(emptyWorkspaceResponse(url));
  });

  await navigateToProjectPage('Sources & keywords');
  expect(await screen.findByRole('heading', { name: 'Platform Outcome Performance' })).toBeInTheDocument();
  const performancePanel = screen.getByRole('region', { name: 'Platform outcome performance' });
  expect(within(performancePanel).getByRole('row', { name: /1 Truelancer 4 2 1 1 1 39/ })).toBeInTheDocument();
  expect(fetchSpy.mock.calls.some(([url]) => String(url).includes('/platforms/performance'))).toBe(true);
});

test('daily opportunity refresh validates its response and preserves previously loaded results on failure', async () => {
  let dailyCalls = 0;
  const project = {
    id: 'daily-retained-1',
    title: 'Preserved daily opportunity',
    description: 'Previously loaded opportunity',
    project_type: 'Web',
  };

  renderAuthenticatedAppWithFetch((url) => {
    const path = String(url);
    if (path.includes('/auth/me')) return Promise.resolve(jsonResponse(mockUser));
    if (path.includes('/analytics/daily-opportunities')) {
      dailyCalls += 1;
      return Promise.resolve(jsonResponse(
        dailyCalls === 1
          ? {
              title: 'Loaded daily opportunities',
              date: '2026-12-04',
              timezone: 'Asia/Kolkata',
              total_projects: 1,
              is_historical: false,
              projects: [project],
            }
          : { total_projects: 1, projects: null },
      ));
    }
    return Promise.resolve(emptyWorkspaceResponse(url));
  });

  expect(await screen.findByText('Preserved daily opportunity')).toBeInTheDocument();
  fireEvent.change(screen.getByLabelText('Select Date'), {
    target: { value: '2026-12-03' },
  });

  expect(await screen.findByRole('alert')).toHaveTextContent(
    /expected a non-negative total_projects and a projects array/i,
  );
  expect(screen.getByText('Preserved daily opportunity')).toBeInTheDocument();
  expect(screen.getByText(/Previously loaded opportunities are retained and may be stale/i)).toBeInTheDocument();
  expect(dailyCalls).toBe(2);
});
