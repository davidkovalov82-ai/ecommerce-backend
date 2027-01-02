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
import { useQuery, useQueryClient } from '@tanstack/react-query';
import { useLocation, useNavigate } from 'react-router-dom';
import {
  addFavorite,
  fetchFavoriteIds,
  removeFavorite,
} from '../api/catalog';
import { useAuth } from '../auth/AuthContext';
import { getErrorText } from '../utils/errors';
import { useToast } from './Toast';

interface FavoritesContextValue {
  favoriteIds: Set<number>;
  totalFavorites: number;
  isFavorite: (productId: number) => boolean;
  getFavoritesCount: (productId: number, serverCount: number) => number;
  toggleFavorite: (
    productId: number,
    productTitle: string,
    serverCount: number,
    options?: {
      onRemoved?: () => void;
      onRestored?: () => void;
    },
  ) => Promise<void>;
}

const FavoritesContext = createContext<FavoritesContextValue | null>(null);

export function FavoritesProvider({ children }: { children: ReactNode }) {
  const { user, isAuthenticated } = useAuth();
  const { showToast } = useToast();
  const queryClient = useQueryClient();
  const navigate = useNavigate();
  const location = useLocation();

  const [favoriteIds, setFavoriteIds] = useState<Set<number>>(() => new Set());
  const [countOverrides, setCountOverrides] = useState<Map<number, number>>(
    () => new Map(),
  );
  const queuesRef = useRef<Map<number, Promise<void>>>(new Map());
  const favoriteIdsRef = useRef<Set<number>>(favoriteIds);
  const countOverridesRef = useRef<Map<number, number>>(countOverrides);
  const activeUserIdRef = useRef<number | null>(null);

  favoriteIdsRef.current = favoriteIds;
  countOverridesRef.current = countOverrides;
  activeUserIdRef.current = isAuthenticated ? (user?.id ?? null) : null;

  const idsQuery = useQuery({
    queryKey: ['favorites-ids', user?.id ?? null],
    queryFn: fetchFavoriteIds,
    enabled: isAuthenticated && Boolean(user?.id),
    staleTime: 30_000,
  });

  useEffect(() => {
    if (!isAuthenticated || !user?.id) {
      setFavoriteIds(new Set());
      setCountOverrides(new Map());
      queuesRef.current.clear();
      return;
    }
    if (idsQuery.data) {
      setFavoriteIds(new Set(idsQuery.data.product_ids));
      setCountOverrides(new Map());
    }
  }, [isAuthenticated, user?.id, idsQuery.data]);

  const isFavorite = useCallback(
    (productId: number) => favoriteIds.has(productId),
    [favoriteIds],
  );

  const getFavoritesCount = useCallback(
    (productId: number, serverCount: number) => {
      const override = countOverrides.get(productId);
      return override !== undefined ? override : serverCount;
    },
    [countOverrides],
  );

  const enqueue = useCallback((productId: number, job: () => Promise<void>) => {
    const prev = queuesRef.current.get(productId) ?? Promise.resolve();
    const next = prev.catch(() => undefined).then(job);
    queuesRef.current.set(productId, next);
    void next.finally(() => {
      if (queuesRef.current.get(productId) === next) {
        queuesRef.current.delete(productId);
      }
    });
    return next;
  }, []);

  const applyServerCount = useCallback((productId: number, count: number) => {
    setCountOverrides((prev) => {
      const next = new Map(prev);
      next.set(productId, Math.max(0, count));
      return next;
    });
  }, []);

  const performSetFavorite = useCallback(
    (
      productId: number,
      targetFav: boolean,
      baseCount: number,
      options?: {
        showUndoToast?: boolean;
        onRemoved?: () => void;
        onRestored?: () => void;
      },
    ) => {
      const prevUserId = activeUserIdRef.current;
      if (!prevUserId) return Promise.resolve();

      return enqueue(productId, async () => {
        if (activeUserIdRef.current !== prevUserId) return;

        const wasFav = favoriteIdsRef.current.has(productId);
        const currentCount = countOverridesRef.current.get(productId) ?? baseCount;
        const delta = targetFav === wasFav ? 0 : targetFav ? 1 : -1;
        const optimisticCount = Math.max(0, currentCount + delta);

        // Оптимистичное обновление состояния и счётчика
        setFavoriteIds((prev) => {
          const next = new Set(prev);
          if (targetFav) next.add(productId);
          else next.delete(productId);
          return next;
        });
        applyServerCount(productId, optimisticCount);

        try {
          const res = targetFav
            ? await addFavorite(productId)
            : await removeFavorite(productId);

          if (activeUserIdRef.current !== prevUserId) return;

          setFavoriteIds((prev) => {
            const next = new Set(prev);
            if (res.is_favorite) next.add(productId);
            else next.delete(productId);
            return next;
          });
          applyServerCount(productId, res.favorites_count);

          void queryClient.invalidateQueries({ queryKey: ['favorites-ids'] });
          void queryClient.invalidateQueries({ queryKey: ['favorites'] });
          void queryClient.invalidateQueries({ queryKey: ['product', productId] });

          if (!targetFav) {
            options?.onRemoved?.();
            if (options?.showUndoToast) {
              showToast(
                'Убрано из избранного',
                {
                  label: 'Вернуть',
                  onClick: () => {
                    void performSetFavorite(productId, true, res.favorites_count, {
                      onRestored: options?.onRestored,
                    });
                  },
                },
                { durationMs: 5000 },
              );
            }
          } else {
            options?.onRestored?.();
          }
        } catch (err) {
          if (activeUserIdRef.current !== prevUserId) return;
          // Откат к предыдущему состоянию при ошибке API
          setFavoriteIds((prev) => {
            const next = new Set(prev);
            if (wasFav) next.add(productId);
            else next.delete(productId);
            return next;
          });
          applyServerCount(productId, currentCount);
          showToast(getErrorText(err), undefined, { durationMs: 3600 });
        }
      });
    },
    [applyServerCount, enqueue, queryClient, showToast],
  );

  const toggleFavorite = useCallback(
    async (
      productId: number,
      _productTitle: string,
      serverCount: number,
      options?: {
        onRemoved?: () => void;
        onRestored?: () => void;
      },
    ) => {
      if (!isAuthenticated) {
        const returnTo = `${location.pathname}${location.search}`;
        navigate(`/login?returnTo=${encodeURIComponent(returnTo)}`);
        return;
      }
      const nextFav = !favoriteIdsRef.current.has(productId);
      await performSetFavorite(productId, nextFav, serverCount, {
        showUndoToast: !nextFav,
        onRemoved: options?.onRemoved,
        onRestored: options?.onRestored,
      });
    },
    [isAuthenticated, location.pathname, location.search, navigate, performSetFavorite],
  );

  const value = useMemo<FavoritesContextValue>(
    () => ({
      favoriteIds,
      totalFavorites: favoriteIds.size,
      isFavorite,
      getFavoritesCount,
      toggleFavorite,
    }),
    [favoriteIds, isFavorite, getFavoritesCount, toggleFavorite],
  );

  return (
    <FavoritesContext.Provider value={value}>
      {children}
    </FavoritesContext.Provider>
  );
}

// eslint-disable-next-line react-refresh/only-export-components
export function useFavorites(): FavoritesContextValue {
  const ctx = useContext(FavoritesContext);
  if (!ctx) {
    throw new Error('useFavorites must be used inside FavoritesProvider');
  }
  return ctx;
}
