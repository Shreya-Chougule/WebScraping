import React, { useCallback, useEffect, useMemo, useState } from 'react';
import { EmptyState, LoadingState, StatusBanner } from '../components/FeedbackStates';
import useBusinessDataRefresh from '../hooks/useBusinessDataRefresh';
import {
  MOCK_QUALIFICATION_LABEL,
  QUALIFICATION_STATUS_OPTIONS,
  evaluateMockCommercialQualification,
} from '../mocks/qualificationMock';

const STATUS_BADGE_CLASS = {
  qualified: 'badge-success',
  needs_review: 'badge-warning',
  disqualified: 'badge-danger',
};

const QUALIFICATION_SERVICES = [
  ['web_development', 'Website and web application development'],
  ['mobile_applications', 'Mobile applications'],
  ['custom_software', 'Custom software and business systems'],
  ['saas_development', 'SaaS development'],
  ['ai_ml', 'AI and machine learning'],
  ['ui_ux', 'UI/UX design'],
];
const APPROVED_WEIGHTS = {
  service_fit: 25, technology_fit: 15, commercial_potential: 20,
  client_quality: 15, market_potential: 10, engagement_potential: 10, feasibility: 5,
};
const DEFAULT_RULES = {
  allowed_services: QUALIFICATION_SERVICES.map(([key]) => key),
  priority_bands: { high: 80, medium: 65, low: 50 },
  minimum_qualification_score: 65,
  minimum_description_chars: 40,
  reject_expired: true,
};

function qualificationRulesFor(configuration) {
  const rules = configuration?.mandatory_eligibility_rules || {};
  return {
    ...DEFAULT_RULES,
    ...rules,
    allowed_services: Array.isArray(rules.allowed_services) ? rules.allowed_services : [...DEFAULT_RULES.allowed_services],
    priority_bands: { ...DEFAULT_RULES.priority_bands, ...(rules.priority_bands || {}) },
  };
}

function PersistentQualifiedLeadsPage({ api, currentUser, onInspectProject }) {
  const [rows, setRows] = useState([]);
  const [configuration, setConfiguration] = useState(null);
  const [configurationWriteAvailable, setConfigurationWriteAvailable] = useState(false);
  const [editingConfiguration, setEditingConfiguration] = useState(false);
  const [configurationDraft, setConfigurationDraft] = useState(DEFAULT_RULES);
  const [configurationEnabledDraft, setConfigurationEnabledDraft] = useState(false);
  const [savingConfiguration, setSavingConfiguration] = useState(false);
  const [filter, setFilter] = useState('approved');
  const [search, setSearch] = useState('');
  const [selected, setSelected] = useState(null);
  const [history, setHistory] = useState([]);
  const [missing, setMissing] = useState([]);
  const [criterion, setCriterion] = useState('');
  const [score, setScore] = useState('');
  const [rationale, setRationale] = useState('');
  const [sourceType, setSourceType] = useState('manual_analysis');
  const [sourceReference, setSourceReference] = useState('');
  const [loading, setLoading] = useState(true);
  const [busy, setBusy] = useState(false);
  const [error, setError] = useState('');
  const [notice, setNotice] = useState('');

  const refresh = useCallback(async () => {
    setLoading(true);
    setError('');
    const statuses = ['approved', 'pending', 'rejected'];
    const results = await Promise.all(statuses.map(async (status) => {
      try {
        const result = await api.get(`/projects/search?qualifying_status=${status}&sort_by=qualification_score&limit=100`);
        if (!Array.isArray(result)) throw new Error('Unexpected response from /projects/search: expected an array.');
        return result;
      } catch (requestError) {
        throw requestError;
      }
    }));
    setRows(results.flat());
    if (currentUser?.role === 'admin') {
      try {
        const result = await api.get('/platforms/qualification/config');
        setConfiguration(result?.configuration || null);
        setConfigurationWriteAvailable(result?.configuration_write_available === true);
      } catch (requestError) {
        setConfiguration(null);
        setError(requestError?.message || 'Qualification configuration is unavailable.');
      }
    }
    setLoading(false);
  }, [api, currentUser?.role]);

  useEffect(() => { refresh().catch((requestError) => {
    setRows([]);
    setError(requestError?.message || 'Qualified opportunities are unavailable.');
    setLoading(false);
  }); }, [refresh]);
  useBusinessDataRefresh(refresh, ['projects', 'qualified', 'dashboard', 'discovery']);

  const visible = useMemo(() => rows.filter((row) => {
    if (filter !== 'all' && row.qualifying_status !== filter) return false;
    const query = search.trim().toLowerCase();
    return !query || `${row.title || ''} ${row.description || ''} ${row.project_type || ''}`.toLowerCase().includes(query);
  }), [rows, filter, search]);
  const pendingCount = rows.filter((row) => row.qualifying_status === 'pending').length;

  const loadHistory = async (row) => {
    setSelected(row);
    setError('');
    setNotice('');
    try {
      const result = await api.get(`/platforms/associations/${encodeURIComponent(row.id)}/qualification/history`);
      const entries = Array.isArray(result?.items) ? result.items : [];
      setHistory(entries);
      const latestState = entries[0]?.after_state || {};
      const decision = entries[0]?.decision || entries[0]?.result || latestState.decision || latestState.evaluation || latestState || {};
      const criterionResults = decision?.qualification?.criteria || {};
      const unknown = Array.isArray(decision?.qualification?.missing_evidence)
        ? decision.qualification.missing_evidence
        : Object.entries(criterionResults).filter(([, value]) => value?.score == null).map(([key]) => key);
      setMissing(unknown);
      setCriterion(unknown[0] || '');
    } catch (requestError) {
      setHistory([]);
      setMissing([]);
      setError(requestError?.message || 'Qualification history is unavailable.');
    }
  };

  const evaluate = async (row) => {
    setBusy(true); setError(''); setNotice('');
    try {
      const key = window.crypto?.randomUUID?.() || `qualification-${Date.now()}-${Math.random().toString(16).slice(2)}`;
      const result = await api.post(`/platforms/associations/${encodeURIComponent(row.id)}/qualification/evaluate`, { idempotency_key: key });
      setNotice(result?.qualification_persisted
        ? `Evaluation persisted at configuration version ${result.evaluation?.config_version || result.association?.qualification_config_version || 'verified'}.`
        : 'No active configuration is available. The opportunity remains pending review; no history was written.');
      await refresh();
      await loadHistory(row);
    } catch (requestError) {
      setError(requestError?.message || 'Qualification evaluation was not completed.');
    } finally { setBusy(false); }
  };

  const saveEvidence = async (event) => {
    event.preventDefault();
    if (!selected || !criterion) return;
    setBusy(true); setError(''); setNotice('');
    try {
      const key = window.crypto?.randomUUID?.() || `evidence-${Date.now()}-${Math.random().toString(16).slice(2)}`;
      const result = await api.post(`/platforms/associations/${encodeURIComponent(selected.id)}/qualification/evidence`, {
        idempotency_key: key,
        criteria: { [criterion]: { score: Number(score), rationale: rationale.trim(), source_type: sourceType, source_reference: sourceReference.trim() } },
      });
      setNotice(`Evidence recorded for ${criterion}; reviewer identity was derived by the backend.`);
      setScore(''); setRationale(''); setSourceReference('');
      await refresh();
      await loadHistory(selected);
      if (result?.reviewer_id) setNotice(`Evidence recorded for ${criterion}; reviewer identity was verified by the backend.`);
    } catch (requestError) {
      setError(requestError?.message || 'Evidence was not saved.');
    } finally { setBusy(false); }
  };

  const beginConfigurationEdit = () => {
    setConfigurationDraft(qualificationRulesFor(configuration));
    setConfigurationEnabledDraft(configuration?.enabled === true);
    setEditingConfiguration(true);
    setError('');
    setNotice('');
  };

  const saveConfiguration = async (event) => {
    event.preventDefault();
    if (!configurationWriteAvailable || currentUser?.role !== 'admin') return;
    if (!configurationDraft.allowed_services.length) {
      setError('Select at least one supported service.');
      return;
    }
    setSavingConfiguration(true);
    setError('');
    setNotice('');
    try {
      const idempotencyKey = window.crypto?.randomUUID?.()
        || `rubric-${Date.now()}-${Math.random().toString(16).slice(2)}`;
      const result = await api.put('/platforms/qualification/config', {
        expected_version: configuration?.version || 0,
        mandatory_eligibility_rules: configurationDraft,
        commercial_scoring_weights: APPROVED_WEIGHTS,
        enabled: configurationEnabledDraft,
        idempotency_key: idempotencyKey,
      });
      if (!result?.configuration || !Number.isInteger(result.configuration.version)) {
        throw new Error('The server did not confirm the saved qualification configuration.');
      }
      setConfiguration(result.configuration);
      setConfigurationWriteAvailable(true);
      setEditingConfiguration(false);
      setNotice(`Qualification criteria saved as version ${result.configuration.version}${result.configuration.enabled ? ' and enabled' : ' (disabled)'}.`);
    } catch (requestError) {
      setError(requestError?.message || 'Qualification criteria were not saved.');
    } finally {
      setSavingConfiguration(false);
    }
  };

  const admin = currentUser?.role === 'admin';
  return <div className="page-stack" data-testid="persistent-qualified-leads">
    <section className="panel">
      <div className="panel-header"><div><h2 className="panel-title">Qualified Leads</h2><p className="muted-text">Organization-associated opportunities from persistent storage. Only approved records are assignment-ready.</p></div>
        <button type="button" className="secondary-btn" onClick={refresh} disabled={loading || busy}>Refresh</button></div>
      <div className="filters-grid-advanced">
        <div className="form-group"><label htmlFor="qualified-status">Qualification status</label><select id="qualified-status" value={filter} onChange={(event) => setFilter(event.target.value)}><option value="approved">Approved</option><option value="pending">Pending review</option><option value="rejected">Rejected</option><option value="all">All</option></select></div>
        <div className="form-group"><label htmlFor="qualified-search">Search</label><input id="qualified-search" value={search} onChange={(event) => setSearch(event.target.value)} /></div>
      </div>
      {admin && <section className="business-record" aria-label="Qualification criteria">
        <div className="panel-header"><div><strong>Organization qualification criteria</strong>
          <p className="muted-text">{configuration?.enabled ? `Version ${configuration.version} is enabled.` : 'No enabled rubric is active. Opportunities remain pending until an Admin saves and enables a valid configuration.'}</p></div>
          {configurationWriteAvailable && <button type="button" className="secondary-btn" onClick={beginConfigurationEdit} disabled={editingConfiguration || savingConfiguration}>{configuration ? 'Edit criteria' : 'Configure criteria'}</button>}
        </div>
        {!configurationWriteAvailable && <p className="muted-text" role="status">Configuration writes are unavailable until the reviewed atomic qualification persistence gate is enabled.</p>}
        {configuration && <>
          <h4>Supported services</h4><ul>{(configuration.mandatory_eligibility_rules?.allowed_services || []).map((service) => <li key={service}>{QUALIFICATION_SERVICES.find(([key]) => key === service)?.[1] || service}</li>)}</ul>
          <p>Minimum score: {configuration.mandatory_eligibility_rules?.minimum_qualification_score ?? 'not configured'}/100 · Minimum description: {configuration.mandatory_eligibility_rules?.minimum_description_chars ?? 'not configured'} characters · Expired projects: rejected</p>
          <p>Priority bands: High {configuration.mandatory_eligibility_rules?.priority_bands?.high ?? '—'}+, Medium {configuration.mandatory_eligibility_rules?.priority_bands?.medium ?? '—'}+, Low {configuration.mandatory_eligibility_rules?.priority_bands?.low ?? '—'}+</p>
          <h4>Commercial scoring weights</h4><ul>{Object.entries(configuration.commercial_scoring_weights || {}).map(([name, weight]) => <li key={name}>{name.replaceAll('_', ' ')}: {weight} points</li>)}</ul>
        </>}
        {editingConfiguration && <form onSubmit={saveConfiguration} aria-label="Edit qualification criteria">
          <fieldset><legend>Services evaluated for this organization</legend>
            {QUALIFICATION_SERVICES.map(([key, label]) => <label key={key} className="checkbox-row"><input type="checkbox" checked={configurationDraft.allowed_services.includes(key)} onChange={(event) => setConfigurationDraft((current) => ({ ...current, allowed_services: event.target.checked ? [...current.allowed_services, key] : current.allowed_services.filter((value) => value !== key) }))} />{label}</label>)}
          </fieldset>
          <div className="filters-grid-advanced">
            <div className="form-group"><label htmlFor="qualification-minimum-score">Minimum qualification score</label><input id="qualification-minimum-score" type="number" min="0" max="100" required value={configurationDraft.minimum_qualification_score} onChange={(event) => setConfigurationDraft((current) => ({ ...current, minimum_qualification_score: Number(event.target.value) }))} /></div>
            <div className="form-group"><label htmlFor="qualification-minimum-description">Minimum description length</label><input id="qualification-minimum-description" type="number" min="20" max="12000" required value={configurationDraft.minimum_description_chars} onChange={(event) => setConfigurationDraft((current) => ({ ...current, minimum_description_chars: Number(event.target.value) }))} /></div>
            {['high', 'medium', 'low'].map((band) => <div className="form-group" key={band}><label htmlFor={`qualification-band-${band}`}>{band[0].toUpperCase() + band.slice(1)} priority threshold</label><input id={`qualification-band-${band}`} type="number" min="0" max="100" required value={configurationDraft.priority_bands[band]} onChange={(event) => setConfigurationDraft((current) => ({ ...current, priority_bands: { ...current.priority_bands, [band]: Number(event.target.value) } }))} /></div>)}
          </div>
          <label className="checkbox-row"><input type="checkbox" checked readOnly disabled />Expired, closed, cancelled, or awarded listings are ineligible.</label>
          <label className="checkbox-row"><input type="checkbox" checked={configurationEnabledDraft} onChange={(event) => setConfigurationEnabledDraft(event.target.checked)} />Enable this qualification rubric for this organization</label>
          <p className="muted-text">Commercial weights stay at the approved 100-point model. The server validates score bands, thresholds, version and organization authorization before saving.</p>
          <div className="business-module-actions"><button type="submit" className="primary-btn" disabled={savingConfiguration}>{savingConfiguration ? 'Saving criteria…' : 'Save criteria'}</button><button type="button" className="secondary-btn" onClick={() => setEditingConfiguration(false)} disabled={savingConfiguration}>Cancel</button></div>
        </form>}
      </section>}
      <StatusBanner type="error" message={error} /><StatusBanner type="success" message={notice} />
      {loading ? <LoadingState message="Loading organization opportunities..." /> : visible.length === 0 ? <EmptyState
        message={search.trim()
          ? 'No opportunities match your search in this status.'
          : filter === 'approved' && pendingCount > 0
            ? `No approved opportunities yet. ${pendingCount} ${pendingCount === 1 ? 'opportunity is' : 'opportunities are'} pending review.`
            : filter === 'approved'
              ? 'No approved opportunities are available yet.'
              : filter === 'pending'
                ? 'No opportunities are pending review.'
                : filter === 'rejected'
                  ? 'No rejected opportunities are available.'
                  : 'No organization opportunities are available yet.'}
        actionLabel={search.trim() ? 'Clear search' : filter === 'approved' && pendingCount > 0 ? 'Review pending opportunities' : undefined}
        onAction={search.trim() ? () => setSearch('') : filter === 'approved' && pendingCount > 0 ? () => setFilter('pending') : undefined}
      /> : <div className="business-record-list">{visible.map((row) => <article className="business-record" key={row.id}>
        <div><strong>{row.title || 'Untitled opportunity'}</strong><p className="muted-text">{row.eligibility_status || 'eligibility not evaluated'} · {row.qualifying_status || 'pending'} · {row.qualification_score == null ? 'score unavailable' : `${row.qualification_score}/100`} · config {row.qualification_config_version || '—'}</p><p>{row.qualification_reason || 'No qualification explanation is available yet.'}</p></div>
        <div className="business-module-actions"><button type="button" className="secondary-btn" onClick={() => onInspectProject?.(row)}>Details</button><button type="button" className="secondary-btn" onClick={() => loadHistory(row)}>History</button>{admin && <button type="button" className="primary-btn" disabled={busy || !configuration?.enabled} onClick={() => evaluate(row)}>Evaluate</button>}</div>
      </article>)}</div>}
    </section>
    {admin && selected && <section className="panel" aria-label="Qualification evidence review">
      <h3>Evidence review · {selected.title || selected.id}</h3>
      <p className="muted-text">Manual evidence is limited to currently unknown criteria, requires a cited source and rationale, and is recorded with the authenticated reviewer. It cannot override eligibility.</p>
      {missing.length > 0 ? <form onSubmit={saveEvidence} className="business-module-actions">
        <div className="form-group"><label htmlFor="evidence-criterion">Unknown criterion</label><select id="evidence-criterion" value={criterion} onChange={(event) => setCriterion(event.target.value)}>{missing.map((name) => <option key={name} value={name}>{name}</option>)}</select></div>
        <div className="form-group"><label htmlFor="evidence-score">Evidence score (0–100)</label><input id="evidence-score" type="number" min="0" max="100" step="1" required value={score} onChange={(event) => setScore(event.target.value)} /></div>
        <div className="form-group"><label htmlFor="evidence-rationale">Rationale (at least 20 characters)</label><textarea id="evidence-rationale" minLength="20" maxLength="1000" required value={rationale} onChange={(event) => setRationale(event.target.value)} /></div>
        <div className="form-group"><label htmlFor="evidence-source-type">Evidence source</label><select id="evidence-source-type" value={sourceType} onChange={(event) => setSourceType(event.target.value)}>{['source_listing','approved_knowledge','platform_profile','client_history','market_research','scope_review','commercial_review','manual_analysis'].map((value) => <option key={value}>{value}</option>)}</select></div>
        <div className="form-group"><label htmlFor="evidence-source-reference">Source reference</label><input id="evidence-source-reference" minLength="3" maxLength="300" required value={sourceReference} onChange={(event) => setSourceReference(event.target.value)} /></div>
        <button type="submit" className="primary-btn" disabled={busy || !configuration?.enabled || !rationale.trim() || !sourceReference.trim()}>{busy ? 'Saving…' : 'Record evidence'}</button>
      </form> : <p role="status">No unknown criterion is available for manual completion. Evaluate the opportunity first.</p>}
      <h4>Evaluation history</h4>{history.length ? <ol>{history.map((item, index) => <li key={item.id || `${item.created_at}-${index}`}>{item.created_at || 'Recorded'} · {item.qualification_status || item.decision?.qualification?.status || 'evaluation'} · config {item.config_version || item.configuration_version || '—'}</li>)}</ol> : <p className="muted-text">Load history to review persisted decisions.</p>}
    </section>}
  </div>;
}

/**
 * Production mode reads persisted organization qualification state. The
 * explicitly isolated demo component below owns all local mock scoring.
 */
function DemoQualifiedLeadsPage({
  projects,
  projectLoadStatus = 'success',
  projectLoadError = '',
  onRetryProjectLoad,
  sourceNameById,
  formatField,
  onInspectProject,
}) {
  const [statusFilter, setStatusFilter] = useState('All');
  const [searchQuery, setSearchQuery] = useState('');
  const [selectedLeadId, setSelectedLeadId] = useState(null);
  const [overrides, setOverrides] = useState({});
  const [noteDraft, setNoteDraft] = useState('');
  const [statusDraft, setStatusDraft] = useState('qualified');
  const [savedNote, setSavedNote] = useState(false);

  const evaluatedLeads = useMemo(() => {
    return (Array.isArray(projects) ? projects : []).map((project) => ({
      project,
      qualification: evaluateMockCommercialQualification(project, overrides[project.id]),
    }));
  }, [projects, overrides]);

  const filteredLeads = useMemo(() => {
    const q = searchQuery.trim().toLowerCase();
    return evaluatedLeads
      .filter(({ project, qualification }) => {
        if (statusFilter !== 'All' && qualification.status !== statusFilter) {
          return false;
        }
        if (!q) return true;
        const technologies = Array.isArray(project.required_technologies)
          ? project.required_technologies.join(' ')
          : project.required_technologies || '';
        return [project.title, project.client_name, project.category, project.location,
          project.description, project.project_type, technologies]
          .filter(Boolean).join(' ').toLowerCase().includes(q);
      })
      .sort((a, b) => b.qualification.commercialFitScore - a.qualification.commercialFitScore);
  }, [evaluatedLeads, statusFilter, searchQuery]);

  const selectedEntry = useMemo(() => {
    if (!filteredLeads.length) return null;
    if (selectedLeadId) {
      const found = evaluatedLeads.find((item) => item.project.id === selectedLeadId);
      if (found) return found;
    }
    return filteredLeads[0];
  }, [evaluatedLeads, filteredLeads, selectedLeadId]);

  const handleSelectLead = (entry) => {
    setSelectedLeadId(entry.project.id);
    setStatusDraft(entry.qualification.status);
    setNoteDraft(entry.qualification.reviewerNotes || '');
    setSavedNote(false);
  };

  const handleSaveDemoOverride = (event) => {
    event.preventDefault();
    if (!selectedEntry) return;
    const pid = selectedEntry.project.id;
    setOverrides((prev) => ({
      ...prev,
      [pid]: {
        status: statusDraft,
        reviewerNotes: noteDraft.trim(),
      },
    }));
    setSavedNote(true);
  };

  const counts = useMemo(() => {
    return evaluatedLeads.reduce(
      (acc, item) => {
        acc[item.qualification.status] = (acc[item.qualification.status] || 0) + 1;
        return acc;
      },
      { qualified: 0, needs_review: 0, disqualified: 0 }
    );
  }, [evaluatedLeads]);
  const projectDataAvailable = projectLoadStatus === 'success' || evaluatedLeads.length > 0;
  const fullProjectLoadFailed = projectLoadStatus === 'error';

  return (
    <div className="page-stack">
      <section className="panel" aria-label="Qualification Mock Notice">
        <div className="panel-header" style={{ marginBottom: 8 }}>
          <h3 className="panel-title">
            Commercial Qualification &amp; Score Explanations
          </h3>
          <span className="badge badge-warning">{MOCK_QUALIFICATION_LABEL}</span>
        </div>
        <p className="muted-text">
          <strong>Real Backend Data:</strong> Project listings and{' '}
          <code>confidence_score</code> (Python keyword relevance, <code>0.00–1.00</code>) come
          directly from the backend.{' '}
          <strong>Mock Layer:</strong> Commercial Fit Score (<code>0–100</code>), factor
          breakdowns, and qualification status overrides are temporary client-side demo logic
          until the backend <code>/qualifications</code> contract is implemented.
        </p>
      </section>

      {projectLoadStatus === 'loading' && evaluatedLeads.length > 0 && (
        <p className="muted-text" role="status">Refreshing the complete project list; currently showing previously loaded data.</p>
      )}
      {fullProjectLoadFailed && (
        <section className="panel" aria-label="Full project list status">
          <StatusBanner
            type="error"
            message={evaluatedLeads.length > 0
              ? `${projectLoadError} Showing previously loaded project data, which may be stale.`
              : projectLoadError}
          />
          <button type="button" className="secondary-btn" onClick={onRetryProjectLoad}>
            Retry full project list
          </button>
        </section>
      )}

      <section className="stats-grid" aria-label="Qualification summary">
        <div className="stat-card">
          <p>Real Projects Evaluated</p>
          <h2>{projectDataAvailable ? evaluatedLeads.length : '—'}</h2>
        </div>
        <div className="stat-card">
          <p>Qualified (Mock Preview)</p>
          <h2>{projectDataAvailable ? counts.qualified : '—'}</h2>
        </div>
        <div className="stat-card">
          <p>Needs Review (Mock Preview)</p>
          <h2>{projectDataAvailable ? counts.needs_review : '—'}</h2>
        </div>
        <div className="stat-card">
          <p>Disqualified (Mock Preview)</p>
          <h2>{projectDataAvailable ? counts.disqualified : '—'}</h2>
        </div>
      </section>

      <div className="scheduler-layout">
        <section className="panel" aria-label="Leads Qualification List">
          <div className="panel-header">
            <h3 className="panel-title">
              Evaluated Opportunities
              <span className="count-badge">{filteredLeads.length}</span>
            </h3>
          </div>

          <div className="filters-grid-advanced" style={{ marginBottom: 16 }}>
            <div className="form-group">
              <label htmlFor="qualSearch">Search Leads</label>
              <input
                id="qualSearch"
                type="text"
                placeholder="Title, client, category, location, technology..."
                value={searchQuery}
                onChange={(e) => setSearchQuery(e.target.value)}
              />
            </div>

            <div className="form-group">
              <label htmlFor="qualStatusFilter">Qualification Status (Mock)</label>
              <select
                id="qualStatusFilter"
                value={statusFilter}
                onChange={(e) => setStatusFilter(e.target.value)}
              >
                <option value="All">All Statuses</option>
                {QUALIFICATION_STATUS_OPTIONS.map((opt) => (
                  <option key={opt.value} value={opt.value}>
                    {opt.label}
                  </option>
                ))}
              </select>
            </div>
          </div>

          {(projectLoadStatus === 'not_loaded' || projectLoadStatus === 'loading') && evaluatedLeads.length === 0 ? (
            <LoadingState message="Loading project opportunities..." />
          ) : fullProjectLoadFailed && evaluatedLeads.length === 0 ? null : !projectDataAvailable ? (
            <LoadingState message="Loading project opportunities..." />
          ) : filteredLeads.length === 0 ? (
            <EmptyState
              message="No projects match the current qualification filters."
              actionLabel={searchQuery || statusFilter !== 'All' ? 'Reset Filters' : undefined}
              onAction={
                searchQuery || statusFilter !== 'All'
                  ? () => {
                      setSearchQuery('');
                      setStatusFilter('All');
                    }
                  : undefined
              }
            />
          ) : (
            <div className="schedule-cards">
              {filteredLeads.map((entry) => {
                const { project, qualification } = entry;
                const isSelected = selectedEntry?.project.id === project.id;
                return (
                  <article
                    key={project.id}
                    className="schedule-card"
                    style={
                      isSelected ? { borderColor: 'var(--accent-primary)' } : undefined
                    }
                  >
                    <div className="panel-header" style={{ marginBottom: 0 }}>
                      <div>
                        <strong>{formatField(project.title)}</strong>
                        <p className="muted-text" style={{ fontSize: '0.8rem' }}>
                          {(project.source_id && sourceNameById[project.source_id]) || 'Source'} ·{' '}
                          {formatField(project.category)}
                        </p>
                      </div>
                      <span
                        className={`badge ${STATUS_BADGE_CLASS[qualification.status] || 'badge-neutral'}`}
                      >
                        {qualification.status.replace('_', ' ')}
                      </span>
                    </div>

                    <div className="detail-grid">
                      <div className="detail-item">
                        <span>Keyword Classifier Confidence (Backend)</span>
                        <strong>
                          {project.confidence_score != null
                            ? Number(project.confidence_score).toFixed(2)
                            : 'Not scored'}
                        </strong>
                      </div>
                      <div className="detail-item">
                        <span>Commercial Fit Score (Mock Demo)</span>
                        <strong>{qualification.commercialFitScore} / 100 · {qualification.tier}</strong>
                      </div>
                    </div>
                    <div className="qualification-score-track" role="progressbar" aria-label={`Demo commercial fit score for ${project.title}`} aria-valuemin="0" aria-valuemax="100" aria-valuenow={qualification.commercialFitScore}>
                      <span style={{ width: `${qualification.commercialFitScore}%` }} />
                    </div>

                    <div className="schedule-card-actions">
                      <button
                        type="button"
                        className="secondary-btn"
                        onClick={() => handleSelectLead(entry)}
                      >
                        Explain Score
                      </button>
                      {typeof onInspectProject === 'function' && (
                        <button
                          type="button"
                          className="secondary-btn"
                          onClick={() => onInspectProject(project)}
                        >
                          Project Details
                        </button>
                      )}
                    </div>
                  </article>
                );
              })}
            </div>
          )}
        </section>

        <aside className="panel" aria-label="Commercial Score Explanation">
          <div className="panel-header">
            <h3 className="panel-title">Score Explanation</h3>
            <span className="badge badge-warning">Mock Breakdown</span>
          </div>

          {!selectedEntry ? (
            <EmptyState message="Select a project opportunity to inspect its score breakdown." />
          ) : (
            <div style={{ display: 'flex', flexDirection: 'column', gap: 14 }}>
              <div>
                <h4>{formatField(selectedEntry.project.title)}</h4>
                <p className="muted-text" style={{ fontSize: '0.82rem', marginTop: 4 }}>
                  Client: {formatField(selectedEntry.project.client_name)} · Budget:{' '}
                  {selectedEntry.project.budget
                    ? `${selectedEntry.project.budget} ${selectedEntry.project.currency || ''}`.trim()
                    : 'Not specified'}
                </p>
              </div>

              <div className="detail-grid">
                <div className="detail-item">
                  <span>Keyword Classifier Confidence (Real)</span>
                  <strong>
                    {selectedEntry.project.confidence_score != null
                      ? Number(selectedEntry.project.confidence_score).toFixed(2)
                      : 'Not specified'}
                  </strong>
                </div>
                <div className="detail-item">
                  <span>Commercial Fit Score (Demo / Mock)</span>
                  <strong>{selectedEntry.qualification.commercialFitScore} / 100 · {selectedEntry.qualification.tier}</strong>
                </div>
              </div>
              <div className="qualification-score-track" role="progressbar" aria-label="Demo commercial fit score" aria-valuemin="0" aria-valuemax="100" aria-valuenow={selectedEntry.qualification.commercialFitScore}>
                <span style={{ width: `${selectedEntry.qualification.commercialFitScore}%` }} />
              </div>

              <div className="source-list">
                {selectedEntry.qualification.factors.map((factor) => (
                  <div className="source-item" key={factor.key} style={{ alignItems: 'flex-start', gap: 12 }}>
                    <div>
                      <strong>{factor.label}</strong>
                      <p className="muted-text" style={{ fontSize: '0.8rem', marginTop: 2 }}>
                        {factor.explanation}
                      </p>
                    </div>
                    <span className="count-badge">
                      {factor.points >= 0 ? `+${factor.points}` : factor.points}
                      {factor.maxPoints > 0 ? `/${factor.maxPoints}` : ''}
                    </span>
                  </div>
                ))}
              </div>

              <form onSubmit={handleSaveDemoOverride}>
                <div className="form-group">
                  <label htmlFor="overrideQualStatus">
                    Demo Qualification Decision (Local Only)
                  </label>
                  <select
                    id="overrideQualStatus"
                    value={statusDraft}
                    onChange={(e) => setStatusDraft(e.target.value)}
                  >
                    {QUALIFICATION_STATUS_OPTIONS.map((opt) => (
                      <option key={opt.value} value={opt.value}>
                        {opt.label}
                      </option>
                    ))}
                  </select>
                </div>

                <div className="form-group">
                  <label htmlFor="overrideQualNotes">Reviewer Notes (Local Demo)</label>
                  <textarea
                    id="overrideQualNotes"
                    placeholder="Record why this lead is qualified or needs follow-up..."
                    value={noteDraft}
                    maxLength={1000}
                    onChange={(e) => { setNoteDraft(e.target.value); setSavedNote(false); }}
                  />
                  <small className="muted-text">{noteDraft.length}/1000 characters · Stored in this page session only.</small>
                </div>

                <button type="submit" className="submit-btn">
                  Save Demo Decision
                </button>
                {savedNote && <p role="status" className="muted-text">Demo decision and reviewer note saved in this session only.</p>}
              </form>
            </div>
          )}
        </aside>
      </div>
    </div>
  );
}

export default function QualifiedLeadsPage(props) {
  if (props.demoMode === false) {
    return <PersistentQualifiedLeadsPage api={props.api} currentUser={props.currentUser} onInspectProject={props.onInspectProject} />;
  }
  return <DemoQualifiedLeadsPage {...props} />;
}
