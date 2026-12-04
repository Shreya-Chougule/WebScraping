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

test('renders login screen by default when unauthenticated', () => {
  render(<App />);

  expect(screen.getByRole('heading', { name: /ScrapeScout/i })).toBeInTheDocument();
  expect(screen.getByRole('button', { name: /Sign In/i })).toBeInTheDocument();
  expect(screen.getByRole('button', { name: /Register/i })).toBeInTheDocument();
  expect(screen.getByPlaceholderText(/Email address/i)).toBeInTheDocument();
  expect(screen.getByPlaceholderText(/Password/i)).toBeInTheDocument();
  expect(screen.getByLabelText(/Email address/i)).toHaveAttribute('autoComplete', 'email');
  expect(screen.getByLabelText(/^Password$/i)).toHaveAttribute('autoComplete', 'current-password');
  expect(screen.getByText(/Accounts are not provided with a default password/i)).toBeInTheDocument();
  expect(screen.queryByText(/Default credentials/i)).not.toBeInTheDocument();
  expect(screen.getByRole('button', { name: /Access Workspace/i })).toBeInTheDocument();
});

test('allows switching between login and registration mode', () => {
  render(<App />);

  const registerTab = screen.getByRole('button', { name: /Register/i });
  expect(registerTab).toHaveAttribute('aria-pressed', 'false');
  fireEvent.click(registerTab);

  expect(screen.getByPlaceholderText(/Full Name/i)).toBeInTheDocument();
  expect(screen.getByLabelText(/Full name/i)).toHaveAttribute('autoComplete', 'name');
  expect(registerTab).toHaveAttribute('aria-pressed', 'true');
  expect(screen.getByRole('button', { name: /Create Account/i })).toBeInTheDocument();

  const signInTab = screen.getByRole('button', { name: /Sign In/i });
  fireEvent.click(signInTab);

  expect(screen.queryByPlaceholderText(/Full Name/i)).not.toBeInTheDocument();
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
  fireEvent.click(screen.getAllByRole('button', { name: /Projects/i })[0]);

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
    expect(screen.getByText(/Viewer Access/i)).toBeInTheDocument();
  });
  expect(screen.queryByRole('button', { name: /Delete/i })).not.toBeInTheDocument();
  await settleAsyncAppUpdates();
});

test('navigates across all sidebar sections and shows planned sources', async () => {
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

  await waitFor(() => {
    expect(screen.getAllByRole('button', { name: /Sources/i }).length).toBeGreaterThanOrEqual(1);
  });
  fireEvent.click(screen.getAllByRole('button', { name: /Sources/i })[0]);
  expect(await screen.findByText(/Connected & Active Sources/i)).toBeInTheDocument();
  expect(screen.getByText(/Planned Freelance Sources/i)).toBeInTheDocument();
  expect(screen.getByText('PeoplePerHour')).toBeInTheDocument();
  expect(screen.getAllByText(/Planned · Not Connected/i).length).toBe(4);

  fireEvent.click(screen.getByRole('button', { name: /Scraping Activity/i }));
  expect(await screen.findByText(/Scraping Run History/i)).toBeInTheDocument();
  expect(await screen.findByText('SUCCESS')).toBeInTheDocument();

  fireEvent.click(screen.getByRole('button', { name: /Settings/i }));
  expect(await screen.findByText(/Appearance & Theme/i)).toBeInTheDocument();
  expect(screen.getAllByText(/System Administrator/i).length).toBeGreaterThanOrEqual(2);
  await settleAsyncAppUpdates();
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

test('triggers manual Truelancer fetch and displays loading and result summary', async () => {
  localStorage.setItem('scrapescout_token', 'mock-token');
  localStorage.setItem('scrapescout_user', JSON.stringify(mockUser));

  let resolveManualFetch;
  const manualFetchPromise = new Promise((resolve) => {
    resolveManualFetch = resolve;
  });

  jest.spyOn(global, 'fetch').mockImplementation((url, opts) => {
    const urlStr = String(url);
    if (urlStr.includes('/auth/me')) {
      return Promise.resolve({ ok: true, json: () => Promise.resolve(mockUser) });
    }
    if (urlStr.includes('/scrape/truelancer/manual') && opts?.method === 'POST') {
      return manualFetchPromise;
    }
    if (urlStr.includes('/analytics/dashboard')) {
      return Promise.resolve({ ok: true, json: () => Promise.resolve(mockAnalytics) });
    }
    return Promise.resolve({ ok: true, json: () => Promise.resolve([]) });
  });

  render(<App />);

  const fetchBtn = await screen.findByRole('button', { name: /Fetch from Truelancer/i });
  fireEvent.click(fetchBtn);

  expect(screen.getByRole('button', { name: /Fetching from Truelancer/i })).toBeDisabled();

  await act(async () => {
    resolveManualFetch({
      ok: true,
      json: () => Promise.resolve({
        run_id: 'run-123',
        source_id: 's1',
        source_name: 'Truelancer',
        provider: 'scraperapi',
        start_url: 'https://www.truelancer.com/freelance-jobs',
        status: 'SUCCESS',
        records_found: 8,
        inserted: 5,
        duplicate_skipped: 2,
        irrelevant_skipped: 1,
        missing_url_skipped: 0,
        invalid_skipped: 0,
        failed: 0,
        submission: {},
      }),
    });
  });

  await waitFor(() => {
    expect(screen.getByLabelText(/Manual fetch summary/i)).toBeInTheDocument();
  });

  expect(screen.getByText(/Truelancer fetch finished \(SUCCESS\): 8 found, 5 inserted/i)).toBeInTheDocument();
  expect(screen.getByText('Records Found')).toBeInTheDocument();
  expect(screen.getByText('Projects Inserted')).toBeInTheDocument();
  expect(
    within(screen.getByLabelText(/Manual fetch summary/i)).getByText('Duplicates Skipped'),
  ).toBeInTheDocument();
  await settleAsyncAppUpdates();
});

test('allows authenticated non-admin viewer to trigger manual Truelancer fetch', async () => {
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

  const fetchBtn = await screen.findByRole('button', { name: /Fetch from Truelancer/i });
  expect(fetchBtn).toBeEnabled();
  await settleAsyncAppUpdates();
});

test('renders Scheduler page, creates a schedule, and displays upcoming executions on Dashboard', async () => {
  localStorage.setItem('scrapescout_token', 'mock-token');
  localStorage.setItem('scrapescout_user', JSON.stringify(mockUser));

  const savedSchedule = {
    id: 'sched-1',
    source_id: 's1',
    name: 'Daily Morning Sync',
    frequency: 'daily',
    time_of_day: '09:00',
    timezone: 'Asia/Kolkata',
    max_pages: 3,
    min_request_interval: 1.0,
    is_enabled: true,
    next_run_at: '2026-11-27T03:30:00Z',
    last_run_at: null,
    last_run_status: null,
  };
  const schedulesDb = [savedSchedule];
  let createdSchedulePayload = null;

  jest.spyOn(global, 'fetch').mockImplementation((url, opts) => {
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
    if (urlStr.includes('/schedules/status')) {
      return Promise.resolve({
        ok: true,
        json: () => Promise.resolve({ scheduler_enabled: false, running: false, default_timezone: 'Asia/Kolkata' }),
      });
    }
    if (urlStr.endsWith('/schedules') && opts?.method === 'POST') {
      createdSchedulePayload = JSON.parse(opts.body);
      const created = {
        ...savedSchedule,
        ...createdSchedulePayload,
        id: 'sched-2',
        next_run_at: '2026-11-28T03:30:00Z',
      };
      schedulesDb.push(created);
      return Promise.resolve({ ok: true, status: 201, json: () => Promise.resolve(created) });
    }
    if (urlStr.endsWith('/schedules')) {
      return Promise.resolve({ ok: true, json: () => Promise.resolve(schedulesDb) });
    }
    if (urlStr.includes('/analytics/dashboard')) {
      return Promise.resolve({
        ok: true,
        json: () => Promise.resolve({
          ...mockAnalytics,
          inserted_today: 4,
          duplicates_skipped: 1,
          active_sources_count: 1,
          scheduler_enabled: false,
          upcoming_schedules: [savedSchedule],
        }),
      });
    }
    return Promise.resolve({ ok: true, json: () => Promise.resolve([]) });
  });

  render(<App />);

  expect(await screen.findByText(/Upcoming Scheduled Executions/i)).toBeInTheDocument();
  expect(await screen.findByText('Daily Morning Sync')).toBeInTheDocument();

  fireEvent.click(screen.getByRole('button', { name: /Scheduler/i }));
  expect(await screen.findByText(/Background Scheduler Status/i)).toBeInTheDocument();
  expect(screen.getByLabelText(/Frequency \*/i)).toBeInTheDocument();
  expect(screen.getByLabelText(/Start Date/i)).toBeDisabled();
  expect(screen.getByLabelText(/Timezone .*Asia\/Kolkata/i)).toHaveValue('Asia/Kolkata');

  await waitFor(() => {
    expect(screen.getByRole('button', { name: /Save Schedule/i })).toBeEnabled();
  });
  fireEvent.change(screen.getByLabelText(/Schedule Name/i), {
    target: { value: 'Monthly Analysis' },
  });
  fireEvent.change(screen.getByLabelText(/Frequency \*/i), {
    target: { value: 'monthly' },
  });
  fireEvent.change(screen.getByLabelText(/Execution Time/i), {
    target: { value: '10:30' },
  });
  fireEvent.change(screen.getByLabelText(/Day of Month/i), {
    target: { value: '15' },
  });
  fireEvent.click(screen.getByRole('button', { name: /Save Schedule/i }));

  expect(await screen.findByText('Schedule created.')).toBeInTheDocument();
  expect(createdSchedulePayload).toMatchObject({
    source_id: 's1',
    name: 'Monthly Analysis',
    frequency: 'monthly',
    time_of_day: '10:30',
    day_of_month: 15,
    timezone: 'Asia/Kolkata',
    is_enabled: true,
  });
  expect(createdSchedulePayload).not.toHaveProperty('start_date');
  expect(screen.getByText('Monthly Analysis')).toBeInTheDocument();
  await settleAsyncAppUpdates();
});

test('rejects malformed schedule refreshes and retains the previously loaded schedules', async () => {
  localStorage.setItem('scrapescout_token', 'mock-token');
  localStorage.setItem('scrapescout_user', JSON.stringify(mockUser));
  const savedSchedule = {
    id: 'schedule-1',
    source_id: 'source-1',
    name: 'Persisted schedule',
    frequency: 'daily',
    timezone: 'Asia/Kolkata',
    time_of_day: '09:00',
    max_pages: 3,
    min_request_interval: 1,
    is_enabled: true,
    next_run_at: '2026-12-05T03:30:00Z',
  };
  let scheduleCalls = 0;
  jest.spyOn(global, 'fetch').mockImplementation((url) => {
    const path = String(url);
    if (path.includes('/auth/me')) return Promise.resolve({ ok: true, json: () => Promise.resolve(mockUser) });
    if (path.endsWith('/schedules/status')) {
      return Promise.resolve({ ok: true, json: () => Promise.resolve({ scheduler_enabled: false, running: false, default_timezone: 'Asia/Kolkata' }) });
    }
    if (path.endsWith('/schedules')) {
      scheduleCalls += 1;
      return Promise.resolve({ ok: true, json: () => Promise.resolve(
        scheduleCalls === 1 ? [savedSchedule] : { schedules: [savedSchedule] }
      ) });
    }
    return Promise.resolve(emptyWorkspaceResponse(url));
  });

  render(<App />);
  fireEvent.click(await screen.findByRole('button', { name: /^Scheduler$/i }));
  expect(await screen.findByText('Persisted schedule')).toBeInTheDocument();
  fireEvent.click(screen.getByRole('button', { name: /^Refresh$/i }));

  expect(await screen.findByText('Unexpected response from /schedules: expected an array. Previously loaded schedules are retained and may be stale.')).toBeInTheDocument();
  expect(screen.getByText('Persisted schedule')).toBeInTheDocument();
  expect(screen.queryByText('No recurring schedules saved yet.')).not.toBeInTheDocument();
});

test('disables schedule writes and shows a clear message when schedule storage is unavailable', async () => {
  localStorage.setItem('scrapescout_token', 'mock-token');
  localStorage.setItem('scrapescout_user', JSON.stringify(mockUser));

  const fetchSpy = jest.spyOn(global, 'fetch').mockImplementation((url, opts = {}) => {
    const urlStr = String(url);
    const method = (opts.method || 'GET').toUpperCase();
    if (urlStr.includes('/auth/me')) {
      return Promise.resolve({ ok: true, json: () => Promise.resolve(mockUser) });
    }
    if (urlStr.endsWith('/schedules/status')) {
      return Promise.resolve({
        ok: true,
        json: () => Promise.resolve({ scheduler_enabled: false, running: false, default_timezone: 'Asia/Kolkata' }),
      });
    }
    if (urlStr.endsWith('/schedules') && method === 'GET') {
      return Promise.resolve({
        ok: false,
        status: 503,
        json: () => Promise.resolve({ detail: 'Schedules table is not initialized. Apply migrations/05_scraping_schedules.sql.' }),
      });
    }
    if (urlStr.includes('/sources?is_active=true')) {
      return Promise.resolve({ ok: true, json: () => Promise.resolve([{ id: 's1', name: 'Truelancer', is_active: true }]) });
    }
    return Promise.resolve({ ok: true, json: () => Promise.resolve([]) });
  });

  render(<App />);
  fireEvent.click(await screen.findByRole('button', { name: /Scheduler/i }));

  expect(await screen.findByRole('alert')).toHaveTextContent(/Schedules table is not initialized/i);
  expect(screen.getByText(/Saved schedules are unavailable because persistent schedule storage is not initialized/i)).toBeInTheDocument();
  expect(screen.getByRole('button', { name: /Save Schedule/i })).toBeDisabled();
  expect(screen.queryByRole('button', { name: /Edit/i })).not.toBeInTheDocument();

  const scheduleMutations = fetchSpy.mock.calls.filter(([url, opts = {}]) => {
    const path = String(url);
    const method = (opts.method || 'GET').toUpperCase();
    return path.includes('/schedules') && method !== 'GET';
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
  if (urlString.includes('/analytics/dashboard')) return jsonResponse({
    total_projects: 0,
    projects_by_source: [],
    scraping_runs: { total: 0, successful: 0, failed: 0, running: 0 },
  });
  if (urlString.includes('/analytics/daily-opportunities')) return jsonResponse({ projects: [], total_projects: 0 });
  return jsonResponse([]);
};

test('shows true empty states after sources, analytics, runs, and projects load successfully empty', async () => {
  renderAuthenticatedAppWithFetch((url) => Promise.resolve(emptyWorkspaceResponse(url)));

  fireEvent.click(await screen.findByRole('button', { name: /^Sources$/i }));
  expect(await screen.findByText('No active sources are currently configured.')).toBeInTheDocument();

  fireEvent.click(screen.getByRole('button', { name: /^Scraping Activity$/i }));
  expect(await screen.findByText('No scraping runs have been recorded yet.')).toBeInTheDocument();

  fireEvent.click(screen.getByRole('button', { name: /^Projects$/i }));
  expect(await screen.findByText('No project opportunities match the active search and filter criteria.')).toBeInTheDocument();

  fireEvent.click(screen.getByRole('button', { name: /^Dashboard$/i }));
  expect(await screen.findByText('No active source statistics are available.')).toBeInTheDocument();
});

test('shows a sources error instead of an empty state and retries successfully', async () => {
  let sourceCalls = 0;
  renderAuthenticatedAppWithFetch((url) => {
    if (String(url).includes('/sources?is_active=true')) {
      sourceCalls += 1;
      return Promise.resolve(sourceCalls === 1
        ? jsonResponse({ detail: 'Sources service unavailable.' }, 503)
        : jsonResponse([]));
    }
    return Promise.resolve(emptyWorkspaceResponse(url));
  });

  fireEvent.click(await screen.findByRole('button', { name: /^Sources$/i }));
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

test('shows a scraping-run error instead of an empty state and retries successfully', async () => {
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

  fireEvent.click(await screen.findByRole('button', { name: /^Scraping Activity$/i }));
  expect(await screen.findByText('Run history unavailable.')).toBeInTheDocument();
  expect(screen.queryByText('No scraping runs have been recorded yet.')).not.toBeInTheDocument();
  fireEvent.click(screen.getByRole('button', { name: 'Retry run history' }));
  expect(await screen.findByText('No scraping runs have been recorded yet.')).toBeInTheDocument();
  expect(runCalls).toBe(2);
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

  fireEvent.click(await screen.findByRole('button', { name: /^Projects$/i }));
  expect(await screen.findByText('Project search unavailable.')).toBeInTheDocument();
  expect(screen.queryByText('No project opportunities match the active search and filter criteria.')).not.toBeInTheDocument();
  fireEvent.click(screen.getByRole('button', { name: 'Retry projects' }));
  expect(await screen.findByText('No project opportunities match the active search and filter criteria.')).toBeInTheDocument();
  expect(projectCalls).toBe(2);
});

test('successful empty full-project response stays empty instead of falling back to search results', async () => {
  renderAuthenticatedAppWithFetch((url) => {
    const path = String(url);
    if (path.includes('/projects/search')) return Promise.resolve(jsonResponse([mockProject]));
    if (path.endsWith('/projects')) return Promise.resolve(jsonResponse([]));
    return Promise.resolve(emptyWorkspaceResponse(url));
  });

  fireEvent.click(await screen.findByRole('button', { name: /^Qualified Leads$/i }));
  expect(await screen.findByText('No projects match the current qualification filters.')).toBeInTheDocument();
  expect(screen.queryByText(mockProject.title)).not.toBeInTheDocument();

  fireEvent.click(screen.getByRole('button', { name: /^Assignments$/i }));
  expect(await screen.findByText('No opportunities match this assignment filter.')).toBeInTheDocument();
  expect(screen.queryByText(mockProject.title)).not.toBeInTheDocument();
});

test('full-project failure does not fall back to paginated results and retry loads the complete list', async () => {
  let fullProjectCalls = 0;
  renderAuthenticatedAppWithFetch((url) => {
    const path = String(url);
    if (path.includes('/projects/search')) return Promise.resolve(jsonResponse([mockProject]));
    if (path.endsWith('/projects')) {
      fullProjectCalls += 1;
      return Promise.resolve(fullProjectCalls === 1
        ? jsonResponse({ detail: 'Full project list unavailable.' }, 503)
        : jsonResponse([mockProject]));
    }
    return Promise.resolve(emptyWorkspaceResponse(url));
  });

  fireEvent.click(await screen.findByRole('button', { name: /^Qualified Leads$/i }));
  expect(await screen.findByText('Full project list unavailable.')).toBeInTheDocument();
  expect(screen.queryByText(mockProject.title)).not.toBeInTheDocument();
  fireEvent.click(screen.getByRole('button', { name: 'Retry full project list' }));
  expect((await screen.findAllByText(mockProject.title)).length).toBeGreaterThanOrEqual(1);
  expect(fullProjectCalls).toBe(2);

  fireEvent.click(screen.getByRole('button', { name: /^Assignments$/i }));
  expect((await screen.findAllByText(mockProject.title)).length).toBeGreaterThanOrEqual(1);
});

test('Qualified Leads and Assignments show full-list loading state without using search results', async () => {
  let resolveFullProjects;
  const fullProjectsPromise = new Promise((resolve) => { resolveFullProjects = resolve; });
  renderAuthenticatedAppWithFetch((url) => {
    const path = String(url);
    if (path.includes('/projects/search')) return Promise.resolve(jsonResponse([mockProject]));
    if (path.endsWith('/projects')) return fullProjectsPromise;
    return Promise.resolve(emptyWorkspaceResponse(url));
  });

  fireEvent.click(await screen.findByRole('button', { name: /^Qualified Leads$/i }));
  expect(screen.getByText('Loading project opportunities...')).toBeInTheDocument();
  expect(screen.queryByText(mockProject.title)).not.toBeInTheDocument();

  fireEvent.click(screen.getByRole('button', { name: /^Assignments$/i }));
  expect(screen.getByText('Loading project opportunities...')).toBeInTheDocument();
  expect(screen.queryByText(mockProject.title)).not.toBeInTheDocument();

  resolveFullProjects(jsonResponse([mockProject]));
  expect(await screen.findByText(mockProject.title)).toBeInTheDocument();
});

test('failed full-project refresh preserves previous data and marks it as potentially stale', async () => {
  let fullProjectCalls = 0;
  renderAuthenticatedAppWithFetch((url, options = {}) => {
    const path = String(url);
    if (path.endsWith('/projects')) {
      fullProjectCalls += 1;
      return Promise.resolve(fullProjectCalls === 1
        ? jsonResponse([mockProject])
        : jsonResponse({ detail: 'Refresh failed.' }, 503));
    }
    if (path.includes('/scrape/truelancer/manual') && options.method === 'POST') {
      return Promise.resolve(jsonResponse({
        status: 'SUCCESS', records_found: 0, inserted: 0, duplicate_skipped: 0,
        irrelevant_skipped: 0, missing_url_skipped: 0, invalid_skipped: 0, failed: 0,
      }));
    }
    return Promise.resolve(emptyWorkspaceResponse(url));
  });

  fireEvent.click(await screen.findByRole('button', { name: /^Qualified Leads$/i }));
  expect((await screen.findAllByText(mockProject.title)).length).toBeGreaterThanOrEqual(1);
  fireEvent.click(screen.getByRole('button', { name: /^Dashboard$/i }));
  fireEvent.click(screen.getByRole('button', { name: /Fetch from Truelancer/i }));
  expect(await screen.findByText(/Showing previously loaded project data, which may be stale/i)).toBeInTheDocument();

  fireEvent.click(screen.getByRole('button', { name: /^Qualified Leads$/i }));
  expect(screen.getAllByText(mockProject.title).length).toBeGreaterThanOrEqual(1);
  expect(screen.getByText(/Showing previously loaded project data, which may be stale/i)).toBeInTheDocument();
  expect(fullProjectCalls).toBe(2);
});

test('non-array full-project and search responses are surfaced as errors', async () => {
  renderAuthenticatedAppWithFetch((url) => {
    const path = String(url);
    if (path.endsWith('/projects')) return Promise.resolve(jsonResponse({ items: [mockProject] }));
    if (path.includes('/projects/search')) return Promise.resolve(jsonResponse({ items: [mockProject] }));
    return Promise.resolve(emptyWorkspaceResponse(url));
  });

  fireEvent.click(await screen.findByRole('button', { name: /^Qualified Leads$/i }));
  expect(await screen.findByText('Unexpected response from /projects: expected an array.')).toBeInTheDocument();
  expect(screen.queryByText(mockProject.title)).not.toBeInTheDocument();

  fireEvent.click(screen.getByRole('button', { name: /^Projects$/i }));
  expect(await screen.findByText('Unexpected response from /projects/search: expected an array.')).toBeInTheDocument();
  expect(screen.queryByText('No project opportunities match the active search and filter criteria.')).not.toBeInTheDocument();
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

  fireEvent.click(await screen.findByRole('button', { name: /^Projects$/i }));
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
  expect(screen.getByRole('heading', { name: /Discovered Projects/i })).toHaveFocus();
  expect(screen.getByRole('button', { name: /^Projects$/i })).toHaveAttribute('aria-current', 'page');

  fireEvent.click(toggle);
  const originalWidth = Object.getOwnPropertyDescriptor(window, 'innerWidth');
  Object.defineProperty(window, 'innerWidth', { configurable: true, value: 1200 });
  fireEvent.resize(window);
  expect(toggle).toHaveAttribute('aria-expanded', 'false');
  expect(document.querySelector('.main-workspace').inert).toBe(false);
  expect(screen.getByRole('heading', { name: /Discovered Projects/i })).toHaveFocus();
  Object.defineProperty(window, 'innerWidth', originalWidth);
});

test('scraping activity table supports keyboard access and exposes column headers', async () => {
  renderAuthenticatedAppWithFetch((url) => {
    if (String(url).includes('/scraping-runs')) {
      return Promise.resolve(jsonResponse([{
        id: 'run-1', source_id: 'source-1', status: 'SUCCESS', records_found: 3,
        started_at: '2026-12-01T10:00:00Z', completed_at: '2026-12-01T10:01:00Z',
      }]));
    }
    return Promise.resolve(emptyWorkspaceResponse(url));
  });
  fireEvent.click(await screen.findByRole('button', { name: /^Scraping Activity$/i }));
  const tableRegion = await screen.findByRole('region', { name: /Scraping runs table; horizontally scroll/i });
  expect(tableRegion).toHaveAttribute('tabindex', '0');
  expect(within(tableRegion).getAllByRole('columnheader').every((header) => header.getAttribute('scope') === 'col')).toBe(true);

  Object.defineProperty(tableRegion, 'clientWidth', { configurable: true, value: 200 });
  Object.defineProperty(tableRegion, 'scrollWidth', { configurable: true, value: 600 });
  Object.defineProperty(tableRegion, 'scrollLeft', { configurable: true, writable: true, value: 0 });
  tableRegion.focus();
  fireEvent.keyDown(tableRegion, { key: 'ArrowRight' });
  expect(tableRegion.scrollLeft).toBe(160);
  fireEvent.keyDown(tableRegion, { key: 'ArrowLeft' });
  expect(tableRegion.scrollLeft).toBe(0);

  const nestedInput = document.createElement('input');
  tableRegion.prepend(nestedInput);
  nestedInput.focus();
  fireEvent.keyDown(nestedInput, { key: 'ArrowRight' });
  expect(tableRegion.scrollLeft).toBe(0);
});

test('scraping activity uses the backend limit and offset contract for Load More and retains rows on malformed refresh', async () => {
  localStorage.setItem('scrapescout_token', 'mock-token');
  localStorage.setItem('scrapescout_user', JSON.stringify(mockUser));
  const firstPage = Array.from({ length: 50 }, (_, index) => ({
    id: `run-${index + 1}`,
    status: 'SUCCESS',
    records_found: index + 1,
    started_at: '2026-12-01T10:00:00Z',
    completed_at: '2026-12-01T10:01:00Z',
    error_log: `Run marker ${index + 1}`,
  }));
  const requests = [];
  let zeroOffsetCalls = 0;
  jest.spyOn(global, 'fetch').mockImplementation((url) => {
    const path = String(url);
    if (path.includes('/auth/me')) return Promise.resolve({ ok: true, json: () => Promise.resolve(mockUser) });
    if (path.includes('/scraping-runs')) {
      const query = new URL(path).searchParams;
      const offset = Number(query.get('offset'));
      requests.push({ limit: query.get('limit'), offset });
      if (offset === 0) {
        zeroOffsetCalls += 1;
        return Promise.resolve({
          ok: true,
          json: () => Promise.resolve(zeroOffsetCalls === 1 ? firstPage : { items: firstPage }),
        });
      }
      return Promise.resolve({
        ok: true,
        json: () => Promise.resolve([{
          id: 'run-51', status: 'SUCCESS', records_found: 51,
          started_at: '2026-12-02T10:00:00Z', completed_at: '2026-12-02T10:01:00Z',
          error_log: 'Run marker 51',
        }]),
      });
    }
    return Promise.resolve(emptyWorkspaceResponse(url));
  });

  render(<App />);
  fireEvent.click(await screen.findByRole('button', { name: /^Scraping Activity$/i }));
  expect(await screen.findByText('Run marker 1')).toBeInTheDocument();
  fireEvent.click(await screen.findByRole('button', { name: /Load More Runs/i }));
  expect(await screen.findByText('Run marker 51')).toBeInTheDocument();

  fireEvent.click(screen.getByRole('button', { name: /Refresh Runs/i }));
  expect(await screen.findByText(/Unexpected response from \/scraping-runs: expected an array\./)).toBeInTheDocument();
  expect(screen.getByText('Run marker 51')).toBeInTheDocument();
  expect(requests).toContainEqual({ limit: '50', offset: 0 });
  expect(requests).toContainEqual({ limit: '50', offset: 50 });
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
