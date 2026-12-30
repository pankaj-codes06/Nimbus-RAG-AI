import React, { useEffect, useState } from 'react';
import { AlertTriangle, ChevronDown, ExternalLink, Folder, MessageSquare, RefreshCw, Search } from 'lucide-react';
import EmptyState from '../components/common/EmptyState';
import Skeleton from '../components/common/Skeleton';
import StatusBadge from '../components/common/StatusBadge';
import { formatDateTime, formatRelativeTime, getStatusVariant } from '../utils/formatters';

export default function OverviewPage({
  health,
  syncStatus,
  documents,
  loading,
  backendOnline,
  error,
  syncing,
  syncModeLabel,
  lastSyncResult,
  syncError,
  onRunSync,
  onRetry,
  onNavigate,
  driveStatus,
  driveFolders,
  loadingFolders,
  driveFoldersError,
  oauthError,
  onDismissOauthError,
  connectingDrive,
  disconnectingDrive,
  onConnectDrive,
  onDisconnectDrive,
  onLoadFolders,
  onVerifyDrive,
}) {
  const [forceFull, setForceFull] = useState(false);
  const [runInBackground, setRunInBackground] = useState(false);
  const [selectedFolderIds, setSelectedFolderIds] = useState([]);
  const [showFolderPicker, setShowFolderPicker] = useState(false);
  const [folderSearch, setFolderSearch] = useState('');

  const isDriveConnected = Boolean(driveStatus?.connected);

  useEffect(() => {
    if (isDriveConnected && driveFolders.length === 0 && !loadingFolders && !driveFoldersError) {
      onLoadFolders();
    }
  }, [driveFolders.length, driveFoldersError, isDriveConnected, loadingFolders, onLoadFolders]);

  const toggleFolder = (id) => {
    setSelectedFolderIds((prev) =>
      prev.includes(id) ? prev.filter((item) => item !== id) : [...prev, id]
    );
  };

  const handleSync = () => {
    const useSelectedGdrive = selectedFolderIds.length > 0;
    onRunSync({
      forceFull,
      background: runInBackground,
      folderIds: useSelectedGdrive ? selectedFolderIds : null,
      source: useSelectedGdrive ? 'gdrive' : 'auto',
    });
  };

  const indexedCount = documents.filter((d) => d.status === 'indexed').length;
  const totalChunks =
    typeof syncStatus?.indexed_chunks === 'number'
      ? syncStatus.indexed_chunks
      : health?.indexed_chunks ?? 0;

  const lastRun = syncStatus?.last_sync || null;
  const summary = lastSyncResult || lastRun?.summary || null;
  const counts = summary?.counts || null;
  const driveMode = health?.drive_mode;

  const recentDocs = [...documents]
    .sort((a, b) => String(b.last_synced_at || '').localeCompare(String(a.last_synced_at || '')))
    .slice(0, 5);
  const visibleFolders = driveFolders.filter((folder) =>
    folder.name.toLowerCase().includes(folderSearch.trim().toLowerCase())
  );

  return (
    <div className="page-container">
      {backendOnline === false ? (
        <div className="banner banner-error">
          <div className="banner-content">
            <AlertTriangle size={16} />
            <div>
              <strong>Backend offline</strong>
              <span>{error || 'Start FastAPI to view workspace data.'}</span>
            </div>
          </div>
          <button type="button" className="btn btn-sm" onClick={onRetry}>
            Retry
          </button>
        </div>
      ) : null}

      <div className="section-header">
        <div>
          <h2>Workspace Overview</h2>
          <p>Document index summary and Google Drive synchronization.</p>
        </div>
        <button
          type="button"
          className="btn btn-primary btn-sm"
          onClick={() => onNavigate('chat')}
        >
          <MessageSquare size={14} /> Open AI Chat
        </button>
      </div>

      {/* Minimal 4-cell summary strip */}
      <div className="summary-strip">
        <div className="summary-cell">
          <span className="summary-label">Indexed Documents</span>
          {loading ? (
            <Skeleton width="40%" height={22} />
          ) : (
            <span className="summary-value">{indexedCount}</span>
          )}
          <span className="summary-meta">{documents.length} total tracked</span>
        </div>

        <div className="summary-cell">
          <span className="summary-label">Text Chunks</span>
          {loading ? (
            <Skeleton width="40%" height={22} />
          ) : (
            <span className="summary-value">{totalChunks}</span>
          )}
          <span className="summary-meta">
            {health?.vector_backend ? `${health.vector_backend.toUpperCase()} + BM25` : 'Vector index'}
          </span>
        </div>

        <div className="summary-cell">
          <span className="summary-label">Last Sync</span>
          {loading ? (
            <Skeleton width="55%" height={22} />
          ) : (
            <span className="summary-value">
              {lastRun ? formatRelativeTime(lastRun.finished_at) : 'Never'}
            </span>
          )}
          <span className="summary-meta">
            {lastRun ? `v${lastRun.sync_version}` : 'Not synced yet'}
          </span>
        </div>

        <div className="summary-cell">
          <span className="summary-label">Google Drive</span>
          {loading ? (
            <Skeleton width="60%" height={22} />
          ) : (
            <span className="summary-value">
              {isDriveConnected ? 'Connected' : 'Not Connected'}
            </span>
          )}
          <span className="summary-meta">
            {driveStatus?.account_email ||
              (isDriveConnected
                ? 'Google Drive account connected'
                : driveMode === 'local'
                ? 'Local mirror active'
                : 'Connect Google Drive')}
          </span>
        </div>
      </div>

      {/* Google Drive & Sync Panel */}
      <section className="panel">
        <div className="panel-header">
          <div>
            <div style={{ display: 'flex', alignItems: 'center', gap: 8, flexWrap: 'wrap' }}>
              <h3 className="panel-title">Google Drive & Sync</h3>
              <StatusBadge variant={isDriveConnected ? 'success' : 'neutral'}>
                {isDriveConnected ? 'Connected' : 'Not Connected'}
              </StatusBadge>
            </div>
            <p className="panel-subtitle">
              {driveStatus?.account_email
                ? `Account: ${driveStatus.account_email} · `
                : ''}
              Last finished: {formatDateTime(lastRun?.finished_at || summary?.finished_at)}
            </p>
          </div>
          <div style={{ display: 'flex', gap: 8, flexWrap: 'wrap' }}>
            {isDriveConnected ? (
              <button
                type="button"
                className="btn btn-danger btn-sm"
                onClick={onDisconnectDrive}
                disabled={disconnectingDrive || backendOnline === false}
              >
                {disconnectingDrive ? 'Disconnecting…' : 'Disconnect'}
              </button>
            ) : null}
            <button
              type="button"
              className="btn btn-sm"
              onClick={onConnectDrive}
              disabled={connectingDrive || backendOnline === false}
            >
              <ExternalLink size={13} />
              {connectingDrive
                ? 'Redirecting…'
                : isDriveConnected
                ? 'Reconnect Drive'
                : 'Connect Google Drive'}
            </button>
            <button
              type="button"
              className="btn btn-primary btn-sm"
              onClick={handleSync}
              disabled={syncing || backendOnline === false}
            >
              <RefreshCw size={13} className={syncing ? 'spin' : ''} />
              {syncing
                ? 'Syncing…'
                : selectedFolderIds.length > 0
                ? `Sync Selected (${selectedFolderIds.length})`
                : 'Sync Now'}
            </button>
          </div>
        </div>

        <div className="panel-body">
          <div className="sync-controls">
            <label className="checkbox-label">
              <input
                type="checkbox"
                checked={forceFull}
                onChange={(e) => setForceFull(e.target.checked)}
                disabled={syncing}
              />
              <span>Full re-index</span>
            </label>
            <label className="checkbox-label">
              <input
                type="checkbox"
                checked={runInBackground}
                onChange={(e) => setRunInBackground(e.target.checked)}
                disabled={syncing}
              />
              <span>Background sync</span>
            </label>
            {isDriveConnected ? (
              <>
                <button
                  type="button"
                  className="btn btn-ghost btn-sm"
                  onClick={() => setShowFolderPicker((open) => !open)}
                  aria-expanded={showFolderPicker}
                >
                  <Folder size={13} />
                  Choose folders{selectedFolderIds.length ? ` (${selectedFolderIds.length})` : ''}
                  <ChevronDown size={13} className={showFolderPicker ? 'rotate-180' : ''} />
                </button>
                <button
                  type="button"
                  className="btn btn-ghost btn-sm"
                  onClick={onVerifyDrive}
                  disabled={loadingFolders}
                >
                  <RefreshCw size={12} className={loadingFolders ? 'spin' : ''} /> Refresh folders
                </button>
              </>
            ) : null}
          </div>

          {oauthError ? (
            <div className="banner banner-error" style={{ marginTop: 14, marginBottom: 0 }}>
              <div className="banner-content">
                <AlertTriangle size={15} style={{ flexShrink: 0 }} />
                <span>{oauthError}</span>
              </div>
              <button type="button" className="btn btn-ghost btn-sm" onClick={onDismissOauthError}>
                Dismiss
              </button>
            </div>
          ) : null}

          {!isDriveConnected && driveStatus?.error ? (
            <div className="banner banner-warning" style={{ marginTop: 14, marginBottom: 0 }}>
              <div className="banner-content">
                <AlertTriangle size={15} style={{ flexShrink: 0 }} />
                <span>{driveStatus.error}</span>
              </div>
            </div>
          ) : null}

          {driveFoldersError ? (
            <div className="banner banner-error" style={{ marginTop: 14, marginBottom: 0 }}>
              <div className="banner-content">
                <AlertTriangle size={15} style={{ flexShrink: 0 }} />
                <span>{driveFoldersError}</span>
              </div>
            </div>
          ) : null}

          {isDriveConnected && showFolderPicker ? (
            <div className="drive-folders-section">
              <div className="drive-picker-heading">
                <div>
                  <strong>Choose Drive folders</strong>
                  <span>Leave all unchecked to sync the configured root folder.</span>
                </div>
                {driveFolders.length > 0 ? (
                  <label className="drive-search-wrap">
                    <Search size={14} aria-hidden="true" />
                    <input
                      type="search"
                      value={folderSearch}
                      onChange={(event) => setFolderSearch(event.target.value)}
                      placeholder="Find a folder"
                      aria-label="Find a Drive folder"
                    />
                  </label>
                ) : null}
              </div>
              {loadingFolders ? (
                <div style={{ display: 'flex', flexDirection: 'column', gap: 6 }}>
                  <Skeleton height={30} />
                  <Skeleton height={30} />
                </div>
              ) : driveFolders.length === 0 ? (
                <div style={{ fontSize: 12.5, color: 'var(--text-muted)' }}>
                  No accessible folders returned by Google Drive.
                </div>
              ) : (
                visibleFolders.length === 0 ? (
                  <div className="drive-folder-empty">No folders match “{folderSearch}”.</div>
                ) : (
                <div className="drive-folder-list">
                  {visibleFolders.map((folder) => {
                    const checked = selectedFolderIds.includes(folder.id);
                    return (
                      <label
                        key={folder.id}
                        className={`drive-folder-item ${checked ? 'selected' : ''}`}
                      >
                        <input
                          type="checkbox"
                          checked={checked}
                          onChange={() => toggleFolder(folder.id)}
                          disabled={syncing}
                        />
                        <Folder size={13} style={{ color: 'var(--text-muted)', flexShrink: 0 }} />
                        <span className="drive-folder-name">{folder.name}</span>
                        <span className="mono" style={{ fontSize: 11, color: 'var(--text-muted)' }}>
                          {folder.id.slice(0, 10)}…
                        </span>
                      </label>
                    );
                  })}
                </div>
                )
              )}
            </div>
          ) : null}

          {syncing ? (
            <div>
              <div style={{ fontSize: 12.5, color: 'var(--text-secondary)', marginTop: 12 }}>
                {syncModeLabel || 'Syncing…'}
              </div>
              <div className="sync-progress-bar">
                <div className="sync-progress-fill" />
              </div>
            </div>
          ) : null}

          {syncError ? (
            <div className="banner banner-error" style={{ marginTop: 14, marginBottom: 0 }}>
              <div className="banner-content">
                <AlertTriangle size={15} />
                <span>{syncError}</span>
              </div>
              <button type="button" className="btn btn-sm" onClick={handleSync}>
                Retry
              </button>
            </div>
          ) : null}

          {counts ? (
            <div className="sync-summary-line">
              <span>Added: <strong>{counts.added ?? 0}</strong></span>
              <span>Updated: <strong>{counts.updated ?? 0}</strong></span>
              <span>Renamed: <strong>{counts.renamed ?? 0}</strong></span>
              <span>Deleted: <strong>{counts.deleted ?? 0}</strong></span>
              <span>Unchanged: <strong>{counts.unchanged ?? 0}</strong></span>
              <span>Duplicates: <strong>{counts.duplicates ?? 0}</strong></span>
              <span>Skipped: <strong>{counts.skipped ?? 0}</strong></span>
              <span style={(counts.errors ?? 0) > 0 ? { color: 'var(--danger)' } : undefined}>
                Errors: <strong>{counts.errors ?? 0}</strong>
              </span>
            </div>
          ) : null}

          {Array.isArray(summary?.errors) && summary.errors.length > 0 ? (
            <div className="banner banner-warning" style={{ marginTop: 12, marginBottom: 0 }}>
              <div className="banner-content" style={{ flexDirection: 'column', alignItems: 'flex-start', gap: 4 }}>
                <strong>Some files could not be synced ({summary.errors.length})</strong>
                {summary.errors.slice(0, 5).map((item, idx) => (
                  <span key={`${item.doc_id || item.file_name}-${idx}`} style={{ fontSize: 12 }}>
                    <strong>{item.file_name}</strong>: {item.reason}
                  </span>
                ))}
                {summary.errors.length > 5 ? (
                  <span style={{ fontSize: 12 }}>
                    …and {summary.errors.length - 5} more file(s).
                  </span>
                ) : null}
              </div>
            </div>
          ) : null}
        </div>
      </section>

      {/* Recent Documents */}
      <section className="panel">
        <div className="panel-header">
          <h3 className="panel-title">Recent Documents</h3>
          <button
            type="button"
            className="btn btn-ghost btn-sm"
            onClick={() => onNavigate('documents')}
          >
            View all
          </button>
        </div>

        {loading ? (
          <div className="panel-body" style={{ display: 'flex', flexDirection: 'column', gap: 10 }}>
            {[1, 2, 3].map((i) => (
              <Skeleton key={i} height={32} />
            ))}
          </div>
        ) : recentDocs.length === 0 ? (
          <EmptyState
            title="No documents yet"
            description="Connect Google Drive or click Sync Now above to ingest documents."
          />
        ) : (
          <div>
            {recentDocs.map((doc) => (
              <div className="list-row" key={doc.doc_id}>
                <div className="list-row-info">
                  <strong>{doc.file_name}</strong>
                  <span>
                    {doc.folder_path || 'Root'} · {doc.chunk_count ?? 0} chunks ·{' '}
                    {formatDateTime(doc.last_synced_at)}
                  </span>
                </div>
                <StatusBadge variant={getStatusVariant(doc.status)}>{doc.status}</StatusBadge>
              </div>
            ))}
          </div>
        )}
      </section>
    </div>
  );
}
