import React, { useCallback, useEffect, useMemo, useState } from 'react';
import AssistantConversation from '../components/AssistantConversation';
import { friendlyConversationError } from '../components/assistantErrors';

function mapSavedMessage(message) {
  return {
    id: message.id, role: message.role, content: message.content, createdAt: message.created_at,
    knowledgeSourceIds: message.knowledge_source_ids || [],
    applicationSourceIds: message.application_source_ids || [],
    knowledgeSources: message.knowledge_sources || [],
    applicationSources: message.application_sources || [],
  };
}

export default function AIAssistantPage({ api, demoMode = false, currentUser }) {
  const [conversations, setConversations] = useState([]);
  const [activeId, setActiveId] = useState('');
  const [historyError, setHistoryError] = useState('');
  const activeConversation = conversations.find((conversation) => conversation.id === activeId) || conversations[0];
  const [historyLoading, setHistoryLoading] = useState(true);
  const [providerStatus, setProviderStatus] = useState(null);
  const readOnly = currentUser?.role === 'viewer';

  useEffect(() => {
    if (demoMode) { setProviderStatus({ can_send: true, generation_available: false }); return undefined; }
    let cancelled = false;
    api.get('/chat/status').then((status) => { if (!cancelled) setProviderStatus(status); })
      .catch(() => { if (!cancelled) setProviderStatus({ status_unavailable: true }); });
    return () => { cancelled = true; };
  }, [api, demoMode]);

  useEffect(() => {
    if (!api) { setHistoryLoading(false); return undefined; }
    let cancelled = false;
    api.get('/chat/conversations').then((response) => {
      if (cancelled) return;
      const saved = (response.conversations || []).map((conversation) => ({
        id: conversation.id, serverId: conversation.id,
        title: conversation.title || 'Saved conversation', messages: [],
      }));
      // A user may start a local conversation while history is still loading.
      // Merge the late response instead of erasing that active conversation.
      setConversations((current) => {
        const local = current.filter((conversation) => !conversation.serverId);
        return [...local, ...saved];
      });
      setActiveId((current) => current || saved[0]?.id || '');
    }).catch((error) => {
      if (!cancelled) setHistoryError(friendlyConversationError(error));
    }).finally(() => { if (!cancelled) setHistoryLoading(false); });
    return () => { cancelled = true; };
  }, [api]);

  useEffect(() => {
    if (!api || !activeConversation?.serverId) return undefined;
    let cancelled = false;
    api.get(`/chat/conversations/${encodeURIComponent(activeConversation.serverId)}`).then((response) => {
      if (cancelled) return;
      const messages = (response.messages || []).map((message) => ({
        id: message.id, role: message.role, content: message.content, createdAt: message.created_at,
        knowledgeSourceIds: message.knowledge_source_ids || [],
        applicationSourceIds: message.application_source_ids || [],
        knowledgeSources: message.knowledge_sources || [],
        applicationSources: message.application_sources || [],
      }));
      setConversations((current) => current.map((conversation) => conversation.id === activeId ? { ...conversation, messages } : conversation));
    }).catch((error) => {
      if (!cancelled) setHistoryError(friendlyConversationError(error, 'detail'));
    });
    return () => { cancelled = true; };
  }, [activeConversation?.serverId, activeId, api]);

  useEffect(() => {
    if (!api || demoMode) return undefined;
    const refreshFromFloatingAssistant = async (event) => {
      const conversationId = String(event.detail?.conversationId || '');
      if (!conversationId) return;
      try {
        const response = await api.get(`/chat/conversations/${encodeURIComponent(conversationId)}`);
        const record = {
          id: conversationId,
          serverId: conversationId,
          title: response.conversation?.title || 'Saved conversation',
          messages: (response.messages || []).map(mapSavedMessage),
        };
        setConversations((current) => {
          const index = current.findIndex((item) => item.id === conversationId || item.serverId === conversationId);
          if (index < 0) return [record, ...current];
          return current.map((item, itemIndex) => itemIndex === index ? record : item);
        });
      } catch (error) {
        setHistoryError(friendlyConversationError(error, 'detail'));
      }
    };
    window.addEventListener('scrapescout:conversation-updated', refreshFromFloatingAssistant);
    return () => window.removeEventListener('scrapescout:conversation-updated', refreshFromFloatingAssistant);
  }, [api, demoMode]);

  const createConversation = () => {
    if (readOnly) return;
    const conversation = { id: `local-${Date.now()}`, title: 'New conversation', messages: [] };
    setConversations((current) => [conversation, ...current]);
    setActiveId(conversation.id);
  };

  const updateActiveMessages = useCallback((update) => {
    setConversations((current) => current.map((conversation) => {
      if (conversation.id !== activeId) return conversation;
      const messages = typeof update === 'function' ? update(conversation.messages) : update;
      const firstUserMessage = messages.find((message) => message.role === 'user');
      return { ...conversation, messages, title: conversation.title === 'New conversation' && firstUserMessage ? firstUserMessage.content.slice(0, 38) : conversation.title };
    }));
  }, [activeId]);

  const history = useMemo(() => conversations, [conversations]);

  return (
    <section className="assistant-page" aria-label="AI Assistant">
      <div className="assistant-page-intro">
        <div><h2>AI Assistant</h2><p>Ask in your own words about approved company knowledge and information available to you.</p></div>
        <button type="button" className="primary-btn" onClick={createConversation} disabled={readOnly}>＋ New Chat</button>
      </div>
      {historyError && <p role="alert">{historyError}</p>}
      <div className="assistant-workspace">
        <aside className="assistant-history" aria-label="Conversation history">
          <h3>Recent chats</h3>
          {historyLoading ? <p role="status" className="muted-text">Loading conversations…</p> : history.length === 0 ? <p className="muted-text">No saved conversations yet. Start a chat to create one.</p> : (
            <ul>
              {history.map((conversation) => (
                <li key={conversation.id}>
                  <button type="button" className={conversation.id === activeId ? 'active' : ''} aria-current={conversation.id === activeId ? 'page' : undefined} onClick={() => setActiveId(conversation.id)}>
                    <span>{conversation.title}</span><small>{conversation.messages.length ? `${conversation.messages.length} messages` : 'Empty chat'}</small>
                  </button>
                </li>
              ))}
            </ul>
          )}
        </aside>
        <section className="assistant-chat-panel" aria-label="Assistant conversation">
          <div className="assistant-panel-header"><div><strong>ScrapeScout Assistant</strong><span>{demoMode ? 'Local demo · synthetic data' : readOnly ? 'Your saved conversations are available to review.' : providerStatus?.generation_available ? 'Your records stay private. External answers are optional.' : providerStatus?.status_unavailable ? 'I can’t check response availability right now; I’ll explain if a service is unavailable.' : 'You can still ask about approved company information.'}</span></div><span className="assistant-status-dot">{demoMode ? 'Demo' : providerStatus?.generation_available ? 'Ready' : providerStatus ? 'Limited' : 'Checking'}</span></div>
          {activeConversation ? <AssistantConversation key={activeConversation.id} sessionKey={activeConversation.id} consentScope={currentUser?.organization_id && currentUser?.id ? `${currentUser.organization_id}:${currentUser.id}` : ''} initialMessages={activeConversation.messages} onMessagesChange={updateActiveMessages} api={api} demoMode={demoMode} readOnly={readOnly} providerAvailable={Boolean(providerStatus?.generation_available)} externalProcessingConsentRequired={Boolean(providerStatus?.external_processing_consent_required)} initialConversationId={activeConversation.serverId} onConversationId={(serverId) => setConversations((current) => current.map((conversation) => conversation.id === activeId ? { ...conversation, serverId } : conversation))} /> : <div className="assistant-empty-state"><h3>{readOnly ? 'Conversation history' : 'Start a conversation'}</h3><p>Your chat history is private to your authenticated account.</p>{!readOnly && <button type="button" className="primary-btn" onClick={createConversation}>New chat</button>}</div>}
        </section>
      </div>
    </section>
  );
}
