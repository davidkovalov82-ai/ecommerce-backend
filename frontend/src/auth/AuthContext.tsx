import {
  createContext,
  useCallback,
  useContext,
  useEffect,
  useMemo,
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
import {
  fetchMe,
  loginUser,
  logoutAllDevices,
  logoutUser,
  registerUser,
  type UserProfile,
} from '../api/users';

interface AuthContextValue {
  user: UserProfile | null;
  isAuthenticated: boolean;
  isInitializing: boolean;
  login: (email: string, password: string) => Promise<UserProfile>;
  registerAndLogin: (email: string, password: string) => Promise<UserProfile>;
  logout: () => Promise<void>;
  logoutAll: () => Promise<void>;
  refreshUser: () => Promise<void>;
  clearSession: () => void;
}

const AuthContext = createContext<AuthContextValue | null>(null);

export function AuthProvider({ children }: { children: ReactNode }) {
  const queryClient = useQueryClient();
  const [user, setUser] = useState<UserProfile | null>(null);
  const [isInitializing, setIsInitializing] = useState(true);

  const clearSession = useCallback(() => {
    setAccessToken(null, true);
    setUser(null);
    queryClient.removeQueries({ queryKey: ['cart'] });
  }, [queryClient]);

  useEffect(() => {
    let active = true;
    const unsubscribe = subscribeAccessToken((token) => {
      if (!active) return;
      if (!token) {
        setUser(null);
        queryClient.removeQueries({ queryKey: ['cart'] });
      }
    });

    const bootstrap = async () => {
      const token = getAccessToken() ?? (await refreshAccessToken());
      if (!active) return;
      if (token) {
        try {
          const me = await fetchMe();
          if (active) setUser(me);
        } catch {
          if (active) {
            setAccessToken(null, false);
            setUser(null);
          }
        }
      }
      if (active) setIsInitializing(false);
    };
    void bootstrap();

    return () => {
      active = false;
      unsubscribe();
    };
  }, [queryClient]);

  const login = useCallback(
    async (email: string, password: string): Promise<UserProfile> => {
      const res = await loginUser(email, password);
      setAccessToken(res.access_token, true);
      const me = await fetchMe();
      setUser(me);
      await queryClient.invalidateQueries({ queryKey: ['cart'] });
      return me;
    },
    [queryClient],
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
    } finally {
      clearSession();
    }
  }, [clearSession]);

  const logoutAll = useCallback(async () => {
    try {
      await logoutAllDevices();
    } finally {
      clearSession();
    }
  }, [clearSession]);

  const refreshUser = useCallback(async () => {
    const me = await fetchMe();
    setUser(me);
  }, []);

  const value = useMemo<AuthContextValue>(
    () => ({
      user,
      isAuthenticated: Boolean(user),
      isInitializing,
      login,
      registerAndLogin,
      logout,
      logoutAll,
      refreshUser,
      clearSession,
    }),
    [user, isInitializing, login, registerAndLogin, logout, logoutAll, refreshUser, clearSession],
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
