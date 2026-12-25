import React from 'react';
import { fireEvent, render, screen, waitFor } from '@testing-library/react';
import NotificationsPage from './NotificationsPage';

test('authenticated user can change their own persisted internal email preference', async () => {
  const api = {
    get: jest.fn(async (path) => {
      if (path.startsWith('/notifications?')) return { notifications: [], unread_count: 0, total: 0 };
      if (path === '/notifications/email-preference') return { enabled: false };
      throw new Error(`Unexpected GET ${path}`);
    }),
    put: jest.fn(async (_path, body) => ({ enabled: body.enabled })),
  };
  render(<NotificationsPage api={api} isAdmin={false} />);
  const preference = await screen.findByRole('checkbox', { name: /email notifications/i });
  await waitFor(() => expect(preference).toBeEnabled());
  expect(preference).not.toBeChecked();
  fireEvent.click(preference);
  await waitFor(() => expect(api.put).toHaveBeenCalledWith('/notifications/email-preference', { enabled: true }));
  await waitFor(() => expect(preference).toBeChecked());
});

test('email preference errors give actionable guidance instead of claiming a missing migration', async () => {
  const api = {
    get: jest.fn(async (path) => {
      if (path.startsWith('/notifications?')) return { notifications: [], unread_count: 0, total: 0 };
      if (path === '/notifications/email-preference') throw new Error('Service unavailable.');
      throw new Error(`Unexpected GET ${path}`);
    }),
  };
  render(<NotificationsPage api={api} isAdmin={false} />);
  expect(await screen.findByText(/preference could not be loaded/i)).toBeInTheDocument();
  expect(screen.queryByText(/migration is activated/i)).not.toBeInTheDocument();
});

test('email provider acceptance is presented separately from read state', async () => {
  const api = {
    get: jest.fn(async (path) => {
      if (path.startsWith('/notifications?')) return {
        notifications: [{ id: 'event-1', title: 'Assignment', message: 'Assigned', type: 'info', is_read: false,
          email_delivery_status: 'accepted', email_delivery_attempts: 1 }], unread_count: 1, total: 1,
      };
      if (path === '/notifications/email-preference') return { enabled: true };
      throw new Error(`Unexpected GET ${path}`);
    }),
  };
  render(<NotificationsPage api={api} isAdmin={false} formatTimestamp={() => 'Today'} />);
  expect(await screen.findByText('Email: accepted')).toBeInTheDocument();
  expect(screen.getByText('Unread')).toBeInTheDocument();
});
