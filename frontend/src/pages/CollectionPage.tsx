import { useQuery } from '@tanstack/react-query';
import { Link, useParams } from 'react-router-dom';
import { fetchProducts, type Product } from '../api/catalog';
import { Button, ButtonLink } from '../components/Button';
import { useCart } from '../components/CartContext';
import { ProductCard } from '../components/ProductCard';
import { ErrorBlock, ProductGridSkeleton } from '../components/StateBlocks';
import { getCollectionBySlug, SHELF_COLLECTIONS } from '../config/shelves';
import { getErrorText } from '../utils/errors';
import { formatPrice, formatStock } from '../utils/format';
import { NotFoundPage } from './NotFoundPage';

export function CollectionPage() {
  const { slug } = useParams<{ slug: string }>();
  const config = getCollectionBySlug(slug);
  const { quantities, isBusy, toggleInCart } = useCart();

  const allProductsQuery = useQuery({
    queryKey: ['products', 'shelf-lookup'],
    queryFn: () => fetchProducts({ limit: 100, offset: 0, sort: 'newest' }),
    enabled: Boolean(config),
    staleTime: 30_000,
  });

  if (!config) {
    return <NotFoundPage />;
  }

  const allProducts = allProductsQuery.data?.items ?? [];
  const byTitle = new Map<string, Product>();
  for (const product of allProducts) {
    if (!byTitle.has(product.title)) {
      byTitle.set(product.title, product);
    }
  }

  const matchedSlots = config.slots
    .map((slot) => ({ slot, product: byTitle.get(slot.title) }))
    .filter((entry): entry is { slot: typeof entry.slot; product: Product } =>
      Boolean(entry.product),
    );

  const shelfIds = new Set(matchedSlots.map((entry) => entry.product.id));
  const relatedItems = allProducts
    .filter((item) => !shelfIds.has(item.id))
    .slice(0, 5);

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

        {allProductsQuery.isLoading ? (
          <ProductGridSkeleton count={4} columns={4} />
        ) : allProductsQuery.isError ? (
          <ErrorBlock
            message={getErrorText(allProductsQuery.error)}
            onRetry={() => {
              void allProductsQuery.refetch();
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

      {relatedItems.length > 0 ? (
        <section className="polka-section">
          <div className="polka-section-head">
            <h2 className="polka-h2">{config.relatedHeading}</h2>
            <Link to="/catalog" className="polka-section-link">
              Все товары
            </Link>
          </div>
          <div className="polka-grid-5">
            {relatedItems.map((product) => (
              <ProductCard key={product.id} product={product} />
            ))}
          </div>
        </section>
      ) : null}
    </>
  );
}
