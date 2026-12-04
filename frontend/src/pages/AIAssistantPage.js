import React, { useCallback, useMemo, useState } from 'react';
import AssistantConversation from '../components/AssistantConversation';

export default function AIAssistantPage() {
  const [conversations, setConversations] = useState(() => [{ id: 'chat-1', title: 'New conversation', messages: [] }]);
  const [activeId, setActiveId] = useState('chat-1');
  const activeConversation = conversations.find((conversation) => conversation.id === activeId) || conversations[0];

  const createConversation = () => {
    const conversation = { id: `chat-${Date.now()}`, title: 'New conversation', messages: [] };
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
        <div><h2>AI Assistant</h2><p>Explore project opportunities with the ScrapeScout assistant interface.</p></div>
        <button type="button" className="primary-btn" onClick={createConversation}>＋ New Chat</button>
      </div>
      <div className="assistant-workspace">
        <aside className="assistant-history" aria-label="Conversation history">
          <h3>Recent chats</h3>
          {history.length === 0 ? <p className="muted-text">No conversations yet.</p> : (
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
          <div className="assistant-panel-header"><div><strong>ScrapeScout Assistant</strong><span>Local demo · Not connected to AI</span></div><span className="assistant-status-dot">Demo</span></div>
          <AssistantConversation key={activeConversation.id} sessionKey={activeConversation.id} initialMessages={activeConversation.messages} onMessagesChange={updateActiveMessages} />
        </section>
      </div>
    </section>
  );
}
