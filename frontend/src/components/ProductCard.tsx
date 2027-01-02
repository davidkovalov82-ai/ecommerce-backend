import { Link } from 'react-router-dom';
import type { Product } from '../api/catalog';
import { formatPrice, formatStock } from '../utils/format';
import { Button } from './Button';
import { useCart } from './CartContext';
import { ProductImage } from './ProductImage';

export interface ProductCardProps {
  product: Product;
  compact?: boolean;
  revealClass?: string;
}

export function ProductCard({ product, compact = false, revealClass }: ProductCardProps) {
  const { quantities, isBusy, toggleInCart } = useCart();
  const stock = formatStock(product.stock);
  const inCart = quantities.has(product.id);
  const busy = isBusy(product.id);

  return (
    <article className={['polka-card', revealClass ?? ''].filter(Boolean).join(' ')}>
      <Link to={`/products/${product.id}`} className="polka-card-media">
        <ProductImage
          src={product.image_url}
          alt={product.title}
          className="polka-card-img"
        />
      </Link>
      <div className="polka-card-price">{formatPrice(product.price_minor, product.currency)}</div>
      <Link to={`/products/${product.id}`} className="polka-card-title">
        {product.title}
      </Link>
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
