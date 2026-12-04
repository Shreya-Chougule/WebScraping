import React from 'react';
import { fireEvent, render, screen } from '@testing-library/react';
import {
  DashboardDistributions,
  budgetDistribution,
  countBy,
  filterProjectsByPeriod,
} from '../components/DashboardDistributions';

const now = Date.parse('2026-12-02T12:00:00Z');
const sampleProjects = [
  {
    category: 'Web Development',
    location: 'Remote',
    budget: '100 - 200',
    currency: 'USD',
    posted_date: '2026-12-01T12:00:00Z',
  },
  {
    category: 'Design',
    location: 'India',
    budget: '1500',
    currency: 'INR',
    created_at: '2026-11-01T12:00:00Z',
  },
  {
    category: 'Web Development',
    location: 'Remote',
    budget: 'Not specified',
    currency: null,
    created_at: '2025-01-01T12:00:00Z',
  },
];

test('aggregates actual category and location values and keeps budget currencies separate', () => {
  expect(countBy(sampleProjects, (project) => project.category)).toEqual([
    { label: 'Web Development', count: 2 },
    { label: 'Design', count: 1 },
  ]);
  expect(countBy(sampleProjects, (project) => project.location)).toEqual([
    { label: 'Remote', count: 2 },
    { label: 'India', count: 1 },
  ]);
  expect(budgetDistribution(sampleProjects)).toEqual([
    { label: 'Budget unspecified or unreadable', count: 1 },
    { label: 'INR · 1,000–4,999', count: 1 },
    { label: 'USD · 100–499', count: 1 },
  ]);
});

test('filters by supported project timestamps and retains all records in all-time view', () => {
  expect(filterProjectsByPeriod(sampleProjects, 'all', now)).toHaveLength(3);
  expect(filterProjectsByPeriod(sampleProjects, '7', now)).toEqual([sampleProjects[0]]);
  expect(filterProjectsByPeriod(sampleProjects, '30', now)).toEqual([sampleProjects[0]]);
});

test('renders period selector and distribution charts from project records', () => {
  const dashboardProjects = [
    { ...sampleProjects[0], posted_date: new Date().toISOString() },
    ...sampleProjects.slice(1),
  ];
  render(<DashboardDistributions projects={dashboardProjects} />);

  expect(screen.getByRole('combobox', { name: /period/i })).toHaveValue('all');
  expect(screen.getByText('Projects by Category')).toBeInTheDocument();
  expect(screen.getByText('Projects by Location')).toBeInTheDocument();
  expect(screen.getByText('Budget Ranges (as listed)')).toBeInTheDocument();
  expect(screen.getByText('3 projects in this period')).toBeInTheDocument();

  fireEvent.change(screen.getByRole('combobox', { name: /period/i }), {
    target: { value: '7' },
  });
  expect(screen.getByText('1 project in this period')).toBeInTheDocument();
  expect(screen.queryByText('Design')).not.toBeInTheDocument();
});

test.each([
  ['loading', { loading: true }, 'Loading project distribution data...'],
  ['error', { error: 'Project data unavailable.' }, 'Project data unavailable.'],
  ['empty', { projects: [] }, 'No projects are available for this period.'],
])('shows the %s state', (_name, props, message) => {
  render(<DashboardDistributions {...props} />);
  expect(screen.getByText(message)).toBeInTheDocument();
});
