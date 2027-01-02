import { useEffect, useRef, useState } from 'react';
import { useInfiniteQuery } from '@tanstack/react-query';
import { Navigate } from 'react-router-dom';
import { fetchFavorites } from '../api/catalog';
import { useAuth } from '../auth/AuthContext';
import { Button, ButtonLink } from '../components/Button';
import { ProductCard } from '../components/ProductCard';
import { ErrorBlock, ProductGridSkeleton } from '../components/StateBlocks';
import { getCardRevealClass, useCardReveal } from '../hooks/useCardReveal';
import { usePageTitle } from '../hooks/usePageTitle';
import { getErrorText } from '../utils/errors';

const PAGE_SIZE = 12;

export function FavoritesPage() {
  usePageTitle('Избранное');
  const { isAuthenticated, isInitializing } = useAuth();
  const [removingIds, setRemovingIds] = useState<Set<number>>(() => new Set());
  const timersRef = useRef<Map<number, number>>(new Map());

  useEffect(() => {
    const timers = timersRef.current;
    return () => {
      for (const id of timers.values()) {
        window.clearTimeout(id);
      }
      timers.clear();
    };
  }, []);

  const favoritesQuery = useInfiniteQuery({
    queryKey: ['favorites'],
    initialPageParam: 0,
    enabled: isAuthenticated,
    queryFn: ({ pageParam }) =>
      fetchFavorites({
        limit: PAGE_SIZE,
        offset: pageParam,
      }),
    getNextPageParam: (lastPage, allPages) => {
      const loaded = allPages.reduce((sum, p) => sum + p.items.length, 0);
      if (lastPage.items.length < PAGE_SIZE || loaded >= lastPage.total) {
        return undefined;
      }
      return loaded;
    },
  });

  const items = favoritesQuery.data?.pages.flatMap((p) => p.items) ?? [];
  const revealMap = useCardReveal(
    'favorites',
    items.map((p) => p.id),
  );

  if (isInitializing) {
    return (
      <div className="polka-state-box" aria-busy="true">
        <p className="polka-auth-muted">Загружаем избранное…</p>
      </div>
    );
  }

  if (!isAuthenticated) {
    return <Navigate to="/login?returnTo=%2Ffavorites" replace />;
  }

  const handleCardRemoved = (productId: number) => {
    setRemovingIds((prev) => {
      const next = new Set(prev);
      next.add(productId);
      return next;
    });
    const existing = timersRef.current.get(productId);
    if (existing !== undefined) window.clearTimeout(existing);
    const timer = window.setTimeout(() => {
      timersRef.current.delete(productId);
      setRemovingIds((prev) => {
        const next = new Set(prev);
        next.delete(productId);
        return next;
      });
    }, 220);
    timersRef.current.set(productId, timer);
  };

  return (
    <section>
      <h1 className="polka-h1 polka-page-title">Избранное</h1>

      {favoritesQuery.isLoading ? (
        <ProductGridSkeleton count={8} columns={4} />
      ) : favoritesQuery.isError ? (
        <ErrorBlock
          message={getErrorText(favoritesQuery.error)}
          onRetry={() => {
            void favoritesQuery.refetch();
          }}
        />
      ) : items.length === 0 ? (
        <div className="polka-favorites-empty">
          <img
            src="/images/shelf/plant.svg"
            alt=""
            className="polka-favorites-empty-img"
            aria-hidden="true"
          />
          <p className="polka-favorites-empty-text">
            Здесь будет то, что вы сохранили. Нажмите на сердечко у товара.
          </p>
          <ButtonLink to="/catalog" variant="primary" size="lg">
            Посмотреть товары
          </ButtonLink>
        </div>
      ) : (
        <>
          <div className="polka-grid-4">
            {items.map((product) => (
              <ProductCard
                key={product.id}
                product={product}
                removing={removingIds.has(product.id)}
                revealClass={getCardRevealClass(revealMap.get(product.id))}
                onRemoved={() => handleCardRemoved(product.id)}
              />
            ))}
          </div>
          {favoritesQuery.hasNextPage ? (
            <div className="polka-load-more">
              <Button
                type="button"
                variant="soft"
                size="lg"
                disabled={favoritesQuery.isFetchingNextPage}
                onClick={() => {
                  void favoritesQuery.fetchNextPage();
                }}
              >
                {favoritesQuery.isFetchingNextPage ? 'Загрузка…' : 'Показать ещё'}
              </Button>
            </div>
          ) : null}
        </>
      )}
    </section>
  );
}
