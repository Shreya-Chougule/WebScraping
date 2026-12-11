import React from 'react';
import { render, screen } from '@testing-library/react';
import AIAssistantPage from './AIAssistantPage';

test('full-page assistant does not show backend exception text in conversation history errors', async () => {
  const api = {
    get: jest.fn(async (path) => {
      if (path === '/chat/status') return { generation_available: false };
      throw new Error('PostgREST 503 stack trace internal-row-uuid');
    }),
  };
  render(<AIAssistantPage api={api} currentUser={{ id: 'synthetic-user', role: 'admin' }} />);
  expect(await screen.findByRole('alert')).toHaveTextContent('I couldn’t load your saved conversations. Please try again.');
  expect(screen.queryByText(/PostgREST|stack trace|internal-row-uuid/i)).not.toBeInTheDocument();
});
