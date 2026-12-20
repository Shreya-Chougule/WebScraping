import React, { useCallback, useEffect, useState } from 'react';
import { EmptyState, LoadingState, StatusBanner } from '../components/FeedbackStates';
import KeyboardScrollableTable from '../components/KeyboardScrollableTable';
import AgentAutomationPanel from '../components/AgentAutomationPanel';
import useBusinessDataRefresh from '../hooks/useBusinessDataRefresh';
import { expectArrayResponse } from '../services/responseValidation';

/**
 * Automation Settings page integrating:
 * - Bounded Truelancer discovery controls (POST /platforms/truelancer/discover)
 * - Sources create, update, and active/inactive toggle (GET/POST/PATCH /sources)
 * - Classification Keywords CRUD (GET/POST/PATCH/DELETE /keywords)
 */
function DemoAutomationSettingsPage({
  api,
  isAdmin,
  fetchingTruelancer,
  lastFetchResult,
  fetchError,
  onDismissFetchError,
  onManualFetch,
  liveDiscoveryEnabled = false,
  liveDiscoveryReason = '',
  onSourcesChanged,
  onOpenScheduler,
  schedulerStatus,
  schedulerStatusLoading,
  schedulerStatusError,
  schedulesUnavailable,
  demoMode = false,
  formatTimestamp,
}) {
  const [bannerError, setBannerError] = useState('');
  const [bannerSuccess, setBannerSuccess] = useState('');

  // Bounded discovery request options.
  const [manualMaxPages, setManualMaxPages] = useState(3);
  const [manualTechnology, setManualTechnology] = useState('');
  const [manualMinimumBudget, setManualMinimumBudget] = useState('');
  const [manualMaximumBudget, setManualMaximumBudget] = useState('');
  const [manualBudgetCurrency, setManualBudgetCurrency] = useState('INR');

  // Sources State (includes both active and inactive sources)
  const [allSources, setAllSources] = useState([]);
  const [sourcesLoading, setSourcesLoading] = useState(false);
  const [sourcesLoadError, setSourcesLoadError] = useState('');
  const [savingSource, setSavingSource] = useState(false);
  const [editingSourceId, setEditingSourceId] = useState(null);
  const [sourceName, setSourceName] = useState('');
  const [sourceBaseUrl, setSourceBaseUrl] = useState('');
  const [sourceScrapingType, setSourceScrapingType] = useState('HTML');
  const [sourceFreqMinutes, setSourceFreqMinutes] = useState('');
  const [sourceStartUrl, setSourceStartUrl] = useState('');
  const [sourceIsActive, setSourceIsActive] = useState(true);

  // Keywords State
  const [keywords, setKeywords] = useState([]);
  const [keywordsLoading, setKeywordsLoading] = useState(false);
  const [keywordsLoadError, setKeywordsLoadError] = useState('');
  const [savingKeyword, setSavingKeyword] = useState(false);
  const [editingKeywordId, setEditingKeywordId] = useState(null);
  const [keywordPhrase, setKeywordPhrase] = useState('');
  const [keywordCategory, setKeywordCategory] = useState('');
  const [keywordIsActive, setKeywordIsActive] = useState(true);
  const [keywordFilter, setKeywordFilter] = useState('');

  const loadSources = useCallback(async () => {
    setSourcesLoading(true);
    setSourcesLoadError('');
    try {
      const data = await api.get('/sources');
      setAllSources(expectArrayResponse(data, '/sources'));
    } catch (err) {
      console.error('Error loading sources:', err);
      setSourcesLoadError(err.message || 'Unable to load sources.');
    } finally {
      setSourcesLoading(false);
    }
  }, [api]);

  const loadKeywords = useCallback(async () => {
    setKeywordsLoading(true);
    setKeywordsLoadError('');
    try {
      const data = await api.get('/keywords');
      setKeywords(expectArrayResponse(data, '/keywords'));
    } catch (err) {
      console.error('Error loading keywords:', err);
      setKeywordsLoadError(err.message || 'Unable to load keywords.');
    } finally {
      setKeywordsLoading(false);
    }
  }, [api]);

  useEffect(() => {
    loadSources();
    loadKeywords();
  }, [loadSources, loadKeywords]);

  // Manual Fetch Handler with Backend-Supported Options
  const handleConfiguredManualFetch = async (event) => {
    event.preventDefault();
    if (demoMode) {
      await onManualFetch({});
      return;
    }
    await onManualFetch({
      query: 'public freelance listings',
      max_pages: Number(manualMaxPages),
      technology: manualTechnology.trim() || null,
      minimum_budget: manualMinimumBudget,
      maximum_budget: manualMaximumBudget,
      budget_currency: manualMinimumBudget || manualMaximumBudget ? manualBudgetCurrency : null,
    });
  };

  // Source Form Helpers
  const resetSourceForm = () => {
    if (!isAdmin) return;
    setEditingSourceId(null);
    setSourceName('');
    setSourceBaseUrl('');
    setSourceScrapingType('HTML');
    setSourceFreqMinutes('');
    setSourceStartUrl('');
    setSourceIsActive(true);
  };

  const handleEditSource = (src) => {
    if (!isAdmin) return;
    setEditingSourceId(src.id);
    setSourceName(src.name || '');
    setSourceBaseUrl(src.base_url || '');
    setSourceScrapingType(src.scraping_type || '');
    setSourceFreqMinutes(src.frequency_minutes != null ? String(src.frequency_minutes) : '');
    setSourceStartUrl(src.scraping_rules?.start_url || '');
    setSourceIsActive(src.is_active !== false);
    setBannerError('');
    setBannerSuccess('');
  };

  const handleSaveSource = async (event) => {
    if (!isAdmin) return;
    event.preventDefault();
    setSavingSource(true);
    setBannerError('');
    setBannerSuccess('');

    const trimmedName = sourceName.trim();
    const trimmedUrl = sourceBaseUrl.trim();
    const trimmedType = sourceScrapingType.trim();
    const trimmedStartUrl = sourceStartUrl.trim();
    const parsedFreq = sourceFreqMinutes.trim() ? Number(sourceFreqMinutes) : null;

    const existingSource = editingSourceId
      ? allSources.find((s) => s.id === editingSourceId)
      : null;

    let scrapingRules = existingSource?.scraping_rules
      ? { ...existingSource.scraping_rules }
      : undefined;

    if (trimmedStartUrl) {
      scrapingRules = { ...(scrapingRules || {}), start_url: trimmedStartUrl };
    } else if (scrapingRules && 'start_url' in scrapingRules) {
      delete scrapingRules.start_url;
    }

    const payload = {
      name: trimmedName,
      base_url: trimmedUrl,
      scraping_type: trimmedType || null,
      frequency_minutes: parsedFreq,
      is_active: sourceIsActive,
      ...(scrapingRules !== undefined ? { scraping_rules: scrapingRules } : {}),
    };

    try {
      if (editingSourceId) {
        await api.patch(`/sources/${editingSourceId}`, payload);
        setBannerSuccess(`Source "${trimmedName}" updated.`);
      } else {
        await api.post('/sources', payload);
        setBannerSuccess(`Source "${trimmedName}" created.`);
      }

      resetSourceForm();
      await loadSources();
      if (typeof onSourcesChanged === 'function') {
        await onSourcesChanged();
      }
    } catch (err) {
      console.error('Error saving source:', err);
      setBannerError(err.message || 'Unable to save source.');
    } finally {
      setSavingSource(false);
    }
  };

  const handleToggleSourceActive = async (src) => {
    if (!isAdmin) return;
    setBannerError('');
    setBannerSuccess('');
    const nextActive = src.is_active === false;
    try {
      await api.patch(`/sources/${src.id}`, { is_active: nextActive });
      setBannerSuccess(
        `Source "${src.name}" ${nextActive ? 'activated' : 'deactivated'}.`
      );
      await loadSources();
      if (typeof onSourcesChanged === 'function') {
        await onSourcesChanged();
      }
    } catch (err) {
      console.error('Error toggling source status:', err);
      setBannerError(err.message || 'Unable to update source status.');
    }
  };

  // Keyword Form Helpers
  const resetKeywordForm = () => {
    if (!isAdmin) return;
    setEditingKeywordId(null);
    setKeywordPhrase('');
    setKeywordCategory('');
    setKeywordIsActive(true);
  };

  const handleEditKeyword = (kw) => {
    if (!isAdmin) return;
    setEditingKeywordId(kw.id);
    setKeywordPhrase(kw.keyword || kw.phrase || '');
    setKeywordCategory(kw.category || '');
    setKeywordIsActive(kw.is_active !== false);
    setBannerError('');
    setBannerSuccess('');
  };

  const handleSaveKeyword = async (event) => {
    if (!isAdmin) return;
    event.preventDefault();
    setSavingKeyword(true);
    setBannerError('');
    setBannerSuccess('');

    const trimmedKeyword = keywordPhrase.trim();
    const trimmedCategory = keywordCategory.trim();

    const payload = {
      keyword: trimmedKeyword,
      category: trimmedCategory || null,
      is_active: keywordIsActive,
    };

    try {
      if (editingKeywordId) {
        await api.patch(`/keywords/${editingKeywordId}`, payload);
        setBannerSuccess(`Keyword "${trimmedKeyword}" updated.`);
      } else {
        await api.post('/keywords', payload);
        setBannerSuccess(`Keyword "${trimmedKeyword}" added.`);
      }

      resetKeywordForm();
      await loadKeywords();
    } catch (err) {
      console.error('Error saving keyword:', err);
      setBannerError(err.message || 'Unable to save keyword.');
    } finally {
      setSavingKeyword(false);
    }
  };

  const handleToggleKeywordActive = async (kw) => {
    if (!isAdmin) return;
    setBannerError('');
    setBannerSuccess('');
    const nextActive = kw.is_active === false;
    try {
      await api.patch(`/keywords/${kw.id}`, { is_active: nextActive });
      setBannerSuccess(
        `Keyword "${kw.keyword || kw.phrase}" ${nextActive ? 'enabled' : 'disabled'}.`
      );
      await loadKeywords();
    } catch (err) {
      console.error('Error toggling keyword:', err);
      setBannerError(err.message || 'Unable to update keyword status.');
    }
  };

  const handleDeleteKeyword = async (kw) => {
    if (!isAdmin) return;
    const label = kw.keyword || kw.phrase;
    if (!window.confirm(`Delete classification keyword "${label}"?`)) return;

    setBannerError('');
    setBannerSuccess('');
    try {
      await api.del(`/keywords/${kw.id}`);
      if (editingKeywordId === kw.id) {
        resetKeywordForm();
      }
      setBannerSuccess(`Keyword "${label}" deleted.`);
      await loadKeywords();
    } catch (err) {
      console.error('Error deleting keyword:', err);
      setBannerError(err.message || 'Unable to delete keyword.');
    }
  };

  const normalizedFilter = keywordFilter.trim().toLowerCase();
  const filteredKeywords = keywords.filter((kw) => {
    if (!normalizedFilter) return true;
    const text = (kw.keyword || kw.phrase || '').toLowerCase();
    const cat = (kw.category || '').toLowerCase();
    return text.includes(normalizedFilter) || cat.includes(normalizedFilter);
  });

  return (
    <div className="page-stack">
      <StatusBanner
        type="error"
        message={bannerError}
        onDismiss={() => setBannerError('')}
      />
      <StatusBanner
        type="success"
        message={bannerSuccess}
        onDismiss={() => setBannerSuccess('')}
      />

      <section className="panel automation-scheduler-card" aria-label="Recurring schedule automation">
        <div>
          <div className="panel-header automation-scheduler-heading">
            <h3 className="panel-title">Recurring Schedule Automation</h3>
            {schedulerStatusLoading ? (
              <span className="badge badge-info">Checking status...</span>
            ) : schedulerStatusError ? (
              <span className="badge badge-warning">Status unavailable</span>
            ) : (
              <span className={`badge ${schedulerStatus?.scheduler_enabled ? 'badge-success' : 'badge-warning'}`}>
                {schedulerStatus?.scheduler_enabled ? 'Automation enabled' : 'Automation disabled'}
              </span>
            )}
          </div>
          <p className="muted-text">
            {demoMode
              ? 'Scheduling is disabled in the local demo; no background jobs are started.'
              : 'Configure recurring scraping schedules in the Scheduler. Schedule timezone defaults to Asia/Kolkata.'}
          </p>
          {schedulerStatusError && <p className="error-text" role="alert">{schedulerStatusError}</p>}
          {schedulesUnavailable && (
            <p className="scheduler-migration-note" role="status">
              Saved schedules are unavailable because persistent schedule storage is not initialized on the backend.
            </p>
          )}
        </div>
        <button type="button" className="secondary-btn" onClick={onOpenScheduler} disabled={demoMode}>
          {demoMode ? 'Scheduler unavailable in demo' : 'Open Scheduler'}
        </button>
      </section>

      {!isAdmin && (
        <section className="panel" role="note" aria-label="Automation read-only access">
          <p className="muted-text">
            {demoMode
              ? 'Read-only access: an administrator is required to run the local synthetic discovery fixture.'
              : 'Read-only access: an administrator role is required to create or manage sources and classification keywords. You can still review their configuration and run the permitted manual fetch.'}
          </p>
        </section>
      )}

      {demoMode && <section className="panel" role="note"><p className="muted-text">Demo configuration is read-only. Sources and classifier keywords are fixtures; live scraping and recurring automation are disabled.</p></section>}

      {/* Section 1: Manual Fetch Options */}
      <section className="panel" aria-label="Manual Fetch Configuration">
        <div className="panel-header">
          <div>
            <h3 className="panel-title">{demoMode ? 'Synthetic Discovery' : 'On-Demand Truelancer Fetch Options'}</h3>
            <p className="muted-text" style={{ marginTop: 4 }}>
              {demoMode
                ? 'Runs a local fixture through normalization and deduplication. No external platform or provider is contacted.'
              : <>Fetch a bounded set through ScraperAPI. Valid listings are saved to private intake first; technology and budget filters affect the result view only.</>}
            </p>
          </div>
        </div>

        <StatusBanner
          type="error"
          message={fetchError}
          onDismiss={onDismissFetchError}
          dismissLabel="Dismiss fetch error"
        />

        <form onSubmit={handleConfiguredManualFetch}>
          {!demoMode && <>
          <div className="filters-grid-advanced">
            <div className="form-group">
              <label htmlFor="manualTechnology">Technology filter</label>
              <input id="manualTechnology" value={manualTechnology} onChange={(event) => setManualTechnology(event.target.value)} maxLength={80} placeholder="e.g. React" />
            </div>
            <div className="form-group">
              <label htmlFor="manualMinimumBudget">Minimum budget</label>
              <input id="manualMinimumBudget" type="number" min="0" step="0.01" value={manualMinimumBudget} onChange={(event) => setManualMinimumBudget(event.target.value)} placeholder="Optional" />
            </div>
            <div className="form-group">
              <label htmlFor="manualMaximumBudget">Maximum budget</label>
              <input id="manualMaximumBudget" type="number" min="0" step="0.01" value={manualMaximumBudget} onChange={(event) => setManualMaximumBudget(event.target.value)} placeholder="Optional" />
            </div>
            <div className="form-group">
              <label htmlFor="manualBudgetCurrency">Budget currency</label>
              <select id="manualBudgetCurrency" value={manualBudgetCurrency} onChange={(event) => setManualBudgetCurrency(event.target.value)} disabled={!manualMinimumBudget && !manualMaximumBudget}>
                {['INR', 'USD', 'EUR', 'GBP', 'CAD', 'AUD'].map((currency) => <option key={currency} value={currency}>{currency}</option>)}
              </select>
            </div>
            <div className="form-group">
              <label htmlFor="manualMaxPages">Max Pages (1–3)</label>
              <input
                id="manualMaxPages"
                type="number"
                min="1"
                max="3"
                value={manualMaxPages}
                onChange={(e) => setManualMaxPages(e.target.value)}
                required
              />
            </div>
          </div>
          </>}

          <div style={{ display: 'flex', alignItems: 'center', gap: 12, marginTop: 8, flexWrap: 'wrap' }}>
            <button
              type="submit"
              className="primary-btn"
              disabled={fetchingTruelancer || !isAdmin || (!demoMode && !liveDiscoveryEnabled)}
            >
              {fetchingTruelancer ? (demoMode ? 'Running synthetic discovery...' : 'Running Truelancer discovery...') : (demoMode ? 'Run Synthetic Discovery' : (liveDiscoveryEnabled ? 'Run Truelancer Discovery' : 'Truelancer discovery disabled'))}
            </button>

            {!demoMode && !liveDiscoveryEnabled && <span className="muted-text" role="status">{liveDiscoveryReason || 'Discovery is disabled in the backend configuration; no request will be sent.'}</span>}

            {lastFetchResult && (
              <span className="muted-text">
                {demoMode
                  ? <>Last synthetic run: <strong>{lastFetchResult.status}</strong> — {lastFetchResult.records_found} found, {lastFetchResult.inserted} inserted</>
                  : <>Last discovery run: <strong>{lastFetchResult.run_status}</strong> — {lastFetchResult.records_persistence_succeeded} persisted or safely reused</>}
              </span>
            )}
          </div>
        </form>
      </section>

      {/* Section 2: Sources Configuration */}
      <div
        className="scheduler-layout"
        style={!isAdmin ? { gridTemplateColumns: '1fr' } : undefined}
      >
        {isAdmin && !demoMode && (
        <aside className="panel" aria-label="Source Form">
          <div className="panel-header">
            <h3 className="panel-title">
              {editingSourceId ? 'Edit Source' : 'Add Source'}
            </h3>
            {editingSourceId && (
              <button type="button" className="reset-btn" onClick={resetSourceForm}>
                Cancel
              </button>
            )}
          </div>

          <form onSubmit={handleSaveSource}>
            <div className="form-group">
              <label htmlFor="sourceName">Source Name *</label>
              <input
                id="sourceName"
                type="text"
                placeholder="e.g. Truelancer"
                value={sourceName}
                onChange={(e) => setSourceName(e.target.value)}
                required
              />
            </div>

            <div className="form-group">
              <label htmlFor="sourceBaseUrl">Base URL *</label>
              <input
                id="sourceBaseUrl"
                type="url"
                placeholder="https://www.truelancer.com"
                value={sourceBaseUrl}
                onChange={(e) => setSourceBaseUrl(e.target.value)}
                required
              />
            </div>

            <div className="form-group">
              <label htmlFor="sourceScrapingType">Scraping Type</label>
              <input
                id="sourceScrapingType"
                type="text"
                placeholder="HTML, RSS, API..."
                value={sourceScrapingType}
                onChange={(e) => setSourceScrapingType(e.target.value)}
              />
            </div>

            <div className="form-group">
              <label htmlFor="sourceFreqMinutes">Frequency (Minutes)</label>
              <input
                id="sourceFreqMinutes"
                type="number"
                min="1"
                placeholder="e.g. 60"
                value={sourceFreqMinutes}
                onChange={(e) => setSourceFreqMinutes(e.target.value)}
              />
            </div>

            <div className="form-group">
              <label htmlFor="sourceStartUrl">Start URL Rule (Optional)</label>
              <input
                id="sourceStartUrl"
                type="url"
                placeholder="https://www.truelancer.com/freelance-jobs"
                value={sourceStartUrl}
                onChange={(e) => setSourceStartUrl(e.target.value)}
              />
            </div>

            <div className="form-group">
              <label style={{ display: 'flex', alignItems: 'center', gap: 8 }}>
                <input
                  type="checkbox"
                  checked={sourceIsActive}
                  onChange={(e) => setSourceIsActive(e.target.checked)}
                />
                Source Active
              </label>
            </div>

            <button type="submit" className="submit-btn" disabled={savingSource}>
              {savingSource
                ? 'Saving Source...'
                : editingSourceId
                  ? 'Update Source'
                  : 'Create Source'}
            </button>
          </form>
        </aside>
        )}

        <section className="panel" aria-label="Configured Sources Management">
          <div className="panel-header">
            <h3 className="panel-title">
              Configured Sources
              <span className="count-badge">{allSources.length}</span>
            </h3>
            <button
              type="button"
              className="secondary-btn"
              onClick={loadSources}
              disabled={sourcesLoading}
            >
              {sourcesLoading ? 'Refreshing...' : 'Refresh Sources'}
            </button>
          </div>

          {sourcesLoadError && (
            <StatusBanner
              type="error"
              message={allSources.length ? `${sourcesLoadError} Previously loaded sources are retained and may be stale.` : sourcesLoadError}
            />
          )}
          {sourcesLoading && allSources.length === 0 ? (
            <LoadingState message="Loading configured sources..." />
          ) : sourcesLoadError && allSources.length === 0 ? (
            <div>
              <button type="button" className="secondary-btn" onClick={loadSources} disabled={sourcesLoading}>
                {sourcesLoading ? 'Retrying...' : 'Retry sources'}
              </button>
            </div>
          ) : allSources.length === 0 ? (
            <EmptyState message="No sources configured in the database yet." />
          ) : (
            <div className="schedule-cards">
              {allSources.map((src) => {
                const active = src.is_active !== false;
                return (
                  <article className="schedule-card" key={src.id}>
                    <div className="panel-header" style={{ marginBottom: 0 }}>
                      <div>
                        <strong>{src.name}</strong>
                        <p className="muted-text" style={{ fontSize: '0.82rem' }}>
                          {src.base_url}
                        </p>
                      </div>
                      <span className={`badge ${active ? 'badge-success' : 'badge-neutral'}`}>
                        {active ? 'Active' : 'Inactive'}
                      </span>
                    </div>

                    <div className="project-meta-list">
                      <p>
                        <strong>Scraping Type:</strong> {src.scraping_type || 'Not specified'}
                      </p>
                      <p>
                        <strong>Frequency:</strong>{' '}
                        {src.frequency_minutes ? `${src.frequency_minutes} mins` : 'On-demand'}
                      </p>
                      {src.scraping_rules?.start_url && (
                        <p>
                          <strong>Start URL:</strong> {src.scraping_rules.start_url}
                        </p>
                      )}
                    </div>

                    {isAdmin && !demoMode && <div className="schedule-card-actions">
                      <button
                        type="button"
                        className="secondary-btn"
                        onClick={() => handleToggleSourceActive(src)}
                      >
                        {active ? 'Deactivate' : 'Activate'}
                      </button>
                      <button
                        type="button"
                        className="secondary-btn"
                        onClick={() => handleEditSource(src)}
                      >
                        Edit Source
                      </button>
                    </div>}
                  </article>
                );
              })}
            </div>
          )}
        </section>
      </div>

      {/* Section 3: Classification Keywords CRUD */}
      <div
        className="scheduler-layout"
        style={!isAdmin ? { gridTemplateColumns: '1fr' } : undefined}
      >
        {isAdmin && !demoMode && (
        <aside className="panel" aria-label="Keyword Form">
          <div className="panel-header">
            <h3 className="panel-title">
              {editingKeywordId ? 'Edit Keyword' : 'Add Classification Keyword'}
            </h3>
            {editingKeywordId && (
              <button type="button" className="reset-btn" onClick={resetKeywordForm}>
                Cancel
              </button>
            )}
          </div>

          <p className="muted-text" style={{ marginBottom: 14 }}>
            Keywords are used by the Python keyword-classification system to evaluate and
            categorize scraped freelance projects.
          </p>

          <form onSubmit={handleSaveKeyword}>
            <div className="form-group">
              <label htmlFor="keywordPhrase">Keyword Phrase *</label>
              <input
                id="keywordPhrase"
                type="text"
                placeholder="e.g. FastAPI, React Native, Next.js"
                value={keywordPhrase}
                onChange={(e) => setKeywordPhrase(e.target.value)}
                required
              />
            </div>

            <div className="form-group">
              <label htmlFor="keywordCategory">Category</label>
              <input
                id="keywordCategory"
                type="text"
                placeholder="e.g. Web Development, Mobile App"
                value={keywordCategory}
                onChange={(e) => setKeywordCategory(e.target.value)}
              />
            </div>

            <div className="form-group">
              <label style={{ display: 'flex', alignItems: 'center', gap: 8 }}>
                <input
                  type="checkbox"
                  checked={keywordIsActive}
                  onChange={(e) => setKeywordIsActive(e.target.checked)}
                />
                Keyword Active
              </label>
            </div>

            <button type="submit" className="submit-btn" disabled={savingKeyword}>
              {savingKeyword
                ? 'Saving Keyword...'
                : editingKeywordId
                  ? 'Update Keyword'
                  : 'Add Keyword'}
            </button>
          </form>
        </aside>
        )}

        <section className="panel" aria-label="Classification Keywords List">
          <div className="panel-header">
            <h3 className="panel-title">
              Classification Keywords
              <span className="count-badge">{filteredKeywords.length}</span>
            </h3>
            <button
              type="button"
              className="secondary-btn"
              onClick={loadKeywords}
              disabled={keywordsLoading}
            >
              {keywordsLoading ? 'Refreshing...' : 'Refresh Keywords'}
            </button>
          </div>

          <div className="form-group" style={{ maxWidth: 360 }}>
            <label htmlFor="keywordSearchFilter">Filter Keywords</label>
            <input
              id="keywordSearchFilter"
              type="text"
              placeholder="Search keyword or category..."
              value={keywordFilter}
              onChange={(e) => setKeywordFilter(e.target.value)}
            />
          </div>

          {keywordsLoadError && (
            <StatusBanner
              type="error"
              message={keywords.length ? `${keywordsLoadError} Previously loaded keywords are retained and may be stale.` : keywordsLoadError}
            />
          )}
          {keywordsLoading && keywords.length === 0 ? (
            <LoadingState message="Loading classification keywords..." />
          ) : keywordsLoadError && keywords.length === 0 ? (
            <div>
              <button type="button" className="secondary-btn" onClick={loadKeywords} disabled={keywordsLoading}>
                {keywordsLoading ? 'Retrying...' : 'Retry keywords'}
              </button>
            </div>
          ) : filteredKeywords.length === 0 ? (
            <EmptyState
              message={
                keywords.length === 0
                  ? 'No classification keywords configured yet.'
                  : 'No keywords match your filter.'
              }
              actionLabel={keywordFilter ? 'Clear Search' : undefined}
              onAction={keywordFilter ? () => setKeywordFilter('') : undefined}
            />
          ) : (
            <KeyboardScrollableTable label="Classification keywords table; horizontally scroll to view all columns">
              <table className="data-table">
                <thead>
                  <tr>
                    <th scope="col">Keyword</th>
                    <th scope="col">Category</th>
                    <th scope="col">Status</th>
                    <th scope="col">Created</th>
                        {isAdmin && !demoMode && <th scope="col">Actions</th>}
                  </tr>
                </thead>
                <tbody>
                  {filteredKeywords.map((kw) => {
                    const phrase = kw.keyword || kw.phrase;
                    const active = kw.is_active !== false;
                    return (
                      <tr key={kw.id}>
                        <td><strong>{phrase}</strong></td>
                        <td>{kw.category || 'Uncategorized'}</td>
                        <td>
                          <span className={`badge ${active ? 'badge-success' : 'badge-neutral'}`}>
                            {active ? 'Active' : 'Inactive'}
                          </span>
                        </td>
                        <td>{formatTimestamp(kw.created_at)}</td>
                        {isAdmin && !demoMode && <td>
                          <div className="schedule-card-actions">
                            <button
                              type="button"
                              className="secondary-btn"
                              onClick={() => handleToggleKeywordActive(kw)}
                            >
                              {active ? 'Disable' : 'Enable'}
                            </button>
                            <button
                              type="button"
                              className="secondary-btn"
                              onClick={() => handleEditKeyword(kw)}
                            >
                              Edit
                            </button>
                            <button
                              type="button"
                              className="delete-btn"
                              onClick={() => handleDeleteKeyword(kw)}
                            >
                              Delete
                            </button>
                          </div>
                        </td>
                        }
                      </tr>
                    );
                  })}
                </tbody>
              </table>
            </KeyboardScrollableTable>
          )}
        </section>
      </div>
    </div>
  );
}

export default function AutomationSettingsPage(props) {
  if (props.demoMode) return <DemoAutomationSettingsPage {...props} />;
  return <IntegratedAutomationSettingsPage {...props} />;
}

function IntegratedAutomationSettingsPage(props) {
  const { onRefreshSchedules, onSourcesChanged } = props;
  const [technology, setTechnology] = useState('');
  const [minimumBudget, setMinimumBudget] = useState('');
  const [maximumBudget, setMaximumBudget] = useState('');
  const [currency, setCurrency] = useState('INR');
  const [pages, setPages] = useState(1);
  const [validationError, setValidationError] = useState('');
  const maxPages = Number.isInteger(props.liveDiscoveryMaxPages)
    ? Math.min(3, Math.max(1, props.liveDiscoveryMaxPages)) : 1;
  useEffect(() => setPages((value) => Math.min(value, maxPages)), [maxPages]);
  const refreshDiscoverySettings = useCallback(() => Promise.all([
    onSourcesChanged?.(), onRefreshSchedules?.(),
  ]), [onSourcesChanged, onRefreshSchedules]);
  useBusinessDataRefresh(refreshDiscoverySettings, ['discovery', 'sources', 'automation', 'scheduler']);

  const submitDiscovery = (event) => {
    event.preventDefault();
    setValidationError('');
    const minimum = minimumBudget === '' ? null : Number(minimumBudget);
    const maximum = maximumBudget === '' ? null : Number(maximumBudget);
    if ((minimum !== null && !Number.isFinite(minimum)) || (maximum !== null && !Number.isFinite(maximum))) {
      setValidationError('Enter a valid numeric budget.');
      return;
    }
    if (minimum !== null && maximum !== null && minimum > maximum) {
      setValidationError('Minimum budget cannot exceed maximum budget.');
      return;
    }
    props.onManualFetch?.({
      query: 'public freelance listings',
      max_pages: Math.min(maxPages, Math.max(1, Number(pages) || 1)),
      technology: technology.trim() || null,
      minimum_budget: minimum,
      maximum_budget: maximum,
      budget_currency: minimum !== null || maximum !== null ? currency : null,
    });
  };

  const role = props.currentUser?.role || props.role || (props.isAdmin ? 'admin' : 'viewer');
  const isAdmin = role === 'admin';
  const enabled = props.liveDiscoveryEnabled === true;
  return <section className="page-stack" data-testid="production-automation-status">
    <section className="panel" aria-labelledby="integrated-discovery-heading">
      <div className="panel-header">
        <div><h2 className="panel-title" id="integrated-discovery-heading">Truelancer discovery</h2>
          <p className="muted-text">The owner has authorized bounded public retrieval through ScraperAPI. Every valid listing is saved to private intake before these display filters are applied.</p></div>
        <span className={`badge ${enabled ? 'badge-success' : 'badge-warning'}`}>{enabled ? 'Ready' : 'Unavailable'}</span>
      </div>
      <form onSubmit={submitDiscovery} aria-label="Truelancer discovery filters">
        <div className="filters-grid-advanced">
          <div className="form-group"><label htmlFor="integrated-discovery-technology">Technology</label>
            <input id="integrated-discovery-technology" value={technology} maxLength={80} onChange={(event) => setTechnology(event.target.value)} placeholder="e.g. React" /></div>
          <div className="form-group"><label htmlFor="integrated-discovery-minimum">Minimum budget</label>
            <input id="integrated-discovery-minimum" type="number" min="0" step="0.01" value={minimumBudget} onChange={(event) => setMinimumBudget(event.target.value)} /></div>
          <div className="form-group"><label htmlFor="integrated-discovery-maximum">Maximum budget</label>
            <input id="integrated-discovery-maximum" type="number" min="0" step="0.01" value={maximumBudget} onChange={(event) => setMaximumBudget(event.target.value)} /></div>
          <div className="form-group"><label htmlFor="integrated-discovery-currency">Currency</label>
            <select id="integrated-discovery-currency" value={currency} onChange={(event) => setCurrency(event.target.value)} disabled={!minimumBudget && !maximumBudget}>
              {['INR', 'USD', 'EUR', 'GBP', 'CAD', 'AUD'].map((value) => <option key={value} value={value}>{value}</option>)}
            </select></div>
          <div className="form-group"><label htmlFor="integrated-discovery-pages">Pages (maximum {maxPages})</label>
            <input id="integrated-discovery-pages" type="number" min="1" max={maxPages} value={pages} onChange={(event) => setPages(Number(event.target.value))} /></div>
        </div>
        {validationError && <p role="alert">{validationError}</p>}
        {props.fetchError && <StatusBanner type="error" message={props.fetchError} onDismiss={props.onDismissFetchError} dismissLabel="Dismiss discovery error" />}
        <div className="form-actions">
          <button type="submit" className="primary-btn" disabled={!isAdmin || !enabled || props.fetchingTruelancer}>
            {props.fetchingTruelancer ? 'Fetching listings…' : 'Fetch and save listings'}
          </button>
          {!enabled && <span className="muted-text" role="status">{props.liveDiscoveryReason || 'The backend has not enabled Truelancer discovery.'}</span>}
          {props.lastFetchResult && <span className="muted-text" role="status">
            Last run: {props.lastFetchResult.run_status}; {props.lastFetchResult.records_persistence_succeeded ?? 0} persisted or reused; {props.lastFetchResult.records_matching_filters ?? 0} matched the filters.
          </span>}
        </div>
      </form>
    </section>
    <AgentAutomationPanel api={props.api} role={props.currentUser?.role || (props.isAdmin ? 'admin' : 'viewer')}
      currentUser={props.currentUser} showConfiguration />
    <section className="panel">
      <div className="panel-header"><div><h2 className="panel-title">Automation and Feature Availability</h2><p className="muted-text">The one-shot discovery status above comes from the backend. Recurring work requires durable storage, an enabled organization policy, approved action handlers and a running worker.</p></div><span className={`badge ${enabled ? 'badge-neutral' : 'badge-warning'}`}>{enabled ? 'One-shot ready · worker status below' : 'Some capabilities unavailable'}</span></div>
      <div className="business-record-list">
        <article className="business-record"><strong>Scheduled Truelancer discovery</strong><span>Recurring discovery is not running. It requires hosted automation persistence, an enabled organization job and action policy, and a persistent worker. The one-shot Admin fetch above is separately capability-gated.</span></article>
        <article className="business-record"><strong>Scheduled agent workflows</strong><span>Admin configuration and run history are available where the backend supports them; saved jobs do not execute unless the durable worker and organization controls are active.</span></article>
        <article className="business-record"><strong>External outreach</strong><span>Dispatch disabled · the runtime has no external delivery adapter. Preparation and manual confirmation remain available.</span></article>
        <article className="business-record"><strong>Follow-up execution</strong><span>Internal follow-up records and reminders remain available; unattended processing depends on the durable worker. No external follow-up is sent.</span></article>
        <article className="business-record"><strong>Qualification rules</strong><span>Admins manage the versioned company criteria on Qualified Leads. This page does not change or activate the organization's rubric.</span></article>
      </div>
      <p role="note">External message delivery and unattended scheduling remain independently gated. A successful fetch creates private review records only; it does not qualify, assign, publish, or contact a listing.</p>
    </section>
  </section>;
}
