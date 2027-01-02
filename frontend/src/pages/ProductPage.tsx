import { useState } from 'react';
import { useQuery } from '@tanstack/react-query';
import { Link, useParams } from 'react-router-dom';
import { fetchCategories, fetchProduct, fetchProducts } from '../api/catalog';
import { fetchPublicProfile } from '../api/users';
import { AvatarCircle } from '../components/AvatarCircle';
import { Button } from '../components/Button';
import { useCart } from '../components/CartContext';
import { HeartButton } from '../components/HeartButton';
import { ProductCard } from '../components/ProductCard';
import { ProductImage } from '../components/ProductImage';
import { ProductReviews } from '../components/ProductReviews';
import { StarIcon } from '../components/StarIcon';
import { ErrorBlock, ProductGridSkeleton } from '../components/StateBlocks';
import { getCardRevealClass, useCardReveal } from '../hooks/useCardReveal';
import { usePageTitle } from '../hooks/usePageTitle';
import { ApiError, getErrorText } from '../utils/errors';
import {
  formatMemberSince,
  formatPrice,
  formatProductDetailStock,
  formatRating,
  formatReviewsCount,
} from '../utils/format';
import { NotFoundPage } from './NotFoundPage';

export function ProductPage() {
  const { id } = useParams<{ id: string }>();
  const productId = Number(id);
  const validId = Number.isInteger(productId) && productId > 0;
  const { addToCart, quantities, isBusy } = useCart();
  const [qty, setQty] = useState(1);

  const productQuery = useQuery({
    queryKey: ['product', productId],
    queryFn: () => fetchProduct(productId),
    enabled: validId,
    retry: (failureCount, err) => {
      if (err instanceof ApiError && err.status === 404) return false;
      return failureCount < 1;
    },
  });

  const categoriesQuery = useQuery({
    queryKey: ['categories'],
    queryFn: fetchCategories,
    staleTime: 60_000,
  });

  const sellerId = productQuery.data?.seller_id;
  const sellerQuery = useQuery({
    queryKey: ['user-profile', sellerId],
    queryFn: () => fetchPublicProfile(sellerId!),
    enabled: Boolean(sellerId),
    staleTime: 60_000,
    retry: false,
  });

  const relatedQuery = useQuery({
    queryKey: ['products', 'related', productQuery.data?.category_id],
    queryFn: () =>
      fetchProducts({
        limit: 6,
        offset: 0,
        category_id: productQuery.data?.category_id ?? undefined,
        sort: 'newest',
      }),
    enabled: Boolean(productQuery.data),
  });

  const product = productQuery.data;
  usePageTitle(product?.title ?? 'Товар');
  const relatedItems = product
    ? (relatedQuery.data?.items ?? [])
        .filter((item) => item.id !== product.id)
        .slice(0, 5)
    : [];
  const relatedRevealMap = useCardReveal(
    `product-related:${validId ? productId : 'invalid'}`,
    relatedItems.map((item) => item.id),
  );

  if (!validId) {
    return <NotFoundPage />;
  }

  if (productQuery.isLoading) {
    return <ProductGridSkeleton count={5} columns={5} />;
  }

  if (productQuery.isError) {
    if (productQuery.error instanceof ApiError && productQuery.error.status === 404) {
      return <NotFoundPage />;
    }
    return (
      <ErrorBlock
        message={getErrorText(productQuery.error)}
        onRetry={() => {
          void productQuery.refetch();
        }}
      />
    );
  }

  if (!product) {
    return <NotFoundPage />;
  }

  const category = categoriesQuery.data?.find((c) => c.id === product.category_id);
  const stockInfo = formatProductDetailStock(product.stock);
  const maxQty = Math.min(99, Math.max(1, product.stock));
  const clampedQty = Math.min(qty, maxQty);
  const inCart = quantities.has(product.id);
  const busy = isBusy(product.id);
  const seller = sellerQuery.isSuccess ? sellerQuery.data : null;
  const sellerSince = seller
    ? formatMemberSince(seller.registered_year, seller.registered_month)
    : null;

  const reviewsCount = product.reviews_count ?? 0;
  const ratingAverage = product.rating_average ?? null;
  const scrollToReviews = () => {
    const target = document.getElementById('reviews');
    if (!target) return;
    const reduced = window.matchMedia('(prefers-reduced-motion: reduce)').matches;
    target.scrollIntoView({ behavior: reduced ? 'auto' : 'smooth' });
  };

  return (
    <>
      <Link
        to={category ? `/category/${category.id}` : '/catalog'}
        className="polka-back-link"
      >
        {category ? `Назад в «${category.name}»` : 'Назад в каталог'}
      </Link>
      <section className="polka-product-detail">
        <div className="polka-product-gallery">
          <ProductImage
            src={product.image_url}
            alt={product.title}
            className="polka-product-gallery-img"
          />
        </div>
        <div className="polka-product-info">
          <div className="polka-product-rating-row">
            {reviewsCount > 0 && ratingAverage !== null ? (
              <>
                <span className="polka-product-stars" aria-hidden="true">
                  {[1, 2, 3, 4, 5].map((k) => (
                    <StarIcon key={k} filled={k <= Math.round(ratingAverage)} />
                  ))}
                </span>
                <b className="polka-card-rating-val">{formatRating(ratingAverage)}</b>
              </>
            ) : null}
            <button
              type="button"
              className="polka-reviews-jump-link"
              onClick={scrollToReviews}
            >
              {reviewsCount > 0
                ? formatReviewsCount(reviewsCount)
                : 'Оставить первый отзыв'}
            </button>
          </div>
          <h1 className="polka-h1">{product.title}</h1>
          <div className="polka-product-price">
            {formatPrice(product.price_minor, product.currency)}
          </div>
          <div
            className={[
              'polka-product-stock',
              stockInfo.tone === 'low'
                ? 'polka-product-stock-low'
                : stockInfo.tone === 'out'
                  ? 'polka-product-stock-out'
                  : '',
            ]
              .filter(Boolean)
              .join(' ')}
          >
            {stockInfo.label}
          </div>
          <div className="polka-product-buy-row">
            {!stockInfo.disabled ? (
              <div role="group" aria-label="Количество" className="polka-stepper">
                <button
                  type="button"
                  className="polka-step-btn"
                  aria-label="Меньше"
                  disabled={clampedQty <= 1}
                  onClick={() => setQty((prev) => Math.max(1, prev - 1))}
                >
                  −
                </button>
                <span aria-live="polite" className="polka-stepper-val">
                  {clampedQty}
                </span>
                <button
                  type="button"
                  className="polka-step-btn"
                  aria-label="Больше"
                  disabled={clampedQty >= maxQty}
                  onClick={() => setQty((prev) => Math.min(maxQty, prev + 1))}
                >
                  +
                </button>
              </div>
            ) : null}
            <Button
              size="xl"
              variant={stockInfo.disabled ? 'muted' : inCart ? 'in-cart' : 'primary'}
              disabled={stockInfo.disabled || busy}
              className="polka-product-buy-btn"
              onClick={() => {
                void addToCart(product.id, product.title, clampedQty);
              }}
            >
              {stockInfo.disabled ? 'Закончился' : inCart ? 'Обновить в корзине' : 'В корзину'}
            </Button>
            <HeartButton
              productId={product.id}
              productTitle={product.title}
              serverCount={product.favorites_count ?? 0}
              variant="detail"
            />
          </div>
          {inCart ? (
            <Link to="/cart" className="polka-back-link">
              Перейти в корзину
            </Link>
          ) : null}
          {product.description ? (
            <>
              <h2 className="polka-product-desc-heading">Описание</h2>
              <p className="polka-product-desc">{product.description}</p>
            </>
          ) : null}
          {seller ? (
            <section className="polka-product-seller" aria-label="Продавец">
              <h2 className="polka-product-desc-heading">Продавец</h2>
              <div className="polka-seller-box">
                <AvatarCircle
                  avatar={seller.avatar}
                  avatarUrl={seller.avatar_url}
                  size="seller"
                />
                <div className="polka-seller-copy">
                  <b className="polka-seller-name">
                    {seller.display_name?.trim() || 'Продавец'}
                  </b>
                  {sellerSince ? (
                    <span className="polka-seller-since">{sellerSince}</span>
                  ) : null}
                  {seller.about ? (
                    <p className="polka-seller-about">{seller.about}</p>
                  ) : null}
                </div>
              </div>
            </section>
          ) : null}
          <div className="polka-product-note">
            До отправки заказ можно отменить, и деньги вернутся на карту.
          </div>
        </div>
      </section>
      <ProductReviews product={product} />
      {relatedQuery.isLoading ? (
        <section className="polka-section">
          <div className="polka-section-head">
            <h2 className="polka-h2">
              {category ? `Ещё из категории «${category.name}»` : 'Ещё товары'}
            </h2>
          </div>
          <ProductGridSkeleton count={5} columns={5} />
        </section>
      ) : relatedItems.length > 0 ? (
        <section className="polka-section">
          <div className="polka-section-head">
            <h2 className="polka-h2">
              {category ? `Ещё из категории «${category.name}»` : 'Ещё товары'}
            </h2>
          </div>
          <div className="polka-grid-5">
            {relatedItems.map((item) => (
              <ProductCard
                key={item.id}
                product={item}
                compact
                revealClass={getCardRevealClass(relatedRevealMap.get(item.id))}
              />
            ))}
          </div>
        </section>
      ) : null}
    </>
  );
}
