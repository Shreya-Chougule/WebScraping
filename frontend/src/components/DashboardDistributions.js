import React, { useMemo, useState } from 'react';

const PERIODS = [
  { value: 'all', label: 'All time' },
  { value: '7', label: 'Last 7 days' },
  { value: '30', label: 'Last 30 days' },
  { value: '90', label: 'Last 90 days' },
];

const BUDGET_RANGES = [
  { label: 'Under 100', min: 0, max: 100 },
  { label: '100–499', min: 100, max: 500 },
  { label: '500–999', min: 500, max: 1000 },
  { label: '1,000–4,999', min: 1000, max: 5000 },
  { label: '5,000+', min: 5000, max: Infinity },
];

function nonEmpty(value) {
  if (value === null || value === undefined) return '';
  const text = String(value).trim();
  return text && text.toLowerCase() !== 'not specified' ? text : '';
}

function projectDate(project) {
  const rawDate = project.posted_date || project.created_at;
  if (!rawDate) return null;
  const date = new Date(rawDate);
  return Number.isNaN(date.getTime()) ? null : date;
}

function filterProjectsByPeriod(projects, period, now = Date.now()) {
  if (period === 'all') return projects;
  const days = Number(period);
  if (!Number.isFinite(days) || days <= 0) return projects;
  const cutoff = now - days * 24 * 60 * 60 * 1000;
  return projects.filter((project) => {
    const date = projectDate(project);
    return date && date.getTime() >= cutoff && date.getTime() <= now;
  });
}

function countBy(projects, getValue, limit = 8) {
  const counts = new Map();
  projects.forEach((project) => {
    const value = nonEmpty(getValue(project)) || 'Unspecified';
    counts.set(value, (counts.get(value) || 0) + 1);
  });
  const sorted = [...counts.entries()].sort((a, b) => b[1] - a[1] || a[0].localeCompare(b[0]));
  if (sorted.length <= limit) return sorted.map(([label, count]) => ({ label, count }));
  const visible = sorted.slice(0, limit);
  const otherCount = sorted.slice(limit).reduce((total, [, count]) => total + count, 0);
  visible.push(['Other', otherCount]);
  return visible.map(([label, count]) => ({ label, count }));
}

function getBudgetAmount(value) {
  const matches = String(value).match(/\d[\d,]*(?:\.\d+)?/g);
  if (!matches?.length) return null;
  const amounts = matches.map((part) => Number(part.replace(/,/g, ''))).filter(Number.isFinite);
  if (!amounts.length) return null;
  return amounts.reduce((total, amount) => total + amount, 0) / amounts.length;
}

function budgetDistribution(projects) {
  const counts = new Map();
  projects.forEach((project) => {
    const rawBudget = nonEmpty(project.budget);
    const amount = rawBudget ? getBudgetAmount(rawBudget) : null;
    const currency = nonEmpty(project.currency) || 'Currency unspecified';
    const range = amount === null
      ? 'Budget unspecified or unreadable'
      : BUDGET_RANGES.find(({ min, max }) => amount >= min && amount < max)?.label;
    const label = range === 'Budget unspecified or unreadable'
      ? range
      : `${currency} · ${range}`;
    counts.set(label, (counts.get(label) || 0) + 1);
  });
  return [...counts.entries()]
    .sort((a, b) => b[1] - a[1] || a[0].localeCompare(b[0]))
    .map(([label, count]) => ({ label, count }));
}

function DistributionChart({ title, items, emptyMessage }) {
  const maxCount = Math.max(...items.map((item) => item.count), 0);
  return (
    <section className="panel distribution-panel" aria-label={title}>
      <h3 className="panel-title">{title}</h3>
      {items.length === 0 ? (
        <p className="empty-state">{emptyMessage}</p>
      ) : (
        <div className="distribution-list">
          {items.map(({ label, count }) => (
            <div className="distribution-item" key={label}>
              <div className="distribution-label-row">
                <span title={label}>{label}</span>
                <strong>{count}</strong>
              </div>
              <div
                className="distribution-track"
                role="progressbar"
                aria-label={`${label}: ${count}`}
                aria-valuemin="0"
                aria-valuemax={maxCount}
                aria-valuenow={count}
              >
                <span style={{ width: `${maxCount ? (count / maxCount) * 100 : 0}%` }} />
              </div>
            </div>
          ))}
        </div>
      )}
    </section>
  );
}

export function DashboardDistributions({ projects = [], loading = false, error = '' }) {
  const [period, setPeriod] = useState('all');
  const filteredProjects = useMemo(
    () => filterProjectsByPeriod(Array.isArray(projects) ? projects : [], period),
    [projects, period]
  );

  return (
    <section className="dashboard-distributions" aria-label="Project distributions">
      <div className="distribution-toolbar">
        <div>
          <h2>Project Distributions</h2>
          <p className="muted-text">Based on available project records. Budget amounts stay grouped by currency.</p>
        </div>
        <label className="distribution-period-control" htmlFor="dashboard-period">
          Period
          <select
            id="dashboard-period"
            value={period}
            onChange={(event) => setPeriod(event.target.value)}
          >
            {PERIODS.map((option) => (
              <option value={option.value} key={option.value}>{option.label}</option>
            ))}
          </select>
        </label>
      </div>

      {loading ? (
        <p className="empty-state" role="status">Loading project distribution data...</p>
      ) : error ? (
        <p className="error-text" role="alert">{error}</p>
      ) : filteredProjects.length === 0 ? (
        <p className="empty-state">No projects are available for this period.</p>
      ) : (
        <>
          <p className="distribution-count">
            {filteredProjects.length} {filteredProjects.length === 1 ? 'project' : 'projects'} in this period
          </p>
          <div className="distribution-grid">
            <DistributionChart
              title="Projects by Category"
              items={countBy(filteredProjects, (project) => project.category)}
              emptyMessage="No category data is available."
            />
            <DistributionChart
              title="Projects by Location"
              items={countBy(filteredProjects, (project) => project.location)}
              emptyMessage="No location data is available."
            />
            <DistributionChart
              title="Budget Ranges (as listed)"
              items={budgetDistribution(filteredProjects)}
              emptyMessage="No budget data is available."
            />
          </div>
        </>
      )}
    </section>
  );
}

export { budgetDistribution, countBy, filterProjectsByPeriod };
