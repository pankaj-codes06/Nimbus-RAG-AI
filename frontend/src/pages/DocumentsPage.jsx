import React, { useMemo, useState } from 'react';
import { AlertTriangle, FileText, RefreshCw, Search } from 'lucide-react';
import EmptyState from '../components/common/EmptyState';
import Skeleton from '../components/common/Skeleton';
import DeleteConfirmModal from '../components/documents/DeleteConfirmModal';
import DocumentDetailModal from '../components/documents/DocumentDetailModal';
import DocumentsTable from '../components/documents/DocumentsTable';
import { getDocuments } from '../services/api';

export default function DocumentsPage({
  documents,
  loading,
  refreshing,
  backendOnline,
  error,
  onRefresh,
  onRemoveDocument,
  onRunSync,
  syncing,
  addToast,
}) {
  const [search, setSearch] = useState('');
  const [statusFilter, setStatusFilter] = useState('all');
  const [folderFilter, setFolderFilter] = useState('all');
  const [includeTrashed, setIncludeTrashed] = useState(false);
  const [trashedDocs, setTrashedDocs] = useState(null);
  const [loadingTrashed, setLoadingTrashed] = useState(false);

  const [selectedDoc, setSelectedDoc] = useState(null);
  const [pendingDelete, setPendingDelete] = useState(null);
  const [deleting, setDeleting] = useState(false);

  const activeList = includeTrashed && trashedDocs !== null ? trashedDocs : documents;

  const folders = useMemo(() => {
    const s = new Set();
    activeList.forEach((d) => s.add(d.folder_path || 'Root'));
    return Array.from(s).sort();
  }, [activeList]);

  const statuses = useMemo(() => {
    const s = new Set();
    activeList.forEach((d) => {
      if (d.status) s.add(d.status);
    });
    return Array.from(s).sort();
  }, [activeList]);

  const filtered = useMemo(() => {
    const q = search.trim().toLowerCase();
    return activeList.filter((d) => {
      if (statusFilter !== 'all' && d.status !== statusFilter) return false;
      if (folderFilter !== 'all' && (d.folder_path || 'Root') !== folderFilter) return false;
      if (q) {
        const hay = `${d.file_name} ${d.doc_id} ${d.folder_path || ''} ${d.mime_type || ''} ${d.status || ''}`.toLowerCase();
        if (!hay.includes(q)) return false;
      }
      return true;
    });
  }, [activeList, folderFilter, search, statusFilter]);

  const handleToggleTrashed = async (checked) => {
    setIncludeTrashed(checked);
    if (!checked) {
      setTrashedDocs(null);
      return;
    }
    setLoadingTrashed(true);
    try {
      const res = await getDocuments({ includeTrashed: true });
      setTrashedDocs(Array.isArray(res?.documents) ? res.documents : []);
    } catch (err) {
      setIncludeTrashed(false);
      addToast(err.message || 'Failed to load deleted documents.', { type: 'error' });
    } finally {
      setLoadingTrashed(false);
    }
  };

  const handleConfirmDelete = async (docId) => {
    setDeleting(true);
    const result = await onRemoveDocument(docId);
    setDeleting(false);
    if (result.ok) {
      setPendingDelete(null);
      if (includeTrashed) {
        try {
          const res = await getDocuments({ includeTrashed: true });
          setTrashedDocs(Array.isArray(res?.documents) ? res.documents : []);
        } catch {
          // ignore
        }
      }
    }
  };

  return (
    <div className="page-container">
      {backendOnline === false ? (
        <div className="banner banner-error">
          <div className="banner-content">
            <AlertTriangle size={16} />
            <span>{error || 'Could not load documents from FastAPI.'}</span>
          </div>
          <button type="button" className="btn btn-sm" onClick={onRefresh}>
            Retry
          </button>
        </div>
      ) : null}

      <div className="section-header">
        <div>
          <h2>Documents</h2>
          <p>
            {filtered.length} of {activeList.length} document(s) tracked.
          </p>
        </div>
        <div style={{ display: 'flex', gap: 8 }}>
          <button
            type="button"
            className="btn btn-sm"
            onClick={onRefresh}
            disabled={refreshing || loading}
          >
            <RefreshCw size={13} className={refreshing ? 'spin' : ''} /> Refresh
          </button>
          <button
            type="button"
            className="btn btn-primary btn-sm"
            onClick={() => onRunSync({ forceFull: false, background: false })}
            disabled={syncing || backendOnline === false}
          >
            <RefreshCw size={13} className={syncing ? 'spin' : ''} />
            {syncing ? 'Syncing…' : 'Sync Now'}
          </button>
        </div>
      </div>

      <div className="panel">
        <div className="panel-body" style={{ borderBottom: '1px solid var(--border)' }}>
          <div className="toolbar">
            <div className="search-wrap">
              <Search size={14} />
              <input
                type="search"
                className="input search-input"
                placeholder="Search file name, ID, folder, or type…"
                value={search}
                onChange={(e) => setSearch(e.target.value)}
              />
            </div>

            <select
              className="select"
              value={statusFilter}
              onChange={(e) => setStatusFilter(e.target.value)}
              aria-label="Filter by status"
            >
              <option value="all">All statuses</option>
              {statuses.map((s) => (
                <option key={s} value={s}>
                  {s}
                </option>
              ))}
            </select>

            <select
              className="select"
              value={folderFilter}
              onChange={(e) => setFolderFilter(e.target.value)}
              aria-label="Filter by folder"
            >
              <option value="all">All folders</option>
              {folders.map((f) => (
                <option key={f} value={f}>
                  {f}
                </option>
              ))}
            </select>

            <label className="checkbox-label">
              <input
                type="checkbox"
                checked={includeTrashed}
                onChange={(e) => handleToggleTrashed(e.target.checked)}
                disabled={backendOnline === false}
              />
              <span>Show deleted</span>
            </label>
          </div>
        </div>

        {loading || loadingTrashed ? (
          <div className="panel-body" style={{ display: 'flex', flexDirection: 'column', gap: 10 }}>
            {[1, 2, 3, 4].map((i) => (
              <Skeleton key={i} height={40} />
            ))}
          </div>
        ) : filtered.length === 0 ? (
          <EmptyState
            icon={FileText}
            title={activeList.length === 0 ? 'No documents yet' : 'No matching documents'}
            description={
              activeList.length === 0
                ? 'Click Sync Now to ingest documents.'
                : 'Try adjusting your search or filters.'
            }
          />
        ) : (
          <DocumentsTable
            documents={filtered}
            onInspect={setSelectedDoc}
            onRequestDelete={setPendingDelete}
          />
        )}
      </div>

      <DocumentDetailModal doc={selectedDoc} onClose={() => setSelectedDoc(null)} />
      <DeleteConfirmModal
        doc={pendingDelete}
        deleting={deleting}
        onCancel={() => setPendingDelete(null)}
        onConfirm={handleConfirmDelete}
      />
    </div>
  );
}
