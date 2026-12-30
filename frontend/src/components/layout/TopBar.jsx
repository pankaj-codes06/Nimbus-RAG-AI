import React from 'react';
import { Menu, Moon, Sun } from 'lucide-react';
import { useTheme } from '../../context/ThemeContext';
import StatusBadge from '../common/StatusBadge';

const PAGE_TITLES = {
  chat: 'AI Chat',
  overview: 'Overview',
  documents: 'Documents',
  settings: 'Settings',
};

export default function TopBar({ activePage, onOpenMobileMenu, backendOnline }) {
  const { theme, toggleTheme } = useTheme();

  return (
    <header className="topbar">
      <div className="topbar-left">
        <button
          type="button"
          className="mobile-menu-btn"
          onClick={onOpenMobileMenu}
          aria-label="Open menu"
        >
          <Menu size={18} />
        </button>
        <h1 className="topbar-title">{PAGE_TITLES[activePage] || 'AI Chat'}</h1>
      </div>

      <div className="topbar-actions">
        <StatusBadge
          variant={
            backendOnline === true ? 'success' : backendOnline === false ? 'danger' : 'warning'
          }
        >
          <span
            className={`status-dot ${
              backendOnline === true ? 'online' : backendOnline === false ? 'offline' : 'checking'
            }`}
            style={{ width: 6, height: 6, boxShadow: 'none' }}
          />
          {backendOnline === true
            ? 'API Online'
            : backendOnline === false
            ? 'API Offline'
            : 'Checking'}
        </StatusBadge>

        <button
          type="button"
          className="topbar-icon-btn"
          onClick={toggleTheme}
          aria-label={`Switch to ${theme === 'dark' ? 'light' : 'dark'} theme`}
          title={`Switch to ${theme === 'dark' ? 'light' : 'dark'} theme`}
        >
          {theme === 'dark' ? <Sun size={16} /> : <Moon size={16} />}
        </button>
      </div>
    </header>
  );
}
