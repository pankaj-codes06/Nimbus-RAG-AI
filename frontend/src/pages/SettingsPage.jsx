import React from 'react';
import { Moon, RefreshCw, Sun, Trash2 } from 'lucide-react';
import StatusBadge from '../components/common/StatusBadge';
import { useAuth } from '../context/AuthContext';
import { useTheme } from '../context/ThemeContext';
import { API_BASE_URL, DISPLAY_API_URL } from '../services/api';

export default function SettingsPage({
  health,
  backendOnline,
  clearingCache,
  onClearCache,
  onRefresh,
  refreshing,
}) {
  const { theme, setTheme } = useTheme();
  const { user, authRequired } = useAuth();
  const cache = health?.cache || null;
  const canClearCache = !authRequired || user?.role === 'admin';

  return (
    <div className="page-container">
      <div className="section-header">
        <div>
          <h2>Settings</h2>
          <p>Runtime configuration reported by FastAPI. Secrets are never exposed.</p>
        </div>
        <button type="button" className="btn btn-sm" onClick={onRefresh} disabled={refreshing}>
          <RefreshCw size={13} className={refreshing ? 'spin' : ''} /> Refresh
        </button>
      </div>

      <section className="panel">
        <div className="panel-header">
          <h3 className="panel-title">Appearance</h3>
        </div>
        <div className="list-row">
          <div className="list-row-info">
            <strong>Theme</strong>
            <span>Saved in localStorage</span>
          </div>
          <div style={{ display: 'flex', gap: 6 }}>
            <button
              type="button"
              className={`btn btn-sm ${theme === 'light' ? 'btn-primary' : ''}`}
              onClick={() => setTheme('light')}
            >
              <Sun size={13} /> Light
            </button>
            <button
              type="button"
              className={`btn btn-sm ${theme === 'dark' ? 'btn-primary' : ''}`}
              onClick={() => setTheme('dark')}
            >
              <Moon size={13} /> Dark
            </button>
          </div>
        </div>
      </section>

      <section className="panel">
        <div className="panel-header">
          <h3 className="panel-title">RAG Pipeline & Models</h3>
        </div>
        <div className="list-row">
          <div className="list-row-info">
            <strong>Answer Provider</strong>
            <span>Server-side <code className="mono">LLM_PROVIDER</code></span>
          </div>
          <span className="mono" style={{ fontSize: 12.5 }}>{health?.llm_provider || '—'}</span>
        </div>
        <div className="list-row">
          <div className="list-row-info">
            <strong>Embeddings</strong>
            <span>Provider and model</span>
          </div>
          <span className="mono" style={{ fontSize: 12.5 }}>
            {health?.embedding_provider || '—'} · {health?.embedding_model || '—'}
          </span>
        </div>
        <div className="list-row">
          <div className="list-row-info">
            <strong>Retrieval</strong>
            <span>Vector store paired with BM25 + RRF</span>
          </div>
          <span className="mono" style={{ fontSize: 12.5 }}>
            {health?.vector_backend || '—'} ({health?.indexed_chunks ?? 0} chunks)
          </span>
        </div>
        <div className="list-row">
          <div className="list-row-info">
            <strong>Source Connector</strong>
            <span>Configured via <code className="mono">DRIVE_MODE</code></span>
          </div>
          <StatusBadge variant={health?.drive_mode === 'gdrive' ? 'success' : 'neutral'}>
            {health?.drive_mode || '—'}
          </StatusBadge>
        </div>
      </section>

      <section className="panel">
        <div className="panel-header">
          <h3 className="panel-title">Cache</h3>
        </div>
        <div className="list-row">
          <div className="list-row-info">
            <strong>Query response cache</strong>
            <span>
              {cache
                ? `${cache.size} / ${cache.max_size} entries · ${cache.hits} hits / ${cache.misses} misses`
                : canClearCache
                ? 'Connect to backend to view stats.'
                : 'Admin role required to view or clear the shared query cache.'}
            </span>
          </div>
          <button
            type="button"
            className="btn btn-danger btn-sm"
            onClick={onClearCache}
            disabled={clearingCache || backendOnline === false || !canClearCache}
            title={!canClearCache ? 'Admin role required' : undefined}
          >
            <Trash2 size={13} /> {clearingCache ? 'Clearing…' : 'Clear cache'}
          </button>
        </div>
      </section>

      <section className="panel">
        <div className="panel-header">
          <h3 className="panel-title">Backend Connection</h3>
        </div>
        <div className="list-row">
          <div className="list-row-info">
            <strong>Frontend API base</strong>
            <span>Routed through Vite proxy</span>
          </div>
          <span className="mono" style={{ fontSize: 12.5 }}>{API_BASE_URL}</span>
        </div>
        <div className="list-row">
          <div className="list-row-info">
            <strong>Target URL</strong>
            <span><code className="mono">VITE_API_BASE_URL</code></span>
          </div>
          <span className="mono" style={{ fontSize: 12.5 }}>{DISPLAY_API_URL}</span>
        </div>
      </section>
    </div>
  );
}
