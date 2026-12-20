import React from 'react';
import { cleanup, fireEvent, render, screen, waitFor } from '@testing-library/react';
import AgentAutomationPanel from './AgentAutomationPanel';

const job = { id: 'job-private-id', name: 'Daily report', trigger_type: 'schedule', state: 'enabled', enabled: true, version: 1 };

function apiFor(statusOverrides = {}, history = { runs: [], history: [] }) {
  return {
    get: jest.fn(async (path) => {
      if (path.endsWith('/status')) return {
        global_state: { engine_enabled: false, emergency_stopped: false },
        settings: { enabled: false, paused: false, version: 0, daily_execution_budget: 0 },
        jobs: [job], worker_enabled: false,
        action_persistence_enabled: true, workflow_persistence_enabled: true,
        can_manage: true, ...statusOverrides,
      };
      if (path === '/agent/catalog') return { actions: [{ action_id: 'opportunities.search', name: 'Search opportunities',
        description: 'Read authorized opportunities.', available: true, category: 'read_only_retrieval',
        external_side_effect: false, allowed_roles: ['admin', 'team_manager'] }] };
      if (path === '/agent/policies/actions') return { policies: [] };
      return history;
    }),
    post: jest.fn().mockResolvedValue({ run: { id: 'run-1' }, worker_enabled: false }),
    put: jest.fn(async (path) => path === '/agent/policies/actions'
      ? { policy: { action_id: 'opportunities.search', version: 1 } }
      : { global_state: { engine_enabled: false, emergency_stopped: true } }),
  };
}

async function openConfiguration() {
  fireEvent.click(await screen.findByText('Configuration and permissions'));
}

test('shows the actual disabled gates and does not permit a manual run through them', async () => {
  const api = apiFor();
  render(<AgentAutomationPanel api={api} role="admin" />);
  expect(await screen.findByText('Configured · server worker off')).toBeInTheDocument();
  expect(screen.getByRole('button', { name: 'Run now' })).toBeDisabled();
  expect(screen.getByText('Background execution is turned off for this server.')).toBeInTheDocument();
});

test('does not resume a saved job while the server worker or organization execution gates are off', async () => {
  const api = apiFor({ jobs: [{ ...job, enabled: false, state: 'paused' }] });
  render(<AgentAutomationPanel api={api} role="admin" />);
  expect(await screen.findByRole('button', { name: 'Resume' })).toBeDisabled();
  expect(api.put).not.toHaveBeenCalled();
});

test('allows resume only when worker, persistence, global and organization execution gates are open', async () => {
  const api = apiFor({
    jobs: [{ ...job, enabled: false, state: 'paused' }],
    worker_enabled: true,
    action_persistence_enabled: true,
    workflow_persistence_enabled: true,
    global_state: { engine_enabled: true, emergency_stopped: false },
    settings: { enabled: true, paused: false, emergency_stopped: false, version: 1, daily_execution_budget: 5 },
  });
  render(<AgentAutomationPanel api={api} role="admin" />);
  expect(await screen.findByRole('button', { name: 'Resume' })).toBeEnabled();
});

test('saves org scoped preferences and creates a disabled scheduled workflow', async () => {
  const api = apiFor({ settings: { enabled: false, paused: false, version: 0, daily_execution_budget: 0 } });
  render(<AgentAutomationPanel api={api} role="admin" showConfiguration currentUser={{ id: 'verified-user' }} />);
  await openConfiguration();
  fireEvent.click(await screen.findByRole('button', { name: 'Save organization policy' }));
  await waitFor(() => expect(api.put).toHaveBeenCalledWith('/agent/automation/settings', expect.objectContaining({
    expected_version: 0, enabled: false, provider_request_budget: 0,
  })));
  expect(await screen.findByText(/preferences were saved/i)).toBeInTheDocument();
  fireEvent.change(screen.getByLabelText('Workflow type'), { target: { value: 'deal-review' } });
  fireEvent.click(screen.getByRole('button', { name: 'Save disabled workflow' }));
  await waitFor(() => expect(api.post).toHaveBeenCalledWith('/agent/automation/jobs', expect.objectContaining({
    delegated_user_id: 'verified-user', enabled: false, trigger_type: 'schedule', retry_limit: 0,
    workflow_template: 'deal-review',
  })));
  expect(await screen.findByText('The workflow was saved disabled. Enable it only after reviewing its scope and the execution gates.')).toBeInTheDocument();
});

test('global controls render only for explicitly configured platform admins', async () => {
  const api = apiFor({ can_manage_global: true, global_state: { engine_enabled: true, emergency_stopped: false } });
  render(<AgentAutomationPanel api={api} role="admin" />);
  fireEvent.click(await screen.findByRole('button', { name: 'Emergency stop' }));
  await waitFor(() => expect(api.put).toHaveBeenCalledWith('/agent/automation/global-state', expect.objectContaining({
    engine_enabled: false, emergency_stopped: true,
  })));

  cleanup();
  render(<AgentAutomationPanel api={apiFor()} role="admin" />);
  await waitFor(() => expect(screen.getAllByRole('button', { name: 'Refresh status' }).length).toBeGreaterThan(0));
  expect(screen.queryByRole('button', { name: 'Emergency stop' })).not.toBeInTheDocument();
});

test('viewer cannot configure or run automation', async () => {
  render(<AgentAutomationPanel api={apiFor()} role="viewer" showConfiguration />);
  expect(await screen.findByText('Daily report')).toBeInTheDocument();
  expect(screen.queryByRole('button', { name: 'Save organization policy' })).not.toBeInTheDocument();
  expect(screen.queryByRole('button', { name: 'Run now' })).not.toBeInTheDocument();
});

test('action policies use the registered catalog and persist Admin-selected read-only access', async () => {
  const api = apiFor();
  render(<AgentAutomationPanel api={api} role="admin" showConfiguration />);
  await openConfiguration();
  fireEvent.click(await screen.findByRole('checkbox', { name: /Enable this action under organization policy/i }));
  fireEvent.change(screen.getByLabelText('Execution approval'), { target: { value: 'automatic' } });
  fireEvent.click(screen.getByRole('button', { name: 'Save action policy' }));
  await waitFor(() => expect(api.put).toHaveBeenCalledWith('/agent/policies/actions', expect.objectContaining({
    action_id: 'opportunities.search', enabled: true, execution_mode: 'automatic',
    allowed_roles: ['admin'], expected_version: 0,
  })));
  expect(await screen.findByText(/Access settings for Search opportunities were saved/i)).toBeInTheDocument();
});

test('loads business settings from existing services and exposes their actual scope', async () => {
  const api = apiFor();
  api.get.mockImplementation(async (path) => {
    if (path.endsWith('/status')) return {
      global_state: { engine_enabled: false, emergency_stopped: false },
      settings: { enabled: false, paused: false, version: 1, daily_execution_budget: 0 },
      jobs: [], worker_enabled: false, action_persistence_enabled: true,
      workflow_persistence_enabled: true,
    };
    if (path === '/agent/automation/history?limit=100') return { runs: [], history: [] };
    if (path === '/agent/catalog') return { actions: [] };
    if (path === '/agent/policies/actions') return { policies: [] };
    if (path === '/platforms/capabilities') return { platforms: [{
      platform_key: 'truelancer', compliance: { allows_automated_discovery: false },
    }] };
    if (path === '/platforms/qualification/config') return { configuration: { version: 3, enabled: false } };
    if (path === '/teams/workforce') return [{ availability: 'available', capacity: 5, current_workload: 2 }];
    if (path === '/templates?active_only=true') return { templates: [{ channel: 'email' }, { channel: 'manual' }] };
    return {};
  });
  render(<AgentAutomationPanel api={api} role="admin" showConfiguration />);
  await openConfiguration();
  expect(await screen.findByText(/Truelancer automated discovery is disabled/i)).toBeInTheDocument();
  expect(screen.getByText(/configuration v3.*disabled/i)).toBeInTheDocument();
  expect(screen.getByText(/1 active employee.*1 available.*2 assigned against capacity 5/i)).toBeInTheDocument();
  expect(screen.getByText(/2 active template.*channels: email, manual/i)).toBeInTheDocument();
});

test('saves real quiet-hours and concurrency settings through the organization API', async () => {
  const api = apiFor({ settings: {
    enabled: false, paused: false, version: 4, daily_execution_budget: 7,
    max_concurrent_runs: 1, timezone_name: 'Asia/Kolkata', quiet_hours: { enabled: false },
  } });
  render(<AgentAutomationPanel api={api} role="admin" showConfiguration />);
  await openConfiguration();
  fireEvent.change(await screen.findByLabelText('Maximum concurrent internal runs'), { target: { value: '3' } });
  fireEvent.click(screen.getByRole('checkbox', { name: /Hold automation during quiet hours/i }));
  fireEvent.change(screen.getByLabelText('Quiet hours start'), { target: { value: '21:30' } });
  fireEvent.change(screen.getByLabelText('Quiet hours end'), { target: { value: '06:30' } });
  fireEvent.click(screen.getByRole('button', { name: 'Save organization policy' }));
  await waitFor(() => expect(api.put).toHaveBeenCalledWith('/agent/automation/settings', expect.objectContaining({
    expected_version: 4, max_concurrent_runs: 3,
    quiet_hours: { enabled: true, start: '21:30', end: '06:30' },
  })));
});

test('saves a weekly report schedule disabled and never implies worker activation', async () => {
  const api = apiFor();
  render(<AgentAutomationPanel api={api} role="admin" showConfiguration currentUser={{ id: 'verified-user' }} />);
  await openConfiguration();
  fireEvent.change(await screen.findByLabelText('Schedule frequency'), { target: { value: 'weekly' } });
  fireEvent.change(screen.getByLabelText('Weekday'), { target: { value: '2' } });
  fireEvent.click(screen.getByRole('button', { name: 'Save disabled workflow' }));
  await waitFor(() => expect(api.post).toHaveBeenCalledWith('/agent/automation/jobs', expect.objectContaining({
    enabled: false, next_run_at: null,
    schedule_config: { frequency: 'weekly', time_of_day: '09:00', timezone: 'Asia/Kolkata', weekdays: [2] },
  })));
});

test('per-opportunity follow-up controls load and save existing Admin configuration', async () => {
  const api = apiFor();
  api.get.mockImplementation(async (path) => {
    if (path.endsWith('/status')) return { global_state: {}, settings: {}, jobs: [], worker_enabled: false };
    if (path === '/agent/automation/history?limit=100') return { runs: [], history: [] };
    if (path.startsWith('/follow-ups/config/')) return { configuration: {
      enabled: true, interval_hours: [72, 120], max_retries: 2,
    } };
    return {};
  });
  api.put.mockImplementation(async (path) => path === '/follow-ups/config/project-1'
    ? { configuration: { enabled: false, interval_hours: [48], max_retries: 1 } }
    : { global_state: {} });
  render(<AgentAutomationPanel api={api} role="admin" showConfiguration />);
  await openConfiguration();
  fireEvent.change(await screen.findByLabelText('Opportunity ID'), { target: { value: 'project-1' } });
  fireEvent.click(screen.getByRole('button', { name: 'Load saved settings' }));
  expect(await screen.findByLabelText('Intervals (hours, comma separated)')).toHaveValue('72, 120');
  fireEvent.change(screen.getByLabelText('Intervals (hours, comma separated)'), { target: { value: '48' } });
  fireEvent.click(screen.getByRole('checkbox', { name: 'Follow-up policy enabled for this opportunity' }));
  fireEvent.change(screen.getByLabelText('Maximum retries'), { target: { value: '1' } });
  fireEvent.click(screen.getByRole('button', { name: 'Save follow-up settings' }));
  await waitFor(() => expect(api.put).toHaveBeenCalledWith('/follow-ups/config/project-1', {
    enabled: false, mode: 'manual', interval_hours: [48], max_retries: 1,
  }));
  expect(await screen.findByText(/Follow-up settings were saved/i)).toBeInTheDocument();
});

test('saves one-time schedules as future, timezone-aware disabled workflows', async () => {
  const api = apiFor();
  render(<AgentAutomationPanel api={api} role="admin" showConfiguration currentUser={{ id: 'verified-user' }} />);
  await openConfiguration();
  fireEvent.change(await screen.findByLabelText('Schedule frequency'), { target: { value: 'once' } });
  fireEvent.change(screen.getByLabelText('Run once at'), { target: { value: '2099-04-05T09:30' } });
  fireEvent.click(screen.getByRole('button', { name: 'Save disabled workflow' }));
  await waitFor(() => expect(api.post).toHaveBeenCalledWith('/agent/automation/jobs', expect.objectContaining({
    enabled: false,
    schedule_config: expect.objectContaining({ frequency: 'once', timezone: 'Asia/Kolkata', run_at: expect.stringMatching(/^2099-04-05T04:00:00\.000Z$/) }),
  })));
});

test('edits an owned schedule through the persistent API and retains its enabled state', async () => {
  const ownedJob = { ...job, created_by: 'verified-user', job_key: 'daily-report', workflow_template: 'business-report', workflow_instruction: 'Old instruction', schedule_config: { frequency: 'daily', time_of_day: '09:00', timezone: 'Asia/Kolkata' }, max_runs_per_day: 2 };
  const api = apiFor({ jobs: [ownedJob] });
  api.put.mockImplementation(async (path, payload) => path.includes('/automation/jobs/') ? { job: payload } : { global_state: {} });
  render(<AgentAutomationPanel api={api} role="admin" showConfiguration currentUser={{ id: 'verified-user' }} />);
  await openConfiguration();
  fireEvent.click(await screen.findByRole('button', { name: 'Edit' }));
  fireEvent.change(screen.getByLabelText('Workflow name'), { target: { value: 'Updated daily report' } });
  fireEvent.click(screen.getByRole('button', { name: 'Save workflow changes' }));
  await waitFor(() => expect(api.put).toHaveBeenCalledWith('/agent/automation/jobs/job-private-id', expect.objectContaining({
    expected_version: 1, job_key: 'daily-report', name: 'Updated daily report', enabled: true,
    delegated_user_id: 'verified-user', workflow_instruction: 'Old instruction',
  })));
});

test('disables an owned workflow through the existing endpoint and retains audit history', async () => {
  const ownedJob = { ...job, created_by: 'verified-user' };
  const api = apiFor({ jobs: [ownedJob] });
  render(<AgentAutomationPanel api={api} role="admin" showConfiguration currentUser={{ id: 'verified-user' }} />);
  await openConfiguration();
  fireEvent.click(await screen.findByRole('button', { name: 'Disable' }));
  await waitFor(() => expect(api.post).toHaveBeenCalledWith('/agent/automation/jobs/job-private-id/disable', expect.objectContaining({ expected_version: 1 })));
  expect(await screen.findByText(/was disabled in the saved configuration\. History is retained/i)).toBeInTheDocument();
});

test('filters, sorts and expands actual execution history without exposing raw run identifiers', async () => {
  const api = apiFor({}, { runs: [
    { id: 'private-run-1', job_id: job.id, status: 'completed', created_at: '2026-12-20T04:00:00Z', started_at: '2026-12-20T04:00:02Z', completed_at: '2026-12-20T04:00:05Z', scheduled_for: '2026-12-20T04:00:00Z', attempt_count: 1, result_summary: { completed_steps: 2, failed_steps: 0, workflow_status: 'completed' } },
    { id: 'private-run-2', job_id: job.id, status: 'failed', created_at: '2026-12-19T04:00:00Z', error_code: 'provider_unavailable', attempt_count: 2 },
  ], history: [] });
  render(<AgentAutomationPanel api={api} role="admin" />);
  expect(await screen.findAllByText('Daily report')).toHaveLength(3);
  fireEvent.change(screen.getByLabelText('Status'), { target: { value: 'completed' } });
  expect(screen.getByText('2 steps completed · 0 failed')).toBeInTheDocument();
  fireEvent.click(screen.getByRole('button', { name: 'View details' }));
  expect(screen.getByText('Workflow result: completed')).toBeInTheDocument();
  expect(screen.queryByText('private-run-1')).not.toBeInTheDocument();
});

test('configures a bounded provider budget and shows reserved usage from the API', async () => {
  const api = apiFor({
    provider_budget_ledger_enabled: true,
    provider_requests_reserved_today: 4,
    settings: { enabled: false, paused: false, version: 2,
      daily_execution_budget: 5, provider_request_budget: 10,
      max_concurrent_runs: 1, timezone_name: 'Asia/Kolkata', quiet_hours: { enabled: false } },
  });
  render(<AgentAutomationPanel api={api} role="admin" showConfiguration />);
  await openConfiguration();
  expect(await screen.findByText(/Requests reserved today: 4 of 10/i)).toBeInTheDocument();
  fireEvent.change(screen.getByLabelText('Daily ScraperAPI request budget'), { target: { value: '24' } });
  fireEvent.click(screen.getByRole('button', { name: 'Save organization policy' }));
  await waitFor(() => expect(api.put).toHaveBeenCalledWith('/agent/automation/settings', expect.objectContaining({
    expected_version: 2, provider_request_budget: 24,
  })));
});
