import React from 'react';
import { AlertTriangle, X } from 'lucide-react';

export default function DeleteConfirmModal({ doc, deleting, onCancel, onConfirm }) {
  if (!doc) return null;

  return (
    <div className="modal-backdrop" onClick={deleting ? undefined : onCancel} role="dialog" aria-modal="true">
      <div className="modal" onClick={(e) => e.stopPropagation()}>
        <div className="modal-header">
          <h3>Delete Document</h3>
          <button
            type="button"
            className="btn btn-ghost btn-icon"
            onClick={onCancel}
            disabled={deleting}
            aria-label="Cancel deletion"
          >
            <X size={15} />
          </button>
        </div>
        <div className="modal-body">
          <div className="banner banner-warning" style={{ marginBottom: 14 }}>
            <div className="banner-content">
              <AlertTriangle size={16} />
              <div>
                <strong>Permanent removal from index</strong>
                <span>
                  Calls <code className="mono">DELETE /documents/{doc.doc_id}</code>, removes
                  indexed chunks, rebuilds FAISS + BM25, and clears cached answers.
                </span>
              </div>
            </div>
          </div>
          <p style={{ margin: 0, color: 'var(--text-primary)' }}>
            Delete <strong>{doc.file_name}</strong>?
          </p>
        </div>
        <div className="modal-footer">
          <button type="button" className="btn btn-ghost btn-sm" onClick={onCancel} disabled={deleting}>
            Cancel
          </button>
          <button
            type="button"
            className="btn btn-danger btn-sm"
            onClick={() => onConfirm(doc.doc_id)}
            disabled={deleting}
          >
            {deleting ? 'Deleting…' : 'Delete Document'}
          </button>
        </div>
      </div>
    </div>
  );
}
