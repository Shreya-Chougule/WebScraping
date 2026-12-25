import React, { useEffect, useRef, useState } from 'react';
import AssistantMarkdown from './AssistantMarkdown';
import { friendlyAssistantError } from './assistantErrors';
import AgentWorkflowPanel from './AgentWorkflowPanel';
import AgentAutomationPanel from './AgentAutomationPanel';
import { reconcileConfirmedTurn } from './conversationHistory';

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

export function resultLinkForAction(actionId) {
  if (actionId === 'discovery.capabilities' || actionId === 'discovery.compare_outcomes') return '/projects/sources';
  if (actionId === 'execution.history') return '/projects/activity';
  if (/^intakes\./.test(actionId)) return '/projects/intake';
  if (/^(discovery\.|opportunities\.|qualification\.)/.test(actionId)) {
    return actionId.startsWith('qualification.') || actionId === 'opportunities.rank' ? '/projects/qualified' : '/projects/all';
  }
  if (/^assignments\./.test(actionId)) return '/projects/assignments';
  if (/^(communications\.|contacts\.|templates\.)/.test(actionId)) return '/projects/communications';
  if (/^(follow_ups\.|reminders\.|escalations\.)/.test(actionId)) return '/projects/follow-ups';
  if (/^(deals\.|proposals\.|pricing\.|negotiations\.)/.test(actionId)) {
    return actionId.startsWith('deals.') ? '/projects/deals' : '/projects/proposals';
  }
  if (/^automation\./.test(actionId)) return '/settings/automation';
  if (actionId.startsWith('analytics.')) return '/dashboard';
  if (actionId.startsWith('team.')) return '/settings/team';
  if (actionId.startsWith('knowledge.')) return '/settings/knowledge';
  if (actionId.startsWith('notifications.')) return '/notifications';
  if (actionId.startsWith('exports.')) return '/exports';
  return null;
}

function WorkflowResults({ execution }) {
  const steps = Array.isArray(execution?.steps) ? execution.steps : [];
  if (!steps.length) return null;
  const labels = {
    records_examined: 'examined', records_extracted: 'extracted',
    records_persistence_succeeded: 'saved or reused', records_newly_persisted: 'newly saved',
    records_skipped_duplicate_existing: 'existing duplicates', records_skipped_duplicate_in_batch: 'in-run duplicates',
    records_persistence_failed: 'persistence failures', records_qualification_approved: 'approved',
    records_qualification_rejected: 'rejected', records_qualification_pending: 'pending review',
    records_automatically_promoted: 'promoted for qualification',
  };
  return <section className="assistant-execution-results" aria-label="Persisted workflow results">
    <h4>Saved workflow results</h4>
    {steps.map((step, index) => {
      const actionId = String(step.action_id || '');
      const link = resultLinkForAction(actionId);
      const metrics = Object.entries(step.counts || {}).filter(([key, value]) => labels[key] && Number.isFinite(value));
      const items = Array.isArray(step.items) ? step.items : [];
      return <article key={`${step.step_key || actionId}-${index}`}>
        <strong>{actionId.split(/[._-]/).filter(Boolean).map((word) => word[0]?.toUpperCase() + word.slice(1)).join(' ') || 'Workflow step'}</strong>
        <span className={`assistant-result-status assistant-result-status--${String(step.status || 'unknown').replace(/[^a-z_]/g, '')}`}>{String(step.status || 'unknown').replaceAll('_', ' ')}</span>
        {step.message && <p>{step.message}</p>}
        {step.explanation && <p>{step.explanation}</p>}
        {metrics.length > 0 && <p>{metrics.map(([key, value]) => `${labels[key]}: ${value ?? 'unavailable'}`).join(' · ')}</p>}
        {items.length > 0 && <ul>{items.slice(0, 5).map((item, itemIndex) => <li key={item.reference || item.id || itemIndex}>
          {link ? <a href={link}>{item.title || 'Saved record'}</a> : <span>{item.title || 'Saved record'}</span>}
          {item.reference && <span> · Ref {item.reference}</span>}
          {item.status && <span> · {String(item.status).replaceAll('_', ' ')}</span>}
          {item.qualification_score != null && <span> · {item.qualification_score}/100</span>}
          {item.priority && <span> · {item.priority} priority</span>}
          {item.assigned_to_name && <span> · Owner: {item.assigned_to_name}</span>}
          {Array.isArray(item.missing_evidence) && item.missing_evidence.length > 0
            && <span> · Missing evidence: {item.missing_evidence.slice(0, 3).join(', ')}</span>}
        </li>)}</ul>}
        {link && <a className="assistant-results-module-link" href={link}>Open related module</a>}
      </article>;
    })}
  </section>;
}

function ProjectExportDownload({ execution, api }) {
  const [loading, setLoading] = useState(false);
  const [error, setError] = useState('');
  const path = typeof execution?.download_path === 'string'
    && execution.download_path.startsWith('/projects/export?')
    && !execution.download_path.startsWith('//')
    ? execution.download_path : '';
  if (!path || typeof api?.getBlob !== 'function') return null;
  const format = execution.download_format === 'excel' ? 'excel' : 'csv';
  const download = async () => {
    if (loading) return;
    setLoading(true);
    setError('');
    try {
      const blob = await api.getBlob(path);
      if (!blob || blob.size === 0) {
        setError('There are no matching projects to export.');
        return;
      }
      const objectUrl = URL.createObjectURL(blob);
      const anchor = document.createElement('a');
      anchor.href = objectUrl;
      anchor.download = `scrapescout-projects.${format === 'excel' ? 'xlsx' : 'csv'}`;
      document.body.appendChild(anchor);
      anchor.click();
      anchor.remove();
      window.setTimeout(() => URL.revokeObjectURL(objectUrl), 1000);
    } catch {
      setError('The export could not be downloaded. Check your access and try again.');
    } finally {
      setLoading(false);
    }
  };
  return <div className="assistant-export-download">
    <button type="button" onClick={download} disabled={loading}>
      {loading ? 'Preparing download…' : `Download ${format.toUpperCase()}`}
    </button>
    {error && <p role="alert">{error}</p>}
  </div>;
}

export default function AssistantConversation({ compact = false, showActivityPanels = true, onAgentActivity, sessionKey = 'assistant', title = 'Message the assistant', initialMessages, onMessagesChange, api, demoMode = false, readOnly = false, role = 'viewer', providerAvailable = false, externalProcessingConsentRequired = false, consentScope = '', initialConversationId, onConversationId, initialPromptRequest = null, onInitialPromptConsumed }) {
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
  const [agentRefreshToken, setAgentRefreshToken] = useState(0);
  const [copiedMessageId, setCopiedMessageId] = useState('');
  const [showScrollToLatest, setShowScrollToLatest] = useState(false);
  const requestKeyRef = useRef(null);
  const sendingRef = useRef(false);
  const shouldFollowMessagesRef = useRef(true);
  const consentRequired = !demoMode && providerAvailable && externalProcessingConsentRequired;
  const showConsentControl = !demoMode && (externalProcessingConsentRequired || externalProcessingConsent);
  const messageListRef = useRef(null);
  const inputRef = useRef(null);
  const consumedPromptRequestRef = useRef('');

  useEffect(() => {
    const requestId = String(initialPromptRequest?.id || '');
    const message = String(initialPromptRequest?.message || '').trim();
    if (!requestId || !message || requestId === consumedPromptRequestRef.current || readOnly) return;
    consumedPromptRequestRef.current = requestId;
    setDraft(message);
    setError('');
    inputRef.current?.focus();
    onInitialPromptConsumed?.(requestId);
  }, [initialPromptRequest?.id, initialPromptRequest?.message, onInitialPromptConsumed, readOnly]);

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

  const scrollToLatest = (behavior = 'smooth') => {
    const list = messageListRef.current;
    if (!list) return;
    list.scrollTo?.({ top: list.scrollHeight, behavior });
    if (!list.scrollTo) list.scrollTop = list.scrollHeight;
    shouldFollowMessagesRef.current = true;
    setShowScrollToLatest(false);
  };

  useEffect(() => {
    const list = messageListRef.current;
    if (!list) return;
    if (shouldFollowMessagesRef.current) {
      window.requestAnimationFrame(() => scrollToLatest('smooth'));
    } else {
      setShowScrollToLatest(list.scrollHeight - list.scrollTop - list.clientHeight > 80);
    }
  }, [messages, loading]);

  const copyMessage = async (message) => {
    try {
      if (!navigator.clipboard?.writeText) throw new Error('Clipboard access is unavailable.');
      await navigator.clipboard.writeText(String(message.content || ''));
      setCopiedMessageId(message.id);
      window.setTimeout(() => setCopiedMessageId((current) => current === message.id ? '' : current), 1400);
    } catch {
      setCopiedMessageId(`failed:${message.id}`);
      window.setTimeout(() => setCopiedMessageId((current) => current === `failed:${message.id}` ? '' : current), 1800);
    }
  };
  const updateMessages = (update) => {
    if (onMessagesChange) onMessagesChange(update);
    else setLocalMessages(update);
  };

  const sendMessage = async (value = draft, { resubmission = false } = {}) => {
    const content = value.trim();
    if (!content || loading || readOnly || sendingRef.current) return;
    sendingRef.current = true;
    shouldFollowMessagesRef.current = true;
    setShowScrollToLatest(false);
    const consentGranted = consentRequired && externalProcessingConsent;
    if (api && (
      !requestKeyRef.current
      || requestKeyRef.current.content !== content
      || requestKeyRef.current.conversationId !== (conversationId || '')
    )) {
      requestKeyRef.current = {
        key: typeof crypto !== 'undefined' && typeof crypto.randomUUID === 'function'
          ? crypto.randomUUID() : `${Date.now()}-${Math.random().toString(16).slice(2)}`,
        content,
        conversationId: conversationId || '',
        optimisticMessageId: `${Date.now()}-${Math.random().toString(16).slice(2)}-user`,
      };
    }
    setError('');
    setDraft('');
    setPendingConsentMessage('');
    if (!resubmission) {
      const optimisticMessageId = requestKeyRef.current?.optimisticMessageId || `${Date.now()}-user`;
      updateMessages((current) => current.some((message) => message.id === optimisticMessageId)
        ? current
        : [...current, { id: optimisticMessageId, role: 'user', content, createdAt: new Date().toISOString() }]);
    }
    setLoading(true);
    if (api) {
      try {
        const requestBody = {
          message: content,
          conversation_id: conversationId || undefined,
          idempotency_key: requestKeyRef.current.key,
        };
        if (consentRequired) requestBody.external_processing_consent = consentGranted;
        const response = await api.post('/chat', requestBody);
        if (
          !response?.conversation_id
          || !response?.message?.id
          || response.message.role !== 'assistant'
          || typeof response.message.content !== 'string'
        ) {
          throw new Error('The assistant returned an incomplete response. Retrying the same message is safe.');
        }
        const requestTurn = requestKeyRef.current;
        requestKeyRef.current = null;
        setAgentRefreshToken((current) => current + 1);
        if (response.agent_plan || response.agent_execution) onAgentActivity?.();
        setConversationId(response.conversation_id);
        onConversationId?.(response.conversation_id);
        const mutationModules = new Set();
        const completedSteps = response.agent_plan?.steps || [];
        for (const step of completedSteps) {
          if (step.status !== 'completed') continue;
          const actionId = String(step.action_id || '');
          if (/^(discovery\.|intakes\.|qualification\.|opportunities\.)/.test(actionId)) {
            ['projects', 'intake', 'qualified', 'dashboard', 'discovery'].forEach((value) => mutationModules.add(value));
          }
          if (/^assignments\./.test(actionId)) ['assignments', 'team', 'dashboard', 'notifications'].forEach((value) => mutationModules.add(value));
          if (/^(communications\.|follow_ups\.|reminders\.|escalations\.|notifications\.)/.test(actionId)) ['communications', 'followups', 'notifications', 'dashboard'].forEach((value) => mutationModules.add(value));
          if (/^(deals\.|proposals\.|pricing\.|negotiations\.)/.test(actionId)) ['deals', 'proposals', 'notifications', 'dashboard'].forEach((value) => mutationModules.add(value));
          if (/^automation\./.test(actionId)) ['automation', 'scheduler', 'dashboard'].forEach((value) => mutationModules.add(value));
        }
        if (mutationModules.size > 0) {
          window.dispatchEvent(new CustomEvent('scrapescout:business-data-updated', {
            detail: { modules: [...mutationModules] },
          }));
        }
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
          const assistantMessage = {
            id: response.message.id,
            role: response.message.role,
            content: response.message.content,
            createdAt: response.message.created_at,
            knowledgeSourceIds: response.message.knowledge_source_ids || [],
            applicationSourceIds: response.message.application_source_ids || [],
            knowledgeSources: response.message.knowledge_sources || response.knowledge_sources || [],
            applicationSources: response.message.application_sources || response.application_sources || [],
            agentPlan: response.agent_plan || null,
            agentExecution: response.agent_execution || null,
          };
          return reconcileConfirmedTurn(
            visible,
            requestTurn?.optimisticMessageId,
            response.user_message_id,
            assistantMessage,
            response.user_message_created_at,
          );
        });
      } catch (requestError) {
        setError(friendlyAssistantError(requestError));
        // Keep the failed prompt ready so retrying keeps the same server key
        // and does not create a second optimistic message.
        setDraft(content);
      } finally {
        sendingRef.current = false;
        setLoading(false);
      }
      return;
    }
    sendingRef.current = false;
    setError('The assistant is temporarily unavailable. Please try again later.');
    setLoading(false);
  };

  const submit = (event) => {
    event.preventDefault();
    sendMessage();
  };

  return (
    <div className={`assistant-conversation${compact ? ' compact' : ''}`}>
      <div className="assistant-message-list" ref={messageListRef} onScroll={(event) => {
        const list = event.currentTarget;
        const atBottom = list.scrollHeight - list.scrollTop - list.clientHeight < 80;
        shouldFollowMessagesRef.current = atBottom;
        setShowScrollToLatest(!atBottom);
      }} role="log" aria-label="Conversation" aria-live="polite" aria-relevant="additions">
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
            <div className="assistant-message-heading">
              <div className="assistant-message-label">{message.role === 'user' ? 'You' : 'ScrapeScout Assistant'}</div>
              <button type="button" className="assistant-copy-message" onClick={() => copyMessage(message)} aria-label={`Copy ${message.role === 'user' ? 'your' : 'assistant'} message`} title="Copy message">
                {copiedMessageId === message.id ? 'Copied' : copiedMessageId === `failed:${message.id}` ? 'Copy unavailable' : 'Copy'}
              </button>
            </div>
            <AssistantMarkdown>{userFacingMessageContent(message)}</AssistantMarkdown>
            <SourceReferences knowledge={message.knowledgeSources || []} application={message.applicationSources || []} />
            {message.agentPlan?.steps?.length > 0 && (
              <section className="assistant-action-plan" aria-label="Action plan">
                <strong>{message.agentExecution?.status === 'completed' ? 'Completed action' : 'Action status'}</strong>
                {message.agentPlan.steps.map((step) => (
                  <p key={step.step_id}>
                    <span>{String(step.action_id || 'Requested action').split(/[._-]/).filter(Boolean).map((part) => part[0]?.toUpperCase() + part.slice(1)).join(' ')}</span>
                    {' · '}{String(step.status || 'proposed').replaceAll('_', ' ')}
                  </p>
                ))}
              </section>
            )}
            <WorkflowResults execution={message.agentExecution} />
            <ProjectExportDownload execution={message.agentExecution} api={api} />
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
        {error && <div className="assistant-error" role="alert"><span>{error}</span>{!readOnly && <button type="button" onClick={() => sendMessage(requestKeyRef.current?.content || draft)}>Retry</button>}</div>}
        {showScrollToLatest && <button type="button" className="assistant-scroll-latest" onClick={() => scrollToLatest()} aria-label="Scroll to latest message">Latest message ↓</button>}
      </div>
      {showActivityPanels && !demoMode && typeof api?.get === 'function' && (
        <details className={`assistant-automation-details assistant-activity-details${compact ? ' chatbot-workflow-details' : ''}`}>
          <summary>Action approvals and recent activity</summary>
          <AgentWorkflowPanel api={api} role={role} refreshToken={agentRefreshToken} />
        </details>
      )}
      {showActivityPanels && !demoMode && typeof api?.get === 'function' && <details className="assistant-automation-details">
        <summary>Automation controls and recent runs</summary>
        <AgentAutomationPanel api={api} role={role} refreshToken={agentRefreshToken} compact />
      </details>}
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
