import React from 'react';
import { fireEvent, render, screen, waitFor } from '@testing-library/react';
import ChatbotWidget from './ChatbotWidget';
import { mergeConversationMessages, reconcileConfirmedTurn } from './conversationHistory';

test('conversation hydration merges stale reads without dropping a just-confirmed assistant reply', () => {
  const saved = [{ id: 'user', role: 'user', content: 'Question', createdAt: '2026-12-10T10:00:00Z' },
    { id: 'assistant', role: 'assistant', content: 'Answer', createdAt: '2026-12-10T10:00:01Z' }];
  const stale = [{ id: 'user', role: 'user', content: 'Question', createdAt: '2026-12-10T10:00:00Z' }];
  expect(mergeConversationMessages(saved, stale).map((message) => message.id)).toEqual(['user', 'assistant']);
});

test('turn reconciliation replaces only its optimistic ID and preserves legitimate repeated prompts', () => {
  const existing = [
    { id: 'saved-user-1', role: 'user', content: 'Show recent projects', createdAt: '2026-12-20T08:00:00Z' },
    { id: 'saved-assistant-1', role: 'assistant', content: 'Earlier answer', createdAt: '2026-12-20T08:00:01Z' },
    { id: 'optimistic-second', role: 'user', content: 'Show recent projects', createdAt: '2026-12-20T08:01:00Z' },
  ];
  const result = reconcileConfirmedTurn(existing, 'optimistic-second', 'saved-user-2', {
    id: 'saved-assistant-2', role: 'assistant', content: 'Latest answer', createdAt: '2026-12-20T08:01:01Z',
  });
  expect(result.map((message) => message.id)).toEqual([
    'saved-user-1', 'saved-assistant-1', 'saved-user-2', 'saved-assistant-2',
  ]);
  expect(result.filter((message) => message.role === 'user' && message.content === 'Show recent projects')).toHaveLength(2);
});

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
  expect(screen.getByRole('log', { name: 'Conversation' })).toHaveClass('assistant-message-list');
  expect(screen.getByRole('log', { name: 'Conversation' }).closest('.chatbot-content')).toBeInTheDocument();
  const composer = screen.getByLabelText('Message ScrapeScout Assistant').closest('form');
  expect(composer).toHaveClass('assistant-composer');
  expect(composer.closest('.chatbot-content')).toBeInTheDocument();
  expect(screen.getByText('Action approvals and recent activity').closest('details')).toBeInTheDocument();
  expect(screen.getByText('Automation controls and recent runs').closest('details')).toBeInTheDocument();
  expect(screen.getByRole('link', { name: 'Source: Engineering Guide · version 2' })).toHaveAttribute('href', expect.stringContaining('/settings/knowledge?'));
  expect(screen.queryByText(/private-version-id|private-document-id/)).not.toBeInTheDocument();
  fireEvent.change(screen.getByLabelText('Message ScrapeScout Assistant'), { target: { value: 'What else does it say?' } });
  fireEvent.click(screen.getByRole('button', { name: 'Send message' }));
  await waitFor(() => expect(api.post).toHaveBeenCalledWith('/chat', expect.objectContaining({
    message: 'What else does it say?', conversation_id: 'conversation-private-to-user',
  })));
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

test('floating assistant reads Gemini readiness and exposes the same scoped consent control', async () => {
  const consentKey = 'scrapescout.external-ai-consent:synthetic-org%3Asynthetic-user';
  window.localStorage.removeItem(consentKey);
  const api = {
    get: jest.fn(async (path) => {
      if (path === '/chat/status') return {
        can_send: true, generation_available: true,
        external_processing_consent_required: true,
      };
      if (path === '/chat/conversations?limit=1') return { conversations: [] };
      return {};
    }),
  };
  render(<ChatbotWidget api={api} currentUser={{
    id: 'synthetic-user', organization_id: 'synthetic-org', role: 'admin',
  }} />);
  fireEvent.click(screen.getByRole('button', { name: 'Open AI Assistant chat' }));
  expect(await screen.findByRole('checkbox')).toBeInTheDocument();
  expect(screen.queryByText(/External answers are temporarily unavailable/i)).not.toBeInTheDocument();
});

test('floating assistant is removed while the full-page assistant is open', () => {
  const { container } = render(<ChatbotWidget api={{ get: jest.fn() }} hideWhenFullPage />);
  expect(container).toBeEmptyDOMElement();
});

test('floating assistant exposes separate expand, minimize, restore, and close controls', () => {
  render(<ChatbotWidget api={{ get: jest.fn(async () => ({ conversations: [] })) }} demoMode />);
  fireEvent.click(screen.getByRole('button', { name: 'Open AI Assistant chat' }));
  const panel = screen.getByRole('region', { name: 'ScrapeScout chatbot' });
  fireEvent.click(screen.getByRole('button', { name: 'Expand chat' }));
  expect(panel).toHaveClass('expanded');
  fireEvent.click(screen.getByRole('button', { name: 'Restore chat size' }));
  expect(panel).not.toHaveClass('expanded');
  fireEvent.click(screen.getByRole('button', { name: 'Minimize chat' }));
  expect(panel).toHaveClass('minimized');
  fireEvent.click(screen.getByRole('button', { name: 'Restore chat' }));
  expect(panel).not.toHaveClass('minimized');
});
