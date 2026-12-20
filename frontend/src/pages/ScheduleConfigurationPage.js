import React, { useCallback, useEffect, useState } from 'react';
import { LoadingState, StatusBanner } from '../components/FeedbackStates';
import useBusinessDataRefresh from '../hooks/useBusinessDataRefresh';

const DEFAULT_CONFIGURATION = { frequency: 'daily', time_of_day: '09:00', weekdays: [0, 1, 2, 3, 4], max_pages: 1 };

function newIdempotencyKey() {
  return window.crypto?.randomUUID?.() || `schedule-${Date.now()}-${Math.random().toString(16).slice(2)}`;
}

export default function ScheduleConfigurationPage({ api, currentUser }) {
  const [configuration, setConfiguration] = useState(DEFAULT_CONFIGURATION);
  const [timezone, setTimezone] = useState('Asia/Kolkata');
  const [loading, setLoading] = useState(true);
  const [loadFailed, setLoadFailed] = useState(false);
  const [saving, setSaving] = useState(false);
  const [error, setError] = useState('');
  const [notice, setNotice] = useState('');
  const isAdmin = currentUser?.role === 'admin';

  const load = useCallback(async () => {
    setLoading(true);
    setLoadFailed(false);
    setError('');
    try {
      const response = await api.get('/schedule-config');
      if (!response || response.execution_enabled !== false) throw new Error('Unexpected schedule configuration response.');
      const saved = response.schedule_configuration;
      if (saved) {
        setTimezone(saved.timezone_name || 'Asia/Kolkata');
        setConfiguration({ ...DEFAULT_CONFIGURATION, ...(saved.configuration || {}) });
      }
    } catch (requestError) {
      setError(requestError?.message || 'Schedule configuration is unavailable.');
      setLoadFailed(true);
    } finally {
      setLoading(false);
    }
  }, [api]);

  useEffect(() => { load(); }, [load]);
  useBusinessDataRefresh(load, ['automation', 'scheduler']);

  const save = async (event) => {
    event.preventDefault();
    setSaving(true);
    setError('');
    setNotice('');
    try {
      const result = await api.put('/schedule-config', {
        timezone_name: timezone,
        frequency: configuration.frequency,
        time_of_day: configuration.time_of_day,
        weekdays: configuration.frequency === 'weekly' ? configuration.weekdays : [],
        max_pages: Number(configuration.max_pages),
        idempotency_key: newIdempotencyKey(),
      });
      if (!result || result.execution_enabled !== false || !result.schedule_configuration) {
        throw new Error('The backend did not confirm a saved configuration with execution disabled.');
      }
      setNotice('Schedule preferences saved. No scheduled job was enabled or executed.');
      await load();
    } catch (requestError) {
      setError(requestError?.message || 'Schedule configuration was not saved.');
    } finally {
      setSaving(false);
    }
  };

  const update = (key, value) => setConfiguration((current) => ({ ...current, [key]: value }));
  const toggleWeekday = (day) => setConfiguration((current) => {
    const weekdays = current.weekdays.includes(day) ? current.weekdays.filter((item) => item !== day) : [...current.weekdays, day].sort();
    return { ...current, weekdays };
  });

  return <div className="page-stack" data-testid="schedule-configuration-page">
    <section className="panel" aria-labelledby="schedule-config-title">
      <div className="panel-header">
        <div><h2 id="schedule-config-title" className="panel-title">Scheduler Configuration</h2><p className="muted-text">Save organization-owned schedule preferences. Background execution remains disabled.</p></div>
        <div><span className="badge badge-warning">Execution disabled</span> <button type="button" className="secondary-btn" onClick={load} disabled={loading}>Refresh</button></div>
      </div>
      <StatusBanner type="error" message={error} />
      <StatusBanner type="success" message={notice} />
      {loading ? <LoadingState message="Loading organization schedule preferences…" /> : <form onSubmit={save}>
        <div className="form-group"><label htmlFor="schedule-timezone">Timezone</label><input id="schedule-timezone" value={timezone} onChange={(event) => setTimezone(event.target.value)} required maxLength={100} placeholder="Asia/Kolkata" /></div>
        <div className="form-group"><label htmlFor="schedule-frequency">Frequency preference</label><select id="schedule-frequency" value={configuration.frequency} onChange={(event) => update('frequency', event.target.value)}><option value="daily">Daily</option><option value="weekly">Weekly</option><option value="monthly">Monthly</option></select></div>
        <div className="form-group"><label htmlFor="schedule-time">Preferred local time</label><input id="schedule-time" type="time" value={configuration.time_of_day} onChange={(event) => update('time_of_day', event.target.value)} required /></div>
        {configuration.frequency === 'weekly' && <fieldset className="schedule-weekday-options"><legend>Preferred weekdays</legend>{[['Mon', 0], ['Tue', 1], ['Wed', 2], ['Thu', 3], ['Fri', 4], ['Sat', 5], ['Sun', 6]].map(([label, day]) => <label key={day}><input type="checkbox" checked={configuration.weekdays.includes(day)} onChange={() => toggleWeekday(day)} /> {label}</label>)}</fieldset>}
        <div className="form-group"><label htmlFor="schedule-max-pages">Maximum pages per future run</label><input id="schedule-max-pages" type="number" min="1" max="3" value={configuration.max_pages} onChange={(event) => update('max_pages', event.target.value)} required /></div>
        {!isAdmin && <p role="note">Read-only access. An organization Admin is required to change schedule preferences.</p>}
        <button className="primary-btn" type="submit" disabled={!isAdmin || saving || loading || loadFailed || (configuration.frequency === 'weekly' && configuration.weekdays.length === 0)}>{saving ? 'Saving preferences…' : 'Save preferences'}</button>
      </form>}
      <p role="note">Saving this configuration does not enable a scheduler, fetch listings, or send messages. Those actions remain separately gated.</p>
    </section>
  </div>;
}
