import { useState } from 'react';
import { useInfiniteQuery, useQueryClient } from '@tanstack/react-query';
import { Link, Navigate } from 'react-router-dom';
import {
  cancelOrder,
  createCheckoutSession,
  fetchOrders,
  type OrderSummary,
} from '../api/orders';
import { useAuth } from '../auth/AuthContext';
import { Button, ButtonLink } from '../components/Button';
import { Modal } from '../components/Modal';
import { ErrorBlock } from '../components/StateBlocks';
import { useToast } from '../components/Toast';
import { usePageTitle } from '../hooks/usePageTitle';
import { getErrorText } from '../utils/errors';
import { formatPrice, formatRuDate } from '../utils/format';
import {
  canCancelOrder,
  canPayOrder,
  getOrderDisplayStatus,
  isIntermediateOrderStatus,
} from '../utils/orderStatus';

const PAGE_SIZE = 10;

export function OrdersPage() {
  usePageTitle('Заказы');
  const { isAuthenticated, isInitializing } = useAuth();
  const { showToast } = useToast();
  const queryClient = useQueryClient();

  const [payingOrderId, setPayingOrderId] = useState<number | null>(null);
  const [cancelTarget, setCancelTarget] = useState<OrderSummary | null>(null);
  const [cancelBusy, setCancelBusy] = useState(false);

  const ordersQuery = useInfiniteQuery({
    queryKey: ['orders'],
    queryFn: ({ pageParam }) => fetchOrders({ limit: PAGE_SIZE, offset: pageParam }),
    initialPageParam: 0,
    getNextPageParam: (lastPage, allPages) => {
      const loaded = allPages.reduce((sum, page) => sum + page.items.length, 0);
      return loaded < lastPage.total ? loaded : undefined;
    },
    enabled: isAuthenticated,
    refetchInterval: (query) => {
      const hasIntermediate = (query.state.data?.pages ?? []).some((page) =>
        page.items.some((order) => isIntermediateOrderStatus(order.status)),
      );
      if (!hasIntermediate) return false;
      if (typeof document !== 'undefined' && document.visibilityState === 'hidden') {
        return false;
      }
      return 4000;
    },
  });

  if (isInitializing) {
    return (
      <div className="polka-state-box" aria-busy="true">
        <p className="polka-auth-muted">Загружаем заказы…</p>
      </div>
    );
  }

  if (!isAuthenticated) {
    return <Navigate to="/login?returnTo=%2Forders" replace />;
  }

  const allOrders = (ordersQuery.data?.pages ?? []).flatMap((page) => page.items);
  const total = ordersQuery.data?.pages[0]?.total ?? 0;

  const handlePay = async (orderId: number) => {
    setPayingOrderId(orderId);
    try {
      const session = await createCheckoutSession(orderId);
      window.location.assign(session.checkout_url);
    } catch (err) {
      showToast(getErrorText(err));
    } finally {
      setPayingOrderId(null);
    }
  };

  const handleConfirmCancel = async () => {
    if (!cancelTarget) return;
    setCancelBusy(true);
    try {
      const updated = await cancelOrder(cancelTarget.id);
      queryClient.setQueryData(['order', updated.id], updated);
      await queryClient.invalidateQueries({ queryKey: ['orders'] });
      showToast(
        updated.status === 'refund_pending'
          ? `Заказ ${updated.id} отменён. Возвращаем деньги.`
          : `Заказ ${updated.id} отменён`,
      );
      setCancelTarget(null);
    } catch (err) {
      showToast(getErrorText(err));
    } finally {
      setCancelBusy(false);
    }
  };

  return (
    <>
      <h1 className="polka-h1 polka-page-title">Мои заказы</h1>

      {ordersQuery.isLoading ? (
        <div className="polka-state-box" aria-busy="true">
          <p className="polka-auth-muted">Загружаем список заказов…</p>
        </div>
      ) : ordersQuery.isError ? (
        <ErrorBlock
          message={getErrorText(ordersQuery.error)}
          onRetry={() => {
            void ordersQuery.refetch();
          }}
        />
      ) : allOrders.length === 0 ? (
        <div className="polka-cart-empty">
          <p className="polka-cart-empty-text">
            У вас пока нет заказов. Выберите что-нибудь в каталоге.
          </p>
          <ButtonLink to="/catalog" size="lg">
            Открыть каталог
          </ButtonLink>
        </div>
      ) : (
        <>
          <div className="polka-orders-list">
            {allOrders.map((order) => {
              const statusInfo = getOrderDisplayStatus(order);
              const showPay = canPayOrder(order);
              const showCancel = canCancelOrder(order);
              const dateLabel = formatRuDate(order.created_at);

              return (
                <article key={order.id} className="polka-order-card">
                  <div className="polka-order-card-main">
                    <span className={`polka-badge polka-badge-${statusInfo.tone}`}>
                      {statusInfo.label}
                    </span>
                    <h2 className="polka-order-card-title">
                      <Link to={`/orders/${order.id}`}>
                        Заказ {order.id}
                        {dateLabel ? ` от ${dateLabel}` : ''}
                      </Link>
                    </h2>
                    <p className="polka-order-card-desc">{statusInfo.description}</p>
                  </div>

                  <div className="polka-order-card-side">
                    <span className="polka-order-card-price">
                      {formatPrice(order.total_minor, order.currency)}
                    </span>
                    <div className="polka-order-card-actions">
                      {showPay ? (
                        <Button
                          variant="primary"
                          size="md"
                          disabled={payingOrderId === order.id}
                          onClick={() => void handlePay(order.id)}
                        >
                          {payingOrderId === order.id ? 'Открываем…' : 'Оплатить'}
                        </Button>
                      ) : showCancel ? (
                        <Button
                          variant="soft"
                          size="md"
                          onClick={() => setCancelTarget(order)}
                        >
                          Отменить заказ
                        </Button>
                      ) : null}
                      <ButtonLink to={`/orders/${order.id}`} variant="soft" size="md">
                        Подробнее
                      </ButtonLink>
                    </div>
                  </div>
                </article>
              );
            })}
          </div>

          {allOrders.length < total ? (
            <div className="polka-load-more-wrap">
              <Button
                variant="soft"
                size="lg"
                disabled={ordersQuery.isFetchingNextPage}
                onClick={() => void ordersQuery.fetchNextPage()}
              >
                {ordersQuery.isFetchingNextPage ? 'Загружаем…' : 'Показать ещё'}
              </Button>
            </div>
          ) : null}
        </>
      )}

      <Modal
        open={Boolean(cancelTarget)}
        title={cancelTarget ? `Отменить заказ ${cancelTarget.id}?` : ''}
        description={
          cancelTarget?.status === 'paid'
            ? `Вернём ${formatPrice(cancelTarget.total_minor, cancelTarget.currency)} на карту, которой вы платили.`
            : 'Товары вернутся в продажу.'
        }
        cancelLabel="Не отменять"
        confirmLabel="Отменить заказ"
        busy={cancelBusy}
        onCancel={() => setCancelTarget(null)}
        onConfirm={() => void handleConfirmCancel()}
      />
    </>
  );
}
