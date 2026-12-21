import React from 'react';
import { fireEvent, render, screen, waitFor } from '@testing-library/react';
import AssistantConversation, { resultLinkForAction } from './AssistantConversation';

test.each([
  ['discovery.capabilities', '/projects/sources'],
  ['discovery.run', '/projects/all'],
  ['intakes.list', '/projects/intake'],
  ['opportunities.rank', '/projects/qualified'],
  ['assignments.recommend', '/projects/assignments'],
  ['communications.prepare_outreach', '/projects/communications'],
  ['follow_ups.list', '/projects/follow-ups'],
  ['deals.read', '/projects/deals'],
  ['proposals.history', '/projects/proposals'],
  ['execution.history', '/projects/activity'],
  ['team.availability', '/settings/team'],
  ['knowledge.search', '/settings/knowledge'],
  ['notifications.list', '/notifications'],
  ['analytics.business_summary', '/dashboard'],
  ['automation.get_config', '/settings/automation'],
  ['exports.projects', '/exports'],
])('assistant action %s links to existing application page %s', (actionId, path) => {
  expect(resultLinkForAction(actionId)).toBe(path);
});

test('demo chat sends through the API and renders exact approved source references', async () => {
  const api = { post: jest.fn().mockResolvedValue({
    conversation_id: 'conversation-1',
    message: { id: 'message-1', role: 'assistant', content: 'Grounded synthetic answer.', created_at: '2026-12-06T00:00:00Z' },
    knowledge_sources: [{ document_id: 'doc-1', version_id: 'version-3', version_number: 3, title: 'Synthetic guide' }],
    application_sources: [{ title: 'Python opportunity', category: 'Web', qualification_status: 'pending_review' }],
    is_escalated: false,
  }) };
  render(<AssistantConversation api={api} demoMode />);
  fireEvent.change(screen.getByLabelText('Message the assistant'), { target: { value: 'Explain the synthetic service.' } });
  fireEvent.click(screen.getByRole('button', { name: 'Send message' }));
  await waitFor(() => expect(api.post).toHaveBeenCalledWith('/chat', expect.objectContaining({ message: 'Explain the synthetic service.', conversation_id: undefined })));
  expect(await screen.findByText('Grounded synthetic answer.')).toBeInTheDocument();
  expect(screen.getByText(/Synthetic guide · version 3/)).toBeInTheDocument();
  expect(screen.getByText(/Python opportunity · Web · pending_review/)).toBeInTheDocument();
});

test('integrated action approvals stay available in a collapsed activity disclosure', async () => {
  const api = { get: jest.fn(async (path) => {
    if (path === '/agent/executions?limit=8') return { executions: [], approvals: [] };
    return {};
  }), post: jest.fn() };
  const { container } = render(<AssistantConversation api={api} />);
  const activity = container.querySelector('.assistant-activity-details');
  expect(activity).toBeInTheDocument();
  expect(activity).not.toHaveAttribute('open');
  expect(screen.getByText('Action approvals and recent activity')).toBeInTheDocument();
});

test('demo chat reports API failure without using the browser mock provider', async () => {
  const unavailable = new Error('503 unavailable');
  unavailable.status = 503;
  const api = { post: jest.fn().mockRejectedValue(unavailable) };
  render(<AssistantConversation api={api} demoMode />);
  fireEvent.change(screen.getByLabelText('Message the assistant'), { target: { value: 'Tell me about the organization.' } });
  fireEvent.click(screen.getByRole('button', { name: 'Send message' }));
  expect(await screen.findByRole('alert')).toHaveTextContent('The assistant could not reach an authorized data service just now.');
  expect(screen.getByRole('alert')).not.toHaveTextContent('503 unavailable');
  expect(screen.queryByText(/mock reply/i)).not.toBeInTheDocument();
  expect(screen.getByLabelText('Message the assistant')).toHaveValue('Tell me about the organization.');
});

test('each message can be copied with brief confirmation', async () => {
  const writeText = jest.fn().mockResolvedValue(undefined);
  Object.defineProperty(navigator, 'clipboard', { configurable: true, value: { writeText } });
  const api = { post: jest.fn().mockResolvedValue({
    conversation_id: 'copy-conversation', user_message_id: 'saved-user',
    message: { id: 'saved-assistant', role: 'assistant', content: 'A concise saved answer.', created_at: '2026-12-20T12:00:00Z' },
  }) };
  render(<AssistantConversation api={api} demoMode />);
  fireEvent.change(screen.getByLabelText('Message the assistant'), { target: { value: 'A synthetic question.' } });
  fireEvent.click(screen.getByRole('button', { name: 'Send message' }));
  const copy = await screen.findByRole('button', { name: 'Copy assistant message' });
  fireEvent.click(copy);
  await waitFor(() => expect(writeText).toHaveBeenCalledWith('A concise saved answer.'));
  expect(await screen.findByRole('button', { name: 'Copy assistant message' })).toHaveTextContent('Copied');
});

test('retrying a failed chat turn reuses the request key and does not duplicate its visible user message', async () => {
  const failure = new Error('service unavailable');
  failure.status = 503;
  const api = { post: jest.fn()
    .mockRejectedValueOnce(failure)
    .mockResolvedValueOnce({
      conversation_id: 'conversation-retry',
      user_message_id: 'persisted-user-retry',
      message: { id: 'assistant-retry', role: 'assistant', content: 'Recovered answer.', created_at: '2026-12-19T00:00:00Z' },
    }) };
  render(<AssistantConversation api={api} />);
  const prompt = 'Summarise today’s discovered opportunities';
  fireEvent.change(screen.getByLabelText('Message the assistant'), { target: { value: prompt } });
  fireEvent.click(screen.getByRole('button', { name: 'Send message' }));
  expect(await screen.findByRole('alert')).toHaveTextContent('authorized data service');
  fireEvent.click(screen.getByRole('button', { name: 'Send message' }));
  expect(await screen.findByText('Recovered answer.')).toBeInTheDocument();
  expect(api.post).toHaveBeenCalledTimes(2);
  expect(api.post.mock.calls[0][1].idempotency_key).toBe(api.post.mock.calls[1][1].idempotency_key);
  expect(screen.getAllByText(prompt)).toHaveLength(1);
});

test('integrated chat persists external-processing consent until the user withdraws it', async () => {
  window.localStorage.removeItem('scrapescout.external-ai-consent:org-test%3Auser-test');
  const api = { post: jest.fn()
    .mockResolvedValueOnce({
      conversation_id: 'conversation-2', generation_status: 'consent_required',
      message: { id: 'message-consent', role: 'assistant', content: 'Only this message would be shared; company documents, records, and chat history stay here.', created_at: '2026-12-10T00:00:00Z' },
    })
    .mockResolvedValueOnce({
      conversation_id: 'conversation-2', generation_status: 'generated',
      message: { id: 'message-generated', role: 'assistant', content: 'Synthetic Gemini answer.', created_at: '2026-12-10T00:01:00Z' },
    })
    .mockResolvedValueOnce({
      conversation_id: 'conversation-2', generation_status: 'generated',
      message: { id: 'message-generated-2', role: 'assistant', content: 'Second synthetic answer.', created_at: '2026-12-10T00:02:00Z' },
    }) };
  const assistantProps = { api, providerAvailable: true, externalProcessingConsentRequired: true, consentScope: 'org-test:user-test' };
  const rendered = render(<AssistantConversation {...assistantProps} />);
  fireEvent.change(screen.getByLabelText('Message the assistant'), { target: { value: 'Explain a fictional software concept.' } });
  fireEvent.click(screen.getByRole('button', { name: 'Send message' }));
  await waitFor(() => expect(api.post).toHaveBeenNthCalledWith(1, '/chat', expect.objectContaining({
    message: 'Explain a fictional software concept.', conversation_id: undefined,
    external_processing_consent: false,
  })));
  expect(await screen.findByText('Your message stayed within ScrapeScout. If you opt in below, you can resubmit this prompt for a general answer.')).toBeInTheDocument();
  const consent = screen.getByRole('checkbox');
  fireEvent.click(consent);
  fireEvent.click(screen.getByRole('button', { name: 'Resubmit confirmed prompt' }));
  await waitFor(() => expect(api.post).toHaveBeenNthCalledWith(2, '/chat', expect.objectContaining({
    message: 'Explain a fictional software concept.', conversation_id: 'conversation-2',
    external_processing_consent: true,
  })));
  expect(await screen.findByText('Synthetic Gemini answer.')).toBeInTheDocument();
  expect(screen.getAllByText('Explain a fictional software concept.')).toHaveLength(1);
  expect(screen.queryByText('Only this message would be shared; company documents, records, and chat history stay here.')).not.toBeInTheDocument();
  expect(consent).toBeChecked();
  expect(window.localStorage.getItem('scrapescout.external-ai-consent:org-test%3Auser-test')).toBe('granted');
  fireEvent.change(screen.getByLabelText('Message the assistant'), { target: { value: 'A second eligible synthetic question.' } });
  fireEvent.click(screen.getByRole('button', { name: 'Send message' }));
  await waitFor(() => expect(api.post).toHaveBeenNthCalledWith(3, '/chat', expect.objectContaining({
    message: 'A second eligible synthetic question.', conversation_id: 'conversation-2', external_processing_consent: true,
  })));
  rendered.unmount();
  render(<AssistantConversation {...assistantProps} />);
  const restoredConsent = screen.getByRole('checkbox');
  expect(restoredConsent).toBeChecked();
  fireEvent.click(restoredConsent);
  expect(window.localStorage.getItem('scrapescout.external-ai-consent:org-test%3Auser-test')).toBeNull();
});

test('integrated assistant can answer locally without Gemini consent', async () => {
  const api = { post: jest.fn().mockResolvedValue({
    conversation_id: 'conversation-local', generation_status: 'local_only',
    message: { id: 'message-local', role: 'assistant', content: 'Here’s what I found:\n\n- Synthetic opportunity.', created_at: '2026-12-10T00:00:00Z' },
  }) };
  render(<AssistantConversation api={api} providerAvailable externalProcessingConsentRequired />);
  fireEvent.change(screen.getByLabelText('Message the assistant'), { target: { value: 'Show my authorized projects' } });
  fireEvent.click(screen.getByRole('button', { name: 'Send message' }));
  await waitFor(() => expect(api.post).toHaveBeenCalledWith('/chat', expect.objectContaining({
    message: 'Show my authorized projects', conversation_id: undefined,
    external_processing_consent: false,
  })));
  expect(await screen.findByText('Synthetic opportunity.')).toBeInTheDocument();
  expect(screen.queryByText(/not sent to Gemini/)).not.toBeInTheDocument();
});

test('assistant renders safe Markdown and readable document source links without raw identifiers', async () => {
  const api = { post: jest.fn().mockResolvedValue({
    conversation_id: 'conversation-md',
    message: {
      id: 'message-md', role: 'assistant', content: '## Summary\n\n- **Python** is used.\n- React is used.',
      created_at: '2026-12-10T00:00:00Z', knowledge_source_ids: ['private-version-uuid'],
      knowledge_sources: [{ title: 'Test doc', version_number: 1, href: '/settings/knowledge?documentId=private-document-uuid&versionId=private-version-uuid' }],
    },
  }) };
  render(<AssistantConversation api={api} />);
  fireEvent.change(screen.getByLabelText('Message the assistant'), { target: { value: 'Which technologies?' } });
  fireEvent.click(screen.getByRole('button', { name: 'Send message' }));
  expect(await screen.findByRole('heading', { name: 'Summary' })).toBeInTheDocument();
  expect(screen.getByText('Python')).toBeInTheDocument();
  expect(screen.getByRole('link', { name: 'Source: Test doc · version 1' })).toHaveAttribute('href', expect.stringContaining('/settings/knowledge?'));
  expect(screen.queryByText(/private-version-uuid|private-document-uuid/)).not.toBeInTheDocument();
});

test('assistant renders safe internal workflow navigation as functional links and rejects unsafe destinations', () => {
  render(<AssistantConversation initialMessages={[{
    id: 'navigation', role: 'assistant',
    content: '[Projects](/projects/all) · [Qualified Leads](/projects/qualified) · [Unsafe](javascript:alert(1))',
    createdAt: '2026-12-20T00:00:00Z',
  }]} />);
  expect(screen.getByRole('link', { name: 'Projects' })).toHaveAttribute('href', '/projects/all');
  expect(screen.getByRole('link', { name: 'Qualified Leads' })).toHaveAttribute('href', '/projects/qualified');
  expect(screen.queryByRole('link', { name: 'Unsafe' })).not.toBeInTheDocument();
  expect(screen.getByText((content) => content.includes('[Unsafe](javascript:alert(1)'))).toBeInTheDocument();
});

test('assistant export control downloads only through the authenticated project export API', async () => {
  const originalCreateObjectURL = URL.createObjectURL;
  const originalRevokeObjectURL = URL.revokeObjectURL;
  URL.createObjectURL = jest.fn(() => 'blob:synthetic-export');
  URL.revokeObjectURL = jest.fn();
  const api = { getBlob: jest.fn().mockResolvedValue(new Blob(['id,title\n1,Synthetic'])) };
  try {
    render(<AssistantConversation api={api} initialMessages={[{
      id: 'export-result', role: 'assistant', content: 'Your export is ready.', createdAt: '2026-12-20T00:00:00Z',
      agentExecution: { action_id: 'exports.projects', status: 'completed', download_format: 'csv', download_path: '/projects/export?format=csv&technology=React' },
    }]} />);
    fireEvent.click(screen.getByRole('button', { name: 'Download CSV' }));
    await waitFor(() => expect(api.getBlob).toHaveBeenCalledWith('/projects/export?format=csv&technology=React'));
    expect(URL.createObjectURL).toHaveBeenCalled();
  } finally {
    URL.createObjectURL = originalCreateObjectURL;
    URL.revokeObjectURL = originalRevokeObjectURL;
  }
});

test('assistant history removes the old generic retrieval preamble', () => {
  const { container } = render(<AssistantConversation initialMessages={[{
    id: 'old-answer', role: 'assistant', content: 'The document says:\n\n- Python is used for the service.',
    createdAt: '2026-12-11T00:00:00Z',
  }]} />);
  expect(container.querySelector('.assistant-markdown')?.textContent).toBe('Python is used for the service.');
  expect(screen.queryByText('The document says:')).not.toBeInTheDocument();
});

test('integrated assistant announces persisted conversation changes to other views', async () => {
  const api = { post: jest.fn().mockResolvedValue({
    conversation_id: 'saved-conversation', generation_status: 'local_only',
    message: { id: 'saved-message', role: 'assistant', content: 'Synthetic answer.', created_at: '2026-12-11T00:00:00Z' },
  }) };
  const listener = jest.fn();
  window.addEventListener('scrapescout:conversation-updated', listener);
  try {
    render(<AssistantConversation api={api} />);
    fireEvent.change(screen.getByLabelText('Message the assistant'), { target: { value: 'Show synthetic information' } });
    fireEvent.click(screen.getByRole('button', { name: 'Send message' }));
    await waitFor(() => expect(listener).toHaveBeenCalled());
    expect(listener.mock.calls[0][0].detail).toEqual({ conversationId: 'saved-conversation' });
  } finally {
    window.removeEventListener('scrapescout:conversation-updated', listener);
  }
});

test('assistant requests refresh only the modules with completed persisted workflow steps', async () => {
  const api = { post: jest.fn().mockResolvedValue({
    conversation_id: 'workflow-chat', generation_status: 'local_only',
    message: { id: 'workflow-report', role: 'assistant', content: 'Discovery saved two projects.', created_at: '2026-12-20T00:00:00Z' },
    agent_plan: { steps: [
      { action_id: 'discovery.run', status: 'completed' },
      { action_id: 'assignments.create', status: 'failed' },
    ] },
  }) };
  const listener = jest.fn();
  window.addEventListener('scrapescout:business-data-updated', listener);
  try {
    render(<AssistantConversation api={api} />);
    fireEvent.change(screen.getByLabelText('Message the assistant'), { target: { value: 'Find new projects' } });
    fireEvent.click(screen.getByRole('button', { name: 'Send message' }));
    await waitFor(() => expect(listener).toHaveBeenCalledTimes(1));
    expect(listener.mock.calls[0][0].detail.modules).toContain('projects');
    expect(listener.mock.calls[0][0].detail.modules).not.toContain('assignments');
  } finally {
    window.removeEventListener('scrapescout:business-data-updated', listener);
  }
});

test('assistant renders provider HTML as text rather than executable markup', async () => {
  const api = { post: jest.fn().mockResolvedValue({
    conversation_id: 'conversation-html',
    message: { id: 'message-html', role: 'assistant', content: '<img src=x onerror=alert(1)>', created_at: '2026-12-10T00:00:00Z' },
  }) };
  render(<AssistantConversation api={api} />);
  fireEvent.change(screen.getByLabelText('Message the assistant'), { target: { value: 'Format test' } });
  fireEvent.click(screen.getByRole('button', { name: 'Send message' }));
  expect(await screen.findByText('<img src=x onerror=alert(1)>')).toBeInTheDocument();
  expect(screen.queryByRole('img')).not.toBeInTheDocument();
});

test('legacy local-answer history hides technical notices and raw document excerpts', () => {
  const api = { post: jest.fn() };
  const { container } = render(<AssistantConversation api={api} initialMessages={[{
    id: 'legacy-answer', role: 'assistant',
    content: 'Approved organization knowledge (handled locally; not sent to Gemini): Test doc: Synthetic KB Test. Project Aurora uses Python, React and PostgreSQL.',
    createdAt: '2026-12-11T00:00:00Z',
    knowledgeSources: [{ title: 'Test doc', version_number: 1, href: '/settings/knowledge?documentId=doc&versionId=version' }],
  }]} />);
  expect(container.querySelector('.assistant-markdown')?.textContent).toBe(
    'I found information in Test doc, but this saved reply was too broad. Ask again for the specific detail.'
  );
  expect(screen.getByText(/Source: Test doc/)).toBeInTheDocument();
  expect(screen.queryByText(/handled locally|not sent to Gemini|Synthetic KB Test|Python, React and PostgreSQL/)).not.toBeInTheDocument();
});

test('legacy excerpt answers are replaced with a concise source-aware history message', () => {
  const api = { post: jest.fn() };
  const { container } = render(<AssistantConversation api={api} initialMessages={[{
    id: 'legacy-excerpt', role: 'assistant',
    content: 'Here’s the relevant information:\n\nThe project is a fictional library management system. Its approved technology stack is Python, React and PostgreSQL. Its fictional reference code is AURORA-TEST-729.',
    createdAt: '2026-12-11T00:00:00Z',
    knowledgeSources: [{ title: 'Test doc', version_number: 1, href: '/settings/knowledge?documentId=doc&versionId=version' }],
  }]} />);
  expect(container.querySelector('.assistant-markdown')?.textContent).toBe(
    'I found information in Test doc, but this saved reply was too broad. Ask again for the specific detail.'
  );
  expect(screen.getByText(/Source: Test doc/)).toBeInTheDocument();
  expect(screen.queryByText(/fictional library management system|Python, React and PostgreSQL|AURORA-TEST-729/)).not.toBeInTheDocument();
});
