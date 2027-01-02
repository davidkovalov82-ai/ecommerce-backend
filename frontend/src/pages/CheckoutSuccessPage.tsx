import { useEffect, useState } from 'react';
import { useQuery } from '@tanstack/react-query';
import { Navigate, useLocation, useSearchParams } from 'react-router-dom';
import { fetchOrder } from '../api/orders';
import { useAuth } from '../auth/AuthContext';
import { ButtonLink } from '../components/Button';
import { ErrorBlock } from '../components/StateBlocks';
import { usePageTitle } from '../hooks/usePageTitle';
import { ApiError, getErrorText } from '../utils/errors';
import { parsePositiveIntId } from '../utils/format';
import { getOrderDisplayStatus } from '../utils/orderStatus';

const POLL_INTERVAL_MS = 2000;
const POLL_MAX_DURATION_MS = 60_000;

export function CheckoutSuccessPage() {
  usePageTitle('Оплата прошла');
  const { isAuthenticated, isInitializing } = useAuth();
  const location = useLocation();
  const [searchParams] = useSearchParams();
  const orderId = parsePositiveIntId(searchParams.get('order_id'));
  const [startedAt] = useState(() => Date.now());
  const [timedOut, setTimedOut] = useState(false);

  useEffect(() => {
    const timer = window.setTimeout(() => {
      setTimedOut(true);
    }, POLL_MAX_DURATION_MS);
    return () => window.clearTimeout(timer);
  }, [startedAt]);

  const orderQuery = useQuery({
    queryKey: ['order', orderId],
    queryFn: () => fetchOrder(orderId!),
    enabled: Boolean(isAuthenticated && orderId),
    retry: (failureCount, error) => {
      if (error instanceof ApiError && error.status === 404) return false;
      return failureCount < 1;
    },
    refetchInterval: (query) => {
      const status = query.state.data?.status;
      if (status === 'paid' || status === 'delivered') return false;
      if (status === 'cancelled' || status === 'expired' || status === 'refunded') return false;
      if (Date.now() - startedAt >= POLL_MAX_DURATION_MS) return false;
      if (typeof document !== 'undefined' && document.visibilityState === 'hidden') {
        return false;
      }
      return POLL_INTERVAL_MS;
    },
  });

  if (isInitializing) {
    return (
      <div className="polka-state-box" aria-busy="true">
        <p className="polka-auth-muted">Проверяем вход…</p>
      </div>
    );
  }

  if (!isAuthenticated) {
    const returnTo = `${location.pathname}${location.search}`;
    return <Navigate to={`/login?returnTo=${encodeURIComponent(returnTo)}`} replace />;
  }

  const isNotFound =
    !orderId ||
    (orderQuery.isError && orderQuery.error instanceof ApiError && orderQuery.error.status === 404);

  if (isNotFound) {
    return (
      <section className="polka-checkout-banner polka-checkout-banner-peach">
        <div className="polka-checkout-banner-inner">
          <h1 className="polka-checkout-title">Заказ не найден</h1>
          <p className="polka-checkout-text">
            Проверьте ссылку или откройте список ваших заказов.
          </p>
          <div className="polka-checkout-actions">
            <ButtonLink to="/orders" variant="primary" size="lg">
              Мои заказы
            </ButtonLink>
            <ButtonLink to="/" variant="white" size="lg">
              На главную
            </ButtonLink>
          </div>
        </div>
        <div className="polka-checkout-shelf" aria-hidden="true">
          <span className="polka-drop">
            <img src="/images/shelf/kettle.svg" alt="" className="polka-checkout-art-lg" />
          </span>
        </div>
        <div className="polka-checkout-ledge" />
        <div className="polka-checkout-edge polka-checkout-edge-peach" />
        <div className="polka-checkout-base" />
      </section>
    );
  }

  if (orderQuery.isError) {
    return (
      <ErrorBlock
        message={getErrorText(orderQuery.error)}
        onRetry={() => {
          void orderQuery.refetch();
        }}
      />
    );
  }

  const order = orderQuery.data;
  const isPaid = order?.status === 'paid' || order?.status === 'delivered';
  const isTerminalUnpaid =
    order?.status === 'cancelled' ||
    order?.status === 'expired' ||
    order?.status === 'refunded' ||
    order?.status === 'refund_pending';

  let title = 'Проверяем оплату';
  let description = timedOut
    ? 'Оплата ещё подтверждается. Вы можете открыть страницу заказа, статус обновится автоматически.'
    : 'Ждём ответ от банка. Страница обновится сама.';
  let toneClass = 'polka-checkout-banner-green';
  let edgeClass = 'polka-checkout-edge-green';

  if (isPaid && order) {
    title = `Заказ ${order.id} оплачен`;
    description = 'Передали его продавцу. Напишем на почту, когда отправит.';
  } else if (isTerminalUnpaid && order) {
    const statusInfo = getOrderDisplayStatus(order);
    title = statusInfo.label;
    description = statusInfo.description;
    toneClass = 'polka-checkout-banner-peach';
    edgeClass = 'polka-checkout-edge-peach';
  }

  return (
    <section className={`polka-checkout-banner ${toneClass}`}>
      <div className="polka-checkout-banner-inner">
        <div aria-live="polite" className="polka-checkout-live">
          <h1 className="polka-checkout-title">{title}</h1>
          <p className="polka-checkout-text">{description}</p>
        </div>
        <div className="polka-checkout-actions">
          {orderId && !isPaid ? (
            <ButtonLink to={`/orders/${orderId}`} variant="primary" size="lg">
              К заказу
            </ButtonLink>
          ) : (
            <ButtonLink to="/orders" variant="primary" size="lg">
              Мои заказы
            </ButtonLink>
          )}
          <ButtonLink to="/" variant="white" size="lg">
            На главную
          </ButtonLink>
        </div>
      </div>
      <div className="polka-checkout-shelf" aria-hidden="true">
        <span className="polka-drop">
          <img src="/images/shelf/kettle.svg" alt="" className="polka-checkout-art-lg" />
        </span>
        <span className="polka-drop polka-delay-1">
          <img src="/images/shelf/mug.svg" alt="" className="polka-checkout-art-sm" />
        </span>
      </div>
      <div className="polka-checkout-ledge" />
      <div className={`polka-checkout-edge ${edgeClass}`} />
      <div className="polka-checkout-base" />
    </section>
  );
}
