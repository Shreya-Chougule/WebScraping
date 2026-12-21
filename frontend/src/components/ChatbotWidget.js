import React, { useEffect, useRef, useState } from 'react';
import AssistantConversation from './AssistantConversation';
import { friendlyConversationError } from './assistantErrors';
import { mergeConversationMessages } from './conversationHistory';

export default function ChatbotWidget({ api, demoMode = false, readOnly = false, currentUser, hideWhenFullPage = false }) {
  const [open, setOpen] = useState(false);
  const [minimized, setMinimized] = useState(false);
  const [expanded, setExpanded] = useState(false);
  const [providerStatus, setProviderStatus] = useState(null);
  const [savedMessages, setSavedMessages] = useState([]);
  const [conversation, setConversation] = useState(null);
  const [historyError, setHistoryError] = useState('');
  const [historyLoadedFor, setHistoryLoadedFor] = useState('');
  const launcherRef = useRef(null);
  const panelRef = useRef(null);

  useEffect(() => {
    if (open && !minimized) {
      panelRef.current?.querySelector('textarea')?.focus();
    }
  }, [open, minimized]);

  useEffect(() => {
    if (!open || demoMode || !api) return undefined;
    let cancelled = false;
    api.get('/chat/status').then((status) => {
      if (!cancelled) setProviderStatus(status);
    }).catch(() => {
      if (!cancelled) setProviderStatus({ status_unavailable: true });
    });
    return () => { cancelled = true; };
  }, [api, demoMode, open]);

  useEffect(() => {
    if (!open || demoMode || !api) return undefined;
    const userKey = currentUser?.id || 'authenticated-user';
    if (historyLoadedFor === userKey) return undefined;
    let cancelled = false;
    setHistoryError('');
    api.get('/chat/conversations?limit=1').then(async (response) => {
      if (cancelled) return;
      const latest = response?.conversations?.[0];
      if (!latest?.id) { setHistoryLoadedFor(userKey); return; }
      const detail = await api.get(`/chat/conversations/${encodeURIComponent(latest.id)}`);
      if (cancelled) return;
      setConversation({ id: latest.id });
      setSavedMessages((detail.messages || []).map((message) => ({
        id: message.id, role: message.role, content: message.content,
        createdAt: message.created_at,
        knowledgeSourceIds: message.knowledge_source_ids || [],
        applicationSourceIds: message.application_source_ids || [],
        knowledgeSources: message.knowledge_sources || [],
        applicationSources: message.application_sources || [],
      })));
      setHistoryLoadedFor(userKey);
    }).catch(() => {
      if (!cancelled) {
        setHistoryError(friendlyConversationError(new Error('history unavailable')));
        setHistoryLoadedFor(userKey);
      }
    });
    return () => { cancelled = true; };
  }, [api, currentUser?.id, demoMode, historyLoadedFor, open]);

  useEffect(() => {
    if (hideWhenFullPage && open) { setOpen(false); setMinimized(false); }
  }, [hideWhenFullPage, open]);

  useEffect(() => {
    if (demoMode || !api) return undefined;
    const syncConversation = async (event) => {
      const conversationId = String(event.detail?.conversationId || '');
      if (!conversationId) return;
      if (event.type === 'scrapescout:conversation-deleted') {
        if (conversation?.id === conversationId) {
          setConversation(null); setSavedMessages([]); setHistoryLoadedFor('');
        }
        return;
      }
      try {
        const detail = await api.get(`/chat/conversations/${encodeURIComponent(conversationId)}`);
        const messages = (detail.messages || []).map((message) => ({
          id: message.id, role: message.role, content: message.content,
          createdAt: message.created_at,
          knowledgeSourceIds: message.knowledge_source_ids || [],
          applicationSourceIds: message.application_source_ids || [],
          knowledgeSources: message.knowledge_sources || [],
          applicationSources: message.application_sources || [],
        }));
        if (!conversation || conversation.id === conversationId) {
          setConversation({ id: conversationId });
          setSavedMessages((current) => mergeConversationMessages(current, messages));
        }
      } catch {
        // The full-page view owns the user-visible error; avoid a second toast.
      }
    };
    window.addEventListener('scrapescout:conversation-updated', syncConversation);
    window.addEventListener('scrapescout:conversation-deleted', syncConversation);
    return () => {
      window.removeEventListener('scrapescout:conversation-updated', syncConversation);
      window.removeEventListener('scrapescout:conversation-deleted', syncConversation);
    };
  }, [api, conversation, demoMode]);

  const closeChat = () => {
    setOpen(false);
    setMinimized(false);
    launcherRef.current?.focus();
  };

  const toggle = () => {
    if (open) {
      setOpen(false);
      setMinimized(false);
    } else {
      setOpen(true);
      setMinimized(false);
    }
  };

  if (hideWhenFullPage) return null;

  return (
    <div className="chatbot-widget">
        <section ref={panelRef} hidden={!open} className={`chatbot-panel${minimized ? ' minimized' : ''}${expanded ? ' expanded' : ''}`} id="scrapescout-chat-panel" aria-label="ScrapeScout chatbot" aria-hidden={!open}>
          <header className="assistant-panel-header chatbot-header">
            <div><strong>ScrapeScout Assistant</strong><span><i className="assistant-status-dot" />{demoMode ? ' Local demo · synthetic data' : readOnly ? ' Your saved conversations are available to review' : ' Private company information stays within ScrapeScout'}</span></div>
            <div className="chatbot-header-actions">
              <button type="button" aria-label={expanded ? 'Restore chat size' : 'Expand chat'} title={expanded ? 'Restore chat size' : 'Expand chat'} onClick={() => { setExpanded((value) => !value); setMinimized(false); }}>{expanded ? '↙' : '↗'}</button>
              <button type="button" aria-label={minimized ? 'Restore chat' : 'Minimize chat'} title={minimized ? 'Restore chat' : 'Minimize chat'} onClick={() => { setMinimized((value) => !value); setExpanded(false); }}>{minimized ? '□' : '−'}</button>
              <button type="button" aria-label="Close chat" onClick={closeChat}>×</button>
            </div>
          </header>
          <div className="chatbot-content" hidden={minimized} aria-hidden={minimized}>
            {historyError && <p className="assistant-history-error" role="status">{historyError}</p>}
            <AssistantConversation
              compact title="Message ScrapeScout Assistant" api={api} demoMode={demoMode}
              readOnly={readOnly} role={currentUser?.role || 'viewer'} providerAvailable={Boolean(providerStatus?.generation_available)}
              externalProcessingConsentRequired={Boolean(providerStatus?.external_processing_consent_required)}
              sessionKey={`floating-${currentUser?.id || 'assistant'}`}
              consentScope={currentUser?.organization_id && currentUser?.id ? `${currentUser.organization_id}:${currentUser.id}` : ''}
              initialMessages={savedMessages} onMessagesChange={setSavedMessages}
              initialConversationId={conversation?.id}
              onConversationId={(id) => setConversation({ id })}
            />
          </div>
      </section>
      <button
        type="button"
        className="chatbot-launcher"
        ref={launcherRef}
        aria-label={open ? 'Close AI Assistant chat' : 'Open AI Assistant chat'}
        aria-controls="scrapescout-chat-panel"
        aria-expanded={open}
        onClick={() => {
          if (open) closeChat();
          else toggle();
        }}
      >
        <span aria-hidden="true">{open ? '×' : '✦'}</span><span className="chatbot-launcher-label">{open ? 'Close chat' : 'Ask AI'}</span>
      </button>
    </div>
  );
}
