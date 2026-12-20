import React, { useCallback, useEffect, useMemo, useState } from 'react';
import { LoadingState, StatusBanner } from '../components/FeedbackStates';

function display(value) {
  if (value === null || value === undefined || value === '') return 'Not provided';
  if (Array.isArray(value)) return value.length ? value.join(', ') : 'Not provided';
  return String(value);
}

function qualificationLabel(row) {
  const value = display(row?.qualification_status);
  if (["approved", "rejected"].includes(String(row?.qualification_status || "").toLowerCase())
      && row?.qualification_persistence_status !== "saved") {
    return `${value} (screening only)`;
  }
  return value;
}

function intakePayload(row) {
  return row && row.payload && typeof row.payload === 'object' ? row.payload : {};
}

export default function DiscoveredIntakePage({ api, demoMode = false, refreshKey = 0, currentUser = null }) {
  const [items, setItems] = useState([]);
  const [status, setStatus] = useState('loading');
  const [error, setError] = useState('');
  const [search, setSearch] = useState('');
  const [relevance, setRelevance] = useState('all');
  const [eligibility, setEligibility] = useState('all');
  const [qualification, setQualification] = useState('all');
  const [source, setSource] = useState('all');
  const [projectType, setProjectType] = useState('all');
  const [technology, setTechnology] = useState('all');
  const [budget, setBudget] = useState('');
  const [manualTitle, setManualTitle] = useState('');
  const [manualUrl, setManualUrl] = useState('');
  const [manualDescription, setManualDescription] = useState('');
  const [manualBusy, setManualBusy] = useState(false);
  const [manualResult, setManualResult] = useState('');
  const [manualError, setManualError] = useState('');
  const [promotionBusy, setPromotionBusy] = useState(false);
  const [promotionResult, setPromotionResult] = useState(null);
  const [promotionError, setPromotionError] = useState('');

  const loadIntakes = useCallback(async () => {
    if (demoMode) {
      setItems([]);
      setStatus('success');
      setError('');
      return;
    }
    setStatus('loading');
    setError('');
    try {
      const response = await api.get('/platforms/intakes');
      if (!response || !Array.isArray(response.items)) {
        throw new Error('Unexpected response from /platforms/intakes.');
      }
      setItems(response.items);
      setStatus('success');
    } catch (err) {
      setError(err?.message || 'Unable to load private discovery intake.');
      setStatus('error');
    }
  }, [api, demoMode]);

  useEffect(() => { loadIntakes(); }, [loadIntakes, refreshKey]);

  const options = useMemo(() => {
    const sources = new Set();
    const types = new Set();
    const technologies = new Set();
    items.forEach((row) => {
      const payload = intakePayload(row);
      if (payload.source_name || payload.source_key) sources.add(payload.source_name || payload.source_key);
      if (payload.project_type) types.add(payload.project_type);
      const values = payload.required_technologies || payload.technologies;
      if (Array.isArray(values)) values.forEach((item) => item && technologies.add(String(item)));
    });
    return {
      sources: Array.from(sources).sort(),
      types: Array.from(types).sort(),
      technologies: Array.from(technologies).sort(),
    };
  }, [items]);

  const filteredItems = useMemo(() => {
    const query = search.trim().toLowerCase();
    return items.filter((row) => {
      const payload = intakePayload(row);
      const relevanceStatus = row.company_relevance?.status || 'pending';
      const technologies = payload.required_technologies || payload.technologies || [];
      const searchable = [payload.title, payload.description].filter(Boolean).join(' ').toLowerCase();
      if (query && !searchable.includes(query)) return false;
      if (relevance !== 'all' && relevanceStatus !== relevance) return false;
      if (eligibility !== 'all' && (row.eligibility_status || 'not_evaluated') !== eligibility) return false;
      if (qualification !== 'all' && (row.qualification_status || 'not_evaluated') !== qualification) return false;
      if (source !== 'all' && (payload.source_name || payload.source_key) !== source) return false;
      if (projectType !== 'all' && payload.project_type !== projectType) return false;
      if (technology !== 'all' && !technologies.includes(technology)) return false;
      if (budget.trim() && !String(payload.budget || '').toLowerCase().includes(budget.trim().toLowerCase())) return false;
      return true;
    });
  }, [items, search, relevance, eligibility, qualification, source, projectType, technology, budget]);

  const submitManualIntake = async (event) => {
    event.preventDefault();
    setManualBusy(true);
    setManualError('');
    setManualResult('');
    try {
      const response = await api.post('/platforms/truelancer/manual-ingest', {
        opportunities: [{
          title: manualTitle.trim(),
          original_url: manualUrl.trim(),
          description: manualDescription.trim() || null,
        }],
      });
      if (!response || !Array.isArray(response.manual_intake_ids) || response.review_status !== 'pending_review') {
        throw new Error('The backend did not confirm private intake persistence.');
      }
      setManualResult(`${response.manual_intake_ids.length} listing persisted to private review intake; ${response.skipped_invalid || 0} invalid listings skipped.`);
      setManualTitle('');
      setManualUrl('');
      setManualDescription('');
      await loadIntakes();
    } catch (err) {
      setManualError(err?.message || 'Unable to save private intake.');
    } finally {
      setManualBusy(false);
    }
  };

  const evaluatePromoted = async (association, intakeId) => {
    const response = await api.post(
      `/platforms/associations/${encodeURIComponent(association.id)}/qualification/evaluate`,
      { idempotency_key: `promotion-evaluate:${intakeId}` }
    );

    if (!response?.association?.id ||
        response.association.id !== association.id) {
      throw new Error('Qualification was not confirmed.');
    }

    setPromotionResult({
      association: response.association,
      intakeId,
      persisted: response.qualification_persisted === true,
      evaluated: true,
      evaluation: response.evaluation
    });
  };

  const promoteAndEvaluate = async (row) => {
    if (promotionBusy || !row.promotion_available) return;

    if (!window.confirm(
      'Link this reviewed public listing and evaluate it using company qualification criteria?'
    )) return;

    setPromotionBusy(true);
    setPromotionResult(null);
    setPromotionError('');

    let linked = false;

    try {
      const response = await api.post(
        `/platforms/intakes/${encodeURIComponent(row.id)}/promote`,
        { idempotency_key: `promote:${row.id}` }
      );

      if (!response?.association?.id ||
          response.review_status !== 'linked_to_canonical_project') {
        throw new Error('Opportunity linking was not confirmed.');
      }

      linked = true;

      setPromotionResult({
        association: response.association,
        intakeId: row.id,
        evaluated: false
      });

      await evaluatePromoted(response.association, row.id);

    } catch (err) {
      setPromotionError(
        (linked ? 'Listing linked; qualification not confirmed. ' : '') +
        (err?.message || 'Unable to complete review.')
      );
    } finally {
      if (linked) await loadIntakes();
      setPromotionBusy(false);
    }
  };

  const retryPromotionEvaluation = async () => {
    if (!promotionResult?.association?.id || promotionBusy) return;

    setPromotionBusy(true);
    setPromotionError('');

    try {
      await evaluatePromoted(
        promotionResult.association,
        promotionResult.intakeId
      );
    } catch (err) {
      setPromotionError(
        err?.message || 'Qualification not confirmed.'
      );
    } finally {
      setPromotionBusy(false);
    }
  };

  if (demoMode) {
    return (
      <section className="panel" aria-labelledby="discovered-intake-heading">
        <h2 id="discovered-intake-heading">Private discovery intake</h2>
        <p className="muted-text">Synthetic demo mode is isolated from persistent organization intake. No live discovery or hosted records are shown here.</p>
      </section>
    );
  }

  return (
    <div className="discovered-intake-page" data-testid="discovered-intake-page">
      {currentUser?.role === 'admin' && <section className="panel" aria-labelledby="manual-intake-heading">
        <h2 id="manual-intake-heading">Add a listing to private review</h2>
        <p className="muted-text">Manually submitted listings remain private for review. They are not automatically linked, qualified, or assigned.</p>
        <form onSubmit={submitManualIntake}>
          <div className="form-group"><label htmlFor="manual-intake-title">Project title</label><input id="manual-intake-title" value={manualTitle} onChange={(event) => setManualTitle(event.target.value)} required maxLength={300} /></div>
          <div className="form-group"><label htmlFor="manual-intake-url">Original listing URL</label><input id="manual-intake-url" type="url" value={manualUrl} onChange={(event) => setManualUrl(event.target.value)} required placeholder="https://www.truelancer.com/freelance-project/..." /></div>
          <div className="form-group"><label htmlFor="manual-intake-description">Description</label><textarea id="manual-intake-description" value={manualDescription} onChange={(event) => setManualDescription(event.target.value)} maxLength={12000} /></div>
          <button className="primary-btn" type="submit" disabled={manualBusy}>{manualBusy ? 'Saving private intake…' : 'Save to private review'}</button>
        </form>
        {manualResult && <p role="status">{manualResult}</p>}
        {manualError && <StatusBanner type="error" message={manualError} />}
      </section>}
      <section className="panel">
        <div className="panel-header">
          <div>
            <h2 id="discovered-intake-heading" className="panel-title">Private discovered listings</h2>
            <p className="muted-text">Automated discovery saves valid listings to private intake first. When the server gates and your active rubric allow it, eligible listings matching the requested filters are linked and qualified automatically. Incomplete or ineligible listings stay private and cannot be assigned.</p>
          </div>
          <div className="count-badge" aria-label={`${filteredItems.length} matching listings`}>
            {filteredItems.length} / {items.length}
          </div>
        </div>

        {promotionError && (
          <StatusBanner type="error" message={promotionError} />
        )}

        {promotionResult && (
          <div className="panel" role="status"
               style={{ marginBottom: '1rem' }}>

            <strong>Organization opportunity linked</strong>

            <p>
              {promotionResult.persisted
                ? 'Qualification saved.'
                : promotionResult.evaluated
                  ? 'Evaluation was not persisted.'
                  : 'Qualification not yet confirmed.'}
            </p>

            <p>
              Status: {display(promotionResult.association.qualifying_status)}
            </p>

            <p>
              Score: {display(promotionResult.association.qualification_score)}
            </p>

            <p>
              Priority: {display(
                promotionResult.evaluation?.qualification?.priority
              )}
            </p>

            {!promotionResult.persisted && (
              <button type="button"
                      className="secondary-btn"
                      disabled={promotionBusy}
                      onClick={retryPromotionEvaluation}>
                Retry evaluation
              </button>
            )}

            <a href="/projects/qualified">
              Open Qualified Leads
            </a>
          </div>
        )}

        <div className="discovered-filter-grid">
          <div className="form-group">
            <label htmlFor="intake-search">Search title and description</label>
            <input id="intake-search" value={search} onChange={(event) => setSearch(event.target.value)} />
          </div>
          <div className="form-group">
            <label htmlFor="intake-relevance">Company relevance</label>
            <select id="intake-relevance" value={relevance} onChange={(event) => setRelevance(event.target.value)}>
              <option value="all">All</option><option value="relevant">Relevant</option><option value="irrelevant">Irrelevant</option><option value="pending">Pending</option>
            </select>
          </div>
          <div className="form-group">
            <label htmlFor="intake-eligibility">Eligibility</label>
            <select id="intake-eligibility" value={eligibility} onChange={(event) => setEligibility(event.target.value)}>
              <option value="all">All</option><option value="eligible">Eligible</option><option value="ineligible">Ineligible</option><option value="pending">Pending</option><option value="not_evaluated">Not evaluated</option>
            </select>
          </div>
          <div className="form-group">
            <label htmlFor="intake-qualification">Commercial qualification</label>
            <select id="intake-qualification" value={qualification} onChange={(event) => setQualification(event.target.value)}>
              <option value="all">All</option><option value="approved">Approved</option><option value="rejected">Rejected</option><option value="pending">Pending</option><option value="not_evaluated">Not evaluated</option>
            </select>
          </div>
          <div className="form-group">
            <label htmlFor="intake-source">Source platform</label>
            <select id="intake-source" value={source} onChange={(event) => setSource(event.target.value)}>
              <option value="all">All sources</option>{options.sources.map((value) => <option key={value} value={value}>{value}</option>)}
            </select>
          </div>
          <div className="form-group">
            <label htmlFor="intake-type">Project type</label>
            <select id="intake-type" value={projectType} onChange={(event) => setProjectType(event.target.value)}>
              <option value="all">All types</option>{options.types.map((value) => <option key={value} value={value}>{value}</option>)}
            </select>
          </div>
          <div className="form-group">
            <label htmlFor="intake-technology">Technology</label>
            <select id="intake-technology" value={technology} onChange={(event) => setTechnology(event.target.value)}>
              <option value="all">All technologies</option>{options.technologies.map((value) => <option key={value} value={value}>{value}</option>)}
            </select>
          </div>
          <div className="form-group">
            <label htmlFor="intake-budget">Budget contains</label>
            <input id="intake-budget" value={budget} onChange={(event) => setBudget(event.target.value)} placeholder="Amount or currency" />
          </div>
        </div>

        {status === 'loading' && <LoadingState message="Loading private discovery intake…" />}
        {error && <StatusBanner type="error" message={error} />}
        {status === 'error' && <button type="button" className="secondary-btn" onClick={loadIntakes}>Retry</button>}
        {status === 'success' && filteredItems.length === 0 && (
          <div className="empty-state" role="status">
            <strong>{items.length ? 'No listings match these filters' : 'No pending private listings'}</strong>
            <p>{items.length ? 'Adjust the filters to see more discovered listings.' : 'Valid listings will appear here after authorized discovery is enabled.'}</p>
          </div>
        )}
        {status === 'success' && filteredItems.length > 0 && (
          <div className="discovered-intake-grid">
            {filteredItems.map((row) => {
              const payload = intakePayload(row);
              const relevanceResult = row.company_relevance || { status: 'pending', reasons: [] };
              return (
                <article className="panel discovered-intake-card" key={row.id}>
                  <div className="discovered-card-heading">
                    <h3>{display(payload.title)}</h3>
                    <span className={`status-pill status-${relevanceResult.status}`}>{relevanceResult.status}</span>
                  </div>
                  <p>{display(payload.description)}</p>
                  <dl>
                    <div><dt>Source</dt><dd>{display(payload.source_name || payload.source_key)}</dd></div>
                    <div><dt>Type / category</dt><dd>{display(payload.project_type || payload.category)}</dd></div>
                    <div><dt>Technologies</dt><dd>{display(payload.required_technologies || payload.technologies)}</dd></div>
                    <div><dt>Budget</dt><dd>{display(payload.budget)} {payload.currency || ''}</dd></div>
                    <div><dt>Deadline</dt><dd>{display(payload.deadline)}</dd></div>
                    <div><dt>Availability</dt><dd>{display(payload.availability)}</dd></div>
                    <div><dt>Eligibility</dt><dd>{display(row.eligibility_status)}</dd></div>
                    <div><dt>Commercial qualification</dt><dd>{qualificationLabel(row)}</dd></div>
                    <div><dt>Qualification score</dt><dd>
                      {row.qualification_score === null || row.qualification_score === undefined
                        ? (row.qualification_status === 'not_evaluated' ? 'Not evaluated' : 'Pending evidence')
                        : `${row.qualification_score}${row.qualification_persistence_status === 'saved' ? '' : ' (screening only)'}`}
                    </dd></div>
                    <div><dt>Priority</dt><dd>
                      {display(row.qualification_priority || row.qualification_evaluation?.qualification?.preliminary_priority_bands?.join(', '))}
                    </dd></div>
                    {row.preliminary_rank && <div><dt>Preliminary rank</dt><dd>#{row.preliminary_rank} by known-evidence score floor</dd></div>}
                  </dl>
                  {row.qualification_evaluation?.qualification?.missing_evidence?.length > 0 && (
                    <p className="muted-text" aria-label="Missing qualification evidence">
                      Preliminary ranking only. Evidence needed: {row.qualification_evaluation.qualification.missing_evidence.join(', ')}.
                      {row.qualification_evaluation.evidence_context?.preliminary_screening && (
                        <> Possible score range: {row.qualification_evaluation.evidence_context.preliminary_screening.minimum_possible_score}–{row.qualification_evaluation.evidence_context.preliminary_screening.maximum_possible_score}.</>
                      )}
                    </p>
                  )}
                  {relevanceResult.reasons?.map((reason) => <small className="muted-text" key={reason}>{reason}</small>)}
                  {payload.original_url && <a href={payload.original_url} target="_blank" rel="noreferrer">Open source listing</a>}
                  {currentUser?.role === 'admin'
                    && row.promotion_available === true && (
                    <button
                      type="button"
                      className="primary-btn"
                      disabled={promotionBusy}
                      onClick={() => promoteAndEvaluate(row)}
                    >
                      {promotionBusy
                        ? 'Processing...'
                        : 'Review & evaluate'}
                    </button>
                  )}
                  <p className="private-intake-note">Private review intake · not assignable</p>
                </article>
              );
            })}
          </div>
        )}
      </section>
    </div>
  );
}
