import React, { useEffect, useRef, useState } from 'react';
import AssistantMarkdown from './AssistantMarkdown';
import { friendlyAssistantError } from './assistantErrors';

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

function readExternalConsent(key) {
  if (!key) return false;
  try { return window.localStorage.getItem(key) === 'granted'; } catch { return false; }
}

function userFacingMessageContent(message) {
  const content = String(message?.content || '');
  const oldRetrievalPreamble = content.match(/^The document says:\s*/i);
  if (oldRetrievalPreamble) return content.slice(oldRetrievalPreamble[0].length).trim();
  const legacyPrefix = content.slice(0, 160).normalize('NFKC')
    .replace(/â€™/g, "'")
    .replace(/[’‘`´\uFFFD]/g, "'")
    .toLowerCase();
  const isLegacyInternalNotice = /^approved organization knowledge \(handled locally; not sent to gemini\):/.test(legacyPrefix);
  const isLegacyExcerpt = /^here'?s the relevant information:/.test(legacyPrefix);
  if (!isLegacyInternalNotice && !isLegacyExcerpt) {
    return content;
  }
  const title = message?.knowledgeSources?.[0]?.title;
  return title
    ? `I found information in **${title}**, but this saved reply was too broad. Ask again for the specific detail.`
    : 'I found information in an approved company document, but this saved reply was too broad. Ask again for the specific detail.';
}

function SourceReferences({ knowledge = [], application = [] }) {
  if (!knowledge.length && !application.length) return null;
  return <section className="assistant-message-sources" aria-label="Sources">
    <strong>Sources</strong>
    <ul>
      {knowledge.map((source, index) => {
        const label = `Source: ${source.title || 'Approved document'}${source.version_number ? ` · version ${source.version_number}` : ''}`;
        return <li key={`knowledge-${source.document_id || index}-${source.version_number || ''}`}>
          {source.href ? <a href={source.href}>{label}</a> : <span>{label}</span>}
        </li>;
      })}
      {application.map((source, index) => <li key={`application-${index}`}>
        <span>{[
          source.title || 'Authorized organization record',
          source.category,
          source.qualification_status,
          source.status,
          source.stage,
        ].filter(Boolean).join(' · ')}</span>
      </li>)}
    </ul>
  </section>;
}

export default function AssistantConversation({ compact = false, sessionKey = 'assistant', title = 'Message the assistant', initialMessages, onMessagesChange, api, demoMode = false, readOnly = false, providerAvailable = false, externalProcessingConsentRequired = false, consentScope = '', initialConversationId, onConversationId }) {
  const [localMessages, setLocalMessages] = useState(initialMessages || []);
  const messages = initialMessages === undefined ? localMessages : initialMessages;
  const [draft, setDraft] = useState('');
  const [loading, setLoading] = useState(false);
  const [error, setError] = useState('');
  const [conversationId, setConversationId] = useState(initialConversationId || null);
  const [escalation, setEscalation] = useState(null);
  const consentPreferenceKey = consentScope ? `scrapescout.external-ai-consent:${encodeURIComponent(consentScope)}` : '';
  const [externalProcessingConsent, setExternalProcessingConsent] = useState(() => readExternalConsent(consentPreferenceKey));
  const [pendingConsentMessage, setPendingConsentMessage] = useState('');
  const consentRequired = !demoMode && providerAvailable && externalProcessingConsentRequired;
  const showConsentControl = !demoMode && (externalProcessingConsentRequired || externalProcessingConsent);
  const endRef = useRef(null);
  const inputRef = useRef(null);

  useEffect(() => {
    if (initialConversationId) setConversationId(initialConversationId);
  }, [initialConversationId]);

  useEffect(() => {
    setExternalProcessingConsent(readExternalConsent(consentPreferenceKey));
  }, [consentPreferenceKey]);

  useEffect(() => {
    if (!consentPreferenceKey) return undefined;
    const syncConsent = (event) => {
      if (event.type === 'scrapescout:external-ai-consent' || event.key === consentPreferenceKey) {
        setExternalProcessingConsent(readExternalConsent(consentPreferenceKey));
      }
    };
    window.addEventListener('storage', syncConsent);
    window.addEventListener('scrapescout:external-ai-consent', syncConsent);
    return () => {
      window.removeEventListener('storage', syncConsent);
      window.removeEventListener('scrapescout:external-ai-consent', syncConsent);
    };
  }, [consentPreferenceKey]);

  useEffect(() => { endRef.current?.scrollIntoView?.({ behavior: 'smooth', block: 'end' }); }, [messages, loading]);
  const updateMessages = (update) => {
    if (onMessagesChange) onMessagesChange(update);
    else setLocalMessages(update);
  };

  const sendMessage = async (value = draft, { resubmission = false } = {}) => {
    const content = value.trim();
    if (!content || loading || readOnly) return;
    const consentGranted = consentRequired && externalProcessingConsent;
    setError('');
    setDraft('');
    setPendingConsentMessage('');
    if (!resubmission) {
      updateMessages((current) => [...current, { id: `${Date.now()}-user`, role: 'user', content, createdAt: new Date().toISOString() }]);
    }
    setLoading(true);
    if (api) {
      try {
        const requestBody = {
          message: content,
          conversation_id: conversationId || undefined,
        };
        if (consentRequired) requestBody.external_processing_consent = consentGranted;
        const response = await api.post('/chat', requestBody);
        setConversationId(response.conversation_id);
        onConversationId?.(response.conversation_id);
        if (!demoMode && response.conversation_id) {
          window.dispatchEvent(new CustomEvent('scrapescout:conversation-updated', {
            detail: { conversationId: response.conversation_id },
          }));
        }
        setEscalation(response.is_escalated ? {
          reason: response.escalation_reason,
          notificationStatus: response.escalation_notification_status || 'unavailable',
        } : null);
        if (response.generation_status === 'consent_required') setPendingConsentMessage(content);
        updateMessages((current) => {
          const visible = resubmission && response.generation_status !== 'consent_required'
            ? current.filter((message) => !(
              message.role === 'assistant'
              && message.content.includes('Only this message would be shared; company documents, records, and chat history stay here.')
            ))
            : current;
          return [...visible, {
            id: response.message.id,
            role: response.message.role,
            content: response.message.content,
            createdAt: response.message.created_at,
            knowledgeSourceIds: response.message.knowledge_source_ids || [],
            applicationSourceIds: response.message.application_source_ids || [],
            knowledgeSources: response.message.knowledge_sources || response.knowledge_sources || [],
            applicationSources: response.message.application_sources || response.application_sources || [],
          }];
        });
      } catch (requestError) {
        setError(friendlyAssistantError(requestError));
      } finally { setLoading(false); }
      return;
    }
    setError('The assistant is temporarily unavailable. Please try again later.');
    setLoading(false);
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
        <p>{demoMode ? 'Choose a prompt to explore synthetic demonstration data.' : 'Ask a question in your own words. I’ll use information available to your role.'}</p>
            <div className="assistant-prompts">
              {SUGGESTED_PROMPTS.map((prompt) => (
                <button type="button" className="assistant-prompt" key={prompt} disabled={readOnly} onClick={() => sendMessage(prompt)}>
                  {prompt}
                </button>
              ))}
            </div>
          </div>
        )}
        {messages.map((message) => (
          <article className={`assistant-message ${message.role}`} key={message.id}>
            <div className="assistant-message-label">{message.role === 'user' ? 'You' : 'ScrapeScout Assistant'}</div>
            <AssistantMarkdown>{userFacingMessageContent(message)}</AssistantMarkdown>
            <SourceReferences knowledge={message.knowledgeSources || []} application={message.applicationSources || []} />
            <time dateTime={message.createdAt}>{timestampLabel(message.createdAt)}</time>
          </article>
        ))}
        {escalation && <p role="status">This request needs review by an authorized team member. Your request has not changed any business record.</p>}
        {pendingConsentMessage && consentRequired && (
          <div className="assistant-consent-retry" role="status">
            <span>Your message stayed within ScrapeScout. If you opt in below, you can resubmit this prompt for a general answer.</span>
            <button type="button" disabled={!externalProcessingConsent || loading} onClick={() => sendMessage(pendingConsentMessage, { resubmission: true })}>Resubmit confirmed prompt</button>
          </div>
        )}
        {loading && <div className="assistant-typing" role="status"><span className="typing-dots" aria-hidden="true">•••</span> Thinking through your question…</div>}
        {error && <div className="assistant-error" role="alert"><span>{error}</span>{!readOnly && <button type="button" onClick={() => sendMessage(messages[messages.length - 1]?.content || '')}>Retry</button>}</div>}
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
          placeholder="Ask a question or follow up…"
          rows={compact ? 1 : 2}
          disabled={loading || readOnly}
          aria-describedby={`assistant-demo-note-${sessionKey}`}
        />
        <button className="primary-btn assistant-send" type="submit" disabled={loading || readOnly || !draft.trim()} aria-label="Send message">
          {loading ? 'Thinking…' : 'Send'}
        </button>
        {showConsentControl && (
          <label className="assistant-external-consent">
            <input
              type="checkbox"
              checked={externalProcessingConsent}
              onChange={(event) => {
                const granted = event.target.checked;
                setExternalProcessingConsent(granted);
                if (consentPreferenceKey) {
                  try {
                    if (granted) window.localStorage.setItem(consentPreferenceKey, 'granted');
                    else window.localStorage.removeItem(consentPreferenceKey);
                    window.dispatchEvent(new Event('scrapescout:external-ai-consent'));
                  } catch { /* Keep consent in component state if storage is unavailable. */ }
                }
              }}
              disabled={loading || readOnly || (!providerAvailable && !externalProcessingConsent)}
            />
            <span>Allow eligible prompts you type to be sent to Gemini. This choice is saved in this browser for your account and organization until you turn it off. Only the current prompt is sent; private records, documents and conversation history stay in ScrapeScout. Sensitive content is blocked. Gemini's free tier may use submitted content to improve Google products.</span>
          </label>
        )}
        <span className="assistant-demo-note" id={`assistant-demo-note-${sessionKey}`}>
          {readOnly ? 'You can review your conversations, but cannot send messages.' : demoMode ? 'Local demo · synthetic data' : providerAvailable ? 'Private company information stays within ScrapeScout. External answers are optional.' : 'I can still help with approved company information. External answers are temporarily unavailable.'}
        </span>
      </form>
    </div>
  );
}
