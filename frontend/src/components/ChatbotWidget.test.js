import React from 'react';
import { fireEvent, render, screen, waitFor } from '@testing-library/react';
import ChatbotWidget from './ChatbotWidget';

test('floating assistant hydrates the signed-in user’s latest conversation and resumes it', async () => {
  const api = {
    get: jest.fn(async (path) => {
      if (path === '/chat/status') return { generation_available: false };
      if (path === '/chat/conversations?limit=1') return { conversations: [{ id: 'conversation-private-to-user' }] };
      if (path === '/chat/conversations/conversation-private-to-user') return { messages: [
        { id: 'user-message', role: 'user', content: 'What technologies are used?', created_at: '2026-12-10T10:00:00Z' },
        { id: 'assistant-message', role: 'assistant', content: 'The guide lists Python and React.', created_at: '2026-12-10T10:00:01Z', knowledge_source_ids: ['private-version-id'], knowledge_sources: [{ title: 'Engineering Guide', version_number: 2, href: '/settings/knowledge?documentId=private-document-id&versionId=private-version-id' }] },
      ] };
      return {};
    }),
    post: jest.fn().mockResolvedValue({
      conversation_id: 'conversation-private-to-user', generation_status: 'local_only',
      message: { id: 'assistant-followup', role: 'assistant', content: 'The guide gives no further detail.', created_at: '2026-12-10T10:01:00Z' },
    }),
  };
  render(<ChatbotWidget api={api} currentUser={{ id: 'user-1', role: 'admin' }} />);
  fireEvent.click(screen.getByRole('button', { name: 'Open AI Assistant chat' }));
  expect(await screen.findByText('The guide lists Python and React.')).toBeInTheDocument();
  expect(screen.getByRole('link', { name: 'Source: Engineering Guide · version 2' })).toHaveAttribute('href', expect.stringContaining('/settings/knowledge?'));
  expect(screen.queryByText(/private-version-id|private-document-id/)).not.toBeInTheDocument();
  fireEvent.change(screen.getByLabelText('Message ScrapeScout Assistant'), { target: { value: 'What else does it say?' } });
  fireEvent.click(screen.getByRole('button', { name: 'Send message' }));
  await waitFor(() => expect(api.post).toHaveBeenCalledWith('/chat', {
    message: 'What else does it say?', conversation_id: 'conversation-private-to-user',
  }));
  expect(await screen.findByText('The guide gives no further detail.')).toBeInTheDocument();
});

test('floating assistant shows a friendly history error without exposing backend details', async () => {
  const api = {
    get: jest.fn().mockRejectedValue(new Error('PostgREST 503 database service stack trace')),
    post: jest.fn(),
  };
  render(<ChatbotWidget api={api} currentUser={{ id: 'user-2', role: 'employee' }} />);
  fireEvent.click(screen.getByRole('button', { name: 'Open AI Assistant chat' }));
  expect(await screen.findByText('I couldn’t load your saved conversations. Please try again.')).toBeInTheDocument();
  expect(screen.queryByText(/PostgREST|stack trace/i)).not.toBeInTheDocument();
});
