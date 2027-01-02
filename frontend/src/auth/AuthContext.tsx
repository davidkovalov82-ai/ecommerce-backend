import {
  createContext,
  useCallback,
  useContext,
  useEffect,
  useMemo,
  useRef,
  useState,
  type ReactNode,
} from 'react';
import { useQueryClient } from '@tanstack/react-query';
import {
  getAccessToken,
  refreshAccessToken,
  setAccessToken,
  subscribeAccessToken,
} from '../api/client';
import type { AvatarPreset } from '../config/avatars';
import {
  fetchMe,
  loginUser,
  logoutAllDevices,
  logoutUser,
  registerUser,
  type UserProfile,
} from '../api/users';
import { ApiError } from '../utils/errors';

interface AuthContextValue {
  user: UserProfile | null;
  isAuthenticated: boolean;
  isInitializing: boolean;
  authCheckError: string | null;
  retryAuthCheck: () => Promise<void>;
  login: (email: string, password: string) => Promise<UserProfile>;
  registerAndLogin: (email: string, password: string) => Promise<UserProfile>;
  logout: () => Promise<void>;
  logoutAll: () => Promise<void>;
  refreshUser: () => Promise<void>;
  applyUserUpdate: (next: UserProfile) => void;
  previewAvatar: AvatarPreset | null;
  setPreviewAvatar: (avatar: AvatarPreset | null) => void;
  previewAvatarUrl: string | null | undefined;
  setPreviewAvatarUrl: (url: string | null | undefined) => void;
  clearSession: () => void;
}

const AuthContext = createContext<AuthContextValue | null>(null);

const AUTH_CHECK_FAILED_MESSAGE = 'Не удалось проверить вход';

export function AuthProvider({ children }: { children: ReactNode }) {
  const queryClient = useQueryClient();
  const [user, setUser] = useState<UserProfile | null>(null);
  const [previewAvatar, setPreviewAvatar] = useState<AvatarPreset | null>(null);
  const [previewAvatarUrl, setPreviewAvatarUrl] = useState<string | null | undefined>(
    undefined,
  );
  const [isInitializing, setIsInitializing] = useState(true);
  const [authCheckError, setAuthCheckError] = useState<string | null>(null);
  const userIdRef = useRef<number | null>(null);

  useEffect(() => {
    userIdRef.current = user?.id ?? null;
  }, [user?.id]);

  const clearUserScopedCache = useCallback(() => {
    queryClient.removeQueries({ queryKey: ['cart'] });
    queryClient.removeQueries({ queryKey: ['orders'] });
    queryClient.removeQueries({ queryKey: ['order'] });
    queryClient.removeQueries({ queryKey: ['seller-shipments'] });
    queryClient.removeQueries({ queryKey: ['seller-shipment'] });
    queryClient.removeQueries({ queryKey: ['admin-users'] });
    queryClient.removeQueries({ queryKey: ['admin-refunds'] });
    queryClient.removeQueries({ queryKey: ['admin-active-admins'] });
  }, [queryClient]);

  const clearSession = useCallback(() => {
    setAccessToken(null, true);
    userIdRef.current = null;
    setUser(null);
    setPreviewAvatar(null);
    setPreviewAvatarUrl(undefined);
    setAuthCheckError(null);
    clearUserScopedCache();
  }, [clearUserScopedCache]);

  const runBootstrapCheck = useCallback(async () => {
    setIsInitializing(true);
    setAuthCheckError(null);

    let token = getAccessToken();
    if (!token) {
      const refreshed = await refreshAccessToken();
      if (refreshed.status === 'transient_error') {
        setAuthCheckError(AUTH_CHECK_FAILED_MESSAGE);
        setIsInitializing(false);
        return;
      }
      if (refreshed.status === 'unauthorized') {
        userIdRef.current = null;
        setUser(null);
        clearUserScopedCache();
        setIsInitializing(false);
        return;
      }
      token = refreshed.token;
    }

    try {
      const me = await fetchMe();
      const prevId = userIdRef.current;
      if (prevId !== null && prevId !== me.id) {
        clearUserScopedCache();
      }
      userIdRef.current = me.id;
      setUser(me);
      setAuthCheckError(null);
    } catch (err) {
      if (err instanceof ApiError && (err.status === 401 || err.status === 403)) {
        setAccessToken(null, false);
        userIdRef.current = null;
        setUser(null);
        clearUserScopedCache();
      } else {
        setAuthCheckError(AUTH_CHECK_FAILED_MESSAGE);
      }
    } finally {
      setIsInitializing(false);
    }
  }, [clearUserScopedCache]);

  const syncRemoteLogin = useCallback(async () => {
    try {
      const me = await fetchMe();
      const prevId = userIdRef.current;
      if (prevId !== me.id) {
        clearUserScopedCache();
      }
      userIdRef.current = me.id;
      setUser(me);
      setPreviewAvatar(null);
      setPreviewAvatarUrl(undefined);
      setAuthCheckError(null);
      setIsInitializing(false);
      await queryClient.invalidateQueries({ queryKey: ['cart'] });
      await queryClient.invalidateQueries({ queryKey: ['orders'] });
      await queryClient.invalidateQueries({ queryKey: ['order'] });
    } catch (err) {
      if (err instanceof ApiError && (err.status === 401 || err.status === 403)) {
        userIdRef.current = null;
        setUser(null);
        clearUserScopedCache();
      } else {
        setAuthCheckError(AUTH_CHECK_FAILED_MESSAGE);
      }
    }
  }, [clearUserScopedCache, queryClient]);

  useEffect(() => {
    let active = true;
    const unsubscribe = subscribeAccessToken((token, meta) => {
      if (!active) return;
      if (!token) {
        userIdRef.current = null;
        setUser(null);
        setPreviewAvatar(null);
        setPreviewAvatarUrl(undefined);
        setAuthCheckError(null);
        clearUserScopedCache();
        return;
      }
      if (meta.source === 'remote') {
        void syncRemoteLogin();
      }
    });

    void runBootstrapCheck();

    return () => {
      active = false;
      unsubscribe();
    };
  }, [clearUserScopedCache, runBootstrapCheck, syncRemoteLogin]);

  const login = useCallback(
    async (email: string, password: string): Promise<UserProfile> => {
      const res = await loginUser(email, password);
      const prevId = userIdRef.current;
      setAccessToken(res.access_token, true);
      const me = await fetchMe();
      if (prevId !== null && prevId !== me.id) {
        clearUserScopedCache();
      } else if (prevId === null) {
        clearUserScopedCache();
      }
      userIdRef.current = me.id;
      setUser(me);
      setPreviewAvatar(null);
      setPreviewAvatarUrl(undefined);
      setAuthCheckError(null);
      await queryClient.invalidateQueries({ queryKey: ['cart'] });
      await queryClient.invalidateQueries({ queryKey: ['orders'] });
      return me;
    },
    [clearUserScopedCache, queryClient],
  );

  const registerAndLogin = useCallback(
    async (email: string, password: string): Promise<UserProfile> => {
      await registerUser(email, password);
      return login(email, password);
    },
    [login],
  );

  const logout = useCallback(async () => {
    try {
      await logoutUser();
    } catch (err) {
      if (err instanceof ApiError && (err.status === 401 || err.status === 403)) {
        clearSession();
        return;
      }
      throw err;
    }
    clearSession();
  }, [clearSession]);

  const logoutAll = useCallback(async () => {
    try {
      await logoutAllDevices();
    } catch (err) {
      if (err instanceof ApiError && (err.status === 401 || err.status === 403)) {
        clearSession();
        return;
      }
      throw err;
    }
    clearSession();
  }, [clearSession]);

  const refreshUser = useCallback(async () => {
    const me = await fetchMe();
    userIdRef.current = me.id;
    setUser(me);
    setPreviewAvatar(null);
    setPreviewAvatarUrl(undefined);
  }, []);

  const applyUserUpdate = useCallback((next: UserProfile) => {
    userIdRef.current = next.id;
    setUser(next);
    setPreviewAvatar(null);
    setPreviewAvatarUrl(undefined);
  }, []);

  const value = useMemo<AuthContextValue>(
    () => ({
      user,
      isAuthenticated: Boolean(user),
      isInitializing,
      authCheckError,
      retryAuthCheck: runBootstrapCheck,
      login,
      registerAndLogin,
      logout,
      logoutAll,
      refreshUser,
      applyUserUpdate,
      previewAvatar,
      setPreviewAvatar,
      previewAvatarUrl,
      setPreviewAvatarUrl,
      clearSession,
    }),
    [
      user,
      isInitializing,
      authCheckError,
      runBootstrapCheck,
      login,
      registerAndLogin,
      logout,
      logoutAll,
      refreshUser,
      applyUserUpdate,
      previewAvatar,
      previewAvatarUrl,
      clearSession,
    ],
  );

  return <AuthContext.Provider value={value}>{children}</AuthContext.Provider>;
}

// eslint-disable-next-line react-refresh/only-export-components
export function useAuth(): AuthContextValue {
  const ctx = useContext(AuthContext);
  if (!ctx) {
    throw new Error('useAuth must be used inside AuthProvider');
  }
  return ctx;
}
