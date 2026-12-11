import React from 'react';
import { render, screen, fireEvent, waitFor, act, within } from '@testing-library/react';
import App from '../App';
import NotificationsPage from '../pages/NotificationsPage';
import { parseOptionalDateTime } from '../components/ProjectDetailModal';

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

const sampleProject = {
  id: 'p-101',
  source_id: 'src-1',
  title: 'SaaS Analytics Portal',
  description: 'Build an analytics portal with React and FastAPI.',
  project_type: 'Web',
  required_technologies: ['React', 'FastAPI'],
  client_name: 'Northstar Labs',
  location: 'Remote',
  budget: '2500',
  currency: 'USD',
  posted_date: '2026-11-15T10:00:00Z',
  deadline: '2026-12-20T18:00:00Z',
  original_url: 'https://example.com/projects/p-101',
  contact_info: 'founder@northstar.example',
  category: 'Web Development',
  confidence_score: 0.92,
  is_duplicate: false,
  created_at: '2026-11-15T10:05:00Z',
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

describe('Project Details & Edit Modal', () => {
  const openProjectEditor = async (patchImplementation) => {
    localStorage.setItem('scrapescout_token', 'admin-token');
    localStorage.setItem('scrapescout_user', JSON.stringify(adminUser));
    const fetchSpy = jest.spyOn(global, 'fetch').mockImplementation((url, opts = {}) => {
      const urlStr = String(url);
      const method = (opts.method || 'GET').toUpperCase();
      if (urlStr.includes('/auth/me')) return Promise.resolve({ ok: true, json: () => Promise.resolve(adminUser) });
      if (urlStr.includes('/projects/search') || urlStr.endsWith('/projects')) {
        return Promise.resolve({ ok: true, json: () => Promise.resolve([sampleProject]) });
      }
      if (urlStr.endsWith('/projects/p-101') && method === 'GET') {
        return Promise.resolve({ ok: true, json: () => Promise.resolve(sampleProject) });
      }
      if (urlStr.endsWith('/projects/p-101') && method === 'PATCH') {
        return patchImplementation(opts);
      }
      return Promise.resolve({ ok: true, json: () => Promise.resolve([]) });
    });
    render(<App />);
    const trigger = (await screen.findAllByRole('button', { name: /^Details$/i }))[0];
    trigger.focus();
    fireEvent.click(trigger);
    const dialog = await screen.findByRole('dialog', { name: /Project Details/i });
    fireEvent.click(within(dialog).getByRole('button', { name: /Edit Project/i }));
    return { dialog, fetchSpy };
  };

  test('converts a valid local date to ISO and sends empty optional dates as null', async () => {
    let payload;
    const { dialog } = await openProjectEditor((opts) => {
      payload = JSON.parse(opts.body);
      return Promise.resolve({ ok: true, json: () => Promise.resolve({ ...sampleProject, ...payload }) });
    });
    fireEvent.change(within(dialog).getByLabelText(/Posted Date/i), { target: { value: '2026-12-24T09:30' } });
    fireEvent.change(within(dialog).getByLabelText(/Deadline/i), { target: { value: '' } });
    fireEvent.click(within(dialog).getByRole('button', { name: /Save Changes/i }));
    await waitFor(() => expect(payload).toBeDefined());
    expect(payload.posted_date).toBe(new Date('2026-12-24T09:30').toISOString());
    expect(payload.deadline).toBeNull();
    expect(await within(dialog).findByRole('button', { name: /Edit Project/i })).toBeInTheDocument();
    expect(within(dialog).getByRole('status')).toHaveTextContent('Project details updated.');
  });

  test('rejects invalid and empty date values safely', () => {
    expect(parseOptionalDateTime('', 'Posted date')).toEqual({ value: null, error: '' });
    expect(parseOptionalDateTime('2026-02-30T10:00', 'Posted date')).toEqual({
      value: null,
      error: 'Posted date must be a valid date and time.',
    });
    expect(parseOptionalDateTime('not-a-date', 'Deadline').error).toMatch(/valid date and time/);
  });

  test('keeps edit values and modal open after an API failure, then retries successfully', async () => {
    let calls = 0;
    const { dialog } = await openProjectEditor((opts) => {
      calls += 1;
      if (calls === 1) {
        return Promise.resolve({ ok: false, status: 503, json: () => Promise.resolve({ detail: 'Project save failed.' }) });
      }
      const payload = JSON.parse(opts.body);
      return Promise.resolve({ ok: true, json: () => Promise.resolve({ ...sampleProject, ...payload }) });
    });
    const titleInput = within(dialog).getByLabelText(/Title \*/i);
    fireEvent.change(titleInput, { target: { value: 'Edited title retained' } });
    fireEvent.click(within(dialog).getByRole('button', { name: /Save Changes/i }));
    expect(await within(dialog).findByRole('alert')).toHaveTextContent('Project save failed.');
    expect(titleInput).toHaveValue('Edited title retained');
    expect(within(dialog).getByRole('button', { name: /Save Changes/i })).toBeEnabled();
    fireEvent.click(within(dialog).getByRole('button', { name: /Save Changes/i }));
    await waitFor(() => expect(calls).toBe(2));
    expect(await within(dialog).findByRole('status')).toHaveTextContent('Project details updated.');
    expect(within(dialog).getByRole('button', { name: /Edit Project/i })).toBeInTheDocument();
  });

  test('prevents duplicate PATCH requests while a save is pending and shows saving state', async () => {
    let resolveSave;
    let calls = 0;
    const { dialog } = await openProjectEditor(() => {
      calls += 1;
      return new Promise((resolve) => { resolveSave = resolve; });
    });
    const form = within(dialog).getByRole('button', { name: /Save Changes/i }).closest('form');
    fireEvent.submit(form);
    fireEvent.submit(form);
    expect(calls).toBe(1);
    expect(within(dialog).getByRole('button', { name: /Saving Changes/i })).toBeDisabled();
    await act(async () => resolveSave({ ok: true, json: () => Promise.resolve(sampleProject) }));
    expect(await within(dialog).findByRole('button', { name: /Edit Project/i })).toBeInTheDocument();
  });

  test('contains modal focus, makes the application background inert, and restores trigger focus', async () => {
    const { dialog } = await openProjectEditor(() => Promise.resolve({ ok: true, json: () => Promise.resolve(sampleProject) }));
    const mainWorkspace = document.querySelector('.main-workspace');
    expect(mainWorkspace.inert).toBe(true);

    const closeButton = within(dialog).getByRole('button', { name: /^Close$/i });
    const cancelButton = within(dialog).getByRole('button', { name: /^Cancel$/i });
    closeButton.focus();
    fireEvent.keyDown(closeButton, { key: 'Tab', shiftKey: true });
    expect(cancelButton).toHaveFocus();
    fireEvent.keyDown(cancelButton, { key: 'Tab' });
    expect(closeButton).toHaveFocus();

    document.querySelector('.theme-toggle-btn').focus();
    expect(dialog).toContainElement(document.activeElement);

    fireEvent.click(closeButton);
    await waitFor(() => expect(screen.queryByRole('dialog')).not.toBeInTheDocument());
    expect(mainWorkspace.inert).toBe(false);
    expect(screen.getAllByRole('button', { name: /^Details$/i })[0]).toHaveFocus();
  });

  test('fetches GET /projects/{id} and updates via PATCH /projects/{id} with schema fields only', async () => {
    localStorage.setItem('scrapescout_token', 'admin-token');
    localStorage.setItem('scrapescout_user', JSON.stringify(adminUser));

    let currentProject = { ...sampleProject };
    const patchPayloads = [];

    jest.spyOn(global, 'fetch').mockImplementation((url, opts = {}) => {
      const urlStr = String(url);
      const method = (opts.method || 'GET').toUpperCase();

      if (urlStr.includes('/auth/me')) {
        return Promise.resolve({ ok: true, json: () => Promise.resolve(adminUser) });
      }
      if (urlStr.includes('/sources')) {
        return Promise.resolve({
          ok: true,
          json: () => Promise.resolve([{ id: 'src-1', name: 'Truelancer', is_active: true }]),
        });
      }
      if (urlStr.includes('/projects/search') || urlStr.endsWith('/projects')) {
        return Promise.resolve({ ok: true, json: () => Promise.resolve([currentProject]) });
      }
      if (urlStr.endsWith('/projects/p-101') && method === 'GET') {
        return Promise.resolve({ ok: true, json: () => Promise.resolve(currentProject) });
      }
      if (urlStr.endsWith('/projects/p-101') && method === 'PATCH') {
        const body = JSON.parse(opts.body);
        patchPayloads.push(body);
        currentProject = { ...currentProject, ...body };
        return Promise.resolve({ ok: true, json: () => Promise.resolve(currentProject) });
      }
      return Promise.resolve({ ok: true, json: () => Promise.resolve([]) });
    });

    render(<App />);

    const detailsButtons = await screen.findAllByRole('button', { name: /^Details$/i });
    await settleAsyncUpdates();
    detailsButtons[0].focus();
    fireEvent.click(detailsButtons[0]);

    const dialog = await screen.findByRole('dialog', { name: /Project Details/i });
    expect(within(dialog).getByRole('button', { name: /Close/i })).toHaveFocus();
    expect(within(dialog).getByText('founder@northstar.example')).toBeInTheDocument();
    expect(within(dialog).getByText('Northstar Labs')).toBeInTheDocument();

    fireEvent.click(within(dialog).getByRole('button', { name: /Edit Project/i }));

    fireEvent.change(within(dialog).getByLabelText(/Title \*/i), {
      target: { value: 'SaaS Analytics Portal v2' },
    });
    fireEvent.change(within(dialog).getByLabelText(/Budget/i), {
      target: { value: '3200' },
    });
    fireEvent.change(within(dialog).getByLabelText(/Required Technologies/i), {
      target: { value: 'React, FastAPI, PostgreSQL' },
    });

    fireEvent.click(within(dialog).getByRole('button', { name: /Save Changes/i }));

    await waitFor(() => {
      expect(patchPayloads).toHaveLength(1);
    });

    expect(patchPayloads[0]).toMatchObject({
      title: 'SaaS Analytics Portal v2',
      budget: '3200',
      required_technologies: ['React', 'FastAPI', 'PostgreSQL'],
    });
    expect(patchPayloads[0]).not.toHaveProperty('id');
    expect(patchPayloads[0]).not.toHaveProperty('is_duplicate');
    expect(patchPayloads[0]).not.toHaveProperty('created_at');

    expect(await screen.findAllByText('SaaS Analytics Portal v2')).not.toHaveLength(0);
    fireEvent.keyDown(document, { key: 'Escape' });
    await waitFor(() => expect(screen.queryByRole('dialog')).not.toBeInTheDocument());
    expect(detailsButtons[0]).toHaveFocus();
    await settleAsyncUpdates();
  });
});

describe('Notifications Center & Admin Broadcast', () => {
  test('uses the scoped local-demo recipient and broadcast routes', async () => {
    const notices = [];
    const recipients = [
      { id: 'demo-admin', full_name: 'Demo Admin', email: 'admin@demo.invalid' },
      { id: 'demo-employee', full_name: 'Demo Employee', email: 'employee@demo.invalid' },
    ];
    const api = {
      get: jest.fn(async (path) => {
        if (path === '/demo/users') return recipients;
        if (path.startsWith('/demo/notifications?')) {
          return { notifications: notices, unread_count: notices.length, total: notices.length };
        }
        throw new Error(`Unexpected demo notification path: ${path}`);
      }),
      post: jest.fn(async (path, payload) => {
        if (path !== '/demo/notifications') throw new Error(`Unexpected demo write path: ${path}`);
        notices.push({ id: 'demo-notice-1', ...payload, is_read: false, created_at: '2026-12-10T00:00:00Z' });
        return { created: 1, recipient_count: 1 };
      }),
      patch: jest.fn(),
    };

    render(<NotificationsPage api={api} isAdmin demoMode formatTimestamp={() => 'Dec 10'} />);
    fireEvent.change(await screen.findByLabelText('Title *'), { target: { value: 'Local notice' } });
    fireEvent.change(screen.getByLabelText('Message *'), { target: { value: 'Synthetic only.' } });
    fireEvent.change(screen.getByLabelText('Recipient'), { target: { value: 'demo-employee' } });
    fireEvent.click(screen.getByRole('button', { name: 'Publish Notification' }));

    expect(await screen.findByText('Targeted notification sent.')).toBeInTheDocument();
    expect(api.post).toHaveBeenCalledWith('/demo/notifications', expect.objectContaining({
      title: 'Local notice', message: 'Synthetic only.', user_id: 'demo-employee',
    }));
    expect(await screen.findByText('Local notice')).toBeInTheDocument();
  });

  test('rejects malformed notification responses and preserves notifications on a failed refresh', async () => {
    localStorage.setItem('scrapescout_token', 'admin-token');
    localStorage.setItem('scrapescout_user', JSON.stringify(adminUser));
    let pageCalls = 0;
    const existingNotification = {
      id: 'existing-notification',
      title: 'Retained notification',
      message: 'This item should remain visible after a malformed refresh.',
      type: 'info',
      is_read: false,
      user_id: null,
      link: null,
      created_at: '2026-12-01T08:00:00Z',
    };
    jest.spyOn(global, 'fetch').mockImplementation((url) => {
      const path = String(url);
      if (path.includes('/auth/me')) return Promise.resolve({ ok: true, json: () => Promise.resolve(adminUser) });
      if (path.endsWith('/users')) return Promise.resolve({ ok: true, json: () => Promise.resolve([adminUser]) });
      if (path.includes('/notifications?')) {
        pageCalls += 1;
        return Promise.resolve({ ok: true, json: () => Promise.resolve(
          pageCalls === 1
            ? { notifications: [existingNotification], unread_count: 1, total: 1 }
            : { notifications: { item: existingNotification }, unread_count: 1, total: 1 }
        ) });
      }
      if (path.endsWith('/notifications')) {
        return Promise.resolve({ ok: true, json: () => Promise.resolve({ notifications: [], unread_count: 0, total: 0 }) });
      }
      return Promise.resolve({ ok: true, json: () => Promise.resolve([]) });
    });

    render(<App />);
    fireEvent.click(await screen.findByRole('button', { name: /^Notifications$/i }));
    expect(await screen.findByText('Retained notification')).toBeInTheDocument();
    fireEvent.click(screen.getByRole('button', { name: /^Refresh$/i }));

    expect(await screen.findByText(/Unexpected response from \/notifications: expected notifications, unread_count, and total\./)).toBeInTheDocument();
    expect(screen.getByText('Retained notification')).toBeInTheDocument();
    expect(screen.queryByText('No notifications available yet.')).not.toBeInTheDocument();
    expect(screen.queryByRole('button', { name: /Load More Notifications/i })).not.toBeInTheDocument();
  });

  test('supports recipient read receipts without exposing manual broadcast in production', async () => {
    localStorage.setItem('scrapescout_token', 'admin-token');
    localStorage.setItem('scrapescout_user', JSON.stringify(adminUser));

    let notifStore = [
      {
        id: 'n-1',
        title: 'System Maintenance',
        message: 'Nightly sync at 02:00 IST.',
        type: 'info',
        is_read: false,
        user_id: null,
        link: null,
        created_at: '2026-12-01T08:00:00Z',
      },
      {
        id: 'n-2',
        title: 'Direct Lead Alert',
        message: 'Assigned follow-up alert.',
        type: 'high_priority',
        is_read: true,
        user_id: adminUser.id,
        link: 'https://example.com/projects/p-101',
        created_at: '2026-12-01T09:00:00Z',
      },
    ];

    jest.spyOn(global, 'fetch').mockImplementation((url, opts = {}) => {
      const urlStr = String(url);
      const method = (opts.method || 'GET').toUpperCase();

      if (urlStr.includes('/auth/me')) {
        return Promise.resolve({ ok: true, json: () => Promise.resolve(adminUser) });
      }
      if (urlStr.endsWith('/users')) {
        return Promise.resolve({ ok: true, json: () => Promise.resolve([adminUser, viewerUser]) });
      }
      if (urlStr.includes('/notifications/read-all') && method === 'POST') {
        let marked = 0;
        notifStore = notifStore.map((n) => {
          if (!n.is_read) marked += 1;
          return { ...n, is_read: true };
        });
        return Promise.resolve({ ok: true, json: () => Promise.resolve({ status: 'success', marked_read: marked }) });
      }
      if (urlStr.includes('/notifications/') && urlStr.endsWith('/read') && method === 'PATCH') {
        const id = urlStr.split('/notifications/')[1].split('/read')[0];
        notifStore = notifStore.map((n) => (n.id === id ? { ...n, is_read: true } : n));
        return Promise.resolve({ ok: true, json: () => Promise.resolve({ status: 'success', id }) });
      }
      if (urlStr.includes('/notifications') && method === 'GET') {
        const unreadOnly = urlStr.includes('unread_only=true');
        const unreadCount = notifStore.filter((n) => !n.is_read).length;
        const visible = unreadOnly ? notifStore.filter((n) => !n.is_read) : notifStore;
        return Promise.resolve({
          ok: true,
          json: () =>
            Promise.resolve({
              notifications: visible,
              unread_count: unreadCount,
              total: notifStore.length,
            }),
        });
      }
      return Promise.resolve({ ok: true, json: () => Promise.resolve([]) });
    });

    render(<App />);

    const navBtn = await screen.findByRole('button', { name: /^Notifications$/i });
    fireEvent.click(navBtn);

    expect(await screen.findByText('System Maintenance')).toBeInTheDocument();
    expect(screen.getByText('System Broadcast')).toBeInTheDocument();
    expect(screen.getByText('Direct Lead Alert')).toBeInTheDocument();
    expect(screen.getByText('Personal')).toBeInTheDocument();
    expect(screen.getByRole('button', { name: /^All \(/i })).toHaveAttribute('aria-pressed', 'true');
    expect(screen.getByLabelText(/Search notifications/i)).toBeInTheDocument();

    const systemCard = screen.getByText('System Maintenance').closest('article');
    expect(systemCard.querySelector('time')).toHaveAttribute('dateTime', '2026-12-01T08:00:00Z');
    fireEvent.change(screen.getByLabelText(/Search notifications/i), {
      target: { value: 'Nightly sync' },
    });
    expect(screen.getByText('System Maintenance')).toBeInTheDocument();
    expect(screen.queryByText('Direct Lead Alert')).not.toBeInTheDocument();
    fireEvent.change(screen.getByLabelText(/Search notifications/i), {
      target: { value: '' },
    });

    // Switch to Unread Only
    fireEvent.click(screen.getByRole('button', { name: /Unread Only/i }));
    expect(screen.getByRole('button', { name: /Unread Only/i })).toHaveAttribute('aria-pressed', 'true');
    await waitFor(() => {
      expect(screen.queryByText('Direct Lead Alert')).not.toBeInTheDocument();
    });
    expect(screen.getByText('System Maintenance')).toBeInTheDocument();

    // Mark single item as read
    fireEvent.click(screen.getByRole('button', { name: /^Mark as read$/i }));
    await waitFor(() => {
      expect(screen.getByText(/You have no unread notifications/i)).toBeInTheDocument();
    });

    // Switch back to All. Production notifications are generated by audited events.
    fireEvent.click(screen.getByRole('button', { name: /^All \(/i }));
    await screen.findByText('Direct Lead Alert');
    expect(screen.queryByLabelText(/Title \*/i)).not.toBeInTheDocument();
    expect(screen.queryByRole('button', { name: /Publish Notification/i })).not.toBeInTheDocument();

    await settleAsyncUpdates();
  });

  test('marks all persistent recipient notifications read', async () => {
    const api = {
      get: jest.fn().mockResolvedValue({ notifications: [{ id: 'n-1', title: 'Assignment update', message: 'Assigned to you.', type: 'info', is_read: false, created_at: '2026-12-01T08:00:00Z' }], unread_count: 1, total: 1 }),
      post: jest.fn().mockResolvedValue({ marked_read: 1 }),
      patch: jest.fn(),
    };
    render(<NotificationsPage api={api} isAdmin={true} formatTimestamp={() => 'Dec 1'} />);
    fireEvent.click(await screen.findByRole('button', { name: /^Mark All Read$/i }));
    await waitFor(() => expect(api.post).toHaveBeenCalledWith('/notifications/read-all'));
    expect(await screen.findByText(/Marked 1 notification\(s\) as read/i)).toBeInTheDocument();
  });

  test('keeps the event-driven production notification view read-only for viewers', async () => {
    localStorage.setItem('scrapescout_token', 'viewer-token');
    localStorage.setItem('scrapescout_user', JSON.stringify(viewerUser));

    const fetchSpy = jest.spyOn(global, 'fetch').mockImplementation((url) => {
      const urlStr = String(url);
      if (urlStr.includes('/auth/me')) {
        return Promise.resolve({ ok: true, json: () => Promise.resolve(viewerUser) });
      }
      if (urlStr.includes('/notifications')) {
        return Promise.resolve({
          ok: true,
          json: () =>
            Promise.resolve({
              notifications: [
                {
                  id: 'n-10',
                  title: 'Welcome Broadcast',
                  message: 'Shared broadcast for all users.',
                  type: 'info',
                  is_read: false,
                  user_id: null,
                  link: null,
                  created_at: '2026-12-01T08:00:00Z',
                },
              ],
              unread_count: 1,
              total: 1,
            }),
        });
      }
      return Promise.resolve({ ok: true, json: () => Promise.resolve([]) });
    });

    render(<App />);

    const navBtn = await screen.findByRole('button', { name: /^Notifications$/i });
    fireEvent.click(navBtn);

    expect(await screen.findByText('Welcome Broadcast')).toBeInTheDocument();
    expect(screen.queryByLabelText(/Title \*/i)).not.toBeInTheDocument();
    expect(screen.queryByRole('button', { name: /Publish Notification/i })).not.toBeInTheDocument();

    const adminCalls = fetchSpy.mock.calls.filter(([url]) => String(url).endsWith('/users'));
    expect(adminCalls).toHaveLength(0);
    await settleAsyncUpdates();
  });
});
