import { useQueries, useQuery } from '@tanstack/react-query';
import { Link, useParams } from 'react-router-dom';
import { fetchCategories, fetchProducts, type Product } from '../api/catalog';
import { Button, ButtonLink } from '../components/Button';
import { useCart } from '../components/CartContext';
import { ProductCard } from '../components/ProductCard';
import { ErrorBlock, ProductGridSkeleton } from '../components/StateBlocks';
import { getCollectionBySlug, SHELF_COLLECTIONS } from '../config/shelves';
import { getCardRevealClass, useCardReveal } from '../hooks/useCardReveal';
import { usePageTitle } from '../hooks/usePageTitle';
import { getErrorText } from '../utils/errors';
import { formatPrice, formatStock } from '../utils/format';
import { NotFoundPage } from './NotFoundPage';

export function CollectionPage() {
  const { slug } = useParams<{ slug: string }>();
  const config = getCollectionBySlug(slug);
  usePageTitle(config?.title ?? 'Подборка');
  const { quantities, isBusy, toggleInCart } = useCart();

  // Ищем товары полок по названию через q, а не в первых 100 товарах.
  const slotQueries = useQueries({
    queries: (config?.slots ?? []).map((slot) => ({
      queryKey: ['products', 'shelf-item', slot.title],
      queryFn: () => fetchProducts({ q: slot.title, limit: 10, offset: 0 }),
      enabled: Boolean(config),
      staleTime: 30_000,
    })),
  });

  const categoriesQuery = useQuery({
    queryKey: ['categories'],
    queryFn: fetchCategories,
    enabled: Boolean(config),
    staleTime: 60_000,
  });

  const relatedCategory = config
    ? (categoriesQuery.data ?? []).find(
        (cat) => cat.name.trim().toLowerCase() === config.relatedCategoryName.trim().toLowerCase(),
      )
    : undefined;

  const relatedQuery = useQuery({
    queryKey: ['products', 'shelf-related', relatedCategory?.id],
    queryFn: () =>
      fetchProducts({
        category_id: relatedCategory!.id,
        limit: 12,
        offset: 0,
        sort: 'newest',
      }),
    enabled: Boolean(config && relatedCategory),
    staleTime: 30_000,
  });

  const isLoadingSlots = slotQueries.some((q) => q.isLoading);
  const firstSlotError = slotQueries.find((q) => q.isError)?.error;

  const matchedSlots = (config?.slots ?? [])
    .map((slot, idx) => {
      const items = slotQueries[idx]?.data?.items ?? [];
      const exact = items.find(
        (item) => item.title.trim().toLowerCase() === slot.title.trim().toLowerCase(),
      );
      return { slot, product: exact };
    })
    .filter((entry): entry is { slot: typeof entry.slot; product: Product } =>
      Boolean(entry.product),
    );

  const shelfIds = new Set(matchedSlots.map((entry) => entry.product.id));
  const relatedItems = config
    ? (relatedQuery.data?.items ?? [])
        .filter((item) => !shelfIds.has(item.id))
        .slice(0, 5)
    : [];
  const relatedRevealMap = useCardReveal(
    `collection-related:${config?.slug ?? ''}:${relatedCategory?.id ?? ''}`,
    relatedItems.map((p) => p.id),
  );

  if (!config) {
    return <NotFoundPage />;
  }

  return (
    <>
      <section className={`polka-shelf-banner ${config.bannerClass}`}>
        <div className="polka-shelf-head">
          <h1 className="polka-shelf-title">{config.title}</h1>
          <nav aria-label="Подборки" className="polka-shelf-tabs">
            {SHELF_COLLECTIONS.map((col) => {
              const active = col.slug === config.slug;
              return (
                <ButtonLink
                  key={col.slug}
                  to={`/collections/${col.slug}`}
                  variant={active ? 'dark' : 'white'}
                  size="md"
                  aria-current={active ? 'page' : undefined}
                >
                  {col.title}
                </ButtonLink>
              );
            })}
          </nav>
        </div>

        {isLoadingSlots ? (
          <ProductGridSkeleton count={4} columns={4} />
        ) : firstSlotError ? (
          <ErrorBlock
            message={getErrorText(firstSlotError)}
            onRetry={() => {
              for (const q of slotQueries) {
                if (q.isError) void q.refetch();
              }
            }}
          />
        ) : matchedSlots.length === 0 ? (
          <p className="polka-auth-muted">
            Товары этой подборки сейчас недоступны. Загляните в общий каталог.
          </p>
        ) : (
          <div className="polka-shelf-grid">
            {matchedSlots.map(({ slot, product }) => {
              const stock = formatStock(product.stock);
              const inCart = quantities.has(product.id);
              const busy = isBusy(product.id);
              return (
                <article key={product.id} className="polka-stand">
                  <Link
                    to={`/products/${product.id}`}
                    className="polka-stand-art-link"
                  >
                    <span
                      className={[
                        'polka-stand-art-wrap polka-drop',
                        slot.widthClass,
                        slot.delayClass,
                      ]
                        .filter(Boolean)
                        .join(' ')}
                    >
                      {slot.glow ? (
                        <svg
                          className="polka-glow"
                          viewBox="0 0 240 240"
                          aria-hidden="true"
                        >
                          <path d="M70 122h100l46 100H24z" fill="#FFF9DC" />
                        </svg>
                      ) : null}
                      <img
                        src={slot.svgPath}
                        alt={product.title}
                        className="polka-stand-img"
                      />
                    </span>
                  </Link>
                  <div className="polka-shelf-ledge" />
                  <div className={`polka-shelf-edge ${config.edgeClass}`} />
                  <div className="polka-stand-card">
                    <span className="polka-stand-price">
                      {formatPrice(product.price_minor, product.currency)}
                    </span>
                    <Link
                      to={`/products/${product.id}`}
                      className="polka-stand-title"
                    >
                      {product.title}
                    </Link>
                    <Button
                      className="polka-stand-btn"
                      size="sm"
                      variant={
                        stock.disabled ? 'muted' : inCart ? 'in-cart' : 'primary'
                      }
                      disabled={stock.disabled || busy}
                      onClick={() => {
                        void toggleInCart(product.id, product.title);
                      }}
                    >
                      {stock.disabled
                        ? 'Закончился'
                        : inCart
                          ? 'В корзине'
                          : 'В корзину'}
                    </Button>
                  </div>
                </article>
              );
            })}
          </div>
        )}
      </section>

      {relatedQuery.isError ? (
        <section className="polka-section">
          <div className="polka-section-head">
            <h2 className="polka-h2">{config.relatedHeading}</h2>
          </div>
          <ErrorBlock
            message={getErrorText(relatedQuery.error)}
            onRetry={() => {
              void relatedQuery.refetch();
            }}
          />
        </section>
      ) : (categoriesQuery.isLoading || relatedQuery.isLoading) && !relatedQuery.data ? (
        <section className="polka-section">
          <div className="polka-section-head">
            <h2 className="polka-h2">{config.relatedHeading}</h2>
          </div>
          <ProductGridSkeleton count={5} columns={5} />
        </section>
      ) : relatedItems.length > 0 ? (
        <section className="polka-section">
          <div className="polka-section-head">
            <h2 className="polka-h2">{config.relatedHeading}</h2>
            <Link
              to={relatedCategory ? `/category/${relatedCategory.id}` : '/catalog'}
              className="polka-section-link"
            >
              Все товары
            </Link>
          </div>
          <div className="polka-grid-5">
            {relatedItems.map((product) => (
              <ProductCard
                key={product.id}
                product={product}
                revealClass={getCardRevealClass(relatedRevealMap.get(product.id))}
              />
            ))}
          </div>
        </section>
      ) : null}
    </>
  );
}
