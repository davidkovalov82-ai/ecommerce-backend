import { useState } from 'react';
import { useQuery } from '@tanstack/react-query';
import { Navigate, useLocation, useSearchParams } from 'react-router-dom';
import { createCheckoutSession, fetchOrder } from '../api/orders';
import { useAuth } from '../auth/AuthContext';
import { Button, ButtonLink } from '../components/Button';
import { ErrorBlock } from '../components/StateBlocks';
import { usePageTitle } from '../hooks/usePageTitle';
import { ApiError, getErrorText } from '../utils/errors';
import { parsePositiveIntId } from '../utils/format';
import { getOrderDisplayStatus } from '../utils/orderStatus';

export function CheckoutCancelPage() {
  usePageTitle('Оплата не завершена');
  const { isAuthenticated, isInitializing } = useAuth();
  const location = useLocation();
  const [searchParams] = useSearchParams();
  const orderId = parsePositiveIntId(searchParams.get('order_id'));
  const [payBusy, setPayBusy] = useState(false);
  const [payError, setPayError] = useState('');

  const orderQuery = useQuery({
    queryKey: ['order', orderId],
    queryFn: () => fetchOrder(orderId!),
    enabled: Boolean(isAuthenticated && orderId),
    retry: (failureCount, error) => {
      if (error instanceof ApiError && error.status === 404) return false;
      return failureCount < 1;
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

  if (orderQuery.isLoading) {
    return (
      <div className="polka-state-box" aria-busy="true">
        <p className="polka-auth-muted">Загружаем статус заказа…</p>
      </div>
    );
  }

  if (orderQuery.isError || !orderQuery.data) {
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
  const isPending = order.status === 'pending_payment';
  const statusInfo = getOrderDisplayStatus(order);

  const handlePayAgain = async () => {
    setPayError('');
    setPayBusy(true);
    try {
      const session = await createCheckoutSession(order.id);
      window.location.assign(session.checkout_url);
    } catch (err) {
      setPayError(getErrorText(err));
    } finally {
      setPayBusy(false);
    }
  };

  return (
    <section
      className={`polka-checkout-banner ${
        isPending ? 'polka-checkout-banner-peach' : 'polka-checkout-banner-green'
      }`}
    >
      <div className="polka-checkout-banner-inner">
        <h1 className="polka-checkout-title">
          {isPending ? 'Оплата не завершена' : `Заказ ${order.id}: ${statusInfo.label}`}
        </h1>
        <p className="polka-checkout-text">
          {isPending
            ? `Деньги не списаны. Заказ ${order.id} сохранён, и товары пока закреплены за вами.`
            : statusInfo.description}
        </p>
        {payError ? (
          <div role="alert" className="polka-auth-error">
            {payError}
          </div>
        ) : null}
        <div className="polka-checkout-actions">
          {isPending ? (
            <Button
              variant="primary"
              size="lg"
              disabled={payBusy}
              onClick={() => void handlePayAgain()}
            >
              {payBusy ? 'Открываем оплату…' : 'Оплатить'}
            </Button>
          ) : null}
          <ButtonLink
            to={`/orders/${order.id}`}
            variant={isPending ? 'white' : 'primary'}
            size="lg"
          >
            К заказу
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
      <div
        className={`polka-checkout-edge ${
          isPending ? 'polka-checkout-edge-peach' : 'polka-checkout-edge-green'
        }`}
      />
      <div className="polka-checkout-base" />
    </section>
  );
}
