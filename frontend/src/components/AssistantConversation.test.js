import React from 'react';
import { fireEvent, render, screen, waitFor } from '@testing-library/react';
import AssistantConversation from './AssistantConversation';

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
  await waitFor(() => expect(api.post).toHaveBeenCalledWith('/chat', { message: 'Explain the synthetic service.', conversation_id: undefined }));
  expect(await screen.findByText('Grounded synthetic answer.')).toBeInTheDocument();
  expect(screen.getByText(/Synthetic guide · version 3/)).toBeInTheDocument();
  expect(screen.getByText(/Python opportunity · Web · pending_review/)).toBeInTheDocument();
});

test('demo chat reports API failure without using the browser mock provider', async () => {
  const api = { post: jest.fn().mockRejectedValue(new Error('503 unavailable')) };
  render(<AssistantConversation api={api} demoMode />);
  fireEvent.change(screen.getByLabelText('Message the assistant'), { target: { value: 'Tell me about the organization.' } });
  fireEvent.click(screen.getByRole('button', { name: 'Send message' }));
  expect(await screen.findByRole('alert')).toHaveTextContent('I couldn’t get a response just now. Please try again in a moment.');
  expect(screen.getByRole('alert')).not.toHaveTextContent('503 unavailable');
  expect(screen.queryByText(/mock reply/i)).not.toBeInTheDocument();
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
  await waitFor(() => expect(api.post).toHaveBeenNthCalledWith(1, '/chat', {
    message: 'Explain a fictional software concept.', conversation_id: undefined,
    external_processing_consent: false,
  }));
  expect(await screen.findByText('Your message stayed within ScrapeScout. If you opt in below, you can resubmit this prompt for a general answer.')).toBeInTheDocument();
  const consent = screen.getByRole('checkbox');
  fireEvent.click(consent);
  fireEvent.click(screen.getByRole('button', { name: 'Resubmit confirmed prompt' }));
  await waitFor(() => expect(api.post).toHaveBeenNthCalledWith(2, '/chat', {
    message: 'Explain a fictional software concept.', conversation_id: 'conversation-2',
    external_processing_consent: true,
  }));
  expect(await screen.findByText('Synthetic Gemini answer.')).toBeInTheDocument();
  expect(screen.getAllByText('Explain a fictional software concept.')).toHaveLength(1);
  expect(screen.queryByText('Only this message would be shared; company documents, records, and chat history stay here.')).not.toBeInTheDocument();
  expect(consent).toBeChecked();
  expect(window.localStorage.getItem('scrapescout.external-ai-consent:org-test%3Auser-test')).toBe('granted');
  fireEvent.change(screen.getByLabelText('Message the assistant'), { target: { value: 'A second eligible synthetic question.' } });
  fireEvent.click(screen.getByRole('button', { name: 'Send message' }));
  await waitFor(() => expect(api.post).toHaveBeenNthCalledWith(3, '/chat', {
    message: 'A second eligible synthetic question.', conversation_id: 'conversation-2', external_processing_consent: true,
  }));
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
  await waitFor(() => expect(api.post).toHaveBeenCalledWith('/chat', {
    message: 'Show my authorized projects', conversation_id: undefined,
    external_processing_consent: false,
  }));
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
