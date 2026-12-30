import { useCallback, useEffect, useRef, useState } from 'react';
import {
  clearCache as apiClearCache,
  deleteDocument as apiDeleteDocument,
  disconnectDrive as apiDisconnectDrive,
  getDocuments,
  getDriveFolders,
  getDriveStatus,
  getGoogleAuthUrl,
  getHealth,
  getSyncStatus,
  syncDrive as apiSyncDrive,
} from '../services/api';

export function useNimbusData({ addToast }) {
  const [health, setHealth] = useState(null);
  const [syncStatus, setSyncStatus] = useState(null);
  const [documents, setDocuments] = useState([]);
  const [loading, setLoading] = useState(true);
  const [refreshing, setRefreshing] = useState(false);
  const [backendOnline, setBackendOnline] = useState(null);
  const [error, setError] = useState(null);

  const [syncing, setSyncing] = useState(false);
  const [syncModeLabel, setSyncModeLabel] = useState('');
  const [lastSyncResult, setLastSyncResult] = useState(null);
  const [syncError, setSyncError] = useState(null);
  const [clearingCache, setClearingCache] = useState(false);

  const [driveStatus, setDriveStatus] = useState(null);
  const [driveFolders, setDriveFolders] = useState([]);
  const [loadingFolders, setLoadingFolders] = useState(false);
  const [driveFoldersError, setDriveFoldersError] = useState(null);
  const [oauthError, setOauthError] = useState(null);
  const [connectingDrive, setConnectingDrive] = useState(false);
  const [disconnectingDrive, setDisconnectingDrive] = useState(false);

  const pollTimerRef = useRef(null);

  const stopPolling = useCallback(() => {
    if (pollTimerRef.current) {
      clearInterval(pollTimerRef.current);
      pollTimerRef.current = null;
    }
  }, []);

  useEffect(() => () => stopPolling(), [stopPolling]);

  const refreshAll = useCallback(async ({ silent = false } = {}) => {
    if (silent) setRefreshing(true);
    else setLoading(true);
    setError(null);

    try {
      const [healthRes, statusRes, docsRes, driveRes] = await Promise.all([
        getHealth(),
        getSyncStatus(),
        getDocuments(),
        getDriveStatus({ verify: false }).catch(() => null),
      ]);
      setHealth(healthRes);
      setSyncStatus(statusRes);
      setDocuments(Array.isArray(docsRes?.documents) ? docsRes.documents : []);
      // Avoid overwriting verified account_email/account_name with verify=false payload
      setDriveStatus((prev) =>
        driveRes
          ? {
              ...driveRes,
              account_email: driveRes.account_email ?? (driveRes.connected ? prev?.account_email : null) ?? null,
              account_name: driveRes.account_name ?? (driveRes.connected ? prev?.account_name : null) ?? null,
            }
          : prev
      );
      setBackendOnline(true);
    } catch (err) {
      setBackendOnline(false);
      setError(err.message || 'Unable to connect to the Nimbus backend.');
    } finally {
      setLoading(false);
      setRefreshing(false);
    }
  }, []);

  const refreshHealth = useCallback(async () => {
    try {
      const healthRes = await getHealth();
      setHealth(healthRes);
      setBackendOnline(true);
    } catch {
      // ignore silent background health check failure
    }
  }, []);

  useEffect(() => {
    refreshAll();
  }, [refreshAll]);

  const loadDriveFolders = useCallback(async (parentId = null) => {
    setLoadingFolders(true);
    setDriveFoldersError(null);
    try {
      const res = await getDriveFolders({ parentId });
      setDriveFolders(Array.isArray(res?.folders) ? res.folders : []);
    } catch (err) {
      setDriveFolders([]);
      setDriveFoldersError(err.message || 'Unable to load Google Drive folders.');
    } finally {
      setLoadingFolders(false);
    }
  }, []);

  const verifyDriveConnection = useCallback(async () => {
    try {
      const status = await getDriveStatus({ verify: true });
      setDriveStatus(status);
      if (status?.connected) {
        await loadDriveFolders();
      }
      return status;
    } catch (err) {
      addToast(err.message || 'Failed to check Google Drive status.', {
        type: 'error',
        title: 'Drive status error',
      });
      return null;
    }
  }, [addToast, loadDriveFolders]);

  const connectGoogleDrive = useCallback(async () => {
    setConnectingDrive(true);
    try {
      const res = await getGoogleAuthUrl();
      if (!res?.authorization_url) {
        throw new Error('Backend did not return a Google authorization URL.');
      }
      window.location.href = res.authorization_url;
    } catch (err) {
      setConnectingDrive(false);
      setDriveFoldersError(err.message || 'Failed to start Google Drive OAuth flow.');
      addToast(err.message || 'Failed to start Google Drive OAuth flow.', {
        type: 'error',
        title: 'Google Drive OAuth',
        duration: 7000,
      });
    }
  }, [addToast]);

  const disconnectGoogleDrive = useCallback(async () => {
    setDisconnectingDrive(true);
    try {
      await apiDisconnectDrive();
      setDriveFolders([]);
      setDriveFoldersError(null);
      setOauthError(null);
      const updatedStatus = await getDriveStatus({ verify: false });
      setDriveStatus(updatedStatus);
      addToast('Google Drive disconnected.', {
        type: 'info',
        title: 'Google Drive',
      });
    } catch (err) {
      addToast(err.message || 'Failed to disconnect Google Drive.', {
        type: 'error',
        title: 'Disconnect failed',
      });
    } finally {
      setDisconnectingDrive(false);
    }
  }, [addToast]);

  const runSync = useCallback(
    async ({ forceFull = false, background = false, folderIds = null, source = 'auto' } = {}) => {
      if (syncing) return null;
      setSyncing(true);
      setSyncError(null);
      setSyncModeLabel(
        background
          ? 'Background sync started…'
          : forceFull
          ? 'Running full re-index…'
          : 'Syncing documents…'
      );

      const previousRunId = syncStatus?.last_sync?.run_id ?? 0;

      try {
        const res = await apiSyncDrive({
          force_full: forceFull,
          run_in_background: background,
          folder_ids: folderIds,
          source,
        });

        if (background) {
          addToast(res?.message || 'Background sync started.', {
            type: 'info',
            title: 'Sync queued',
          });

          let attempts = 0;
          const maxAttempts = 45;
          stopPolling();
          pollTimerRef.current = setInterval(async () => {
            attempts += 1;
            try {
              const latestStatus = await getSyncStatus();
              setSyncStatus(latestStatus);
              const latestRunId = latestStatus?.last_sync?.run_id ?? 0;

              if (latestRunId > previousRunId) {
                stopPolling();
                setSyncing(false);
                setSyncModeLabel('');
                setLastSyncResult(latestStatus.last_sync.summary || null);
                await refreshAll({ silent: true });
                addToast('Background sync completed.', {
                  type: 'success',
                  title: 'Sync complete',
                });
              } else if (attempts >= maxAttempts) {
                stopPolling();
                setSyncing(false);
                setSyncModeLabel('');
                await refreshAll({ silent: true });
                addToast('Sync is still running. Refresh to check status.', {
                  type: 'info',
                  title: 'Sync status',
                });
              }
            } catch (pollErr) {
              stopPolling();
              setSyncing(false);
              setSyncModeLabel('');
              setSyncError(pollErr.message);
            }
          }, 2000);
          return res;
        }

        setLastSyncResult(res);
        setSyncing(false);
        setSyncModeLabel('');
        await refreshAll({ silent: true });

        const c = res?.counts || {};
        addToast(
          `Added ${c.added ?? 0}, updated ${c.updated ?? 0}, renamed ${c.renamed ?? 0}, deleted ${c.deleted ?? 0}.`,
          { type: 'success', title: 'Sync complete' }
        );
        return res;
      } catch (err) {
        stopPolling();
        setSyncing(false);
        setSyncModeLabel('');
        const msg = err.message || 'Synchronization failed.';
        setSyncError(msg);
        addToast(msg, { type: 'error', title: 'Sync failed' });
        return null;
      }
    },
    [addToast, refreshAll, stopPolling, syncStatus, syncing]
  );

  const removeDocument = useCallback(
    async (docId) => {
      try {
        const res = await apiDeleteDocument(docId);
        await refreshAll({ silent: true });
        addToast(`Removed "${res?.file_name || docId}".`, {
          type: 'success',
          title: 'Document deleted',
        });
        return { ok: true, data: res };
      } catch (err) {
        addToast(err.message || 'Failed to delete document.', {
          type: 'error',
          title: 'Delete failed',
        });
        return { ok: false, error: err };
      }
    },
    [addToast, refreshAll]
  );

  const clearQueryCache = useCallback(async () => {
    setClearingCache(true);
    try {
      const res = await apiClearCache();
      await refreshAll({ silent: true });
      addToast(`Cleared ${res?.entries_removed ?? 0} cached response(s).`, {
        type: 'success',
        title: 'Cache cleared',
      });
      return res;
    } catch (err) {
      addToast(err.message || 'Failed to clear cache.', {
        type: 'error',
        title: 'Cache error',
      });
      return null;
    } finally {
      setClearingCache(false);
    }
  }, [addToast, refreshAll]);

  return {
    health,
    syncStatus,
    documents,
    loading,
    refreshing,
    backendOnline,
    error,
    syncing,
    syncModeLabel,
    lastSyncResult,
    syncError,
    clearingCache,
    driveStatus,
    driveFolders,
    loadingFolders,
    driveFoldersError,
    oauthError,
    setOauthError,
    connectingDrive,
    disconnectingDrive,
    refreshAll,
    refreshHealth,
    runSync,
    removeDocument,
    clearQueryCache,
    loadDriveFolders,
    verifyDriveConnection,
    connectGoogleDrive,
    disconnectGoogleDrive,
  };
}
