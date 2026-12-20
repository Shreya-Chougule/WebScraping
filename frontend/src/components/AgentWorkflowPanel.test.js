import React from 'react';
import { fireEvent, render, screen, waitFor } from '@testing-library/react';
import AgentWorkflowPanel from './AgentWorkflowPanel';

function workflowApi() {
  const api = {
    get: jest.fn(async (path) => {
      if (path === '/agent/catalog') return { persistent_execution_enabled: true };
      if (path.startsWith('/agent/approvals')) return { approvals: [{
        id: 'approval-private-id', status: 'pending', requester_user_id: 'requester-id',
        proposed_action: { action_id: 'opportunities.search', arguments: { query: 'pending projects' } },
        expected_consequences: 'Read the opportunities visible to your role.',
        required_approver_roles: ['admin'], expires_at: '2026-12-18T12:00:00Z',
      }] };
      return { executions: [{ id: 'execution-private-id', action_id: 'opportunities.search', status: 'queued', can_resume: true }] };
    }),
    post: jest.fn().mockResolvedValue({}),
  };
  return api;
}

test('assistant action review calls the backend to approve and refreshes persisted state', async () => {
  const api = workflowApi();
  render(<AgentWorkflowPanel api={api} role="admin" />);
  expect(await screen.findByText(/Opportunities Search ·/)).toBeInTheDocument();
  expect(screen.getByText('Read the opportunities visible to your role.')).toBeInTheDocument();
  fireEvent.click(screen.getByRole('button', { name: 'Approve' }));
  await waitFor(() => expect(api.post).toHaveBeenCalledWith(
    '/agent/approvals/approval-private-id/decision', { decision: 'approved' }
  ));
  expect(await screen.findByText('Approved. ScrapeScout rechecked access before continuing.')).toBeInTheDocument();
  expect(api.get).toHaveBeenCalledWith('/agent/executions?limit=10');
  expect(screen.queryByText(/approval-private-id|requester-id|execution-private-id/)).not.toBeInTheDocument();
});

test('viewer sees no approval controls and action status remains readable', async () => {
  const api = workflowApi();
  render(<AgentWorkflowPanel api={api} role="viewer" />);
  expect(await screen.findByText('Waiting for review')).toBeInTheDocument();
  expect(screen.queryByRole('button', { name: 'Approve' })).not.toBeInTheDocument();
  expect(screen.queryByRole('button', { name: 'Decline' })).not.toBeInTheDocument();
});

test('persistent tracking disabled is described without implying execution', async () => {
  const api = { get: jest.fn().mockResolvedValue({ persistent_execution_enabled: false }) };
  render(<AgentWorkflowPanel api={api} role="admin" />);
  expect(await screen.findByText(/Action review and saved execution history are unavailable/)).toBeInTheDocument();
});

test('requester can continue a queued action through the backend and see a truthful result', async () => {
  const api = workflowApi();
  api.post.mockResolvedValueOnce({ execution: { status: 'completed' } });
  render(<AgentWorkflowPanel api={api} role="employee" />);
  fireEvent.click(await screen.findByRole('button', { name: 'Continue' }));
  await waitFor(() => expect(api.post).toHaveBeenCalledWith('/agent/executions/execution-private-id/resume', {}));
  expect(await screen.findByText('The request is complete.')).toBeInTheDocument();
});

test('failed read-only execution exposes an authorized retry control', async () => {
  const api = workflowApi();
  api.get.mockImplementation(async (path) => {
    if (path === '/agent/catalog') return { persistent_execution_enabled: true };
    if (path.startsWith('/agent/approvals')) return { approvals: [] };
    return { executions: [{ id: 'execution-private-id', action_id: 'opportunities.search', status: 'failed', can_retry: true }] };
  });
  api.post.mockResolvedValueOnce({ execution: { status: 'completed' } });
  render(<AgentWorkflowPanel api={api} role="employee" />);
  fireEvent.click(await screen.findByRole('button', { name: 'Retry' }));
  await waitFor(() => expect(api.post).toHaveBeenCalledWith('/agent/executions/execution-private-id/retry', {}));
});

test('approval panel renders persisted action items and qualification results', async () => {
  const api = workflowApi();
  api.get.mockImplementation(async (path) => {
    if (path === '/agent/catalog') return { persistent_execution_enabled: true };
    if (path.startsWith('/agent/approvals')) return { approvals: [] };
    return { executions: [{
      id: 'execution-private-id', action_id: 'qualification.evaluate', status: 'completed',
      result: { message: 'Evaluation saved.', items: [{
        title: 'Synthetic web application', qualification_score: 86, priority: 'high',
      }] },
    }] };
  });
  render(<AgentWorkflowPanel api={api} role="admin" />);
  expect(await screen.findByText(/Evaluation saved\. Synthetic web application \(86\/100\) · high priority/)).toBeInTheDocument();
});

test('action history summarizes safe assignment and draft details without exposing record identifiers', async () => {
  const api = workflowApi();
  api.get.mockImplementation(async (path) => {
    if (path === '/agent/catalog') return { persistent_execution_enabled: true };
    if (path.startsWith('/agent/approvals')) return { approvals: [] };
    return { executions: [{ id: 'execution-private-id', action_id: 'assignments.create', status: 'completed',
      result: { message: 'Assignment saved.', items: [{ title: 'Synthetic opportunity', status: 'active', details: {
        assigned_to_name: 'Synthetic Employee', sent: false, opportunity_reference: 'private-record-id',
      } }] } }] };
  });
  render(<AgentWorkflowPanel api={api} role="admin" />);
  expect(await screen.findByText(/Assignment saved\. Synthetic opportunity · active — Assigned to Synthetic Employee · Not sent/)).toBeInTheDocument();
  expect(screen.queryByText('private-record-id')).not.toBeInTheDocument();
});

test('business summary renders readable values, denominators and explanations', async () => {
  const api = workflowApi();
  api.get.mockImplementation(async (path) => {
    if (path === '/agent/catalog') return { persistent_execution_enabled: true };
    if (path.startsWith('/agent/approvals')) return { approvals: [] };
    return { executions: [{ id: 'execution-private-id', action_id: 'analytics.business_summary', status: 'completed',
      result: { message: 'Business summary is ready.', items: [{ title: 'Opportunity qualification rate', status: 'available', details: {
        value: 75, unit: 'percent', denominator: 4, explanation: 'Three of four evaluated opportunities were qualified.',
      } }] } }] };
  });
  render(<AgentWorkflowPanel api={api} role="admin" />);
  expect(await screen.findByText(/Opportunity qualification rate · Available — 75 percent · of 4 evaluated/)).toBeInTheDocument();
  expect(screen.getByText(/Three of four evaluated opportunities were qualified\./)).toBeInTheDocument();
});

test('workflow preview is server generated and explicit start persists backend progress', async () => {
  const api = workflowApi();
  api.get.mockImplementation(async (path) => {
    if (path === '/agent/catalog') return { persistent_execution_enabled: true, workflow_persistence_enabled: true };
    if (path.startsWith('/agent/approvals')) return { approvals: [] };
    if (path.startsWith('/agent/executions')) return { executions: [] };
    return { workflows: [] };
  });
  api.post.mockImplementation(async (path) => {
    if (path === '/agent/workflows/preview') return { executed: false, plan: {
      title: 'Business activity report', can_start: true, steps: [{ step_key: 'report', action_id: 'analytics.activity_summary', depends_on: [],
        affected_records: 'Organization-scoped activity available to your role.',
        expected_consequences: 'Reads authorized information only; it does not change records.' }],
    } };
    if (path === '/agent/workflows') return { executed: true, workflow: { id: 'wf-id', title: 'Business activity report', status: 'completed' }, steps: [] };
    return {};
  });
  render(<AgentWorkflowPanel api={api} role="admin" />);
  fireEvent.change(await screen.findByLabelText('What would you like ScrapeScout to do?'), { target: { value: 'Prepare a weekly business activity report' } });
  fireEvent.click(screen.getByRole('button', { name: 'Review plan' }));
  expect(await screen.findByText('Business activity report')).toBeInTheDocument();
  expect(screen.getByText(/May affect: Organization-scoped activity available to your role\./)).toBeInTheDocument();
  expect(screen.getByText(/Expected effect: Reads authorized information only/)).toBeInTheDocument();
  fireEvent.click(screen.getByRole('button', { name: 'Start workflow' }));
  await waitFor(() => expect(api.post).toHaveBeenCalledWith('/agent/workflows', expect.objectContaining({
    instruction: 'Prepare a weekly business activity report', idempotency_key: expect.any(String),
  })));
  expect(await screen.findByText('The workflow completed.')).toBeInTheDocument();
});

test('conversational continuation resumes the saved workflow without creating a new one', async () => {
  const api = workflowApi();
  api.get.mockImplementation(async (path) => {
    if (path === '/agent/catalog') return { persistent_execution_enabled: true, workflow_persistence_enabled: true };
    if (path.startsWith('/agent/approvals')) return { approvals: [] };
    if (path.startsWith('/agent/executions')) return { executions: [] };
    return { workflows: [] };
  });
  api.post.mockResolvedValueOnce({ executed: true, reused_existing_workflow: true,
    workflow: { id: 'saved-wf', status: 'completed' }, steps: [] });
  render(<AgentWorkflowPanel api={api} role="admin" />);
  fireEvent.change(await screen.findByLabelText('What would you like ScrapeScout to do?'), { target: { value: 'Continue that workflow' } });
  fireEvent.click(screen.getByRole('button', { name: 'Review plan' }));
  await waitFor(() => expect(api.post).toHaveBeenCalledWith('/agent/workflows/continue', { instruction: 'Continue that workflow' }));
  expect(api.post).not.toHaveBeenCalledWith('/agent/workflows', expect.anything());
  expect(await screen.findByText('The saved workflow completed. No duplicate workflow was created.')).toBeInTheDocument();
});

test('unavailable action preview explains that no operation ran', async () => {
  const api = workflowApi();
  api.get.mockImplementation(async (path) => {
    if (path === '/agent/catalog') return { persistent_execution_enabled: true, workflow_persistence_enabled: true };
    if (path.startsWith('/agent/approvals')) return { approvals: [] };
    if (path.startsWith('/agent/executions')) return { executions: [] };
    return { workflows: [] };
  });
  api.post.mockResolvedValueOnce({ executed: false, plan: {
    title: 'Discover and prioritize opportunities', can_start: false,
    clarification_question: 'Automated discovery remains restricted.',
    steps: [{ step_key: 'discover', action_id: 'discovery.run', availability_reason: 'Automated discovery remains restricted.' }],
  } });
  render(<AgentWorkflowPanel api={api} role="admin" />);
  fireEvent.change(await screen.findByLabelText('What would you like ScrapeScout to do?'), { target: { value: 'Find projects, qualify and assign them' } });
  fireEvent.click(screen.getByRole('button', { name: 'Review plan' }));
  expect(await screen.findAllByText('Automated discovery remains restricted.')).toHaveLength(2);
  expect(screen.getByText('This plan cannot run yet. No action has been taken.')).toBeInTheDocument();
  expect(screen.queryByRole('button', { name: 'Start workflow' })).not.toBeInTheDocument();
});
