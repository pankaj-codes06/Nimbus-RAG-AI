import React, { useEffect, useMemo, useRef, useState } from 'react';
import { AlertTriangle, Send, SlidersHorizontal, Sparkles, Trash2 } from 'lucide-react';
import ChatEmptyState from '../components/chat/ChatEmptyState';
import ChatMessage from '../components/chat/ChatMessage';
import { askQuestion } from '../services/api';

export default function ChatPage({ documents, backendOnline, addToast, onAfterQuery }) {
  const [messages, setMessages] = useState([]);
  const [input, setInput] = useState('');
  const [sending, setSending] = useState(false);
  const [showFilters, setShowFilters] = useState(false);

  const [folderFilter, setFolderFilter] = useState('');
  const [userRole, setUserRole] = useState('');
  const [includeArchived, setIncludeArchived] = useState(false);
  const [useCache, setUseCache] = useState(true);

  const endRef = useRef(null);
  const textareaRef = useRef(null);

  const folderOptions = useMemo(() => {
    const s = new Set();
    documents.forEach((d) => {
      if (d.folder_path) s.add(d.folder_path);
    });
    return Array.from(s).sort();
  }, [documents]);

  useEffect(() => {
    endRef.current?.scrollIntoView({ behavior: 'smooth' });
  }, [messages, sending]);

  const activeFilterCount =
    (folderFilter ? 1 : 0) + (userRole ? 1 : 0) + (includeArchived ? 1 : 0) + (!useCache ? 1 : 0);

  const resizeTextarea = (el) => {
    if (!el) return;
    el.style.height = 'auto';
    el.style.height = `${Math.min(el.scrollHeight, 160)}px`;
  };

  const handleSend = async (rawQuestion) => {
    const query = (rawQuestion ?? input).trim();
    if (!query || sending) return;

    setMessages((prev) => [...prev, { id: `u-${Date.now()}`, role: 'user', content: query }]);
    if (rawQuestion === undefined) {
      setInput('');
      if (textareaRef.current) textareaRef.current.style.height = 'auto';
    }

    setSending(true);
    try {
      const filters = folderFilter ? { folder_path: folderFilter } : undefined;
      const res = await askQuestion({
        query,
        filters,
        include_archived: includeArchived,
        user_role: userRole || null,
        use_cache: useCache,
      });

      setMessages((prev) => [
        ...prev,
        {
          id: `a-${Date.now()}`,
          role: 'assistant',
          content: res.answer,
          sources: res.sources || [],
          citations: res.citations || [],
          provider: res.provider,
          cached: res.cached,
          sync_version: res.sync_version,
          latency_ms: res.latency_ms,
          warnings: res.warnings || [],
        },
      ]);
      if (onAfterQuery) onAfterQuery();
    } catch (err) {
      const message = err.message || 'Failed to get an answer from the backend.';
      setMessages((prev) => [
        ...prev,
        {
          id: `e-${Date.now()}`,
          role: 'assistant',
          content: message,
          isError: true,
          retryQuery: query,
        },
      ]);
      addToast(message, { type: 'error', title: 'Query failed' });
    } finally {
      setSending(false);
    }
  };

  const handleKeyDown = (e) => {
    if (e.key === 'Enter' && !e.shiftKey) {
      e.preventDefault();
      handleSend();
    }
  };

  return (
    <div className="page-container chat-container">
      {backendOnline === false ? (
        <div className="banner banner-error" style={{ marginTop: 12, marginBottom: 0 }}>
          <div className="banner-content">
            <AlertTriangle size={15} />
            <span>Backend API is offline. Start FastAPI on port 8000 to ask questions.</span>
          </div>
        </div>
      ) : null}

      <div className="chat-toolbar">
        <button
          type="button"
          className="btn btn-ghost btn-sm"
          onClick={() => setShowFilters((v) => !v)}
        >
          <SlidersHorizontal size={13} />
          <span>Filters{activeFilterCount > 0 ? ` (${activeFilterCount})` : ''}</span>
        </button>

        <button
          type="button"
          className="btn btn-ghost btn-sm"
          onClick={() => setMessages([])}
          disabled={messages.length === 0 || sending}
        >
          <Trash2 size={13} />
          <span>Clear chat</span>
        </button>
      </div>

      {showFilters ? (
        <div className="chat-filters-bar">
          <select
            className="select"
            style={{ height: 30, fontSize: 12.5 }}
            value={folderFilter}
            onChange={(e) => setFolderFilter(e.target.value)}
            aria-label="Filter by folder"
          >
            <option value="">All folders</option>
            {folderOptions.map((f) => (
              <option key={f} value={f}>
                {f}
              </option>
            ))}
          </select>

          <select
            className="select"
            style={{ height: 30, fontSize: 12.5 }}
            value={userRole}
            onChange={(e) => setUserRole(e.target.value)}
            aria-label="Role for RBAC"
          >
            <option value="">Role: Standard</option>
            <option value="hr_leadership">Role: hr_leadership</option>
            <option value="admin">Role: admin</option>
          </select>

          <label className="checkbox-label">
            <input
              type="checkbox"
              checked={includeArchived}
              onChange={(e) => setIncludeArchived(e.target.checked)}
            />
            <span>Include archived</span>
          </label>

          <label className="checkbox-label">
            <input
              type="checkbox"
              checked={useCache}
              onChange={(e) => setUseCache(e.target.checked)}
            />
            <span>Use cache</span>
          </label>
        </div>
      ) : null}

      {messages.length === 0 ? (
        <ChatEmptyState
          onPickSuggestion={(q) => handleSend(q)}
          disabled={sending || backendOnline === false}
        />
      ) : (
        <div className="chat-messages">
          {messages.map((msg) => (
            <ChatMessage key={msg.id} message={msg} onRetry={(q) => handleSend(q)} />
          ))}

          {sending ? (
            <div className="message-row assistant">
              <div className="message-avatar" aria-hidden="true">
                <Sparkles size={13} />
              </div>
              <div className="message-bubble assistant">
                <div className="typing-dots" aria-label="Generating answer">
                  <span />
                  <span />
                  <span />
                </div>
              </div>
            </div>
          ) : null}

          <div ref={endRef} />
        </div>
      )}

      <div className="chat-composer-wrap">
        <div className="chat-composer">
          <textarea
            ref={textareaRef}
            className="chat-textarea"
            rows={1}
            placeholder="Message Nimbus…"
            value={input}
            onChange={(e) => {
              setInput(e.target.value);
              resizeTextarea(e.target);
            }}
            onKeyDown={handleKeyDown}
            disabled={sending || backendOnline === false}
          />
          <button
            type="button"
            className="btn btn-primary btn-sm"
            onClick={() => handleSend()}
            disabled={!input.trim() || sending || backendOnline === false}
            aria-label="Send message"
          >
            <Send size={14} />
          </button>
        </div>
        <div className="chat-hint">Enter to send · Shift+Enter for new line</div>
      </div>
    </div>
  );
}
