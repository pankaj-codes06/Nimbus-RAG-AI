import React, { createContext, useCallback, useContext, useEffect, useState } from 'react';
import {
  getCurrentUser,
  loginUser,
  logoutUser,
  registerUser,
  setUnauthorizedHandler,
} from '../services/api';

const AuthContext = createContext(null);

export function AuthProvider({ children }) {
  const [user, setUser] = useState(null);
  const [authRequired, setAuthRequired] = useState(true);
  const [loading, setLoading] = useState(true);
  const [sessionMessage, setSessionMessage] = useState('');

  useEffect(() => {
    setUnauthorizedHandler(() => {
      setUser(null);
      setSessionMessage('Your session has expired. Please sign in again.');
    });
    return () => setUnauthorizedHandler(null);
  }, []);

  const checkSession = useCallback(async () => {
    setLoading(true);
    try {
      const res = await getCurrentUser();
      setAuthRequired(res?.auth_required !== false);
      setUser(res?.user || null);
      setSessionMessage('');
    } catch (err) {
      if (err?.status === 401) {
        setAuthRequired(true);
        setUser(null);
      } else {
        // Backend offline — let shell render offline state cleanly
        setAuthRequired(false);
        setUser(null);
      }
    } finally {
      setLoading(false);
    }
  }, []);

  useEffect(() => {
    checkSession();
  }, [checkSession]);

  const login = useCallback(async (email, password) => {
    const res = await loginUser({ email, password });
    setUser(res?.user || null);
    setAuthRequired(true);
    setSessionMessage('');
    return res;
  }, []);

  const register = useCallback(async (email, password, displayName) => {
    const res = await registerUser({ email, password, display_name: displayName });
    setUser(res?.user || null);
    setAuthRequired(true);
    setSessionMessage('');
    return res;
  }, []);

  const logout = useCallback(async () => {
    try {
      await logoutUser();
    } catch {
      // clear local state regardless
    }
    setUser(null);
    setSessionMessage('');
  }, []);

  return (
    <AuthContext.Provider
      value={{
        user,
        authRequired,
        loading,
        sessionMessage,
        login,
        register,
        logout,
        checkSession,
      }}
    >
      {children}
    </AuthContext.Provider>
  );
}

export function useAuth() {
  const ctx = useContext(AuthContext);
  if (!ctx) throw new Error('useAuth must be used inside AuthProvider');
  return ctx;
}
