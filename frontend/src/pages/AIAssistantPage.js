import React, { useCallback, useEffect, useMemo, useState } from 'react';
import AssistantConversation from '../components/AssistantConversation';
import AgentWorkflowPanel from '../components/AgentWorkflowPanel';
import AgentAutomationPanel from '../components/AgentAutomationPanel';
import { friendlyConversationError } from '../components/assistantErrors';
import { mergeConversationMessages } from '../components/conversationHistory';

function mapSavedMessage(message) {
  return {
    id: message.id, role: message.role, content: message.content, createdAt: message.created_at,
    knowledgeSourceIds: message.knowledge_source_ids || [],
    applicationSourceIds: message.application_source_ids || [],
    knowledgeSources: message.knowledge_sources || [],
    applicationSources: message.application_sources || [],
  };
}

export default function AIAssistantPage({ api, demoMode = false, currentUser, initialPromptRequest = null, onInitialPromptConsumed }) {
  const [conversations, setConversations] = useState([]);
  const [activeId, setActiveId] = useState('');
  const [historyError, setHistoryError] = useState('');
  const [historySearch, setHistorySearch] = useState('');
  const [historyCollapsed, setHistoryCollapsed] = useState(() => (
    typeof window.matchMedia === 'function'
      && window.matchMedia('(max-width: 640px)').matches
  ));
  const [activityCollapsed, setActivityCollapsed] = useState(() => (
    typeof window.matchMedia === 'function'
      && window.matchMedia('(max-width: 760px)').matches
  ));
  const [agentRefreshToken, setAgentRefreshToken] = useState(0);
  const [fullScreen, setFullScreen] = useState(false);
  const activeConversation = conversations.find((conversation) => conversation.id === activeId) || conversations[0];
  const [historyLoading, setHistoryLoading] = useState(true);
  const [providerStatus, setProviderStatus] = useState(null);
  const readOnly = currentUser?.role === 'viewer';

  useEffect(() => {
    if (!fullScreen) return undefined;
    const closeOnEscape = (event) => { if (event.key === 'Escape') setFullScreen(false); };
    window.addEventListener('keydown', closeOnEscape);
    return () => window.removeEventListener('keydown', closeOnEscape);
  }, [fullScreen]);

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
        createdAt: conversation.created_at || null,
        updatedAt: conversation.updated_at || null,
        messageCount: Number.isInteger(conversation.message_count) ? conversation.message_count : null,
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
      setConversations((current) => current.map((conversation) => conversation.id === activeId
        ? { ...conversation, messages: mergeConversationMessages(conversation.messages, messages) } : conversation));
    }).catch((error) => {
      if (!cancelled) setHistoryError(friendlyConversationError(error, 'detail'));
    });
    return () => { cancelled = true; };
  }, [activeConversation?.serverId, activeId, api]);

  useEffect(() => {
    if (!initialPromptRequest?.id || readOnly || historyLoading) return;
    if (!conversations.length) {
      const conversation = {
        id: `local-${initialPromptRequest.id}`,
        title: 'New conversation',
        messages: [],
        createdAt: new Date().toISOString(),
        messageCount: 0,
      };
      setConversations([conversation]);
      setActiveId(conversation.id);
    } else if (!activeId) {
      setActiveId(conversations[0].id);
    }
  }, [activeId, conversations, historyLoading, initialPromptRequest?.id, readOnly]);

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
          // A rename event carries the just-confirmed server title. The detail
          // read can race with a replica/cache and return the previous title.
          title: typeof event.detail?.title === 'string'
            ? event.detail.title
            : response.conversation?.title || 'Saved conversation',
          messages: (response.messages || []).map(mapSavedMessage),
        createdAt: response.conversation?.created_at || null,
        updatedAt: response.conversation?.updated_at || null,
        messageCount: Array.isArray(response.messages) ? response.messages.length : null,
        };
        setConversations((current) => {
          const index = current.findIndex((item) => item.id === conversationId || item.serverId === conversationId);
          if (index < 0) return [record, ...current];
          return current.map((item, itemIndex) => itemIndex === index
            ? { ...record, messages: mergeConversationMessages(item.messages, record.messages) } : item);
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
    const emptyLocalConversation = conversations.find((conversation) => !conversation.serverId && conversation.messages.length === 0);
    if (emptyLocalConversation) {
      setActiveId(emptyLocalConversation.id);
      return;
    }
    const conversation = { id: `local-${Date.now()}`, title: 'New conversation', messages: [], createdAt: new Date().toISOString(), messageCount: 0 };
    setConversations((current) => [conversation, ...current]);
    setActiveId(conversation.id);
  };

  const renameConversation = async (conversation) => {
    if (readOnly) return;
    const title = window.prompt('Rename conversation', conversation.title || '');
    if (title === null) return;
    const cleaned = title.trim();
    if (!cleaned) { setHistoryError('Enter a conversation name before saving.'); return; }
    try {
      let savedTitle = cleaned.slice(0, 200);
      if (conversation.serverId) {
        const response = await api.patch(`/chat/conversations/${encodeURIComponent(conversation.serverId)}`, { title: savedTitle });
        savedTitle = response?.conversation?.title || savedTitle;
      }
      setConversations((current) => current.map((item) => item.id === conversation.id ? { ...item, title: savedTitle } : item));
      setHistoryError('');
      if (conversation.serverId) window.dispatchEvent(new CustomEvent('scrapescout:conversation-updated', { detail: { conversationId: conversation.serverId, title: savedTitle } }));
    } catch (error) {
      setHistoryError(friendlyConversationError(error, 'rename'));
    }
  };

  const deleteConversation = async (conversation) => {
    if (readOnly) return;
    if (!window.confirm(`Permanently delete “${conversation.title || 'this conversation'}”? Business records and workflow history will remain.`)) return;
    try {
      if (conversation.serverId) {
        const response = await api.del(`/chat/conversations/${encodeURIComponent(conversation.serverId)}`);
        if (response?.deleted !== true) throw new Error('The conversation deletion was not confirmed.');
      }
      const remaining = conversations.filter((item) => item.id !== conversation.id);
      setConversations(remaining);
      if (activeId === conversation.id) setActiveId(remaining[0]?.id || '');
      setHistoryError('');
      if (conversation.serverId) window.dispatchEvent(new CustomEvent('scrapescout:conversation-deleted', { detail: { conversationId: conversation.serverId } }));
    } catch (error) {
      setHistoryError(friendlyConversationError(error, 'delete'));
    }
  };

  const updateActiveMessages = useCallback((update) => {
    setConversations((current) => current.map((conversation) => {
      if (conversation.id !== activeId) return conversation;
      const messages = typeof update === 'function' ? update(conversation.messages) : update;
      const firstUserMessage = messages.find((message) => message.role === 'user');
      return { ...conversation, messages, messageCount: messages.length, updatedAt: new Date().toISOString(), title: conversation.title === 'New conversation' && firstUserMessage ? firstUserMessage.content.slice(0, 38) : conversation.title };
    }));
  }, [activeId]);

  const history = useMemo(() => {
    const query = historySearch.trim().toLocaleLowerCase();
    return conversations.filter((conversation) => !query || String(conversation.title || '').toLocaleLowerCase().includes(query));
  }, [conversations, historySearch]);

  const formatConversationDate = (value) => {
    if (!value) return '';
    const date = new Date(value);
    if (Number.isNaN(date.getTime())) return '';
    return new Intl.DateTimeFormat(undefined, { month: 'short', day: 'numeric', hour: 'numeric', minute: '2-digit' }).format(date);
  };

  return (
    <section className={`assistant-page${historyCollapsed ? ' assistant-page--history-collapsed' : ''}${activityCollapsed ? ' assistant-page--activity-collapsed' : ''}${fullScreen ? ' assistant-page--fullscreen' : ''}`} aria-label="AI Assistant">
      <div className="assistant-page-intro">
          <div><h2>AI Assistant</h2><p>{providerStatus?.generation_status_message || 'Ask in your own words about approved company knowledge and information available to you.'}</p></div>
        <div className="assistant-page-actions">
          <button type="button" className="secondary-btn assistant-toolbar-btn" onClick={() => setHistoryCollapsed((value) => !value)} aria-expanded={!historyCollapsed} aria-controls="assistant-conversation-sidebar">{historyCollapsed ? 'Show chats' : 'Hide chats'}</button>
          {!demoMode && <button type="button" className="secondary-btn assistant-toolbar-btn" onClick={() => setActivityCollapsed((value) => !value)} aria-expanded={!activityCollapsed} aria-controls="assistant-activity-sidebar">{activityCollapsed ? 'Show activity' : 'Hide activity'}</button>}
          <button type="button" className="secondary-btn assistant-toolbar-btn" onClick={() => setFullScreen((value) => !value)} aria-pressed={fullScreen}>{fullScreen ? 'Exit full screen' : 'Expand'}</button>
          <button type="button" className="primary-btn" onClick={createConversation} disabled={readOnly}>New Chat</button>
        </div>
      </div>
      {historyError && <p role="alert">{historyError}</p>}
      <div className="assistant-workspace">
        <aside id="assistant-conversation-sidebar" className="assistant-history" aria-label="Conversation history" hidden={historyCollapsed}>
          <div className="assistant-history-heading"><h3>Recent chats</h3><span className="badge badge-neutral">{history.length}</span></div>
          {conversations.length > 0 && <div className="assistant-history-search">
            <label className="visually-hidden" htmlFor="assistant-history-search">Search conversations</label>
            <input id="assistant-history-search" type="search" value={historySearch} onChange={(event) => setHistorySearch(event.target.value)} placeholder="Search conversations" />
          </div>}
          {historyLoading ? <p role="status" className="muted-text">Loading conversations…</p> : history.length === 0 ? <p className="muted-text">No saved conversations yet. Start a chat to create one.</p> : (
            <ul>
              {history.map((conversation) => (
                <li key={conversation.id}>
                  <button type="button" className={conversation.id === activeId ? 'active' : ''} aria-current={conversation.id === activeId ? 'page' : undefined} onClick={() => setActiveId(conversation.id)}>
                    <span>{conversation.title}</span>
                    <small>{conversation.messages.length
                      ? `${conversation.messages.length} messages`
                      : conversation.messageCount > 0 ? `${conversation.messageCount} messages`
                        : conversation.messageCount === 0 ? 'No messages'
                          : conversation.serverId ? 'Saved conversation' : 'New chat'}
                      {(formatConversationDate(conversation.updatedAt || conversation.createdAt)) && ` · ${formatConversationDate(conversation.updatedAt || conversation.createdAt)}`}</small>
                  </button>
                  {!readOnly && <details className="assistant-conversation-menu">
                    <summary aria-label={`Actions for ${conversation.title || 'conversation'}`} title="Conversation actions">⋯</summary>
                    <div role="group" aria-label={`Conversation actions for ${conversation.title || 'conversation'}`}>
                      <button type="button" onClick={() => renameConversation(conversation)}>Rename</button>
                      <button type="button" className="assistant-conversation-delete" onClick={() => deleteConversation(conversation)}>Delete</button>
                    </div>
                  </details>}
                </li>
              ))}
            </ul>
          )}
          {!historyLoading && conversations.length > 0 && history.length === 0 && <p className="muted-text" role="status">No conversations match that search.</p>}
        </aside>
        <section className="assistant-chat-panel" aria-label="Assistant conversation">
          <div className="assistant-panel-header"><div><strong>ScrapeScout Assistant</strong><span>{demoMode ? 'Local demo · synthetic data' : readOnly ? 'Your saved conversations are available to review.' : providerStatus?.generation_available ? 'Your records stay private. External answers are optional.' : providerStatus?.status_unavailable ? 'I can’t check response availability right now; I’ll explain if a service is unavailable.' : 'You can still ask about approved company information.'}</span></div><span className="assistant-status-dot">{demoMode ? 'Demo' : providerStatus?.generation_available ? (providerStatus.generation_reason_code === 'configured_unverified' ? 'Configured' : 'Ready') : providerStatus ? 'Limited' : 'Checking'}</span></div>
          {activeConversation ? <AssistantConversation key={activeConversation.id} showActivityPanels={false} onAgentActivity={() => setAgentRefreshToken((value) => value + 1)} sessionKey={activeConversation.id} consentScope={currentUser?.organization_id && currentUser?.id ? `${currentUser.organization_id}:${currentUser.id}` : ''} initialMessages={activeConversation.messages} onMessagesChange={updateActiveMessages} api={api} demoMode={demoMode} readOnly={readOnly} role={currentUser?.role || 'viewer'} providerAvailable={Boolean(providerStatus?.generation_available)} externalProcessingConsentRequired={Boolean(providerStatus?.external_processing_consent_required)} initialConversationId={activeConversation.serverId} initialPromptRequest={initialPromptRequest} onInitialPromptConsumed={onInitialPromptConsumed} onConversationId={(serverId) => setConversations((current) => current.map((conversation) => conversation.id === activeId ? { ...conversation, serverId } : conversation))} /> : <div className="assistant-empty-state"><h3>{readOnly ? 'Conversation history' : 'Start a conversation'}</h3><p>Your chat history is private to your authenticated account.</p>{!readOnly && <button type="button" className="primary-btn" onClick={createConversation}>New chat</button>}</div>}
        </section>
        {!demoMode && <aside id="assistant-activity-sidebar" className="assistant-activity-sidebar" aria-label="Assistant activity and automation" hidden={activityCollapsed}>
          <div className="assistant-activity-sidebar-heading"><h3>Activity &amp; automation</h3><button type="button" className="secondary-btn" aria-label="Hide activity panel" title="Hide activity panel" onClick={() => setActivityCollapsed(true)}>›</button></div>
          <details className="assistant-automation-details" open>
            <summary>Action approvals and recent activity</summary>
            <AgentWorkflowPanel api={api} role={currentUser?.role || 'viewer'} refreshToken={agentRefreshToken} />
          </details>
          <details className="assistant-automation-details">
            <summary>Automation controls and recent runs</summary>
            <AgentAutomationPanel api={api} role={currentUser?.role || 'viewer'} refreshToken={agentRefreshToken} compact />
          </details>
        </aside>}
      </div>
    </section>
  );
}
