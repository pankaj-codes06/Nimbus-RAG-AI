import React, { useState } from 'react';
import { Cloud, Lock } from 'lucide-react';
import { useAuth } from '../context/AuthContext';

export default function LoginPage() {
  const { login, register, sessionMessage } = useAuth();
  const [mode, setMode] = useState('login');
  const [email, setEmail] = useState('');
  const [password, setPassword] = useState('');
  const [displayName, setDisplayName] = useState('');
  const [error, setError] = useState('');
  const [submitting, setSubmitting] = useState(false);

  const handleSubmit = async (e) => {
    e.preventDefault();
    setError('');
    setSubmitting(true);
    try {
      if (mode === 'login') {
        await login(email, password);
      } else {
        await register(email, password, displayName);
      }
    } catch (err) {
      setError(err.message || 'Authentication failed.');
    } finally {
      setSubmitting(false);
    }
  };

  return (
    <div
      style={{
        minHeight: '100vh',
        display: 'flex',
        alignItems: 'center',
        justifyContent: 'center',
        background: 'var(--bg-app)',
        padding: 20,
      }}
    >
      <div className="panel" style={{ width: '100%', maxWidth: 400, margin: 0 }}>
        <div className="panel-body" style={{ padding: 28 }}>
          <div style={{ display: 'flex', alignItems: 'center', gap: 10, marginBottom: 18 }}>
            <div className="brand-mark-wrap" aria-hidden="true">
              <Cloud size={16} strokeWidth={2.2} />
            </div>
            <div>
              <div style={{ fontWeight: 600, fontSize: 16, color: 'var(--text-primary)' }}>
                Nimbus RAG
              </div>
              <div style={{ fontSize: 12, color: 'var(--text-muted)' }}>
                AI Knowledge Assistant
              </div>
            </div>
          </div>

          <h2 style={{ margin: '0 0 6px', fontSize: 18, color: 'var(--text-primary)' }}>
            {mode === 'login' ? 'Sign in' : 'Create account'}
          </h2>
          <p style={{ margin: '0 0 18px', fontSize: 13, color: 'var(--text-secondary)' }}>
            {mode === 'login'
              ? 'Sign in to access your isolated documents and Google Drive sync.'
              : 'Create a standard workspace account with isolated document storage.'}
          </p>

          {sessionMessage ? (
            <div className="banner banner-warning" style={{ marginBottom: 14 }}>
              <div className="banner-content">
                <Lock size={14} />
                <span>{sessionMessage}</span>
              </div>
            </div>
          ) : null}

          {error ? (
            <div className="banner banner-error" style={{ marginBottom: 14 }}>
              <div className="banner-content">
                <span>{error}</span>
              </div>
            </div>
          ) : null}

          <form onSubmit={handleSubmit} style={{ display: 'flex', flexDirection: 'column', gap: 12 }}>
            {mode === 'register' ? (
              <div>
                <label className="detail-label" htmlFor="displayName">Display name</label>
                <input
                  id="displayName"
                  type="text"
                  className="input"
                  style={{ width: '100%', marginTop: 4 }}
                  placeholder="Your name"
                  value={displayName}
                  onChange={(e) => setDisplayName(e.target.value)}
                  maxLength={100}
                />
              </div>
            ) : null}

            <div>
              <label className="detail-label" htmlFor="email">Email</label>
              <input
                id="email"
                type="email"
                className="input"
                style={{ width: '100%', marginTop: 4 }}
                placeholder="you@company.com"
                value={email}
                onChange={(e) => setEmail(e.target.value)}
                required
                autoComplete="email"
              />
            </div>

            <div>
              <label className="detail-label" htmlFor="password">Password</label>
              <input
                id="password"
                type="password"
                className="input"
                style={{ width: '100%', marginTop: 4 }}
                placeholder={mode === 'register' ? 'At least 8 characters' : 'Your password'}
                value={password}
                onChange={(e) => setPassword(e.target.value)}
                required
                minLength={mode === 'register' ? 8 : 1}
                autoComplete={mode === 'login' ? 'current-password' : 'new-password'}
              />
            </div>

            <button
              type="submit"
              className="btn btn-primary"
              style={{ width: '100%', justifyContent: 'center', marginTop: 6 }}
              disabled={submitting}
            >
              {submitting
                ? 'Please wait…'
                : mode === 'login'
                ? 'Sign in'
                : 'Create account'}
            </button>
          </form>

          <div style={{ marginTop: 16, textAlign: 'center', fontSize: 12.5, color: 'var(--text-secondary)' }}>
            {mode === 'login' ? (
              <>
                No account yet?{' '}
                <button
                  type="button"
                  className="btn btn-ghost btn-sm"
                  onClick={() => {
                    setMode('register');
                    setError('');
                  }}
                >
                  Create account
                </button>
              </>
            ) : (
              <>
                Already have an account?{' '}
                <button
                  type="button"
                  className="btn btn-ghost btn-sm"
                  onClick={() => {
                    setMode('login');
                    setError('');
                  }}
                >
                  Sign in
                </button>
              </>
            )}
          </div>
        </div>
      </div>
    </div>
  );
}
