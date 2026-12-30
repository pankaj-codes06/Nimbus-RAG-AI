import React from 'react';
import {
  Cloud,
  FileText,
  LayoutDashboard,
  LogOut,
  MessageSquare,
  RefreshCw,
  Settings,
  X,
} from 'lucide-react';
import { useAuth } from '../../context/AuthContext';

const NAV_ITEMS = [
  { id: 'chat', label: 'AI Chat', icon: MessageSquare },
  { id: 'overview', label: 'Overview', icon: LayoutDashboard },
  { id: 'documents', label: 'Documents', icon: FileText },
  { id: 'settings', label: 'Settings', icon: Settings },
];

export default function Sidebar({
  activePage,
  onSelectPage,
  mobileOpen,
  onCloseMobile,
  backendOnline,
  documentCount,
  onRefresh,
  refreshing,
}) {
  const { user, authRequired, logout } = useAuth();
  const statusClass =
    backendOnline === true ? 'online' : backendOnline === false ? 'offline' : 'checking';
  const statusLabel =
    backendOnline === true
      ? 'Connected'
      : backendOnline === false
      ? 'Offline'
      : 'Connecting…';

  return (
    <>
      <div
        className={`sidebar-backdrop ${mobileOpen ? 'open' : ''}`}
        onClick={onCloseMobile}
        aria-hidden="true"
      />
      <aside className={`sidebar ${mobileOpen ? 'open' : ''}`}>
        <div className="sidebar-brand">
          <div className="brand-mark-wrap" aria-hidden="true">
            <Cloud size={16} strokeWidth={2.2} />
          </div>
          <span className="brand-name">Nimbus</span>
          <button
            type="button"
            className="sidebar-mobile-close"
            onClick={onCloseMobile}
            aria-label="Close navigation"
          >
            <X size={18} />
          </button>
        </div>

        <nav className="sidebar-nav" aria-label="Primary navigation">
          {NAV_ITEMS.map(({ id, label, icon: Icon }) => (
            <button
              key={id}
              type="button"
              className={`nav-item ${activePage === id ? 'active' : ''}`}
              onClick={() => {
                onSelectPage(id);
                onCloseMobile();
              }}
            >
              <Icon size={16} strokeWidth={activePage === id ? 2.1 : 1.75} />
              <span>{label}</span>
              {id === 'documents' && documentCount > 0 ? (
                <span className="nav-badge">{documentCount}</span>
              ) : null}
            </button>
          ))}
        </nav>

        <div className="sidebar-footer">
          <div className="sidebar-conn-row">
            <div className="status-indicator">
              <span className={`status-dot ${statusClass}`} />
              <span>{statusLabel}</span>
            </div>
            <button
              type="button"
              className="icon-btn-subtle"
              onClick={onRefresh}
              disabled={refreshing}
              aria-label="Refresh backend status"
              title="Refresh status"
            >
              <RefreshCw size={13} className={refreshing ? 'spin' : ''} />
            </button>
          </div>

          {authRequired && user ? (
            <div className="sidebar-conn-row" style={{ marginTop: 8, paddingTop: 8, borderTop: '1px solid var(--border)' }}>
              <div style={{ minWidth: 0, overflow: 'hidden' }}>
                <div style={{ fontSize: 12, fontWeight: 500, color: 'var(--text-primary)', whiteSpace: 'nowrap', overflow: 'hidden', textOverflow: 'ellipsis' }}>
                  {user.display_name || user.email}
                </div>
                <div style={{ fontSize: 11, color: 'var(--text-muted)' }}>
                  {user.role}
                </div>
              </div>
              <button
                type="button"
                className="icon-btn-subtle"
                onClick={logout}
                aria-label="Sign out"
                title="Sign out"
              >
                <LogOut size={14} />
              </button>
            </div>
          ) : null}
        </div>
      </aside>
    </>
  );
}
