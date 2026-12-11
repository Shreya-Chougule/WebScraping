import React from 'react';
import { fireEvent, render, screen, waitFor, within } from '@testing-library/react';
import AIAssistantPage from '../pages/AIAssistantPage';
import AssistantConversation from '../components/AssistantConversation';
import ChatbotWidget from '../components/ChatbotWidget';
import App from '../App';

const admin = {
  id: 'user-chat-test',
  email: 'chat-test@example.com',
  full_name: 'Chat Test User',
  role: 'admin',
};

function mockAuthenticatedApi() {
  localStorage.setItem('scrapescout_token', 'chat-test-token');
  localStorage.setItem('scrapescout_user', JSON.stringify(admin));
  jest.spyOn(global, 'fetch').mockImplementation((url) => {
    const path = String(url);
    let body = [];
    if (path.includes('/auth/me')) body = admin;
    else if (path.includes('/notifications')) body = { notifications: [], unread_count: 0, total: 0 };
    else if (path.includes('/schedules/status')) body = { scheduler_enabled: false, running: false };
    else if (path.includes('/analytics/daily-opportunities')) body = { title: 'Daily opportunities', total_projects: 0, projects: [] };
    else if (path.includes('/analytics/dashboard')) body = { total_projects: 0, projects_today: 0, projects_by_type: {}, scraping_runs: {}, projects_by_source: [] };
    return Promise.resolve({ ok: true, status: 200, json: () => Promise.resolve(body) });
  });
}

beforeEach(() => {
  localStorage.clear();
  jest.clearAllMocks();
  window.history.replaceState({}, '', '/');
});

afterEach(() => {
  jest.useRealTimers();
  jest.restoreAllMocks();
});

test('AI Assistant page creates a scoped conversation and reports provider failure without a canned answer', async () => {
  const api = {
    get: jest.fn(async () => ({ conversations: [] })),
    post: jest.fn(async () => { throw new Error('Assistant responses are unavailable. No response was generated.'); }),
  };
  render(<AIAssistantPage api={api} />);

  expect(screen.getByRole('region', { name: 'AI Assistant' })).toBeInTheDocument();
  expect(screen.getByRole('complementary', { name: 'Conversation history' })).toBeInTheDocument();
  const newChatButtons = screen.getAllByRole('button', { name: /New Chat/i });
  fireEvent.click(newChatButtons[0]);
  fireEvent.click(await screen.findByRole('button', { name: /Find projects related to Artificial Intelligence/i }));
  expect(await screen.findByRole('alert')).toHaveTextContent(/couldn’t get a response just now/i);
  expect(api.post).toHaveBeenCalledWith('/chat', expect.objectContaining({ message: expect.stringContaining('Artificial Intelligence') }));
  expect(screen.queryByText('Here are three opportunities')).not.toBeInTheDocument();
});

test('unauthenticated users see invitation-only sign-in and no floating chatbot', () => {
  render(<App />);

  expect(screen.getByRole('button', { name: /Access Workspace/i })).toBeInTheDocument();
  expect(screen.queryByRole('button', { name: /Open AI Assistant chat/i })).not.toBeInTheDocument();
  expect(screen.getByText(/Access is invitation-only/i)).toBeInTheDocument();
  expect(screen.queryByRole('button', { name: /Register|Create Account/i })).not.toBeInTheDocument();
  expect(screen.queryByRole('button', { name: /Open AI Assistant chat/i })).not.toBeInTheDocument();
});

test('authenticated sidebar opens the AI Assistant and shows the floating launcher', async () => {
  mockAuthenticatedApi();
  render(<App />);

  expect(await screen.findByRole('button', { name: /Open AI Assistant chat/i })).toBeInTheDocument();
  fireEvent.click(screen.getByRole('button', { name: /^AI Assistant$/i }));

  expect(screen.getByRole('heading', { name: 'AI Assistant', level: 1 })).toBeInTheDocument();
  expect(screen.getByRole('region', { name: 'AI Assistant' })).toBeInTheDocument();
});

test('launcher opens chat, focuses its input, and close restores focus to launcher', () => {
  render(<ChatbotWidget />);
  const launcher = screen.getByRole('button', { name: /Open AI Assistant chat/i });

  fireEvent.click(launcher);
  expect(screen.getByRole('region', { name: 'ScrapeScout chatbot' })).toBeVisible();
  expect(screen.getByRole('textbox', { name: 'Message ScrapeScout Assistant' })).toHaveFocus();

  fireEvent.click(screen.getByRole('button', { name: 'Close chat' }));
  expect(document.getElementById('scrapescout-chat-panel')).not.toBeVisible();
  expect(launcher).toHaveFocus();
});

test('empty messages are rejected and an unavailable API never returns a canned success', async () => {
  render(<AssistantConversation />);
  const input = screen.getByRole('textbox', { name: 'Message the assistant' });
  const send = screen.getByRole('button', { name: 'Send message' });

  expect(send).toBeDisabled();
  fireEvent.click(send);
  expect(screen.queryByText('You')).not.toBeInTheDocument();

  fireEvent.change(input, { target: { value: 'Find Python opportunities' } });
  fireEvent.keyDown(input, { key: 'Enter' });
  expect(screen.getByText('Find Python opportunities')).toBeInTheDocument();
  expect(await screen.findByRole('alert')).toHaveTextContent(/temporarily unavailable/i);
  expect(screen.queryByText(/local demo reply/i)).not.toBeInTheDocument();
  expect(input).toBeEnabled();
});

test('Shift+Enter does not submit and supports a multiline message', () => {
  render(<AssistantConversation />);
  const input = screen.getByRole('textbox', { name: 'Message the assistant' });
  fireEvent.change(input, { target: { value: 'first line\nsecond line' } });
  const shiftEnter = new KeyboardEvent('keydown', { key: 'Enter', shiftKey: true, bubbles: true, cancelable: true });

  fireEvent(input, shiftEnter);
  expect(shiftEnter.defaultPrevented).toBe(false);
  expect(input).toHaveValue('first line\nsecond line');
  expect(screen.queryByText('first line')).not.toBeInTheDocument();
});

test('New Chat starts empty and selecting the previous local conversation does not resend it', async () => {
  const api = {
    get: jest.fn(async () => ({ conversations: [] })),
    post: jest.fn(async () => { throw new Error('Assistant service unavailable. No response was generated.'); }),
  };
  render(<AIAssistantPage api={api} />);
  fireEvent.click(screen.getAllByRole('button', { name: /New Chat/i })[0]);
  const input = await screen.findByRole('textbox', { name: 'Message the assistant' });
  fireEvent.change(input, { target: { value: 'Explain a Python project' } });
  fireEvent.click(screen.getByRole('button', { name: 'Send message' }));
  expect(await screen.findByRole('alert')).toHaveTextContent(/couldn.t get a response just now/i);

  fireEvent.click(screen.getAllByRole('button', { name: /New Chat/i })[0]);
  expect(within(screen.getByRole('log')).getByText(/Ask a question in your own words/)).toBeInTheDocument();
  expect(within(screen.getByRole('log')).queryByText('Explain a Python project')).not.toBeInTheDocument();

  fireEvent.click(screen.getByRole('button', { name: /Explain a Python project/i }));
  expect(within(screen.getByRole('log')).getByText('Explain a Python project')).toBeInTheDocument();
  expect(api.post).toHaveBeenCalledTimes(1);
  expect(screen.queryByText(/local demo reply/i)).not.toBeInTheDocument();
});

test('minimizing and closing the widget preserve user input after an unavailable response', async () => {
  render(<ChatbotWidget />);
  fireEvent.click(screen.getByRole('button', { name: /Open AI Assistant chat/i }));
  const input = screen.getByRole('textbox', { name: 'Message ScrapeScout Assistant' });
  fireEvent.change(input, { target: { value: 'Keep this message' } });
  fireEvent.click(screen.getByRole('button', { name: 'Send message' }));
  expect(await screen.findByRole('alert')).toHaveTextContent(/temporarily unavailable/i);
  expect(screen.getByText('Keep this message')).toBeInTheDocument();

  fireEvent.click(screen.getByRole('button', { name: 'Minimize chat' }));
  expect(screen.queryByText('Keep this message')).not.toBeVisible();
  fireEvent.click(screen.getByRole('button', { name: 'Expand chat' }));
  expect(screen.getByText('Keep this message')).toBeVisible();

  fireEvent.click(screen.getByRole('button', { name: 'Close chat' }));
  fireEvent.click(screen.getByRole('button', { name: /Open AI Assistant chat/i }));
  expect(screen.getByText('Keep this message')).toBeVisible();
});
