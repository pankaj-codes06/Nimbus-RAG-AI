import React from 'react';
import { ShieldAlert } from 'lucide-react';
import StatusBadge from '../common/StatusBadge';

export default function CitationCard({ citation }) {
  const scorePct =
    typeof citation.cosine_score === 'number'
      ? Math.round(citation.cosine_score * 100)
      : null;

  return (
    <div className="citation-row">
      <div className="citation-row-head">
        <span className="citation-file">{citation.file_name}</span>
        <div className="tag-row">
          {citation.injection_detected ? (
            <StatusBadge variant="danger" title="Prompt-injection line neutralized">
              <ShieldAlert size={10} /> Neutralized
            </StatusBadge>
          ) : null}
          {scorePct !== null ? (
            <span className="citation-meta mono" title={`RRF: ${citation.score} | BM25: ${citation.bm25_score}`}>
              {scorePct}%
            </span>
          ) : null}
        </div>
      </div>
      <div className="citation-meta">
        {citation.folder_path || 'Root'} · Page {citation.page_number ?? 1}
        {typeof citation.chunk_index === 'number' ? ` · Chunk #${citation.chunk_index}` : ''}
        {citation.section ? ` · ${citation.section}` : ''}
      </div>
      {citation.snippet ? <p className="citation-snippet">{citation.snippet}</p> : null}
    </div>
  );
}
