import React, { useEffect, useRef, useState } from 'react';
import AssistantConversation from './AssistantConversation';

export default function ChatbotWidget() {
  const [open, setOpen] = useState(false);
  const [minimized, setMinimized] = useState(false);
  const launcherRef = useRef(null);
  const panelRef = useRef(null);

  useEffect(() => {
    if (open && !minimized) {
      panelRef.current?.querySelector('textarea')?.focus();
    }
  }, [open, minimized]);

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

  return (
    <div className="chatbot-widget">
        <section ref={panelRef} hidden={!open} className={`chatbot-panel${minimized ? ' minimized' : ''}`} id="scrapescout-chat-panel" aria-label="ScrapeScout chatbot" aria-hidden={!open}>
          <header className="assistant-panel-header chatbot-header">
            <div><strong>ScrapeScout Assistant</strong><span><i className="assistant-status-dot" /> Local demo · Not connected</span></div>
            <div className="chatbot-header-actions">
              <button type="button" aria-label={minimized ? 'Expand chat' : 'Minimize chat'} onClick={() => setMinimized((value) => !value)}>{minimized ? '□' : '−'}</button>
              <button type="button" aria-label="Close chat" onClick={closeChat}>×</button>
            </div>
          </header>
          <div hidden={minimized} aria-hidden={minimized}>
            <AssistantConversation compact title="Message ScrapeScout Assistant" />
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
