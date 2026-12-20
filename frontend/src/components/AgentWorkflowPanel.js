import React, { useCallback, useEffect, useState } from 'react';

const labels = {
  pending: 'Waiting for review',
  awaiting_approval: 'Waiting for approval',
  pending_approval: 'Waiting for approval',
  queued: 'Ready to run',
  running: 'In progress',
  completed: 'Completed',
  available: 'Available',
  partial: 'Partial',
  unavailable: 'Unavailable',
  failed: 'Could not complete',
  cancelled: 'Cancelled',
  approved: 'Approved',
  rejected: 'Declined',
  expired: 'Expired',
};

const isContinuationReference = (instruction) => /^(?:please\s+)?(?:continue|resume)\s+(?:(?:the|my|that|this|last|previous|existing)\s+){0,2}(?:workflow(?:\s+run)?|it|that)\s*[.!]?$/i.test(instruction.trim());

function readableAction(value) {
  return String(value || 'Requested action').split(/[._-]/).filter(Boolean)
    .map((part) => part.charAt(0).toUpperCase() + part.slice(1)).join(' ');
}

function requestSummary(approval) {
  const action = approval?.proposed_action || {};
  const args = action.arguments || {};
  const query = typeof args.query === 'string' ? args.query.trim() : '';
  return query ? `${readableAction(action.action_id)} · “${query.slice(0, 160)}”` : readableAction(action.action_id);
}

function resultSummary(execution) {
  const result = execution?.result;
  if (!result || typeof result !== 'object') return '';
  const records = Array.isArray(result.items) ? result.items : result.records;
  if (!Array.isArray(records)) return typeof result.message === 'string' ? result.message : '';
  const count = records.length;
  const message = typeof result.message === 'string' ? result.message : '';
  if (!count) return message || 'No matching records were found.';
  const titles = records.slice(0, 5).map((record) => {
    if (!record?.title) return '';
    const score = Number.isFinite(record.qualification_score) ? ` (${record.qualification_score}/100)` : '';
    const priority = record.priority && record.priority !== 'unknown' ? ` · ${record.priority} priority` : '';
    const details = record.details && typeof record.details === 'object' ? record.details : {};
    const readableDetails = [];
    if (Object.prototype.hasOwnProperty.call(details, 'value')) {
      const value = details.value;
      const unit = typeof details.unit === 'string' ? details.unit : '';
      if (value !== null && value !== undefined && typeof value === 'object') {
        const parts = Object.entries(value).slice(0, 5)
          .filter(([, entry]) => ['string', 'number', 'boolean'].includes(typeof entry))
          .map(([key, entry]) => `${key.replaceAll('_', ' ')}: ${entry}`);
        if (parts.length) readableDetails.push(parts.join(', '));
      } else if (value !== null && value !== undefined) readableDetails.push(`${value}${unit ? ` ${unit}` : ''}`);
    }
    if (Number.isFinite(details.count)) readableDetails.push(`${details.count} record${details.count === 1 ? '' : 's'}`);
    if (Number.isFinite(details.denominator)) readableDetails.push(`of ${details.denominator} evaluated`);
    if (typeof details.evidence === 'string' && details.evidence.trim()) readableDetails.push(`Based on ${details.evidence.trim().slice(0, 180)}`);
    if (typeof details.explanation === 'string' && details.explanation.trim()) readableDetails.push(details.explanation.trim().slice(0, 220));
    if (typeof details.objectives === 'string' && details.objectives.trim()) readableDetails.push(`Objectives: ${details.objectives.trim().slice(0, 200)}`);
    if (typeof details.scope_of_work === 'string' && details.scope_of_work.trim()) readableDetails.push(`Scope: ${details.scope_of_work.trim().slice(0, 200)}`);
    if (typeof details.deliverables === 'string' && details.deliverables.trim()) readableDetails.push(`Deliverables: ${details.deliverables.trim().slice(0, 200)}`);
    if (Array.isArray(details.milestones) && details.milestones.length) {
      const milestoneTitles = details.milestones.slice(0, 5).map((milestone) => milestone?.title).filter(Boolean);
      if (milestoneTitles.length) readableDetails.push(`Milestones: ${milestoneTitles.join(', ')}`);
    }
    if (Number.isFinite(details.milestone_count)) readableDetails.push(`${details.milestone_count} milestones`);
    if (Array.isArray(details.sources) && details.sources.length) {
      const sourceTitles = details.sources.slice(0, 3).map((source) => source?.title).filter((title) => typeof title === 'string' && title.trim());
      if (sourceTitles.length) readableDetails.push(`Sources: ${sourceTitles.join(', ')}`);
    }
    if (typeof details.stage === 'string' && details.stage.trim()) readableDetails.push(`Stage ${details.stage.replaceAll('_', ' ').toLowerCase()}`);
    if (typeof details.pricing_status === 'string' && details.pricing_status.trim()) readableDetails.push(`Pricing ${labels[details.pricing_status.toLowerCase()] || details.pricing_status.replaceAll('_', ' ').toLowerCase()}`);
    if (typeof details.assigned_to_name === 'string') readableDetails.push(`Assigned to ${details.assigned_to_name}`);
    if (typeof details.due_at === 'string') {
      const due = new Date(details.due_at);
      if (!Number.isNaN(due.getTime())) readableDetails.push(`Due ${due.toLocaleString()}`);
    }
    if (Number.isFinite(details.attempt_limit)) readableDetails.push(`${details.attempt_limit} allowed attempts`);
    if (details.sent === false) readableDetails.push('Not sent');
    if (typeof details.subject === 'string' && details.subject.trim()) readableDetails.push(`Subject: ${details.subject.trim().slice(0, 100)}`);
    if (typeof details.body === 'string' && details.body.trim()) readableDetails.push(details.body.trim().slice(0, 240));
    if (Number.isFinite(details.revision_number)) readableDetails.push(`Draft revision ${details.revision_number}`);
    if (typeof details.resolution === 'string' && details.resolution.trim()) readableDetails.push(details.resolution.trim().slice(0, 180));
    const statusValue = typeof record.status === 'string' ? record.status : '';
    const statusKey = statusValue.toLowerCase().replaceAll(' ', '_');
    const status = statusValue ? ` · ${labels[statusKey] || statusValue.replaceAll('_', ' ').toLowerCase()}` : '';
    const summary = `${record.title}${score}${priority}${status}`;
    return readableDetails.length ? `${summary} — ${readableDetails.join(' · ')}` : summary;
  }).filter(Boolean);
  const summary = titles.length ? titles.join('; ') : `${count} record${count === 1 ? '' : 's'}`;
  return message ? `${message} ${summary}` : `Found ${summary}.`;
}

export default function AgentWorkflowPanel({ api, role = 'viewer', refreshToken = 0 }) {
  const [enabled, setEnabled] = useState(null);
  const [workflowEnabled, setWorkflowEnabled] = useState(false);
  const [approvals, setApprovals] = useState([]);
  const [executions, setExecutions] = useState([]);
  const [workflows, setWorkflows] = useState([]);
  const [instruction, setInstruction] = useState('');
  const [preview, setPreview] = useState(null);
  const [busyId, setBusyId] = useState('');
  const [notice, setNotice] = useState('');
  const [error, setError] = useState('');

  const refresh = useCallback(async () => {
    if (!api?.get) return;
    try {
      const catalog = await api.get('/agent/catalog');
      const persistenceEnabled = catalog?.persistent_execution_enabled === true;
      setEnabled(persistenceEnabled);
      const workflowsAvailable = catalog?.workflow_persistence_enabled === true;
      setWorkflowEnabled(workflowsAvailable);
      if (!persistenceEnabled) {
        setApprovals([]);
        setExecutions([]);
        setWorkflows([]);
        return;
      }
      const requests = [
        api.get('/agent/approvals?limit=20'),
        api.get('/agent/executions?limit=10'),
      ];
      if (workflowsAvailable) requests.push(api.get('/agent/workflows?limit=10'));
      const [approvalResponse, executionResponse, workflowResponse] = await Promise.all(requests);
      setApprovals(approvalResponse?.approvals || []);
      setExecutions(executionResponse?.executions || []);
      setWorkflows(workflowResponse?.workflows || []);
      setError('');
    } catch {
      setEnabled(false);
      setError('Action review is temporarily unavailable. Your message is still saved in the conversation.');
    }
  }, [api]);

  useEffect(() => { refresh(); }, [refresh, refreshToken]);

  const decide = async (approval, decision) => {
    setBusyId(approval.id);
    setNotice('');
    setError('');
    try {
      await api.post(`/agent/approvals/${encodeURIComponent(approval.id)}/decision`, { decision });
      setNotice(decision === 'approved' ? 'Approved. ScrapeScout rechecked access before continuing.' : 'Request declined.');
      await refresh();
    } catch {
      setError('This request could not be updated. Refresh the page and check its current status.');
    } finally { setBusyId(''); }
  };

  const cancel = async (execution) => {
    setBusyId(execution.id);
    setNotice('');
    setError('');
    try {
      await api.post(`/agent/executions/${encodeURIComponent(execution.id)}/cancel`, {});
      setNotice('Cancellation was recorded. If the action was already running, it will stop only at a safe point.');
      await refresh();
    } catch {
      setError('This action can no longer be cancelled, or its status could not be refreshed.');
    } finally { setBusyId(''); }
  };

  const continueExecution = async (execution, retry = false) => {
    setBusyId(execution.id);
    setNotice('');
    setError('');
    try {
      const suffix = retry ? 'retry' : 'resume';
      const response = await api.post(`/agent/executions/${encodeURIComponent(execution.id)}/${suffix}`, {});
      const status = response?.execution?.status;
      setNotice(status === 'completed' ? 'The request is complete.'
        : status === 'running' ? 'The request is still in progress.'
          : status === 'failed' ? 'The request could not be completed. Review the message below.'
            : 'The request status was updated.');
      await refresh();
    } catch {
      setError('This request could not continue. Refresh its status and try again if it is still available.');
    } finally { setBusyId(''); }
  };

  const previewWorkflow = async (event) => {
    event.preventDefault();
    setBusyId('workflow-preview'); setError(''); setNotice(''); setPreview(null);
    try {
      if (isContinuationReference(instruction)) {
        const response = await api.post('/agent/workflows/continue', { instruction });
        if (response?.executed && response?.workflow) {
          const status = response.workflow.status;
          setNotice(status === 'completed' ? 'The saved workflow completed. No duplicate workflow was created.'
            : `Continued the saved workflow. Current status: ${labels[status] || status}.`);
        } else {
          setNotice(response?.clarification_question || 'Choose a saved workflow from history before continuing.');
        }
        await refresh();
        return;
      }
      const response = await api.post('/agent/workflows/preview', { instruction });
      setPreview(response?.plan || null);
      if (!response?.plan?.can_start) setNotice(response?.plan?.clarification_question || 'This workflow needs an available action or additional information before it can run.');
    } catch {
      setError('I couldn’t prepare that workflow. Check your request and try again.');
    } finally { setBusyId(''); }
  };

  const startWorkflow = async () => {
    if (!preview?.can_start) return;
    setBusyId('workflow-start'); setError(''); setNotice('');
    try {
      const cryptoApi = typeof window !== 'undefined' ? window.crypto : null;
      const key = cryptoApi?.randomUUID?.() || `workflow-${Date.now()}-${Math.random().toString(16).slice(2)}`;
      const response = await api.post('/agent/workflows', { instruction, idempotency_key: key });
      if (!response?.executed || !response?.workflow) {
        setNotice(response?.plan?.clarification_question || 'No workflow was started. Review the latest availability and requirements.');
      } else {
        setNotice(response.workflow.status === 'completed' ? 'The workflow completed.'
          : response.workflow.status === 'awaiting_approval' ? 'The workflow is waiting for an authorized review.'
            : `Workflow status: ${labels[response.workflow.status] || response.workflow.status}.`);
      }
      setPreview(null); await refresh();
    } catch {
      setError('I couldn’t confirm that workflow started. Refresh its history before trying again.');
    } finally { setBusyId(''); }
  };

  const updateWorkflow = async (workflow, operation) => {
    setBusyId(workflow.id); setError(''); setNotice('');
    try {
      const response = await api.post(`/agent/workflows/${encodeURIComponent(workflow.id)}/${operation}`, {});
      const state = response?.workflow?.status;
      setNotice(state === 'completed' ? 'The workflow completed.'
        : state === 'partially_completed' ? 'Some steps completed. Review the remaining steps.'
          : `Workflow status: ${labels[state] || state || 'updated'}.`);
      await refresh();
    } catch {
      setError('That workflow could not be updated. Refresh its progress and try again if the action is still available.');
    } finally { setBusyId(''); }
  };

  if (!api?.get || enabled === null) return null;

  return (
    <section className="agent-workflow-panel" aria-label="Action approvals and history">
      <div className="agent-workflow-heading">
        <div><h3>Action review</h3><p>Review requests and see what ScrapeScout has completed.</p></div>
        <button type="button" className="agent-refresh-button" onClick={refresh}>Refresh</button>
      </div>
      {enabled === false && <p className="agent-workflow-muted" role="status">Action review and saved execution history are unavailable in this workspace.</p>}
      {notice && <p className="agent-workflow-notice" role="status">{notice}</p>}
      {error && <p className="agent-workflow-error" role="alert">{error}</p>}
      {busyId && <p className="agent-workflow-muted" role="status" aria-live="polite">Updating this action…</p>}
      {enabled && workflowEnabled && <div className="agent-workflow-compose">
        <h4>Plan a workflow</h4>
        <form onSubmit={previewWorkflow}>
          <label htmlFor="agent-workflow-instruction">What would you like ScrapeScout to do?</label>
          <textarea id="agent-workflow-instruction" value={instruction} maxLength={4000}
            onChange={(event) => { setInstruction(event.target.value); setPreview(null); }}
            placeholder="For example, review the current deal pipeline and summarize it" />
          <button type="submit" className="secondary-btn" disabled={!instruction.trim() || Boolean(busyId)}>Review plan</button>
        </form>
        {preview && <div className="agent-workflow-preview" aria-live="polite">
          <strong>{preview.title}</strong>
          <ol>{(preview.steps || []).map((step) => <li key={step.step_key}>
            <span>{readableAction(step.action_id)}</span>
            {step.depends_on?.length > 0 && <small>After {step.depends_on.join(', ')}</small>}
            {step.required_approval?.length > 0 && <small>Human approval required</small>}
            {step.affected_records && <small>May affect: {step.affected_records}</small>}
            {step.expected_consequences && <small>Expected effect: {step.expected_consequences}</small>}
            {step.missing_information?.length > 0 && <small>Needs: {step.missing_information.join(', ')}</small>}
            {step.availability_reason && <small>{step.availability_reason}</small>}
          </li>)}</ol>
          {!preview.can_start && <p role="status">This plan cannot run yet. No action has been taken.</p>}
          {preview.can_start && <button type="button" className="primary-btn" disabled={Boolean(busyId)} onClick={startWorkflow}>Start workflow</button>}
        </div>}
        <div className="agent-workflow-history" aria-live="polite">
          <h4>Workflow history</h4>
          {workflows.length === 0 && <p className="agent-workflow-muted">No saved workflows yet.</p>}
          {workflows.map((workflow) => <article className="agent-workflow-history-row" key={workflow.id}>
            <div><strong>{workflow.title}</strong><span>{labels[workflow.status] || workflow.status}</span>
              <ol>{(workflow.steps || []).map((step) => <li key={step.step_key}>
                {readableAction(step.action_id)} — {labels[step.status] || step.status}
                {step.error_code && <small> {step.error_message || 'This step could not complete.'}</small>}
                {step.status === 'completed' && resultSummary({ result: step.result }) && <small> {resultSummary({ result: step.result })}</small>}
              </li>)}</ol>
            </div>
            <div className="agent-workflow-actions">
              {workflow.can_resume && <button type="button" className="primary-btn" disabled={busyId === workflow.id} onClick={() => updateWorkflow(workflow, 'resume')}>Continue</button>}
              {workflow.can_retry && <button type="button" className="primary-btn" disabled={busyId === workflow.id} onClick={() => updateWorkflow(workflow, 'retry')}>Retry remaining steps</button>}
              {workflow.can_pause && <button type="button" className="secondary-btn" disabled={busyId === workflow.id} onClick={() => updateWorkflow(workflow, 'pause')}>Pause</button>}
              {workflow.can_cancel && <button type="button" className="secondary-btn" disabled={busyId === workflow.id} onClick={() => updateWorkflow(workflow, 'cancel')}>Cancel</button>}
            </div>
          </article>)}
        </div>
      </div>}
      {enabled && <>
        <div className="agent-workflow-list">
          {approvals.map((approval) => (
            <article className="agent-workflow-item" key={approval.id}>
              <div className="agent-workflow-item-top"><strong>{requestSummary(approval)}</strong><span>{labels[approval.status] || 'Needs review'}</span></div>
              <p>{approval.expected_consequences || 'The requested action will follow your organization’s policy.'}</p>
              {approval.expires_at && <small>Review by {new Date(approval.expires_at).toLocaleString()}</small>}
              {approval.status === 'pending' && (approval.required_approver_roles || []).includes(role) && (
                <div className="agent-workflow-actions">
                  <button type="button" className="primary-btn" disabled={busyId === approval.id} onClick={() => decide(approval, 'approved')}>Approve</button>
                  <button type="button" className="secondary-btn" disabled={busyId === approval.id} onClick={() => decide(approval, 'rejected')}>Decline</button>
                </div>
              )}
            </article>
          ))}
        </div>
        <div className="agent-workflow-history" aria-live="polite">
          <h4>Recent actions</h4>
          {executions.length === 0 && approvals.length === 0 && <p className="agent-workflow-muted">No tracked actions yet.</p>}
          {executions.map((execution) => (
            <article className="agent-workflow-history-row" key={execution.id}>
              <div><strong>{readableAction(execution.action_id)}</strong><span>{labels[execution.status] || execution.status}</span>
                {execution.error_message && <p>{execution.error_message}</p>}
                {execution.status === 'completed' && resultSummary(execution) && <p>{resultSummary(execution)}</p>}
              </div>
              <div className="agent-workflow-actions">
                {execution.can_resume && ['queued', 'running'].includes(execution.status) && (
                  <button type="button" className="primary-btn" disabled={busyId === execution.id}
                    onClick={() => continueExecution(execution)}>
                    {execution.status === 'running' ? 'Check progress' : 'Continue'}
                  </button>
                )}
                {execution.can_retry && execution.status === 'failed' && (
                  <button type="button" className="primary-btn" disabled={busyId === execution.id}
                    onClick={() => continueExecution(execution, true)}>Retry</button>
                )}
                {['pending', 'awaiting_approval', 'queued', 'running'].includes(execution.status)
                  && <button type="button" className="secondary-btn" disabled={busyId === execution.id} onClick={() => cancel(execution)}>
                    {execution.status === 'running' ? 'Request stop' : 'Cancel'}
                  </button>}
              </div>
            </article>
          ))}
        </div>
      </>}
    </section>
  );
}
