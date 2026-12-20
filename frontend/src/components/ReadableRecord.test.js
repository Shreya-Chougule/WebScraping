import React from 'react';
import { fireEvent, render, screen } from '@testing-library/react';
import ReadableRecord from './ReadableRecord';

test('presents authorized record values as readable fields and suppresses raw identifiers', () => {
  render(<ReadableRecord value={{
    id: 'private-record-id',
    title: 'Aurora project',
    budget: null,
    qualification_status: 'pending_review',
    organization_id: 'private-org-id',
    technologies: ['Python', 'React'],
  }} />);

  expect(screen.getByText('Aurora project')).toBeInTheDocument();
  expect(screen.getByText('Not provided')).toBeInTheDocument();
  expect(screen.getByText('pending_review')).toBeInTheDocument();
  expect(screen.getByText('Python')).toBeInTheDocument();
  expect(screen.getByText('React')).toBeInTheDocument();
  expect(screen.queryByText('private-record-id')).not.toBeInTheDocument();
  expect(screen.queryByText('private-org-id')).not.toBeInTheDocument();
});

test('renders nested business records through an explicit disclosure', () => {
  render(<ReadableRecord value={{ document: { title: 'Approved guide', version_number: 2 } }} />);
  expect(screen.getByText('View details')).toBeInTheDocument();
  expect(screen.queryByText('Approved guide')).not.toBeVisible();
  fireEvent.click(screen.getByText('View details'));
  expect(screen.getByText('Approved guide')).toBeVisible();
});
