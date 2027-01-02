import { Link } from 'react-router-dom';
import type { Product } from '../api/catalog';
import {
  formatPrice,
  formatRating,
  formatReviewsCount,
  formatStock,
} from '../utils/format';
import { Button } from './Button';
import { useCart } from './CartContext';
import { HeartButton } from './HeartButton';
import { ProductImage } from './ProductImage';
import { StarIcon } from './StarIcon';

export interface ProductCardProps {
  product: Product;
  compact?: boolean;
  revealClass?: string;
  removing?: boolean;
  onRemoved?: () => void;
}

export function ProductCard({
  product,
  compact = false,
  revealClass,
  removing = false,
  onRemoved,
}: ProductCardProps) {
  const { quantities, isBusy, toggleInCart } = useCart();
  const stock = formatStock(product.stock);
  const inCart = quantities.has(product.id);
  const busy = isBusy(product.id);
  const reviewsCount = product.reviews_count ?? 0;
  const ratingAverage = product.rating_average ?? null;

  return (
    <article
      className={[
        'polka-card',
        revealClass ?? '',
        removing ? 'polka-card-out' : '',
      ]
        .filter(Boolean)
        .join(' ')}
    >
      <div className="polka-card-media-wrap">
        <Link to={`/products/${product.id}`} className="polka-card-media">
          <ProductImage
            src={product.image_url}
            alt={product.title}
            className="polka-card-img"
          />
        </Link>
        <HeartButton
          productId={product.id}
          productTitle={product.title}
          serverCount={product.favorites_count ?? 0}
          variant="card"
          onRemoved={onRemoved}
        />
      </div>
      <div className="polka-card-price">{formatPrice(product.price_minor, product.currency)}</div>
      <Link to={`/products/${product.id}`} className="polka-card-title">
        {product.title}
      </Link>
      <div className="polka-card-rating">
        {reviewsCount > 0 && ratingAverage !== null ? (
          <>
            <StarIcon filled />
            <b className="polka-card-rating-val">{formatRating(ratingAverage)}</b>
            <span>{formatReviewsCount(reviewsCount)}</span>
          </>
        ) : (
          <span>Пока нет отзывов</span>
        )}
      </div>
      {!compact ? (
        <>
          <div
            className={[
              'polka-card-stock',
              stock.tone === 'low' ? 'polka-card-stock-low' : '',
            ]
              .filter(Boolean)
              .join(' ')}
          >
            {stock.label}
          </div>
          <Button
            className="polka-card-action"
            size="sm"
            variant={stock.disabled ? 'muted' : inCart ? 'in-cart' : 'primary'}
            disabled={stock.disabled || busy}
            onClick={() => {
              void toggleInCart(product.id, product.title);
            }}
          >
            {stock.disabled ? 'Закончился' : inCart ? 'В корзине' : 'В корзину'}
          </Button>
        </>
      ) : null}
    </article>
  );
}
