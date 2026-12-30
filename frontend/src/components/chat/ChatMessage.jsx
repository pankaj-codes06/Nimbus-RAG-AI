import React, { useState } from 'react';
import { AlertTriangle, ChevronDown, ChevronRight, RotateCcw, Sparkles } from 'lucide-react';
import CitationCard from './CitationCard';

/** Safe, minimal inline bold renderer (**text**) without dangerouslySetInnerHTML */
function renderInline(text) {
  const parts = text.split(/(\*\*[^*]+\*\*)/g);
  return parts.map((part, i) => {
    if (part.startsWith('**') && part.endsWith('**') && part.length > 4) {
      return <strong key={i}>{part.slice(2, -2)}</strong>;
    }
    return <React.Fragment key={i}>{part}</React.Fragment>;
  });
}

/** Renders structured RAG headings, numbered points, bullets, and paragraphs cleanly */
function FormattedAnswer({ text }) {
  const lines = String(text || '').split('\n');
  const blocks = [];
  let i = 0;

  while (i < lines.length) {
    const raw = lines[i];
    const trimmed = raw.trim();

    if (!trimmed) {
      i += 1;
      continue;
    }

    // Standalone bold heading line like "**Direct Answer**"
    if (trimmed.startsWith('**') && trimmed.endsWith('**') && trimmed.indexOf('**', 2) === trimmed.length - 2) {
      blocks.push(
        <div className="answer-heading" key={`h-${i}`}>
          {trimmed.slice(2, -2)}
        </div>
      );
      i += 1;
      continue;
    }

    // Numbered list block
    if (/^\d+\.\s+/.test(trimmed)) {
      const items = [];
      while (i < lines.length && /^\d+\.\s+/.test(lines[i].trim())) {
        items.push(lines[i].trim().replace(/^\d+\.\s+/, ''));
        i += 1;
      }
      blocks.push(
        <ol className="answer-list" key={`ol-${i}`}>
          {items.map((item, idx) => (
            <li key={idx}>{renderInline(item)}</li>
          ))}
        </ol>
      );
      continue;
    }

    // Bullet list block (- or •)
    if (/^[-•]\s+/.test(trimmed)) {
      const items = [];
      while (i < lines.length && /^[-•]\s+/.test(lines[i].trim())) {
        items.push(lines[i].trim().replace(/^[-•]\s+/, ''));
        i += 1;
      }
      blocks.push(
        <ul className="answer-list" key={`ul-${i}`}>
          {items.map((item, idx) => (
            <li key={idx}>{renderInline(item)}</li>
          ))}
        </ul>
      );
      continue;
    }

    blocks.push(
      <p className="answer-para" key={`p-${i}`}>
        {renderInline(trimmed)}
      </p>
    );
    i += 1;
  }

  return <div className="formatted-answer">{blocks}</div>;
}

export default function ChatMessage({ message, onRetry }) {
  const [showCitations, setShowCitations] = useState(false);

  if (message.role === 'user') {
    return (
      <div className="message-row user">
        <div className="message-bubble user">{message.content}</div>
      </div>
    );
  }

  const citations = Array.isArray(message.citations) ? message.citations : [];
  const sources = Array.isArray(message.sources) ? message.sources : [];
  const warnings = Array.isArray(message.warnings) ? message.warnings : [];

  return (
    <div className="message-row assistant">
      <div className="message-avatar" aria-hidden="true">
        <Sparkles size={13} />
      </div>
      <div className={`message-bubble assistant ${message.isError ? 'error' : ''}`}>
        {message.isError ? (
          <div className="message-text">{message.content}</div>
        ) : (
          <FormattedAnswer text={message.content} />
        )}

        {message.isError && message.retryQuery && onRetry ? (
          <div style={{ marginTop: 8 }}>
            <button
              type="button"
              className="btn btn-sm"
              onClick={() => onRetry(message.retryQuery)}
            >
              <RotateCcw size={12} /> Retry
            </button>
          </div>
        ) : null}

        {warnings.length > 0 ? (
          <div className="message-warnings">
            {warnings.map((w, idx) => (
              <div className="warning-pill" key={`${idx}-${w}`}>
                <AlertTriangle size={12} />
                <span>{w}</span>
              </div>
            ))}
          </div>
        ) : null}

        {citations.length > 0 ? (
          <div>
            <button
              type="button"
              className="citations-toggle"
              onClick={() => setShowCitations((open) => !open)}
            >
              {showCitations ? <ChevronDown size={13} /> : <ChevronRight size={13} />}
              <span>
                {citations.length} retrieved chunk{citations.length === 1 ? '' : 's'}
                {sources.length > 0 ? ` · ${sources.join(', ')}` : ''}
              </span>
            </button>
            {showCitations ? (
              <div className="citations-list">
                {citations.map((c, idx) => (
                  <CitationCard key={`${c.chunk_id || c.doc_id}-${idx}`} citation={c} />
                ))}
              </div>
            ) : null}
          </div>
        ) : null}

        {!message.isError ? (
          <div className="message-meta">
            {message.provider ? <span>{message.provider}</span> : null}
            {typeof message.latency_ms === 'number' ? (
              <span>{message.latency_ms.toFixed(0)} ms</span>
            ) : null}
            {message.cached ? <span>cached</span> : null}
          </div>
        ) : null}
      </div>
    </div>
  );
}
