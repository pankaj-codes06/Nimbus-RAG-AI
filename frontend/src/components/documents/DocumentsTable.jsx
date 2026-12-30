import React from 'react';
import { Eye, ShieldAlert, Trash2 } from 'lucide-react';
import {
  formatBytes,
  formatDateTime,
  formatMimeShort,
  getStatusVariant,
} from '../../utils/formatters';
import StatusBadge from '../common/StatusBadge';

export default function DocumentsTable({ documents, onInspect, onRequestDelete }) {
  return (
    <div className="table-scroll">
      <table className="data-table">
        <thead>
          <tr>
            <th>File Name</th>
            <th>Type</th>
            <th>Document ID</th>
            <th>Status</th>
            <th>Metadata</th>
            <th>Chunks</th>
            <th>Last Updated</th>
            <th style={{ textAlign: 'right' }}>Actions</th>
          </tr>
        </thead>
        <tbody>
          {documents.map((doc) => (
            <tr key={doc.doc_id}>
              <td>
                <div style={{ maxWidth: 260 }}>
                  <div style={{ fontWeight: 500, color: 'var(--text-primary)', wordBreak: 'break-word' }}>
                    {doc.file_name}
                  </div>
                  <div style={{ fontSize: 11.5, color: 'var(--text-muted)' }}>
                    {doc.folder_path || 'Root'} · {formatBytes(doc.size_bytes)} · v{doc.version ?? 1}
                  </div>
                </div>
              </td>
              <td>
                <StatusBadge variant="neutral" title={doc.mime_type}>
                  {formatMimeShort(doc.mime_type)}
                </StatusBadge>
              </td>
              <td>
                <span className="mono" style={{ fontSize: 12 }}>
                  {doc.doc_id}
                </span>
              </td>
              <td>
                <div style={{ display: 'flex', flexDirection: 'column', gap: 3, alignItems: 'flex-start' }}>
                  <StatusBadge variant={getStatusVariant(doc.status)}>{doc.status}</StatusBadge>
                  {doc.status !== 'indexed' && doc.status_reason ? (
                    <span style={{ fontSize: 11, color: 'var(--text-muted)', maxWidth: 190 }}>
                      {doc.status_reason}
                    </span>
                  ) : null}
                </div>
              </td>
              <td>
                <div className="tag-row">
                  <StatusBadge variant="neutral">{doc.source || 'gdrive'}</StatusBadge>
                  {doc.access_level === 'restricted' ? (
                    <StatusBadge variant="warning">restricted</StatusBadge>
                  ) : null}
                  {doc.is_archived ? <StatusBadge variant="neutral">archived</StatusBadge> : null}
                  {doc.used_ocr ? <StatusBadge variant="info">OCR</StatusBadge> : null}
                  {doc.is_duplicate ? <StatusBadge variant="neutral">duplicate</StatusBadge> : null}
                  {doc.injection_detected ? (
                    <StatusBadge variant="danger" title="Prompt-injection neutralized">
                      <ShieldAlert size={10} /> injection
                    </StatusBadge>
                  ) : null}
                </div>
              </td>
              <td>
                <span className="mono" style={{ fontSize: 12.5 }}>
                  {doc.chunk_count ?? 0}
                </span>
              </td>
              <td style={{ fontSize: 12, whiteSpace: 'nowrap' }}>
                {formatDateTime(doc.last_synced_at)}
              </td>
              <td>
                <div className="row-actions">
                  <button
                    type="button"
                    className="btn btn-ghost btn-icon"
                    title="Inspect metadata"
                    aria-label={`Inspect ${doc.file_name}`}
                    onClick={() => onInspect(doc)}
                  >
                    <Eye size={14} />
                  </button>
                  <button
                    type="button"
                    className="btn btn-danger btn-icon"
                    title="Delete document"
                    aria-label={`Delete ${doc.file_name}`}
                    disabled={Boolean(doc.trashed)}
                    onClick={() => onRequestDelete(doc)}
                  >
                    <Trash2 size={14} />
                  </button>
                </div>
              </td>
            </tr>
          ))}
        </tbody>
      </table>
    </div>
  );
}
