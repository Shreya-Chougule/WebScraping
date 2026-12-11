import React from 'react';
import { fireEvent, render, screen, waitFor } from '@testing-library/react';
import AutomationSettingsPage from './AutomationSettingsPage';

function makeApi() {
  return {
    get: jest.fn(async (path) => path === '/sources'
      ? [{ id: 'demo-source', name: 'Synthetic source', base_url: 'https://source.invalid', is_active: true }]
      : [{ id: 'demo-keyword', keyword: 'React', is_active: true }]),
    post: jest.fn(),
    patch: jest.fn(),
    del: jest.fn(),
  };
}

test('demo automation offers synthetic discovery and never calls live scraping or configuration writes', async () => {
  const api = makeApi();
  const onManualFetch = jest.fn().mockResolvedValue(undefined);
  render(
    <AutomationSettingsPage
      api={api}
      isAdmin
      demoMode
      fetchingTruelancer={false}
      onManualFetch={onManualFetch}
      onDismissFetchError={() => {}}
      onOpenScheduler={() => {}}
      schedulerStatus={{ scheduler_enabled: false, running: false, default_timezone: 'Asia/Kolkata' }}
      schedulesUnavailable
      formatTimestamp={(value) => value || '—'}
    />,
  );

  expect(await screen.findByText('Synthetic source')).toBeInTheDocument();
  expect(await screen.findByText('React')).toBeInTheDocument();
  expect(screen.getByRole('button', { name: 'Run Synthetic Discovery' })).toBeInTheDocument();
  expect(screen.queryByLabelText('Scraping Provider')).not.toBeInTheDocument();
  expect(screen.queryByRole('button', { name: 'Create Source' })).not.toBeInTheDocument();
  expect(screen.queryByRole('button', { name: 'Add Classification Keyword' })).not.toBeInTheDocument();
  expect(screen.getByRole('button', { name: 'Scheduler unavailable in demo' })).toBeDisabled();

  fireEvent.click(screen.getByRole('button', { name: 'Run Synthetic Discovery' }));
  await waitFor(() => expect(onManualFetch).toHaveBeenCalledWith({}));
  expect(api.post).not.toHaveBeenCalled();
  expect(api.patch).not.toHaveBeenCalled();
  expect(api.del).not.toHaveBeenCalled();
});
