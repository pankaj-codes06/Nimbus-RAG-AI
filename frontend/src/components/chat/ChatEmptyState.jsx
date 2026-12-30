import React from 'react';
import { ArrowUpRight, MessageSquare } from 'lucide-react';

const SUGGESTIONS = [
  { label: 'Refunds', query: 'What is our refund policy?' },
  { label: 'Leave policy', query: 'How many earned leaves does an intern get?' },
  { label: 'Learning budget', query: 'What is the annual learning budget?' },
  { label: 'Security', query: 'What should I do if I lose my laptop?' },
];

export default function ChatEmptyState({ onPickSuggestion, disabled }) {
  return (
    <div className="chat-empty">
      <div className="chat-empty-icon" aria-hidden="true"><MessageSquare size={20} /></div>
      <span className="chat-eyebrow">Ask your documents</span>
      <h2>What would you like to know?</h2>
      <p>Ask a question about your documents. Nimbus will answer with clear points and source citations.</p>
      <div className="suggestion-heading">Try asking</div>
      <div className="suggestion-grid">
        {SUGGESTIONS.map(({ label, query }) => (
          <button
            key={query}
            type="button"
            className="suggestion-btn"
            onClick={() => onPickSuggestion(query)}
            disabled={disabled}
          >
            <span><small>{label}</small>{query}</span>
            <ArrowUpRight size={15} aria-hidden="true" />
          </button>
        ))}
      </div>
    </div>
  );
}
