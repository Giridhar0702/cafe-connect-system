import React, {
  createContext,
  useCallback,
  useContext,
  useEffect,
  useState,
} from 'react';
import {
  AdminApiError,
  loginAdmin,
  logoutAdmin,
  registerUnauthorizedHandler,
  verifyAdminSession,
  type AdminUser,
} from '../api/adminApi';

export type AdminAuthStatus =
  | 'checking'
  | 'authenticated'
  | 'unauthenticated'
  | 'unavailable';

interface AdminAuthContextValue {
  status: AdminAuthStatus;
  admin: AdminUser | null;
  serviceError: string | null;
  login: (username: string, password: string) => Promise<AdminUser>;
  logout: () => Promise<void>;
  refreshSession: () => Promise<void>;
  invalidateSession: () => void;
}

const LEGACY_ADMIN_STORAGE_KEY = 'isAdminLoggedIn';

const AdminAuthContext = createContext<AdminAuthContextValue | undefined>(
  undefined
);

function removeLegacyAuthStorage(): void {
  try {
    localStorage.removeItem(LEGACY_ADMIN_STORAGE_KEY);
    sessionStorage.removeItem(LEGACY_ADMIN_STORAGE_KEY);
  } catch {
    // Ignore storage access errors in restricted browser contexts.
  }
}

export const AdminAuthProvider: React.FC<{ children: React.ReactNode }> = ({
  children,
}) => {
  const [status, setStatus] = useState<AdminAuthStatus>('checking');
  const [admin, setAdmin] = useState<AdminUser | null>(null);
  const [serviceError, setServiceError] = useState<string | null>(null);

  const invalidateSession = useCallback(() => {
    setAdmin(null);
    setServiceError(null);
    setStatus('unauthenticated');
  }, []);

  const checkSession = useCallback(
    async (options?: { signal?: AbortSignal; silent?: boolean }) => {
      const silent = options?.silent ?? false;
      if (!silent) {
        setStatus('checking');
        setServiceError(null);
      }

      try {
        const data = await verifyAdminSession(options?.signal);
        setAdmin(data.admin);
        setServiceError(null);
        setStatus('authenticated');
      } catch (err) {
        if (err instanceof DOMException && err.name === 'AbortError') {
          return;
        }

        if (err instanceof AdminApiError && err.status === 401) {
          setAdmin(null);
          setServiceError(null);
          setStatus('unauthenticated');
          return;
        }

        if (silent) {
          // Do not disrupt an active UI on a transient background focus check.
          return;
        }

        const message =
          err instanceof AdminApiError && err.isNetworkError
            ? 'Unable to reach the authentication server. Please verify that the backend is running.'
            : 'Authentication service is temporarily unavailable. Please try again.';

        setAdmin(null);
        setServiceError(message);
        setStatus('unavailable');
      }
    },
    []
  );

  // Register global 401 handler so future protected admin API calls invalidate auth state.
  useEffect(() => {
    registerUnauthorizedHandler(invalidateSession);
    return () => {
      registerUnauthorizedHandler(null);
    };
  }, [invalidateSession]);

  // Remove any legacy localStorage auth flag and restore session on mount / refresh.
  useEffect(() => {
    removeLegacyAuthStorage();
    const controller = new AbortController();

    const restoreSession = async () => {
      try {
        const data = await verifyAdminSession(controller.signal);
        setAdmin(data.admin);
        setServiceError(null);
        setStatus('authenticated');
      } catch (err) {
        if (err instanceof DOMException && err.name === 'AbortError') {
          return;
        }

        if (err instanceof AdminApiError && err.status === 401) {
          setAdmin(null);
          setServiceError(null);
          setStatus('unauthenticated');
          return;
        }

        const message =
          err instanceof AdminApiError && err.isNetworkError
            ? 'Unable to reach the authentication server. Please verify that the backend is running.'
            : 'Authentication service is temporarily unavailable. Please try again.';

        setAdmin(null);
        setServiceError(message);
        setStatus('unavailable');
      }
    };

    void restoreSession();
    return () => {
      controller.abort();
    };
  }, []);

  // Silently re-check active sessions when returning to the tab to detect expiry/revocation.
  useEffect(() => {
    if (status !== 'authenticated') {
      return;
    }

    const handleFocus = () => {
      void checkSession({ silent: true });
    };

    window.addEventListener('focus', handleFocus);
    return () => {
      window.removeEventListener('focus', handleFocus);
    };
  }, [status, checkSession]);

  const login = useCallback(
    async (username: string, password: string): Promise<AdminUser> => {
      const data = await loginAdmin(username, password);
      removeLegacyAuthStorage();
      setAdmin(data.admin);
      setServiceError(null);
      setStatus('authenticated');
      return data.admin;
    },
    []
  );

  const logout = useCallback(async (): Promise<void> => {
    // Only clear local auth state after the backend confirms session revocation (HTTP 204).
    await logoutAdmin();
    removeLegacyAuthStorage();
    setAdmin(null);
    setServiceError(null);
    setStatus('unauthenticated');
  }, []);

  const refreshSession = useCallback(async (): Promise<void> => {
    await checkSession({ silent: false });
  }, [checkSession]);

  return (
    <AdminAuthContext.Provider
      value={{
        status,
        admin,
        serviceError,
        login,
        logout,
        refreshSession,
        invalidateSession,
      }}
    >
      {children}
    </AdminAuthContext.Provider>
  );
};

export function useAdminAuth(): AdminAuthContextValue {
  const context = useContext(AdminAuthContext);
  if (!context) {
    throw new Error('useAdminAuth must be used within AdminAuthProvider');
  }
  return context;
}
