import React, { useEffect, useState } from 'react';
import Sidebar from './components/layout/Sidebar';
import ToastContainer from './components/layout/ToastContainer';
import TopBar from './components/layout/TopBar';
import { AuthProvider, useAuth } from './context/AuthContext';
import { ThemeProvider } from './context/ThemeContext';
import { useNimbusData } from './hooks/useNimbusData';
import { useToasts } from './hooks/useToasts';
import ChatPage from './pages/ChatPage';
import DocumentsPage from './pages/DocumentsPage';
import LoginPage from './pages/LoginPage';
import OverviewPage from './pages/OverviewPage';
import SettingsPage from './pages/SettingsPage';

function NimbusShell() {
  const [activePage, setActivePage] = useState('chat');
  const [mobileMenuOpen, setMobileMenuOpen] = useState(false);

  const { toasts, addToast, dismissToast } = useToasts();
  const data = useNimbusData({ addToast });

  useEffect(() => {
    const params = new URLSearchParams(window.location.search);
    const driveAuth = params.get('drive_auth');
    if (!driveAuth) return;

    setActivePage('overview');
    if (driveAuth === 'success') {
      data.setOauthError(null);
      addToast('Google Drive connected successfully.', {
        type: 'success',
        title: 'Google Drive',
      });
      data.verifyDriveConnection();
    } else {
      const msg = params.get('message') || 'Google Drive authorization failed.';
      data.setOauthError(msg);
      addToast(msg, {
        type: 'error',
        title: 'Google Drive OAuth',
        duration: 8000,
      });
    }
    params.delete('drive_auth');
    params.delete('message');
    const cleanSearch = params.toString();
    const newUrl = `${window.location.pathname}${cleanSearch ? `?${cleanSearch}` : ''}`;
    window.history.replaceState({}, '', newUrl);
    // eslint-disable-next-line react-hooks/exhaustive-deps
  }, []);

  return (
    <div className="app-shell">
      <Sidebar
        activePage={activePage}
        onSelectPage={setActivePage}
        mobileOpen={mobileMenuOpen}
        onCloseMobile={() => setMobileMenuOpen(false)}
        backendOnline={data.backendOnline}
        documentCount={data.documents.length}
        onRefresh={() => data.refreshAll({ silent: true })}
        refreshing={data.refreshing}
      />

      <div className="main-area">
        <TopBar
          activePage={activePage}
          onOpenMobileMenu={() => setMobileMenuOpen(true)}
          backendOnline={data.backendOnline}
        />

        {activePage === 'chat' ? (
          <ChatPage
            documents={data.documents}
            backendOnline={data.backendOnline}
            addToast={addToast}
            onAfterQuery={() => data.refreshHealth()}
          />
        ) : null}

        {activePage === 'overview' ? (
          <OverviewPage
            health={data.health}
            syncStatus={data.syncStatus}
            documents={data.documents}
            loading={data.loading}
            backendOnline={data.backendOnline}
            error={data.error}
            syncing={data.syncing}
            syncModeLabel={data.syncModeLabel}
            lastSyncResult={data.lastSyncResult}
            syncError={data.syncError}
            onRunSync={data.runSync}
            onRetry={() => data.refreshAll()}
            onNavigate={setActivePage}
            driveStatus={data.driveStatus}
            driveFolders={data.driveFolders}
            loadingFolders={data.loadingFolders}
            driveFoldersError={data.driveFoldersError}
            oauthError={data.oauthError}
            onDismissOauthError={() => data.setOauthError(null)}
            connectingDrive={data.connectingDrive}
            disconnectingDrive={data.disconnectingDrive}
            onConnectDrive={data.connectGoogleDrive}
            onDisconnectDrive={data.disconnectGoogleDrive}
            onLoadFolders={data.loadDriveFolders}
            onVerifyDrive={data.verifyDriveConnection}
          />
        ) : null}

        {activePage === 'documents' ? (
          <DocumentsPage
            documents={data.documents}
            loading={data.loading}
            refreshing={data.refreshing}
            backendOnline={data.backendOnline}
            error={data.error}
            onRefresh={() => data.refreshAll({ silent: true })}
            onRemoveDocument={data.removeDocument}
            onRunSync={data.runSync}
            syncing={data.syncing}
            addToast={addToast}
          />
        ) : null}

        {activePage === 'settings' ? (
          <SettingsPage
            health={data.health}
            backendOnline={data.backendOnline}
            clearingCache={data.clearingCache}
            onClearCache={data.clearQueryCache}
            onRefresh={() => data.refreshAll({ silent: true })}
            refreshing={data.refreshing}
          />
        ) : null}
      </div>

      <ToastContainer toasts={toasts} onDismiss={dismissToast} />
    </div>
  );
}

function AuthGate() {
  const { user, authRequired, loading } = useAuth();
  if (loading) {
    return (
      <div style={{ minHeight: '100vh', display: 'flex', alignItems: 'center', justifyContent: 'center', background: 'var(--bg-app)', color: 'var(--text-muted)', fontSize: 13 }}>
        Loading Nimbus…
      </div>
    );
  }
  if (authRequired && !user) {
    return <LoginPage />;
  }
  return <NimbusShell />;
}

export default function App() {
  return (
    <ThemeProvider>
      <AuthProvider>
        <AuthGate />
      </AuthProvider>
    </ThemeProvider>
  );
}
