import { useRef, useState } from 'react';
import { useFavorites } from './FavoritesContext';

export interface HeartButtonProps {
  productId: number;
  productTitle: string;
  serverCount: number;
  variant: 'card' | 'detail';
  onRemoved?: () => void;
  onRestored?: () => void;
}

export function HeartButton({
  productId,
  productTitle,
  serverCount,
  variant,
  onRemoved,
  onRestored,
}: HeartButtonProps) {
  const { isFavorite, getFavoritesCount, toggleFavorite } = useFavorites();
  const [popping, setPopping] = useState(false);
  const popTimerRef = useRef<number | null>(null);

  const pressed = isFavorite(productId);
  const count = getFavoritesCount(productId, serverCount);

  const handleClick = () => {
    const willAdd = !pressed;
    if (popTimerRef.current !== null) {
      window.clearTimeout(popTimerRef.current);
      popTimerRef.current = null;
    }
    if (willAdd) {
      setPopping(false);
      window.requestAnimationFrame(() => {
        setPopping(true);
        popTimerRef.current = window.setTimeout(() => {
          setPopping(false);
          popTimerRef.current = null;
        }, 420);
      });
    } else {
      setPopping(false);
    }

    void toggleFavorite(productId, productTitle, serverCount, {
      onRemoved,
      onRestored,
    });
  };

  return (
    <button
      type="button"
      className={[
        'polka-heart-btn',
        variant === 'card' ? 'polka-heart-card' : 'polka-heart-detail',
        popping ? 'polka-heart-pop' : '',
      ]
        .filter(Boolean)
        .join(' ')}
      aria-pressed={pressed}
      aria-label={
        pressed
          ? `Убрать из избранного: ${productTitle}, ${count}`
          : `В избранное: ${productTitle}, ${count}`
      }
      onClick={handleClick}
    >
      <svg viewBox="0 0 24 24" aria-hidden="true" className="polka-heart-svg">
        <path d="M12 20.5S3 15 3 8.8A4.8 4.8 0 0 1 12 6.5a4.8 4.8 0 0 1 9 2.3C21 15 12 20.5 12 20.5z" />
      </svg>
      <span>{count}</span>
    </button>
  );
}
