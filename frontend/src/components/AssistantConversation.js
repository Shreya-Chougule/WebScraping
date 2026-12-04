import React, { useEffect, useRef, useState } from 'react';
import { getMockAssistantReply } from '../mocks/chatbotMock';

export const SUGGESTED_PROMPTS = [
  'Find projects related to Artificial Intelligence.',
  'Show projects requiring Python.',
  'Explain the requirements of a selected project.',
  'Find recently added opportunities.',
  'Summarize available project opportunities.',
];

function timestampLabel(value) {
  const date = new Date(value);
  return Number.isNaN(date.getTime()) ? '' : date.toLocaleTimeString([], { hour: 'numeric', minute: '2-digit' });
}

export default function AssistantConversation({ compact = false, sessionKey = 'assistant', title = 'Message the assistant', initialMessages, onMessagesChange }) {
  const [localMessages, setLocalMessages] = useState(initialMessages || []);
  const messages = initialMessages === undefined ? localMessages : initialMessages;
  const [draft, setDraft] = useState('');
  const [loading, setLoading] = useState(false);
  const [error, setError] = useState('');
  const timerRef = useRef(null);
  const endRef = useRef(null);
  const inputRef = useRef(null);

  useEffect(() => () => window.clearTimeout(timerRef.current), []);
  useEffect(() => { endRef.current?.scrollIntoView?.({ behavior: 'smooth', block: 'end' }); }, [messages, loading]);
  const updateMessages = (update) => {
    if (onMessagesChange) onMessagesChange(update);
    else setLocalMessages(update);
  };

  const sendMessage = (value = draft) => {
    const content = value.trim();
    if (!content || loading) return;
    setError('');
    setDraft('');
    updateMessages((current) => [...current, { id: `${Date.now()}-user`, role: 'user', content, createdAt: new Date().toISOString() }]);
    setLoading(true);
    timerRef.current = window.setTimeout(() => {
      try {
        updateMessages((current) => [...current, { id: `${Date.now()}-assistant`, role: 'assistant', content: getMockAssistantReply(content), createdAt: new Date().toISOString() }]);
      } catch {
        setError('The demo assistant could not prepare a reply. Please try again.');
      } finally {
        setLoading(false);
      }
    }, 500);
  };

  const submit = (event) => {
    event.preventDefault();
    sendMessage();
  };

  return (
    <div className={`assistant-conversation${compact ? ' compact' : ''}`}>
      <div className="assistant-message-list" role="log" aria-label="Conversation" aria-live="polite" aria-relevant="additions">
        {messages.length === 0 && !loading && (
          <div className="assistant-empty-state">
            <div className="assistant-empty-icon" aria-hidden="true">✦</div>
            <h3>What would you like to explore?</h3>
            <p>Choose a prompt to preview this local chatbot demo.</p>
            <div className="assistant-prompts">
              {SUGGESTED_PROMPTS.map((prompt) => (
                <button type="button" className="assistant-prompt" key={prompt} onClick={() => sendMessage(prompt)}>
                  {prompt}
                </button>
              ))}
            </div>
          </div>
        )}
        {messages.map((message) => (
          <article className={`assistant-message ${message.role}`} key={message.id}>
            <div className="assistant-message-label">{message.role === 'user' ? 'You' : 'ScrapeScout Assistant'}</div>
            <p>{message.content}</p>
            <time dateTime={message.createdAt}>{timestampLabel(message.createdAt)}</time>
          </article>
        ))}
        {loading && <div className="assistant-typing" role="status"><span className="typing-dots" aria-hidden="true">•••</span> Assistant is typing…</div>}
        {error && <div className="assistant-error" role="alert"><span>{error}</span><button type="button" onClick={() => sendMessage(messages[messages.length - 1]?.content || '')}>Retry</button></div>}
        <div ref={endRef} />
      </div>
      <form className="assistant-composer" onSubmit={submit}>
        <label className="visually-hidden" htmlFor={`assistant-input-${sessionKey}`}>{title}</label>
        <textarea
          id={`assistant-input-${sessionKey}`}
          ref={inputRef}
          value={draft}
          onChange={(event) => setDraft(event.target.value)}
          onKeyDown={(event) => {
            if (event.key === 'Enter' && !event.shiftKey) {
              event.preventDefault();
              submit(event);
            }
          }}
          placeholder="Ask about project opportunities…"
          rows={compact ? 1 : 2}
          disabled={loading}
          aria-describedby={`assistant-demo-note-${sessionKey}`}
        />
        <button className="primary-btn assistant-send" type="submit" disabled={loading || !draft.trim()} aria-label="Send message">
          {loading ? 'Sending…' : 'Send'}
        </button>
        <span className="assistant-demo-note" id={`assistant-demo-note-${sessionKey}`}>Local demo only · No live AI or project search</span>
      </form>
    </div>
  );
}
