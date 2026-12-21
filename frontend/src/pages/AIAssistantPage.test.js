import React from 'react';
import { fireEvent, render, screen, waitFor, within } from '@testing-library/react';
import AIAssistantPage from './AIAssistantPage';

test('full-page assistant does not show backend exception text in conversation history errors', async () => {
  const api = {
    get: jest.fn(async (path) => {
      if (path === '/chat/status') return { generation_available: false };
      throw new Error('PostgREST 503 stack trace internal-row-uuid');
    }),
  };
  render(<AIAssistantPage api={api} currentUser={{ id: 'synthetic-user', role: 'admin' }} />);
  expect(await screen.findByText('I couldn’t load your saved conversations. Please try again.')).toHaveAttribute('role', 'alert');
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

test('provider configuration is not reported as live-verified readiness', async () => {
  const api = {
    get: jest.fn(async (path) => {
      if (path === '/chat/status') return {
        can_send: true,
        generation_available: true,
        generation_reason_code: 'configured_unverified',
        generation_status_message: 'External answer generation is configured; availability is confirmed only when a request succeeds.',
        external_processing_consent_required: true,
      };
      if (path === '/chat/conversations') return { conversations: [] };
      return {};
    }),
  };
  render(<AIAssistantPage api={api} currentUser={{ id: 'synthetic-user', organization_id: 'synthetic-org', role: 'admin' }} />);
  expect(await screen.findByText('Configured')).toBeInTheDocument();
  expect(screen.queryByText('Ready')).not.toBeInTheDocument();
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

test('full-page assistant places workflow and automation controls in a collapsible side panel', async () => {
  const api = {
    get: jest.fn(async (path) => {
      if (path === '/chat/status') return { generation_available: false, generation_status_message: 'External answers are disabled; local records remain available.' };
      if (path === '/chat/conversations') return { conversations: [] };
      if (path === '/agent/executions?limit=8') return { executions: [], approvals: [] };
      return {};
    }),
  };
  render(<AIAssistantPage api={api} currentUser={{ id: 'synthetic-user', organization_id: 'org-1', role: 'admin' }} />);
  const sidebar = await screen.findByLabelText('Assistant activity and automation');
  expect(sidebar).toBeVisible();
  expect(within(sidebar).getByText('Action approvals and recent activity')).toBeInTheDocument();
  expect(within(sidebar).getByText('Automation controls and recent runs')).toBeInTheDocument();
  fireEvent.click(screen.getByRole('button', { name: 'Hide activity' }));
  expect(sidebar).not.toBeVisible();
  fireEvent.click(screen.getByRole('button', { name: 'Show activity' }));
  expect(sidebar).toBeVisible();
});

test('activity drawer starts collapsed on narrow screens so it does not cover the conversation', async () => {
  const originalMatchMedia = window.matchMedia;
  window.matchMedia = jest.fn().mockImplementation((query) => ({
    matches: query === '(max-width: 760px)' || query === '(max-width: 640px)',
    media: query,
    addListener: jest.fn(),
    removeListener: jest.fn(),
    addEventListener: jest.fn(),
    removeEventListener: jest.fn(),
    dispatchEvent: jest.fn(),
  }));
  try {
    render(<AIAssistantPage api={{ get: jest.fn(async (path) => (
      path === '/chat/status' ? { generation_available: false } : { conversations: [] }
    )) }} currentUser={{ id: 'mobile-user', role: 'admin' }} />);
    await screen.findByRole('button', { name: 'New Chat' });
    const sidebar = screen.getByLabelText('Assistant activity and automation');
    expect(sidebar).not.toBeVisible();
    expect(screen.getByRole('button', { name: 'Show activity' })).toBeInTheDocument();
    expect(screen.getByRole('button', { name: 'Show chats' })).toBeInTheDocument();
    expect(screen.getByLabelText('Conversation history')).not.toBeVisible();
    expect(screen.getByRole('region', { name: 'Assistant conversation' })).toBeVisible();
  } finally {
    if (originalMatchMedia) window.matchMedia = originalMatchMedia;
    else delete window.matchMedia;
  }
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
