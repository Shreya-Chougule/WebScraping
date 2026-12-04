import React, { useMemo, useState } from 'react';
import { EmptyState, LoadingState, StatusBanner } from '../components/FeedbackStates';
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

/**
 * Qualified Leads & Commercial Score Explanations page.
 * Combines real backend projects + classifier `confidence_score`
 * with isolated mock commercial fit scoring (pending backend /qualifications API).
 */
export default function QualifiedLeadsPage({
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
