import { Button } from './Button';

export function ProductGridSkeleton({
  count = 5,
  columns = 5,
}: {
  count?: number;
  columns?: 4 | 5;
}) {
  return (
    <div
      className={columns === 4 ? 'polka-grid-4' : 'polka-grid-5'}
      aria-busy="true"
      aria-label="Загрузка товаров"
    >
      {Array.from({ length: count }).map((_, idx) => (
        <div key={idx} className="polka-skeleton-card">
          <div className="polka-skeleton-box polka-skeleton-media" />
          <div className="polka-skeleton-box polka-skeleton-line-lg" />
          <div className="polka-skeleton-box polka-skeleton-line-md" />
          <div className="polka-skeleton-box polka-skeleton-btn" />
        </div>
      ))}
    </div>
  );
}

export function ErrorBlock({
  message,
  onRetry,
}: {
  message: string;
  onRetry: () => void;
}) {
  return (
    <div className="polka-state-box" role="alert">
      <p className="polka-auth-muted">{message}</p>
      <Button variant="primary" size="md" onClick={onRetry}>
        Повторить
      </Button>
    </div>
  );
}
