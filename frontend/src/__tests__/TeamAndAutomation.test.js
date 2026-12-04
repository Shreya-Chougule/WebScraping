import React from 'react';
import { render, screen, fireEvent, waitFor, act, within } from '@testing-library/react';
import App from '../App';

jest.setTimeout(15000);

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

describe('Team Management Page', () => {
  test('rejects malformed user responses and keeps the last successful directory during refresh', async () => {
    localStorage.setItem('scrapescout_token', 'admin-token');
    localStorage.setItem('scrapescout_user', JSON.stringify(adminUser));
    let userCalls = 0;
    jest.spyOn(global, 'fetch').mockImplementation((url) => {
      const path = String(url);
      if (path.includes('/auth/me')) return Promise.resolve({ ok: true, json: () => Promise.resolve(adminUser) });
      if (path.endsWith('/users')) {
        userCalls += 1;
        return Promise.resolve({ ok: true, json: () => Promise.resolve(
          userCalls === 1 ? [adminUser, viewerUser] : { users: [adminUser, viewerUser] }
        ) });
      }
      return Promise.resolve({ ok: true, json: () => Promise.resolve([]) });
    });

    render(<App />);
    fireEvent.click(await screen.findByRole('button', { name: /Team/i }));
    expect(await screen.findByText(viewerUser.email)).toBeInTheDocument();
    fireEvent.click(screen.getByRole('button', { name: /Refresh Users/i }));

    expect(await screen.findByText(/Unexpected response from \/users: expected an array\./)).toBeInTheDocument();
    expect(screen.getByText(viewerUser.email)).toBeInTheDocument();
    expect(screen.queryByText(/No team members are registered/i)).not.toBeInTheDocument();
  });

  test('renders team user directory for admin using GET /users', async () => {
    localStorage.setItem('scrapescout_token', 'admin-token');
    localStorage.setItem('scrapescout_user', JSON.stringify(adminUser));

    const directory = [
      {
        id: 'u1',
        email: 'admin@scrapescout.com',
        role: 'admin',
        full_name: 'System Administrator',
        created_at: '2026-11-01T10:00:00Z',
      },
      {
        id: 'u2',
        email: 'analyst@scrapescout.com',
        role: 'viewer',
        full_name: null,
        created_at: null,
      },
    ];

    jest.spyOn(global, 'fetch').mockImplementation((url) => {
      const urlStr = String(url);
      if (urlStr.includes('/auth/me')) {
        return Promise.resolve({ ok: true, json: () => Promise.resolve(adminUser) });
      }
      if (urlStr.endsWith('/users')) {
        return Promise.resolve({ ok: true, json: () => Promise.resolve(directory) });
      }
      return Promise.resolve({ ok: true, json: () => Promise.resolve([]) });
    });

    render(<App />);

    const teamBtn = await screen.findByRole('button', { name: /Team/i });
    fireEvent.click(teamBtn);

    expect(await screen.findByText('Team Members')).toBeInTheDocument();
    expect(await screen.findByText('analyst@scrapescout.com')).toBeInTheDocument();
    expect(screen.getByText('Not specified')).toBeInTheDocument();
    expect(screen.getByText('—')).toBeInTheDocument();

    const searchInput = screen.getByLabelText(/Search team members/i);
    fireEvent.change(searchInput, { target: { value: 'analyst' } });
    expect(screen.getByText('analyst@scrapescout.com')).toBeInTheDocument();
    expect(screen.queryByText('admin@scrapescout.com')).not.toBeInTheDocument();

    fireEvent.change(searchInput, { target: { value: '' } });
    fireEvent.change(screen.getByLabelText(/Filter by role/i), { target: { value: 'admin' } });
    expect(screen.getByText('admin@scrapescout.com')).toBeInTheDocument();
    expect(screen.queryByText('analyst@scrapescout.com')).not.toBeInTheDocument();
    fireEvent.change(screen.getByLabelText(/Filter by role/i), { target: { value: 'viewer' } });
    expect(screen.getByText('analyst@scrapescout.com')).toBeInTheDocument();

    expect(screen.getAllByText('Not provided')).toHaveLength(1);
    expect(screen.getByRole('button', { name: /^Activate .* unavailable$/i })).toBeDisabled();
    expect(screen.getByRole('button', { name: /^Deactivate .* unavailable$/i })).toBeDisabled();
    fireEvent.click(screen.getByRole('button', { name: /Edit role for analyst/i }));
    expect(screen.getByRole('combobox', { name: /Role for analyst/i })).toHaveValue('viewer');
    expect(screen.getByRole('button', { name: /Save role unavailable/i })).toBeDisabled();

    await settleAsyncUpdates();
  });

  test('shows permission notice to viewer and does not request /users', async () => {
    localStorage.setItem('scrapescout_token', 'viewer-token');
    localStorage.setItem('scrapescout_user', JSON.stringify(viewerUser));

    const fetchSpy = jest.spyOn(global, 'fetch').mockImplementation((url) => {
      const urlStr = String(url);
      if (urlStr.includes('/auth/me')) {
        return Promise.resolve({ ok: true, json: () => Promise.resolve(viewerUser) });
      }
      return Promise.resolve({ ok: true, json: () => Promise.resolve([]) });
    });

    render(<App />);

    const teamBtn = await screen.findByRole('button', { name: /Team/i });
    fireEvent.click(teamBtn);

    expect(
      await screen.findByText(/Administrator privileges are required to view system users/i)
    ).toBeInTheDocument();
    expect(screen.getByText('Admin Only')).toBeInTheDocument();
    expect(screen.queryByText('System Users')).not.toBeInTheDocument();

    const usersCalls = fetchSpy.mock.calls.filter(([url]) => String(url).endsWith('/users'));
    expect(usersCalls).toHaveLength(0);
    await settleAsyncUpdates();
  });

  test('displays backend 403 permission error cleanly if /users rejects request', async () => {
    localStorage.setItem('scrapescout_token', 'admin-token');
    localStorage.setItem('scrapescout_user', JSON.stringify(adminUser));

    jest.spyOn(global, 'fetch').mockImplementation((url) => {
      const urlStr = String(url);
      if (urlStr.includes('/auth/me')) {
        return Promise.resolve({ ok: true, json: () => Promise.resolve(adminUser) });
      }
      if (urlStr.endsWith('/users')) {
        return Promise.resolve({
          ok: false,
          status: 403,
          json: () => Promise.resolve({ detail: 'Administrator access required.' }),
        });
      }
      return Promise.resolve({ ok: true, json: () => Promise.resolve([]) });
    });

    render(<App />);

    const teamBtn = await screen.findByRole('button', { name: /Team/i });
    fireEvent.click(teamBtn);

    expect(await screen.findByRole('alert')).toHaveTextContent(/Administrator access required/i);
    await settleAsyncUpdates();
  });

  test('creates a viewer account through the existing registration API without replacing the admin session', async () => {
    localStorage.setItem('scrapescout_token', 'admin-token');
    localStorage.setItem('scrapescout_user', JSON.stringify(adminUser));
    let users = [];
    let registrationBody;

    jest.spyOn(global, 'fetch').mockImplementation((url, options = {}) => {
      const urlStr = String(url);
      const method = (options.method || 'GET').toUpperCase();
      if (urlStr.includes('/auth/me')) {
        return Promise.resolve({ ok: true, json: () => Promise.resolve(adminUser) });
      }
      if (urlStr.endsWith('/users')) {
        return Promise.resolve({ ok: true, json: () => Promise.resolve(users) });
      }
      if (urlStr.includes('/auth/register') && method === 'POST') {
        registrationBody = JSON.parse(options.body);
        const created = {
          id: 'new-viewer',
          email: registrationBody.email,
          full_name: registrationBody.full_name,
          role: 'viewer',
        };
        users = [created];
        return Promise.resolve({
          ok: true,
          status: 201,
          json: () => Promise.resolve({
            access_token: 'new-user-token',
            token_type: 'bearer',
            user: created,
          }),
        });
      }
      return Promise.resolve({ ok: true, json: () => Promise.resolve([]) });
    });

    render(<App />);
    fireEvent.click(await screen.findByRole('button', { name: /Team/i }));
    fireEvent.click(await screen.findByRole('button', { name: /Add Team Member/i }));
    fireEvent.change(screen.getByLabelText(/^Name$/i), { target: { value: 'New Analyst' } });
    fireEvent.change(screen.getByLabelText(/^Email$/i), { target: { value: 'new@example.com' } });
    fireEvent.change(screen.getByLabelText(/Set password/i), { target: { value: 'fresh-pass-123' } });
    fireEvent.change(screen.getByLabelText(/Confirm password/i), { target: { value: 'fresh-pass-123' } });
    fireEvent.click(screen.getByRole('button', { name: /Create Viewer Account/i }));

    expect(await screen.findByText('new@example.com')).toBeInTheDocument();
    expect(registrationBody).toEqual({
      full_name: 'New Analyst',
      email: 'new@example.com',
      password: 'fresh-pass-123',
    });
    expect(localStorage.getItem('scrapescout_token')).toBe('admin-token');
  });
});

describe('Automation Settings Page', () => {
  test('rejects malformed source and keyword refreshes while retaining the last valid lists', async () => {
    localStorage.setItem('scrapescout_token', 'admin-token');
    localStorage.setItem('scrapescout_user', JSON.stringify(adminUser));
    let sourceCalls = 0;
    let keywordCalls = 0;
    jest.spyOn(global, 'fetch').mockImplementation((url) => {
      const path = String(url);
      if (path.includes('/auth/me')) return Promise.resolve({ ok: true, json: () => Promise.resolve(adminUser) });
      if (path.endsWith('/schedules/status')) {
        return Promise.resolve({ ok: true, json: () => Promise.resolve({ scheduler_enabled: false, running: false, default_timezone: 'Asia/Kolkata' }) });
      }
      if (path.endsWith('/sources')) {
        sourceCalls += 1;
        return Promise.resolve({ ok: true, json: () => Promise.resolve(
          sourceCalls === 1 ? [{ id: 'source-1', name: 'Stored Source', base_url: 'https://example.test', is_active: true }] : { items: [] }
        ) });
      }
      if (path.endsWith('/keywords')) {
        keywordCalls += 1;
        return Promise.resolve({ ok: true, json: () => Promise.resolve(
          keywordCalls === 1 ? [{ id: 'keyword-1', keyword: 'Persisted Keyword', is_active: true }] : { items: [] }
        ) });
      }
      return Promise.resolve({ ok: true, json: () => Promise.resolve([]) });
    });

    render(<App />);
    fireEvent.click(await screen.findByRole('button', { name: /Automation/i }));
    expect(await screen.findByText('Stored Source')).toBeInTheDocument();
    expect(await screen.findByText('Persisted Keyword')).toBeInTheDocument();

    fireEvent.click(screen.getByRole('button', { name: /Refresh Sources/i }));
    fireEvent.click(screen.getByRole('button', { name: /Refresh Keywords/i }));

    expect(await screen.findByText(/Unexpected response from \/sources: expected an array\./)).toBeInTheDocument();
    expect(await screen.findByText(/Unexpected response from \/keywords: expected an array\./)).toBeInTheDocument();
    expect(screen.getByText('Stored Source')).toBeInTheDocument();
    expect(screen.getByText('Persisted Keyword')).toBeInTheDocument();
    expect(screen.queryByText('No sources configured in the database yet.')).not.toBeInTheDocument();
  });

  test('shows scheduler status and opens the existing schedule manager', async () => {
    localStorage.setItem('scrapescout_token', 'admin-token');
    localStorage.setItem('scrapescout_user', JSON.stringify(adminUser));

    jest.spyOn(global, 'fetch').mockImplementation((url) => {
      const urlStr = String(url);
      if (urlStr.includes('/auth/me')) {
        return Promise.resolve({ ok: true, json: () => Promise.resolve(adminUser) });
      }
      if (urlStr.includes('/schedules/status')) {
        return Promise.resolve({
          ok: true,
          json: () => Promise.resolve({ scheduler_enabled: true, running: true, default_timezone: 'Asia/Kolkata' }),
        });
      }
      return Promise.resolve({ ok: true, json: () => Promise.resolve([]) });
    });

    render(<App />);
    fireEvent.click(await screen.findByRole('button', { name: /Automation/i }));

    const schedulerCard = await screen.findByRole('region', { name: /Recurring schedule automation/i });
    expect(await within(schedulerCard).findByText(/Automation enabled/i)).toBeInTheDocument();
    expect(screen.getByText(/Asia\/Kolkata/i)).toBeInTheDocument();
    fireEvent.click(screen.getByRole('button', { name: /Open Scheduler/i }));
    expect(await screen.findByText(/Background Scheduler Status/i)).toBeInTheDocument();
  });

  test('supports manual fetch options, Sources create/update/toggle, and Keywords CRUD', async () => {
    localStorage.setItem('scrapescout_token', 'admin-token');
    localStorage.setItem('scrapescout_user', JSON.stringify(adminUser));

    let sourcesDb = [
      {
        id: 'src-1',
        name: 'Truelancer',
        base_url: 'https://www.truelancer.com',
        scraping_type: 'HTML',
        frequency_minutes: 60,
        scraping_rules: { start_url: 'https://www.truelancer.com/freelance-jobs' },
        is_active: true,
        created_at: '2026-11-05T10:00:00Z',
      },
      {
        id: 'src-2',
        name: 'Archived Feed',
        base_url: 'https://example.org/jobs',
        scraping_type: 'RSS',
        frequency_minutes: null,
        scraping_rules: null,
        is_active: false,
        created_at: '2026-11-06T10:00:00Z',
      },
    ];

    let keywordsDb = [
      {
        id: 'kw-1',
        keyword: 'React',
        category: 'Web Development',
        is_active: true,
        created_at: '2026-11-05T10:00:00Z',
      },
    ];

    const manualBodies = [];

    jest.spyOn(global, 'fetch').mockImplementation((url, opts = {}) => {
      const urlStr = String(url);
      const method = (opts.method || 'GET').toUpperCase();

      if (urlStr.includes('/auth/me')) {
        return Promise.resolve({ ok: true, json: () => Promise.resolve(adminUser) });
      }

      if (urlStr.includes('/scrape/truelancer/manual') && method === 'POST') {
        manualBodies.push(JSON.parse(opts.body || '{}'));
        return Promise.resolve({
          ok: true,
          json: () =>
            Promise.resolve({
              run_id: 'run-99',
              source_id: 'src-1',
              source_name: 'Truelancer',
              provider: 'scraperapi',
              start_url: 'https://www.truelancer.com/freelance-jobs',
              status: 'SUCCESS',
              records_found: 10,
              inserted: 4,
              duplicate_skipped: 3,
              irrelevant_skipped: 3,
              missing_url_skipped: 0,
              invalid_skipped: 0,
              failed: 0,
              submission: {},
            }),
        });
      }

      if (urlStr.includes('/sources?is_active=true') && method === 'GET') {
        return Promise.resolve({
          ok: true,
          json: () => Promise.resolve(sourcesDb.filter((s) => s.is_active !== false)),
        });
      }

      if (urlStr.endsWith('/sources') && method === 'GET') {
        return Promise.resolve({ ok: true, json: () => Promise.resolve(sourcesDb) });
      }

      if (urlStr.endsWith('/sources') && method === 'POST') {
        const payload = JSON.parse(opts.body);
        const created = { id: 'src-3', created_at: '2026-12-01T10:00:00Z', ...payload };
        sourcesDb = [...sourcesDb, created];
        return Promise.resolve({ ok: true, status: 201, json: () => Promise.resolve(created) });
      }

      if (urlStr.includes('/sources/') && method === 'PATCH') {
        const id = urlStr.split('/sources/')[1];
        const patch = JSON.parse(opts.body);
        let updated = null;
        sourcesDb = sourcesDb.map((s) => {
          if (s.id === id) {
            updated = { ...s, ...patch };
            return updated;
          }
          return s;
        });
        return Promise.resolve({ ok: true, json: () => Promise.resolve(updated) });
      }

      if (urlStr.endsWith('/keywords') && method === 'GET') {
        return Promise.resolve({ ok: true, json: () => Promise.resolve(keywordsDb) });
      }

      if (urlStr.endsWith('/keywords') && method === 'POST') {
        const payload = JSON.parse(opts.body);
        const created = { id: 'kw-2', created_at: '2026-12-01T10:00:00Z', ...payload };
        keywordsDb = [...keywordsDb, created];
        return Promise.resolve({ ok: true, status: 201, json: () => Promise.resolve(created) });
      }

      if (urlStr.includes('/keywords/') && method === 'PATCH') {
        const id = urlStr.split('/keywords/')[1];
        const patch = JSON.parse(opts.body);
        let updated = null;
        keywordsDb = keywordsDb.map((k) => {
          if (k.id === id) {
            updated = { ...k, ...patch };
            return updated;
          }
          return k;
        });
        return Promise.resolve({ ok: true, json: () => Promise.resolve(updated) });
      }

      if (urlStr.includes('/keywords/') && method === 'DELETE') {
        const id = urlStr.split('/keywords/')[1];
        keywordsDb = keywordsDb.filter((k) => k.id !== id);
        return Promise.resolve({ ok: true, status: 204 });
      }

      return Promise.resolve({ ok: true, json: () => Promise.resolve([]) });
    });

    jest.spyOn(window, 'confirm').mockReturnValue(true);

    render(<App />);

    const automationBtn = await screen.findByRole('button', { name: /Automation/i });
    fireEvent.click(automationBtn);

    // 1. Verify active & inactive sources loaded
    expect(await screen.findByText('Archived Feed')).toBeInTheDocument();
    expect(screen.getByText('Inactive')).toBeInTheDocument();

    // 2. Configured manual fetch options
    fireEvent.change(screen.getByLabelText(/Max Pages/i), { target: { value: '5' } });
    fireEvent.change(screen.getByLabelText(/Min Request Interval/i), {
      target: { value: '2.5' },
    });
    fireEvent.change(screen.getByLabelText(/Scraping Provider/i), {
      target: { value: 'scraperapi' },
    });
    fireEvent.click(screen.getByRole('button', { name: /Run Configured Fetch/i }));

    await waitFor(() => {
      expect(manualBodies).toHaveLength(1);
    });
    expect(manualBodies[0]).toEqual({
      max_pages: 5,
      min_request_interval: 2.5,
      provider: 'scraperapi',
    });

    // 3. Create source
    fireEvent.change(screen.getByLabelText(/Source Name \*/i), {
      target: { value: 'RemoteBoard' },
    });
    fireEvent.change(screen.getByLabelText(/Base URL \*/i), {
      target: { value: 'https://remoteboard.example.com' },
    });
    fireEvent.click(screen.getByRole('button', { name: /Create Source/i }));

    expect(await screen.findByText('RemoteBoard')).toBeInTheDocument();

    // 4. Toggle source inactive -> active on Archived Feed
    const archivedCard = screen.getByText('Archived Feed').closest('article');
    fireEvent.click(within(archivedCard).getByRole('button', { name: /^Activate$/i }));
    await waitFor(() => {
      expect(within(archivedCard).getByText('Active')).toBeInTheDocument();
    });

    // 5. Edit existing source
    fireEvent.click(within(archivedCard).getByRole('button', { name: /Edit Source/i }));
    fireEvent.change(screen.getByLabelText(/Source Name \*/i), {
      target: { value: 'Updated Feed' },
    });
    fireEvent.click(screen.getByRole('button', { name: /Update Source/i }));
    expect(await screen.findByText('Updated Feed')).toBeInTheDocument();

    // 6. Keywords CRUD: Create, Edit, Toggle, Delete
    fireEvent.change(screen.getByLabelText(/Keyword Phrase \*/i), {
      target: { value: 'FastAPI' },
    });
    fireEvent.change(screen.getByLabelText(/^Category$/i), {
      target: { value: 'Backend API' },
    });
    fireEvent.click(screen.getByRole('button', { name: /Add Keyword/i }));

    expect(await screen.findByText('FastAPI')).toBeInTheDocument();

    const fastapiRow = screen.getByText('FastAPI').closest('tr');
    fireEvent.click(within(fastapiRow).getByRole('button', { name: /^Disable$/i }));
    await waitFor(() => {
      expect(within(fastapiRow).getByText('Inactive')).toBeInTheDocument();
    });

    fireEvent.click(within(fastapiRow).getByRole('button', { name: /^Edit$/i }));
    fireEvent.change(screen.getByLabelText(/Keyword Phrase \*/i), {
      target: { value: 'FastAPI Pro' },
    });
    fireEvent.click(screen.getByRole('button', { name: /Update Keyword/i }));
    expect(await screen.findByText('FastAPI Pro')).toBeInTheDocument();

    const updatedRow = screen.getByText('FastAPI Pro').closest('tr');
    fireEvent.click(within(updatedRow).getByRole('button', { name: /^Delete$/i }));
    await waitFor(() => {
      expect(screen.queryByText('FastAPI Pro')).not.toBeInTheDocument();
    });

    await settleAsyncUpdates();
  });

  test('keeps Automation read-only for viewers while preserving permitted viewing and manual fetch', async () => {
    localStorage.setItem('scrapescout_token', 'viewer-token');
    localStorage.setItem('scrapescout_user', JSON.stringify(viewerUser));

    const fetchSpy = jest.spyOn(global, 'fetch').mockImplementation((url) => {
      const urlStr = String(url);
      if (urlStr.includes('/auth/me')) {
        return Promise.resolve({ ok: true, json: () => Promise.resolve(viewerUser) });
      }
      if (urlStr.includes('/sources')) {
        return Promise.resolve({
          ok: true,
          json: () => Promise.resolve([
            {
              id: 'src-1',
              name: 'Truelancer',
              base_url: 'https://www.truelancer.com',
              scraping_type: 'HTML',
              frequency_minutes: 60,
              is_active: true,
            },
          ]),
        });
      }
      if (urlStr.includes('/keywords')) {
        return Promise.resolve({
          ok: true,
          json: () => Promise.resolve([
            { id: 'kw-1', keyword: 'React', category: 'Web Development', is_active: true },
          ]),
        });
      }
      return Promise.resolve({ ok: true, json: () => Promise.resolve([]) });
    });

    render(<App />);
    fireEvent.click(await screen.findByRole('button', { name: /Automation/i }));

    expect(await screen.findByRole('note', { name: /Automation read-only access/i }))
      .toHaveTextContent(/administrator role is required/i);
    expect(
      await within(screen.getByLabelText(/Configured Sources Management/i)).findByText('Truelancer')
    ).toBeInTheDocument();
    expect(await screen.findByText('React')).toBeInTheDocument();
    expect(screen.getByRole('button', { name: /Run Configured Fetch/i })).toBeEnabled();
    expect(screen.getByRole('button', { name: /Refresh Sources/i })).toBeEnabled();
    expect(screen.getByRole('button', { name: /Refresh Keywords/i })).toBeEnabled();

    expect(screen.queryByLabelText(/Source Name/i)).not.toBeInTheDocument();
    expect(screen.queryByLabelText(/Keyword Phrase/i)).not.toBeInTheDocument();
    for (const actionName of [
      /Create Source/i,
      /Edit Source/i,
      /Activate/i,
      /Deactivate/i,
      /Add Keyword/i,
      /Update Keyword/i,
      /Enable/i,
      /Disable/i,
      /^Delete$/i,
    ]) {
      expect(screen.queryByRole('button', { name: actionName })).not.toBeInTheDocument();
    }

    const restrictedMutations = fetchSpy.mock.calls.filter(([url, options = {}]) => {
      const path = String(url);
      const method = (options.method || 'GET').toUpperCase();
      return (path.includes('/sources') || path.includes('/keywords')) && method !== 'GET';
    });
    expect(restrictedMutations).toHaveLength(0);

    await settleAsyncUpdates();
  });

  test('keeps project creation and schedule controls available to authenticated viewers', async () => {
    localStorage.setItem('scrapescout_token', 'viewer-token');
    localStorage.setItem('scrapescout_user', JSON.stringify(viewerUser));

    jest.spyOn(global, 'fetch').mockImplementation((url) => {
      const urlStr = String(url);
      if (urlStr.includes('/auth/me')) {
        return Promise.resolve({ ok: true, json: () => Promise.resolve(viewerUser) });
      }
      if (urlStr.includes('/sources')) {
        return Promise.resolve({
          ok: true,
          json: () => Promise.resolve([
            { id: 'src-1', name: 'Truelancer', base_url: 'https://www.truelancer.com', is_active: true },
          ]),
        });
      }
      if (urlStr.includes('/schedules/status')) {
        return Promise.resolve({
          ok: true,
          json: () => Promise.resolve({ scheduler_enabled: false, running: false }),
        });
      }
      return Promise.resolve({ ok: true, json: () => Promise.resolve([]) });
    });

    render(<App />);
    await screen.findByText('Project Viewer');
    fireEvent.click(screen.getByRole('button', { name: /^Projects$/i }));
    expect(await screen.findByRole('button', { name: /Add Opportunity/i })).toBeEnabled();

    fireEvent.click(screen.getByRole('button', { name: /^Scheduler$/i }));
    await waitFor(() => {
      expect(screen.getByRole('button', { name: /Save Schedule/i })).toBeEnabled();
    });

    await settleAsyncUpdates();
  });
});
