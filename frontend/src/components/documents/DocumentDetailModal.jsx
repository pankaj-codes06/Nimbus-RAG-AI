import React from 'react';
import { X } from 'lucide-react';

export default function DocumentDetailModal({ doc, onClose }) {
  if (!doc) return null;

  const fields = [
    ['Document ID', doc.doc_id],
    ['Folder Path', doc.folder_path || 'Root'],
    ['MIME Type', doc.mime_type],
    ['Source', doc.source],
    ['Status', doc.status],
    ['Version', `v${doc.version ?? 1}`],
    ['Chunk Count', String(doc.chunk_count ?? 0)],
    ['Size (Bytes)', String(doc.size_bytes ?? 0)],
    ['Access Level', doc.access_level || 'public'],
    ['Archived', doc.is_archived ? 'Yes' : 'No'],
    ['Used OCR', doc.used_ocr ? 'Yes' : 'No'],
    ['Injection Detected', doc.injection_detected ? 'Yes (neutralized)' : 'No'],
    ['Duplicate', doc.is_duplicate ? `Yes (of ${doc.duplicate_of_doc_id || 'unknown'})` : 'No'],
    ['Last Synced', doc.last_synced_at || '—'],
    ['Modified Time', doc.modified_time || '—'],
    ['Status Reason', doc.status_reason || '—', true],
    ['Checksum', doc.checksum || '—', true],
    ['Content Hash', doc.content_hash || '—', true],
  ];

  return (
    <div className="modal-backdrop" onClick={onClose} role="dialog" aria-modal="true">
      <div className="modal" style={{ maxWidth: 620 }} onClick={(e) => e.stopPropagation()}>
        <div className="modal-header">
          <h3 style={{ wordBreak: 'break-word' }}>{doc.file_name}</h3>
          <button
            type="button"
            className="btn btn-ghost btn-icon"
            onClick={onClose}
            aria-label="Close details"
          >
            <X size={15} />
          </button>
        </div>
        <div className="modal-body">
          <div className="detail-grid">
            {fields.map(([label, value, full]) => (
              <div className={`detail-item ${full ? 'full' : ''}`} key={label}>
                <span className="detail-label">{label}</span>
                <span className="detail-value mono">{value}</span>
              </div>
            ))}
          </div>
        </div>
        <div className="modal-footer">
          <button type="button" className="btn btn-primary btn-sm" onClick={onClose}>
            Close
          </button>
        </div>
      </div>
    </div>
  );
}
