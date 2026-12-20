import React, { useCallback, useEffect, useState } from 'react';

function requestKey(prefix) {
  const id = (window.crypto && typeof window.crypto.randomUUID === 'function' && window.crypto.randomUUID())
    || `${Date.now()}-${Math.random().toString(16).slice(2)}`;
  return `${prefix}-${id}`.slice(0, 200);
}

function friendlyStatusError() {
  return 'Automation status is not available in this environment yet.';
}

const workflowTemplates = [
  ['business-report', 'Business activity summary', 'Prepare a daily business activity summary using records available to my organization.'],
  ['deal-review', 'Deal pipeline review', 'Review the current deal pipeline and summarize stalled deals.'],
  ['discovery-qualification-prioritization', 'Discovery and qualification review', 'Find projects, evaluate and rank qualified opportunities.'],
  ['qualification-assignment-outreach', 'Qualification and assignment review', 'Qualify eligible opportunities, assign them and prepare outreach drafts.'],
  ['reply-follow-up', 'Reply and follow-up review', 'Review recorded replies and prepare appropriate follow-up drafts.'],
  ['proposal-pricing-review', 'Proposal and pricing review', 'Review a deal, prepare a proposal draft and request pricing review.'],
  ['follow-up-review', 'Overdue follow-up review', 'Review overdue follow-ups and prepare internal reminders.'],
];

function zonedDateTimeInput(value, timeZone) {
  if (!value) return '';
  const date = new Date(value);
  if (Number.isNaN(date.getTime())) return '';
  try {
    const parts = new Intl.DateTimeFormat('en-CA', {
      timeZone, year: 'numeric', month: '2-digit', day: '2-digit',
      hour: '2-digit', minute: '2-digit', hourCycle: 'h23',
    }).formatToParts(date).reduce((result, part) => ({ ...result, [part.type]: part.value }), {});
    return `${parts.year}-${parts.month}-${parts.day}T${parts.hour}:${parts.minute}`;
  } catch { return ''; }
}

function zonedDateTimeToIso(value, timeZone) {
  const match = /^(\d{4})-(\d{2})-(\d{2})T(\d{2}):(\d{2})$/.exec(value || '');
  if (!match) throw new Error('Choose a valid date and time.');
  const wanted = match.slice(1).map(Number);
  const naiveUtc = Date.UTC(wanted[0], wanted[1] - 1, wanted[2], wanted[3], wanted[4]);
  let candidate = naiveUtc;
  try {
    for (let attempt = 0; attempt < 3; attempt += 1) {
      const parts = new Intl.DateTimeFormat('en-US', {
        timeZone, year: 'numeric', month: '2-digit', day: '2-digit',
        hour: '2-digit', minute: '2-digit', hourCycle: 'h23',
      }).formatToParts(new Date(candidate)).reduce((result, part) => ({ ...result, [part.type]: Number(part.value) }), {});
      const representedUtc = Date.UTC(parts.year, parts.month - 1, parts.day, parts.hour, parts.minute);
      candidate += naiveUtc - representedUtc;
    }
  } catch { throw new Error('Choose a valid organization time zone before saving.'); }
  const resolved = new Date(candidate);
  const check = zonedDateTimeInput(resolved.toISOString(), timeZone);
  if (check !== value) throw new Error('That local time is not valid in the selected time zone.');
  if (resolved.getTime() <= Date.now()) throw new Error('Choose a one-time schedule in the future.');
  return resolved.toISOString();
}

function formatDateTime(value, timeZone = 'Asia/Kolkata') {
  if (!value) return 'Not scheduled';
  const date = new Date(value);
  if (Number.isNaN(date.getTime())) return 'Time unavailable';
  try {
    return new Intl.DateTimeFormat(undefined, {
      timeZone, dateStyle: 'medium', timeStyle: 'short',
    }).format(date);
  } catch { return date.toLocaleString(); }
}

function runDuration(run) {
  if (!run.started_at || !run.completed_at) return null;
  const duration = new Date(run.completed_at).getTime() - new Date(run.started_at).getTime();
  return Number.isFinite(duration) && duration >= 0 ? `${(duration / 1000).toFixed(1)} seconds` : null;
}

export default function AgentAutomationPanel({ api, role = 'viewer', refreshToken = 0, compact = false,
  showConfiguration = false, currentUser = null }) {
  const [status, setStatus] = useState(null);
  const [history, setHistory] = useState({ runs: [], history: [] });
  const [actionCatalog, setActionCatalog] = useState([]);
  const [savedActionPolicies, setSavedActionPolicies] = useState([]);
  const [domainConfiguration, setDomainConfiguration] = useState({});
  const [configurationLoadErrors, setConfigurationLoadErrors] = useState([]);
  const [selectedActionId, setSelectedActionId] = useState('');
  const [actionPolicyEnabled, setActionPolicyEnabled] = useState(false);
  const [actionExecutionMode, setActionExecutionMode] = useState('disabled');
  const [actionAllowedRole, setActionAllowedRole] = useState('admin');
  const [actionApproverRole, setActionApproverRole] = useState('admin');
  const [actionPolicyError, setActionPolicyError] = useState('');
  const [loading, setLoading] = useState(true);
  const [busy, setBusy] = useState('');
  const [error, setError] = useState('');
  const [notice, setNotice] = useState('');
  const [organizationEnabled, setOrganizationEnabled] = useState(false);
  const [dailyBudget, setDailyBudget] = useState(0);
  const [providerRequestBudget, setProviderRequestBudget] = useState(0);
  const [maxConcurrentRuns, setMaxConcurrentRuns] = useState(1);
  const [timezoneName, setTimezoneName] = useState('Asia/Kolkata');
  const [quietHoursEnabled, setQuietHoursEnabled] = useState(false);
  const [quietHoursStart, setQuietHoursStart] = useState('22:00');
  const [quietHoursEnd, setQuietHoursEnd] = useState('07:00');
  const [jobName, setJobName] = useState('Daily business activity summary');
  const [jobInstruction, setJobInstruction] = useState('Prepare a daily business activity summary using records available to my organization.');
  const [workflowTemplate, setWorkflowTemplate] = useState('business-report');
  const [runTime, setRunTime] = useState('09:00');
  const [jobFrequency, setJobFrequency] = useState('daily');
  const [jobWeekday, setJobWeekday] = useState(0);
  const [jobDayOfMonth, setJobDayOfMonth] = useState(1);
  const [followUpProjectId, setFollowUpProjectId] = useState('');
  const [followUpIntervals, setFollowUpIntervals] = useState('72, 120, 168');
  const [followUpMaxRetries, setFollowUpMaxRetries] = useState(3);
  const [followUpEnabled, setFollowUpEnabled] = useState(true);
  const [followUpConfigLoaded, setFollowUpConfigLoaded] = useState(false);
  const [editingJob, setEditingJob] = useState(null);
  const [oneTimeDateTime, setOneTimeDateTime] = useState('');
  const [historyFilter, setHistoryFilter] = useState('all');
  const [historySearch, setHistorySearch] = useState('');
  const [historySort, setHistorySort] = useState('newest');
  const [historyPage, setHistoryPage] = useState(1);
  const [expandedRuns, setExpandedRuns] = useState({});
  const isAdmin = role === 'admin';

  const refresh = useCallback(async () => {
    if (!api) { setLoading(false); return; }
    setLoading(true);
    setError('');
    try {
      const [nextStatus, nextHistory] = await Promise.all([
        api.get('/agent/automation/status'),
        api.get('/agent/automation/history?limit=100'),
      ]);
      setStatus(nextStatus || null);
      setHistory(nextHistory || { runs: [], history: [] });
      const savedSettings = nextStatus?.settings || {};
      setOrganizationEnabled(Boolean(savedSettings.enabled));
      setDailyBudget(Number(savedSettings.daily_execution_budget || 0));
      setProviderRequestBudget(Number(savedSettings.provider_request_budget || 0));
      setMaxConcurrentRuns(Number(savedSettings.max_concurrent_runs || 1));
      setTimezoneName(savedSettings.timezone_name || 'Asia/Kolkata');
      const quietHours = savedSettings.quiet_hours || {};
      setQuietHoursEnabled(Boolean(quietHours.enabled));
      setQuietHoursStart(quietHours.start || '22:00');
      setQuietHoursEnd(quietHours.end || '07:00');
      if (showConfiguration && isAdmin) {
        const configReads = [
          api.get('/agent/catalog'),
          api.get('/agent/policies/actions'),
          api.get('/platforms/capabilities'),
          api.get('/platforms/qualification/config'),
          api.get('/teams/workforce'),
          api.get('/templates?active_only=true'),
        ];
        const [catalogResult, policiesResult, platformsResult, qualificationResult, workforceResult, templatesResult] = await Promise.allSettled(configReads);
        if (catalogResult.status === 'fulfilled') {
          const nextActions = Array.isArray(catalogResult.value?.actions) ? catalogResult.value.actions : [];
          setActionCatalog(nextActions);
          setSelectedActionId((current) => current || nextActions.find((item) => item.available)?.action_id || nextActions[0]?.action_id || '');
        } else {
          setActionPolicyError('The action catalog is unavailable. No policy changes can be made right now.');
        }
        if (policiesResult.status === 'fulfilled') {
          setSavedActionPolicies(Array.isArray(policiesResult.value?.policies) ? policiesResult.value.policies : []);
        } else {
          setActionPolicyError('Saved action policies are unavailable. Refresh before changing access.');
        }
        const nextConfig = {};
        const failedReads = [];
        if (platformsResult.status === 'fulfilled') nextConfig.platforms = platformsResult.value?.platforms || [];
        else failedReads.push('discovery source permissions');
        if (qualificationResult.status === 'fulfilled') nextConfig.qualification = qualificationResult.value?.configuration || null;
        else failedReads.push('qualification settings');
        if (workforceResult.status === 'fulfilled') nextConfig.workforce = Array.isArray(workforceResult.value) ? workforceResult.value : [];
        else failedReads.push('eligible team capacity');
        if (templatesResult.status === 'fulfilled') nextConfig.templates = templatesResult.value?.templates || [];
        else failedReads.push('communication templates');
        setDomainConfiguration(nextConfig);
        setConfigurationLoadErrors(failedReads);
      }
    } catch {
      setError(friendlyStatusError());
    } finally {
      setLoading(false);
    }
  }, [api, isAdmin, showConfiguration]);

  const selectedAction = actionCatalog.find((item) => item.action_id === selectedActionId) || null;
  const selectedSavedActionPolicy = savedActionPolicies.find((item) => item.action_id === selectedActionId) || null;

  useEffect(() => {
    if (!selectedAction) return;
    const allowedRoles = Array.isArray(selectedSavedActionPolicy?.allowed_roles)
      ? selectedSavedActionPolicy.allowed_roles : [];
    const defaultRole = selectedAction.allowed_roles?.includes('admin') ? 'admin' : selectedAction.allowed_roles?.[0] || '';
    setActionPolicyEnabled(Boolean(selectedSavedActionPolicy?.enabled));
    setActionExecutionMode(selectedSavedActionPolicy?.execution_mode || 'disabled');
    setActionAllowedRole(allowedRoles[0] || defaultRole);
    setActionApproverRole(selectedSavedActionPolicy?.approver_roles?.[0] || 'admin');
    setActionPolicyError('');
  }, [selectedAction, selectedSavedActionPolicy]);

  useEffect(() => { refresh(); }, [refresh, refreshToken]);
  const hasActiveRuns = Boolean(status?.worker_enabled)
    && (history.runs || []).some((run) => ['queued', 'running'].includes(run.status));
  useEffect(() => {
    if (!api || !hasActiveRuns) return undefined;
    let cancelled = false;
    const poll = async () => {
      try {
        const [nextStatus, nextHistory] = await Promise.all([
          api.get('/agent/automation/status'), api.get('/agent/automation/history?limit=100'),
        ]);
        if (!cancelled) { setStatus(nextStatus || null); setHistory(nextHistory || { runs: [], history: [] }); }
      } catch {
        if (!cancelled) setError('Live execution status could not be refreshed. Use Refresh status to retry.');
      }
    };
    const interval = window.setInterval(poll, 15000);
    return () => { cancelled = true; window.clearInterval(interval); };
  }, [api, hasActiveRuns]);

  const changeJob = async (job, operation) => {
    const key = requestKey(`automation-${operation}`);
    setBusy(`${job.id}:${operation}`); setError(''); setNotice('');
    try {
      await api.post(`/agent/automation/jobs/${encodeURIComponent(job.id)}/${operation}`, {
        expected_version: job.version, idempotency_key: key,
      });
      setNotice(`“${job.name}” was ${operation === 'pause' ? 'paused' : operation === 'disable' ? 'disabled' : 'updated'} in the saved configuration. History is retained.`);
      await refresh();
    } catch {
      setError('That change could not be saved. Refresh the automation status and try again.');
    } finally { setBusy(''); }
  };

  const editJob = (job) => {
    setEditingJob(job);
    setJobName(job.name || '');
    setJobInstruction(job.workflow_instruction || '');
    setWorkflowTemplate(job.workflow_template || 'business-report');
    const schedule = job.schedule_config || {};
    setJobFrequency(job.trigger_type === 'schedule' ? (schedule.frequency || 'daily') : 'daily');
    setRunTime(schedule.time_of_day || '09:00');
    setJobWeekday(Array.isArray(schedule.weekdays) ? schedule.weekdays[0] ?? 0 : 0);
    setJobDayOfMonth(schedule.day_of_month || 1);
    setOneTimeDateTime(zonedDateTimeInput(schedule.run_at, schedule.timezone || timezoneName));
    const editor = document.getElementById('automation-job-name');
    if (typeof editor?.scrollIntoView === 'function') editor.scrollIntoView({ behavior: 'smooth', block: 'center' });
  };

  const resetJobEditor = () => {
    setEditingJob(null);
    setJobName('Daily business activity summary');
    setJobInstruction('Prepare a daily business activity summary using records available to my organization.');
    setWorkflowTemplate('business-report');
    setJobFrequency('daily');
    setRunTime('09:00');
    setJobWeekday(0);
    setJobDayOfMonth(1);
    setOneTimeDateTime('');
  };

  const runNow = async (job) => {
    setBusy(`${job.id}:run`); setError(''); setNotice('');
    try {
      const response = await api.post(`/agent/automation/jobs/${encodeURIComponent(job.id)}/run`, {
        idempotency_key: requestKey('automation-manual-run'),
      });
      setNotice(response?.worker_enabled
        ? `A run of “${job.name}” was added to the queue.`
        : 'The run request was saved, but the background worker is currently off.');
      await refresh();
    } catch {
      setError('The run was not queued. Check the organization and worker gates before trying again.');
    } finally { setBusy(''); }
  };

  const cancel = async (run) => {
    setBusy(`${run.id}:cancel`); setError(''); setNotice('');
    try {
      await api.post(`/agent/automation/runs/${encodeURIComponent(run.id)}/cancel`, {
        expected_status: run.status, idempotency_key: requestKey('automation-cancel'),
      });
      setNotice('The pending run was cancelled.');
      await refresh();
    } catch {
      setError('The run could not be cancelled. It may already have started or changed state.');
    } finally { setBusy(''); }
  };

  const updateGlobalGate = async (stop) => {
    setBusy('global-state'); setError(''); setNotice('');
    try {
      const response = await api.put('/agent/automation/global-state', {
        engine_enabled: !stop, emergency_stopped: stop,
        stop_reason: stop ? 'Emergency stop requested by authorized platform administrator.' : null,
      });
      setNotice(stop ? 'The global emergency stop is active.' : 'The global switch is open; server, organization and action gates still apply.');
      setStatus((current) => current ? { ...current, global_state: response?.global_state || current.global_state } : current);
    } catch {
      setError('Global automation control could not be changed for this account.');
    } finally { setBusy(''); }
  };

  const saveOrganizationSettings = async (event) => {
    event.preventDefault(); setBusy('settings'); setError(''); setNotice('');
    try {
      await api.put('/agent/automation/settings', {
        expected_version: status?.settings?.version || 0,
        enabled: organizationEnabled, paused: Boolean(status?.settings?.paused),
        emergency_stopped: Boolean(status?.settings?.emergency_stopped),
        daily_execution_budget: Number(dailyBudget),
        max_concurrent_runs: Number(maxConcurrentRuns),
        provider_request_budget: Number(providerRequestBudget), timezone_name: timezoneName,
        quiet_hours: quietHoursEnabled
          ? { enabled: true, start: quietHoursStart, end: quietHoursEnd }
          : { enabled: false },
        idempotency_key: requestKey('automation-settings'),
      });
      setNotice('Organization automation preferences were saved. Server and global gates still control execution.');
      await refresh();
    } catch {
      setError('Organization automation preferences could not be saved. Refresh and try again.');
    } finally { setBusy(''); }
  };

  const saveActionPolicy = async (event) => {
    event.preventDefault();
    if (!selectedAction || !actionAllowedRole) return;
    setBusy('action-policy'); setError(''); setNotice(''); setActionPolicyError('');
    try {
      const payload = {
        action_id: selectedAction.action_id,
        enabled: actionPolicyEnabled,
        execution_mode: actionPolicyEnabled ? actionExecutionMode : 'disabled',
        allowed_roles: [actionExecutionMode === 'automatic' && selectedAction.standing_automatic_eligible ? 'admin' : actionAllowedRole],
        approver_roles: actionPolicyEnabled && actionExecutionMode === 'approval_required' ? [actionApproverRole] : [],
        expected_version: selectedSavedActionPolicy?.version || 0,
        idempotency_key: requestKey('agent-action-policy'),
      };
      const result = await api.put('/agent/policies/actions', payload);
      if (!result?.policy) throw new Error('policy_not_confirmed');
      setNotice(`Access settings for ${selectedAction.name} were saved. Automation still requires the configured server, organization and action gates.`);
      await refresh();
    } catch {
      setActionPolicyError('These access settings were not confirmed. Refresh the catalog and check the action’s availability.');
    } finally { setBusy(''); }
  };

  const saveScheduledJob = async (event) => {
    event.preventDefault(); setBusy('save-job'); setError(''); setNotice('');
    if (!currentUser?.id) { setError('A verified signed-in account is required to configure a scheduled workflow.'); setBusy(''); return; }
    try {
      if (!jobName.trim() || !jobInstruction.trim()) throw new Error('Enter a workflow name and instruction.');
      let scheduleConfig = editingJob?.schedule_config || {};
      let triggerType = editingJob?.trigger_type || 'schedule';
      let eventType = editingJob?.event_type || null;
      if (triggerType === 'schedule') {
        scheduleConfig = { frequency: jobFrequency, timezone: timezoneName };
        if (jobFrequency === 'once') scheduleConfig.run_at = zonedDateTimeToIso(oneTimeDateTime, timezoneName);
        else {
          scheduleConfig.time_of_day = runTime;
          if (jobFrequency === 'weekly') scheduleConfig.weekdays = [Number(jobWeekday)];
          if (jobFrequency === 'monthly') scheduleConfig.day_of_month = Number(jobDayOfMonth);
        }
      }
      const payload = {
        expected_version: editingJob?.version || 0,
        job_id: editingJob?.id || null,
        job_key: editingJob?.job_key || `workflow-${Date.now().toString(36)}`.toLowerCase(),
        name: jobName.trim(), description: editingJob?.description || 'Organization-scoped workflow; execution is gated by saved policies.',
        trigger_type: triggerType, event_type: eventType, schedule_config: scheduleConfig,
        workflow_template: workflowTemplate, workflow_instruction: jobInstruction.trim(),
        delegated_user_id: editingJob?.delegated_user_id || currentUser.id,
        enabled: Boolean(editingJob?.enabled), next_run_at: null,
        max_consecutive_failures: editingJob?.max_consecutive_failures || 3,
        retry_limit: editingJob?.retry_limit ?? 0,
        max_runs_per_day: editingJob?.max_runs_per_day || 1,
        execution_timeout_seconds: editingJob?.execution_timeout_seconds || 30,
        idempotency_key: requestKey('automation-job'),
      };
      if (editingJob) {
        await api.put(`/agent/automation/jobs/${encodeURIComponent(editingJob.id)}`, payload);
        setNotice(`“${payload.name}” was updated. Its enabled state and execution gates were preserved.`);
      } else {
        await api.post('/agent/automation/jobs', payload);
        setNotice('The workflow was saved disabled. Enable it only after reviewing its scope and the execution gates.');
      }
      resetJobEditor();
      await refresh();
    } catch (saveError) {
      setError(saveError?.message === 'Choose a valid date and time.'
        || saveError?.message?.startsWith('Choose a one-time')
        || saveError?.message?.startsWith('That local time')
        || saveError?.message?.startsWith('Choose a valid organization')
        || saveError?.message?.startsWith('Enter a workflow')
        ? saveError.message
        : 'The workflow was not saved. Refresh the settings and check its schedule and authorization.');
    } finally { setBusy(''); }
  };

  const loadFollowUpConfiguration = async (event) => {
    event.preventDefault(); setBusy('follow-up-config'); setError(''); setNotice(''); setFollowUpConfigLoaded(false);
    try {
      const response = await api.get(`/follow-ups/config/${encodeURIComponent(followUpProjectId.trim())}`);
      const config = response?.configuration;
      if (!config) {
        setFollowUpIntervals('72, 120, 168'); setFollowUpMaxRetries(3); setFollowUpEnabled(true);
      } else {
        setFollowUpIntervals((config.interval_hours || []).join(', '));
        setFollowUpMaxRetries(Number(config.max_retries ?? 3)); setFollowUpEnabled(Boolean(config.enabled));
      }
      setFollowUpConfigLoaded(true);
    } catch {
      setError('Follow-up settings could not be loaded for that opportunity. Verify its ID and your Admin access.');
    } finally { setBusy(''); }
  };

  const saveFollowUpConfiguration = async (event) => {
    event.preventDefault(); setBusy('follow-up-config-save'); setError(''); setNotice('');
    const intervals = followUpIntervals.split(',').map((value) => Number(value.trim()));
    if (!intervals.length || intervals.some((value) => !Number.isInteger(value) || value < 1 || value > 8760)) {
      setError('Enter one or more whole-hour intervals between 1 and 8,760, separated by commas.'); setBusy(''); return;
    }
    try {
      const response = await api.put(`/follow-ups/config/${encodeURIComponent(followUpProjectId.trim())}`, {
        enabled: followUpEnabled, mode: 'manual', interval_hours: intervals,
        max_retries: Number(followUpMaxRetries),
      });
      const saved = response?.configuration;
      if (!saved) throw new Error('configuration_not_confirmed');
      setFollowUpIntervals((saved.interval_hours || []).join(', '));
      setFollowUpMaxRetries(Number(saved.max_retries)); setFollowUpEnabled(Boolean(saved.enabled));
      setNotice('Follow-up settings were saved. Messages remain manual-review only; existing reply, opt-out, closure and pause stop conditions remain active.');
    } catch {
      setError('Follow-up settings were not confirmed. Check the opportunity ID, intervals and Admin authorization.');
    } finally { setBusy(''); }
  };

  if (loading && !status && !error) return <section className="panel" aria-label="Automation status"><p role="status">Loading automation status…</p></section>;
  if (error && !status) return <section className="panel" aria-label="Automation status"><p role="status">{error}</p><button type="button" className="secondary-btn" onClick={refresh}>Retry</button></section>;

  const global = status?.global_state || {};
  const settings = status?.settings || {};
  const runInProgress = history.runs?.some((run) => run.status === 'running');
  const truelancerProfile = (domainConfiguration.platforms || []).find((row) => row.platform_key === 'truelancer');
  const qualificationConfiguration = domainConfiguration.qualification;
  const workforceRows = domainConfiguration.workforce || [];
  const activeTemplates = domainConfiguration.templates || [];
  const availableEmployees = workforceRows.filter((row) => row.availability === 'available').length;
  const workforceCapacity = workforceRows.reduce((sum, row) => sum + Number(row.capacity || 0), 0);
  const workforceLoad = workforceRows.reduce((sum, row) => sum + Number(row.current_workload || 0), 0);
  const templateChannels = [...new Set(activeTemplates.map((row) => row.channel).filter(Boolean))];
  const workerReady = Boolean(status?.worker_enabled && status?.action_persistence_enabled
    && status?.workflow_persistence_enabled && global.engine_enabled && !global.emergency_stopped
    && settings.enabled && !settings.paused && !settings.emergency_stopped
    && Number(settings.daily_execution_budget || 0) > 0);
  const gateLabel = !status ? 'Unavailable'
    : !status.worker_enabled ? 'Configured · server worker off'
      : !status.action_persistence_enabled || !status.workflow_persistence_enabled ? 'Blocked · persistence unavailable'
        : global.emergency_stopped ? 'Emergency stopped'
          : !global.engine_enabled ? 'Paused · global gate'
            : settings.emergency_stopped ? 'Emergency stopped'
              : settings.paused ? 'Paused · organization'
                : !settings.enabled || Number(settings.daily_execution_budget || 0) < 1 ? 'Configured · disabled'
                  : runInProgress ? 'Running' : 'Available';
  const jobs = status?.jobs || [];
  const enabledJobs = jobs.filter((job) => job.enabled && job.state === 'enabled').length;
  const activeRuns = (history.runs || []).filter((run) => ['queued', 'running'].includes(run.status)).length;
  const nextScheduledJob = jobs.filter((job) => job.enabled && job.next_run_at)
    .sort((left, right) => new Date(left.next_run_at) - new Date(right.next_run_at))[0];
  const historyStatuses = ['all', 'queued', 'running', 'completed', 'partially_completed', 'failed', 'cancelled', 'paused', 'awaiting_approval'];
  const filteredRuns = (history.runs || []).filter((run) => {
    if (historyFilter !== 'all' && run.status !== historyFilter) return false;
    const relatedJob = jobs.find((job) => String(job.id) === String(run.job_id));
    const query = historySearch.trim().toLocaleLowerCase();
    const fields = [relatedJob?.name, run.workflow_name, run.status, run.error_code,
      run.source_event_id ? 'event triggered' : 'scheduled or manual', run.result_summary?.workflow_status]
      .filter(Boolean).join(' ').toLocaleLowerCase();
    return !query || fields.includes(query);
  }).sort((left, right) => {
    const direction = historySort === 'newest' ? -1 : 1;
    return direction * (new Date(left.created_at || 0) - new Date(right.created_at || 0));
  });
  const historyPageSize = compact ? 5 : 10;
  const historyPageCount = Math.max(1, Math.ceil(filteredRuns.length / historyPageSize));
  const currentHistoryPage = Math.min(historyPage, historyPageCount);
  const visibleRuns = filteredRuns.slice((currentHistoryPage - 1) * historyPageSize, currentHistoryPage * historyPageSize);

  return (
    <section className={`panel agent-automation-panel${compact ? ' compact' : ''}`} aria-label="Agent automation">
      <div className="panel-header">
        <div><h3 className="panel-title">Automation</h3><p className="muted-text">Saved workflows and recent run status.</p></div>
        <span className={`badge ${workerReady ? 'badge-success' : 'badge-warning'}`}>{gateLabel}</span>
      </div>
      {error && <p role="alert" className="assistant-error">{error}</p>}
      {notice && <p role="status" className="assistant-status-message">{notice}</p>}
      <div className="automation-overview-grid" aria-label="Automation overview">
        <article className="automation-overview-card"><span>Background worker</span><strong>{status?.worker_enabled ? 'Running' : 'Off'}</strong></article>
        <article className="automation-overview-card"><span>Global engine</span><strong>{global.emergency_stopped ? 'Emergency stopped' : global.engine_enabled ? 'Open' : 'Paused'}</strong></article>
        <article className="automation-overview-card"><span>Organization policy</span><strong>{settings.emergency_stopped ? 'Emergency stopped' : settings.paused ? 'Paused' : settings.enabled ? 'Enabled' : 'Disabled'}</strong></article>
        <article className="automation-overview-card"><span>Enabled workflows</span><strong>{enabledJobs} of {jobs.length}</strong></article>
        <article className="automation-overview-card"><span>Active executions</span><strong>{activeRuns}</strong></article>
        <article className="automation-overview-card"><span>Next scheduled run</span><strong>{nextScheduledJob ? formatDateTime(nextScheduledJob.next_run_at, settings.timezone_name || timezoneName) : 'None scheduled'}</strong></article>
        <article className="automation-overview-card"><span>Daily execution budget</span><strong>{Number(settings.daily_execution_budget || 0)} runs</strong></article>
        <article className="automation-overview-card"><span>Provider reservations today</span><strong>{status?.provider_budget_ledger_enabled
          ? `${Number(status.provider_requests_reserved_today || 0)} / ${Number(settings.provider_request_budget || 0)}`
          : 'Not available'}</strong></article>
      </div>
      <p className="muted-text" role="note">
        {!status?.worker_enabled ? 'Background execution is turned off for this server.'
          : !global.engine_enabled || global.emergency_stopped ? 'The global automation switch is off.'
            : !settings.enabled || settings.paused || settings.emergency_stopped ? 'Your organization has paused automation.'
              : 'Automation is available under the saved organization policy.'}
      </p>
      {status?.can_manage_global && <div className="schedule-card-actions" aria-label="Global automation controls">
        {!global.emergency_stopped && global.engine_enabled && <button type="button" className="secondary-btn danger-outline-btn" disabled={Boolean(busy)} onClick={() => updateGlobalGate(true)}>Emergency stop</button>}
        {(global.emergency_stopped || !global.engine_enabled) && <button type="button" className="secondary-btn" disabled={Boolean(busy) || !status?.worker_enabled} onClick={() => updateGlobalGate(false)}>Open global gate</button>}
      </div>}
      <details className="automation-section" open>
        <summary>Configured workflows <span className="automation-section-count">{jobs.length}</span></summary>
      {jobs.length ? <div className="business-record-list automation-job-list">
        {jobs.map((job) => <article className="business-record automation-job-card" key={job.id}>
          <strong>{job.name}</strong>
          <span>{job.trigger_type === 'schedule' ? 'Scheduled workflow' : `Runs when ${String(job.event_type || 'an event').replaceAll('.', ' ')}`}
            {' · '}{String(job.state || 'configured').replaceAll('_', ' ')}</span>
          {job.trigger_type === 'schedule' && <span>Schedule: {job.schedule_config?.frequency || 'Schedule unavailable'}
            {job.schedule_config?.time_of_day ? ` at ${job.schedule_config.time_of_day}` : ''}
            {job.schedule_config?.frequency === 'once' ? ` · ${formatDateTime(job.schedule_config.run_at, job.schedule_config.timezone || timezoneName)}` : ''}
            {job.schedule_config?.frequency !== 'once' ? ` · ${job.schedule_config?.timezone || settings.timezone_name || timezoneName}` : ''}</span>}
          {job.next_run_at && <span>Next run: {formatDateTime(job.next_run_at, settings.timezone_name || timezoneName)}</span>}
          {job.last_run_at && <span>Last run: {formatDateTime(job.last_run_at, settings.timezone_name || timezoneName)}
            {job.last_run_status ? ` · ${String(job.last_run_status).replaceAll('_', ' ')}` : ''}</span>}
          <span>Limit: {job.max_runs_per_day || 1} run(s)/day · {job.retry_limit || 0} retries · {job.execution_timeout_seconds || 30}s max</span>
          {job.provider_request_budget > 0 && <span>Per-workflow provider request budget: {job.provider_request_budget}</span>}
          <div className="schedule-card-actions">
            {isAdmin && job.enabled && job.state === 'enabled'
              ? <button type="button" className="secondary-btn" disabled={Boolean(busy)} onClick={() => changeJob(job, 'pause')}>Pause</button>
              : isAdmin && (['paused', 'configured'].includes(job.state)
                || (job.state === 'disabled' && (job.trigger_type !== 'schedule' || job.schedule_config?.frequency !== 'once')))
                ? <button type="button" className="secondary-btn" disabled={!workerReady || Boolean(busy)} title={!workerReady ? `Blocked: ${gateLabel}` : undefined} onClick={() => changeJob(job, job.state === 'paused' ? 'resume' : 'enable')}>{job.state === 'paused' ? 'Resume' : 'Enable'}</button>
                : null}
            {isAdmin && <button type="button" className="secondary-btn" disabled={!workerReady || !job.enabled || Boolean(busy)} title={!workerReady ? `Blocked: ${gateLabel}` : undefined} onClick={() => runNow(job)}>Run now</button>}
            {isAdmin && job.trigger_type === 'schedule' && job.created_by === currentUser?.id
              && <button type="button" className="secondary-btn" disabled={Boolean(busy)} onClick={() => editJob(job)}>Edit</button>}
            {isAdmin && job.created_by === currentUser?.id && !['disabled', 'suspended'].includes(job.state)
              && <button type="button" className="secondary-btn danger-outline-btn" disabled={Boolean(busy)} onClick={() => changeJob(job, 'disable')}>Disable</button>}
          </div>
          {isAdmin && job.created_by !== currentUser?.id && <small className="muted-text">Only the Admin who created this workflow can edit its saved configuration.</small>}
          {isAdmin && !workerReady && job.enabled && <small className="muted-text">Run now is unavailable because {gateLabel.toLowerCase()}.</small>}
        </article>)}
      </div> : <p className="muted-text">No automation jobs have been configured.</p>}
      </details>
      {showConfiguration && isAdmin && <details className="automation-section automation-configuration-section">
        <summary>Configuration and permissions</summary>
        <div className="agent-automation-configuration">
        <form className="panel" onSubmit={saveActionPolicy}>
          <h4>Action access and approval</h4>
          <label htmlFor="automation-action-id">Registered action</label>
          <select id="automation-action-id" value={selectedActionId} onChange={(event) => setSelectedActionId(event.target.value)}>
            {actionCatalog.map((action) => <option value={action.action_id} key={action.action_id}>
              {action.name}{action.available ? '' : ' (unavailable)'}
            </option>)}
          </select>
          {selectedAction && <>
            <p className="muted-text">{selectedAction.description}</p>
            <label><input type="checkbox" checked={actionPolicyEnabled} disabled={!selectedAction.available}
              onChange={(event) => setActionPolicyEnabled(event.target.checked)} /> Enable this action under organization policy</label>
            <label htmlFor="automation-action-mode">Execution approval</label>
            <select id="automation-action-mode" value={actionExecutionMode} onChange={(event) => {
              const nextMode = event.target.value;
              setActionExecutionMode(nextMode);
              if (nextMode === 'automatic' && selectedAction.standing_automatic_eligible) setActionAllowedRole('admin');
            }}>
              <option value="disabled">Disabled</option>
              <option value="approval_required">Require authorized approval</option>
              <option value="automatic" disabled={
                selectedAction.standing_automatic_eligible
                  ? false
                  : selectedAction.category !== 'read_only_retrieval' || selectedAction.external_side_effect
              }>
                {selectedAction.standing_automatic_eligible
                  ? 'Automatic (Admin-approved routine action)'
                  : 'Automatic (verified read-only only)'}
              </option>
            </select>
            <label htmlFor="automation-action-role">Allowed role</label>
            <select id="automation-action-role" value={actionExecutionMode === 'automatic' && selectedAction.standing_automatic_eligible ? 'admin' : actionAllowedRole}
              disabled={actionExecutionMode === 'automatic' && selectedAction.standing_automatic_eligible}
              onChange={(event) => setActionAllowedRole(event.target.value)}>
              {(actionExecutionMode === 'automatic' && selectedAction.standing_automatic_eligible
                ? ['admin'] : (selectedAction.allowed_roles || [])).map((role) => <option value={role} key={role}>{role.replaceAll('_', ' ')}</option>)}
            </select>
            {actionPolicyEnabled && actionExecutionMode === 'approval_required' && <>
              <label htmlFor="automation-action-approver">Approver role</label>
              <select id="automation-action-approver" value={actionApproverRole} onChange={(event) => setActionApproverRole(event.target.value)}>
                <option value="admin">Admin</option><option value="team_manager">Team Manager</option>
              </select>
            </>}
            {!selectedAction.available && <p className="muted-text">This action has no verified handler and cannot be enabled.</p>}
          </>}
          {actionPolicyError && <p role="alert" className="assistant-error">{actionPolicyError}</p>}
          <p className="muted-text">The server rechecks permissions, policy version and availability. Sensitive commercial actions and external communication always require their separate approvals.</p>
          <button type="submit" className="secondary-btn" disabled={Boolean(busy) || !selectedAction || !actionAllowedRole}>
            Save action policy
          </button>
        </form>
        <form className="panel" onSubmit={saveOrganizationSettings}>
          <h4>Organization automation policy</h4>
          <label><input type="checkbox" checked={organizationEnabled} onChange={(event) => setOrganizationEnabled(event.target.checked)} /> Allow configured workflows when all server and global gates are open</label>
          <label htmlFor="automation-daily-budget">Daily execution budget</label>
          <input id="automation-daily-budget" type="number" min="0" max="1000" value={dailyBudget} onChange={(event) => setDailyBudget(event.target.value)} />
          <label htmlFor="automation-concurrency">Maximum concurrent internal runs</label>
          <input id="automation-concurrency" type="number" min="1" max="10" value={maxConcurrentRuns} onChange={(event) => setMaxConcurrentRuns(event.target.value)} />
          <label htmlFor="automation-timezone">Time zone</label>
          <input id="automation-timezone" value={timezoneName} maxLength={100} onChange={(event) => setTimezoneName(event.target.value)} />
          <label><input type="checkbox" checked={quietHoursEnabled} onChange={(event) => setQuietHoursEnabled(event.target.checked)} /> Hold automation during quiet hours</label>
          {quietHoursEnabled && <div className="form-row">
            <div><label htmlFor="automation-quiet-start">Quiet hours start</label><input id="automation-quiet-start" type="time" value={quietHoursStart} onChange={(event) => setQuietHoursStart(event.target.value)} required /></div>
            <div><label htmlFor="automation-quiet-end">Quiet hours end</label><input id="automation-quiet-end" type="time" value={quietHoursEnd} onChange={(event) => setQuietHoursEnd(event.target.value)} required /></div>
          </div>}
          <label htmlFor="automation-provider-request-budget">Daily ScraperAPI request budget</label>
          <input id="automation-provider-request-budget" type="number" min="0" max="1000"
            value={providerRequestBudget} onChange={(event) => setProviderRequestBudget(event.target.value)} />
          {status?.provider_budget_ledger_enabled
            ? <p className="muted-text">Requests reserved today: {status.provider_requests_reserved_today ?? 0} of {status.settings?.provider_request_budget ?? 0}. The reservation covers the configured page limit and bounded retries.</p>
            : <p className="muted-text">Scheduled Truelancer retrieval stays stopped until the provider-budget ledger and its server gate are activated.</p>}
          <button type="submit" className="primary-btn" disabled={Boolean(busy)}>Save organization policy</button>
        </form>
        <section className="panel" aria-label="Existing business configuration">
          <h4>Existing business configuration</h4>
          {configurationLoadErrors.length > 0 && <p className="muted-text" role="status">Some settings could not be loaded: {configurationLoadErrors.join(', ')}. Retry after the underlying service is available.</p>}
          <div className="business-record-list">
            <article className="business-record"><strong>Discovery sources</strong><span>{truelancerProfile
              ? (truelancerProfile.compliance?.allows_automated_discovery
                ? 'The owner authorizes bounded public retrieval through ScraperAPI. Provider configuration and the server discovery flag still control access.'
                : 'Truelancer automated discovery is disabled by its platform compliance capability. Manual review remains available.')
              : 'Source capabilities are unavailable; no discovery source can be enabled here.'}</span></article>
            <article className="business-record"><strong>Qualification criteria</strong><span>{qualificationConfiguration
              ? `Organization configuration v${qualificationConfiguration.version ?? 'unknown'} · ${qualificationConfiguration.enabled ? 'enabled' : 'disabled'} · criteria and scoring remain managed by the existing qualification service.`
              : 'No readable organization qualification configuration was returned. This panel does not create or enable one.'}</span><a href="/projects/qualified">Review qualification</a></article>
            <article className="business-record"><strong>Assignment capacity</strong><span>{Array.isArray(domainConfiguration.workforce)
              ? `${workforceRows.length} active employee(s); ${availableEmployees} available; ${workforceLoad} assigned against capacity ${workforceCapacity}. Eligibility and round-robin assignment use the existing team service.`
              : 'Workforce settings are unavailable. Assignment capacity cannot be changed from this panel.'}</span><a href="/settings/team">Manage team capacity</a></article>
            <article className="business-record"><strong>Approved communication templates</strong><span>{Array.isArray(domainConfiguration.templates)
              ? `${activeTemplates.length} active template(s)${templateChannels.length ? ` · channels: ${templateChannels.join(', ')}` : ''}. External dispatch remains disabled.`
              : 'Templates are unavailable. No communication capability is enabled by this panel.'}</span><a href="/projects/communications">Manage templates</a></article>
            <article className="business-record"><strong>Reporting and delivery</strong><span>Scheduled summaries are stored as internal workflow jobs. Delivery preference is in-app only; email and client delivery are not configured.</span></article>
            <article className="business-record"><strong>Follow-up stop conditions</strong><span>Reply, decline, opt-out, closed or inactive opportunity, unavailable/unverified contact, and organization/opportunity pause stop follow-ups. External dispatch is disabled.</span></article>
          </div>
        </section>
        <form className="panel" onSubmit={loadFollowUpConfiguration}>
          <h4>Per-opportunity follow-up settings</h4>
          <label htmlFor="follow-up-config-project">Opportunity ID</label>
          <input id="follow-up-config-project" value={followUpProjectId} onChange={(event) => { setFollowUpProjectId(event.target.value); setFollowUpConfigLoaded(false); }} required maxLength={200} />
          <button type="submit" className="secondary-btn" disabled={Boolean(busy) || !followUpProjectId.trim()}>Load saved settings</button>
          {followUpConfigLoaded && <div className="business-record-list">
            <label><input type="checkbox" checked={followUpEnabled} onChange={(event) => setFollowUpEnabled(event.target.checked)} /> Follow-up policy enabled for this opportunity</label>
            <label htmlFor="follow-up-config-intervals">Intervals (hours, comma separated)</label>
            <input id="follow-up-config-intervals" value={followUpIntervals} onChange={(event) => setFollowUpIntervals(event.target.value)} required />
            <label htmlFor="follow-up-config-retries">Maximum retries</label>
            <input id="follow-up-config-retries" type="number" min="0" max="20" value={followUpMaxRetries} onChange={(event) => setFollowUpMaxRetries(event.target.value)} required />
            <p className="muted-text">This saves the existing manual follow-up policy for this opportunity. It does not send messages or enable unattended execution.</p>
            <button type="button" className="primary-btn" disabled={Boolean(busy)} onClick={saveFollowUpConfiguration}>Save follow-up settings</button>
          </div>}
        </form>
        <form className="panel" onSubmit={saveScheduledJob}>
          <h4>{editingJob ? 'Edit saved workflow' : 'Configure an internal scheduled workflow'}</h4>
          {editingJob && <p className="muted-text">Editing preserves the current enabled state. Saving changes does not run the workflow.</p>}
          <label htmlFor="automation-workflow-template">Workflow type</label>
          <select id="automation-workflow-template" value={workflowTemplate} onChange={(event) => {
            const selected = workflowTemplates.find(([id]) => id === event.target.value);
            setWorkflowTemplate(event.target.value);
            if (selected) setJobInstruction(selected[2]);
          }}>
            {workflowTemplates.map(([id, title]) => <option value={id} key={id}>{title}</option>)}
          </select>
          <label htmlFor="automation-job-frequency">Schedule frequency</label>
          <select id="automation-job-frequency" value={jobFrequency} onChange={(event) => setJobFrequency(event.target.value)}>
            <option value="once">One time</option><option value="daily">Daily</option><option value="weekly">Weekly</option><option value="monthly">Monthly</option>
          </select>
          {jobFrequency === 'once' ? <>
            <label htmlFor="automation-job-run-at">Run once at</label>
            <input id="automation-job-run-at" type="datetime-local" value={oneTimeDateTime} onChange={(event) => setOneTimeDateTime(event.target.value)} required />
            <p className="muted-text">The selected time uses the organization time zone: {timezoneName}. The workflow remains disabled until an authorized Admin enables it.</p>
          </> : <>
          {jobFrequency === 'weekly' && <><label htmlFor="automation-job-weekday">Weekday</label><select id="automation-job-weekday" value={jobWeekday} onChange={(event) => setJobWeekday(event.target.value)}>{['Monday', 'Tuesday', 'Wednesday', 'Thursday', 'Friday', 'Saturday', 'Sunday'].map((day, index) => <option key={day} value={index}>{day}</option>)}</select></>}
          {jobFrequency === 'monthly' && <><label htmlFor="automation-job-monthday">Day of month</label><input id="automation-job-monthday" type="number" min="1" max="31" value={jobDayOfMonth} onChange={(event) => setJobDayOfMonth(event.target.value)} /></>}
          <label htmlFor="automation-job-time">Run time ({timezoneName})</label>
          <input id="automation-job-time" type="time" value={runTime} onChange={(event) => setRunTime(event.target.value)} required />
          </>}
          <label htmlFor="automation-job-name">Workflow name</label>
          <input id="automation-job-name" value={jobName} maxLength={120} onChange={(event) => setJobName(event.target.value)} required />
          <label htmlFor="automation-job-instruction">What should it prepare?</label>
          <textarea id="automation-job-instruction" value={jobInstruction} maxLength={4000} onChange={(event) => setJobInstruction(event.target.value)} required rows={3} />
          {!editingJob && <p className="muted-text">New workflows are saved disabled. External communication and provider actions stay restricted by the backend action registry.</p>}
          <div className="form-actions">
            <button type="submit" className="secondary-btn" disabled={Boolean(busy)}>{editingJob ? 'Save workflow changes' : 'Save disabled workflow'}</button>
            {editingJob && <button type="button" className="secondary-btn" disabled={Boolean(busy)} onClick={resetJobEditor}>Cancel editing</button>}
          </div>
        </form>
        </div>
      </details>}
      <details className="automation-section" open={history.runs?.length > 0}>
        <summary>Execution history <span className="automation-section-count">{history.runs?.length || 0}</span></summary>
        {history.runs?.length ? <>
          <div className="filters-grid-advanced automation-history-filters">
            <div className="form-group"><label htmlFor="automation-history-search">Search run history</label><input id="automation-history-search" type="search" value={historySearch} onChange={(event) => { setHistorySearch(event.target.value); setHistoryPage(1); }} placeholder="Workflow or status" /></div>
            <div className="form-group"><label htmlFor="automation-history-status">Status</label><select id="automation-history-status" value={historyFilter} onChange={(event) => { setHistoryFilter(event.target.value); setHistoryPage(1); }}>{historyStatuses.map((value) => <option key={value} value={value}>{value === 'all' ? 'All statuses' : value.replaceAll('_', ' ')}</option>)}</select></div>
            <div className="form-group"><label htmlFor="automation-history-sort">Sort by</label><select id="automation-history-sort" value={historySort} onChange={(event) => setHistorySort(event.target.value)}><option value="newest">Newest first</option><option value="oldest">Oldest first</option></select></div>
          </div>
          <div className="business-record-list automation-run-list">
          {visibleRuns.map((run) => {
            const relatedJob = jobs.find((job) => String(job.id) === String(run.job_id));
            const timestamp = run.created_at ? new Date(run.created_at).toLocaleString() : '';
            const duration = runDuration(run);
            const expanded = Boolean(expandedRuns[run.id]);
            return <article className="business-record automation-run-card" key={run.id}>
              <div className="automation-run-copy">
                <strong>{relatedJob?.name || run.workflow_name || 'Workflow run'}</strong>
                <span className={`badge automation-run-status status-${String(run.status || 'unknown').toLowerCase()}`}>{String(run.status || 'unknown').replaceAll('_', ' ')}</span>
                {timestamp && <time dateTime={run.created_at}>{timestamp}</time>}
                <span>{run.source_event_id ? 'Event-triggered run' : 'Scheduled or manually queued run'}</span>
                {run.scheduled_for && <span>Scheduled for {formatDateTime(run.scheduled_for, settings.timezone_name || timezoneName)}</span>}
                {run.result_summary?.completed_steps != null && <span>{run.result_summary.completed_steps} steps completed{run.result_summary.failed_steps != null ? ` · ${run.result_summary.failed_steps} failed` : ''}</span>}
                {duration && <span>Duration: {duration}</span>}
                {run.error_code && <span className="automation-run-error">Run did not complete. Reference: {String(run.error_code).replaceAll('_', ' ')}</span>}
              </div>
              <button type="button" className="secondary-btn" aria-expanded={expanded} onClick={() => setExpandedRuns((current) => ({ ...current, [run.id]: !current[run.id] }))}>{expanded ? 'Hide details' : 'View details'}</button>
              {expanded && <div className="automation-run-details">
                <span>Created: {formatDateTime(run.created_at, settings.timezone_name || timezoneName)}</span>
                <span>Started: {formatDateTime(run.started_at, settings.timezone_name || timezoneName)}</span>
                <span>Finished: {formatDateTime(run.completed_at, settings.timezone_name || timezoneName)}</span>
                <span>Attempts: {run.attempt_count ?? 'Not reported'}</span>
                {run.result_summary?.workflow_status && <span>Workflow result: {String(run.result_summary.workflow_status).replaceAll('_', ' ')}</span>}
                {run.error_code && <span>Failure reference: {String(run.error_code).replaceAll('_', ' ')}</span>}
              </div>}
              {isAdmin && ['queued', 'paused', 'awaiting_approval'].includes(run.status)
                && <button type="button" className="secondary-btn" disabled={Boolean(busy)} onClick={() => cancel(run)}>Cancel pending run</button>}
            </article>;
          })}
          </div>
          {filteredRuns.length === 0 && <p className="muted-text automation-empty">No runs match these filters.</p>}
          {historyPageCount > 1 && <nav className="pagination-controls" aria-label="Execution history pages"><button type="button" className="secondary-btn" disabled={currentHistoryPage <= 1} onClick={() => setHistoryPage((page) => Math.max(1, page - 1))}>Previous</button><span>Page {currentHistoryPage} of {historyPageCount}</span><button type="button" className="secondary-btn" disabled={currentHistoryPage >= historyPageCount} onClick={() => setHistoryPage((page) => Math.min(historyPageCount, page + 1))}>Next</button></nav>}
        </> : <p className="muted-text automation-empty">No workflow runs have been recorded.</p>}
      </details>
      <button type="button" className="secondary-btn" onClick={refresh} disabled={loading || Boolean(busy)}>Refresh status</button>
    </section>
  );
}
