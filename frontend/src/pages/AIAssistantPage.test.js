import React from 'react';
import { fireEvent, render, screen, waitFor } from '@testing-library/react';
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

test('full-page assistant reflects Gemini readiness and offers the approved consent control', async () => {
  const api = {
    get: jest.fn(async (path) => {
      if (path === '/chat/status') return {
        can_send: true, generation_available: true,
        external_processing_consent_required: true,
      };
      if (path === '/chat/conversations') return { conversations: [] };
      return {};
    }),
  };
  render(<AIAssistantPage api={api} currentUser={{
    id: 'synthetic-user', organization_id: 'synthetic-org', role: 'admin',
  }} />);
  expect(await screen.findByText('Ready')).toBeInTheDocument();
  fireEvent.click((await screen.findAllByRole('button', { name: /New Chat/i }))[0]);
  expect(await screen.findByRole('checkbox')).toBeInTheDocument();
  expect(screen.queryByText(/External answers are temporarily unavailable/i)).not.toBeInTheDocument();
});

test('conversation history is searchable and does not label unloaded saved conversations as empty', async () => {
  const api = {
    get: jest.fn(async (path) => {
      if (path === '/chat/status') return { generation_available: false };
      if (path === '/chat/conversations') return { conversations: [
        { id: 'conversation-1', title: 'Budget review', created_at: '2026-12-18T09:00:00Z', message_count: 4 },
        { id: 'conversation-2', title: 'Hiring plan', created_at: '2026-12-17T09:00:00Z', message_count: 2 },
      ] };
      if (path.startsWith('/chat/conversations/')) return { messages: [] };
      return {};
    }),
  };
  render(<AIAssistantPage api={api} currentUser={{ id: 'synthetic-user', role: 'admin' }} />);
  expect(await screen.findByText('Budget review')).toBeInTheDocument();
  expect(screen.getByText(/4 messages/)).toBeInTheDocument();
  expect(screen.queryByText('Empty chat')).not.toBeInTheDocument();
  fireEvent.change(screen.getByRole('searchbox', { name: 'Search conversations' }), { target: { value: 'hiring' } });
  expect(screen.getByText('Hiring plan')).toBeInTheDocument();
  expect(screen.queryByText('Budget review')).not.toBeInTheDocument();
});

test('New Chat reuses the current empty local conversation instead of creating duplicates', async () => {
  const api = {
    get: jest.fn(async (path) => path === '/chat/conversations' ? { conversations: [] } : { generation_available: false }),
  };
  render(<AIAssistantPage api={api} currentUser={{ id: 'synthetic-user', role: 'admin' }} />);
  fireEvent.click(await screen.findByRole('button', { name: 'New Chat' }));
  fireEvent.click(screen.getByRole('button', { name: 'New Chat' }));
  expect(screen.getAllByText('New conversation')).toHaveLength(1);
});

test('assistant supports persistent rename and confirmed permanent conversation deletion', async () => {
  const api = {
    get: jest.fn(async (path) => {
      if (path === '/chat/status') return { generation_available: false };
      if (path === '/chat/conversations') return { conversations: [
        { id: 'saved-chat', title: 'Discovery run', created_at: '2026-12-20T08:00:00Z', message_count: 2 },
      ] };
      if (path === '/chat/conversations/saved-chat') return { conversation: { id: 'saved-chat', title: 'Discovery run' }, messages: [] };
      return {};
    }),
    patch: jest.fn(async (_path, body) => ({ conversation: { title: body.title } })),
    del: jest.fn().mockResolvedValue({ deleted: true, conversation_id: 'saved-chat' }),
  };
  const prompt = jest.spyOn(window, 'prompt').mockReturnValue('Weekly discovery review');
  const confirm = jest.spyOn(window, 'confirm').mockReturnValue(true);
  try {
    render(<AIAssistantPage api={api} currentUser={{ id: 'synthetic-user', role: 'admin' }} />);
    fireEvent.click(await screen.findByLabelText('Actions for Discovery run'));
    fireEvent.click(screen.getByRole('button', { name: 'Rename' }));
    expect(prompt).toHaveBeenCalledTimes(1);
    await waitFor(() => expect(api.patch).toHaveBeenCalledWith('/chat/conversations/saved-chat', { title: 'Weekly discovery review' }));
    await waitFor(() => expect(api.get.mock.calls.filter(([path]) => path === '/chat/conversations/saved-chat')).toHaveLength(2));
    expect(screen.getByText('Weekly discovery review')).toBeInTheDocument();
    expect(screen.queryByText('Discovery run')).not.toBeInTheDocument();
    fireEvent.click(screen.getByLabelText('Actions for Weekly discovery review'));
    fireEvent.click(screen.getByRole('button', { name: 'Delete' }));
    await waitFor(() => expect(api.del).toHaveBeenCalledWith('/chat/conversations/saved-chat'));
    expect(await screen.findByText('No saved conversations yet. Start a chat to create one.')).toBeInTheDocument();
    expect(prompt).toHaveBeenCalledTimes(1);
    expect(confirm).toHaveBeenCalledTimes(1);
  } finally {
    prompt.mockRestore();
    confirm.mockRestore();
  }
});

test('assistant can collapse history, expand to full screen, and exit full screen with Escape', async () => {
  render(<AIAssistantPage api={{ get: jest.fn(async (path) => path === '/chat/status' ? { generation_available: false } : { conversations: [] }) }} currentUser={{ id: 'u', role: 'admin' }} />);
  const sidebar = await screen.findByLabelText('Conversation history');
  fireEvent.click(screen.getByRole('button', { name: 'Hide chats' }));
  expect(sidebar).not.toBeVisible();
  fireEvent.click(screen.getByRole('button', { name: 'Expand' }));
  expect(screen.getByRole('region', { name: 'AI Assistant' })).toHaveClass('assistant-page--fullscreen');
  fireEvent.keyDown(window, { key: 'Escape' });
  expect(screen.getByRole('region', { name: 'AI Assistant' })).not.toHaveClass('assistant-page--fullscreen');
});
