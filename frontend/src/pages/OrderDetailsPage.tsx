import { useMemo, useState } from 'react';
import { useQueries, useQuery, useQueryClient } from '@tanstack/react-query';
import { Link, Navigate, useLocation, useParams } from 'react-router-dom';
import { fetchProduct } from '../api/catalog';
import {
  cancelOrder,
  confirmShipmentDelivery,
  createCheckoutSession,
  fetchOrder,
} from '../api/orders';
import { useAuth } from '../auth/AuthContext';
import { Button, ButtonLink } from '../components/Button';
import { Modal } from '../components/Modal';
import { ProductImage } from '../components/ProductImage';
import { ErrorBlock } from '../components/StateBlocks';
import { useToast } from '../components/Toast';
import { usePageTitle } from '../hooks/usePageTitle';
import { ApiError, getErrorText } from '../utils/errors';
import { formatPrice, formatRuDate, formatRuDateTime, parsePositiveIntId } from '../utils/format';
import {
  canCancelOrder,
  canConfirmShipmentDelivery,
  canPayOrder,
  getCountryName,
  getOrderDisplayStatus,
  getShipmentStatusDisplay,
  isIntermediateOrderStatus,
  PAYMENT_DISCREPANCY_NOTICE,
} from '../utils/orderStatus';

export function OrderDetailsPage() {
  const { id } = useParams<{ id: string }>();
  const orderId = parsePositiveIntId(id);
  const { isAuthenticated, isInitializing } = useAuth();
  const { showToast } = useToast();
  const location = useLocation();
  const queryClient = useQueryClient();

  const initialPaymentError =
    (location.state as { paymentError?: string } | null)?.paymentError ?? '';
  const [actionError, setActionError] = useState(initialPaymentError);
  const [payBusy, setPayBusy] = useState(false);
  const [cancelModalOpen, setCancelModalOpen] = useState(false);
  const [cancelBusy, setCancelBusy] = useState(false);
  const [deliverBusyId, setDeliverBusyId] = useState<number | null>(null);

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
      if (!status || !isIntermediateOrderStatus(status)) return false;
      if (typeof document !== 'undefined' && document.visibilityState === 'hidden') {
        return false;
      }
      return 3000;
    },
  });

  const order = orderQuery.data;
  usePageTitle(order ? `Заказ ${order.id}` : 'Заказ');

  // Дедупликация product_id для загрузки фото товаров из Catalog без повторных запросов.
  const uniqueProductIds = useMemo(() => {
    const ids = new Set<number>();
    for (const item of order?.items ?? []) {
      ids.add(item.product_id);
    }
    return Array.from(ids).sort((a, b) => a - b);
  }, [order?.items]);

  const productQueries = useQueries({
    queries: uniqueProductIds.map((productId) => ({
      queryKey: ['product', productId],
      queryFn: () => fetchProduct(productId),
      enabled: Boolean(isAuthenticated && order),
      staleTime: 60_000,
      retry: false,
    })),
  });

  const imageByProductId = useMemo(() => {
    const map = new Map<number, string | null>();
    uniqueProductIds.forEach((productId, idx) => {
      map.set(productId, productQueries[idx]?.data?.image_url ?? null);
    });
    return map;
  }, [productQueries, uniqueProductIds]);

  if (isInitializing) {
    return (
      <div className="polka-state-box" aria-busy="true">
        <p className="polka-auth-muted">Загружаем заказ…</p>
      </div>
    );
  }

  if (!isAuthenticated) {
    return <Navigate to={`/login?returnTo=${encodeURIComponent(location.pathname)}`} replace />;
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
            Проверьте адрес страницы или вернитесь к списку ваших заказов.
          </p>
          <div className="polka-checkout-actions">
            <ButtonLink to="/orders" variant="primary" size="lg">
              Мои заказы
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
        <p className="polka-auth-muted">Загружаем детали заказа…</p>
      </div>
    );
  }

  if (orderQuery.isError || !order) {
    return (
      <ErrorBlock
        message={getErrorText(orderQuery.error)}
        onRetry={() => {
          void orderQuery.refetch();
        }}
      />
    );
  }

  const statusInfo = getOrderDisplayStatus(order);
  const showPay = canPayOrder(order);
  const showCancel = canCancelOrder(order);
  const createdDate = formatRuDate(order.created_at);
  const expiresLabel = order.expires_at ? formatRuDateTime(order.expires_at) : '';

  const totalShipments = order.shipments.length;
  const shippedCount = order.shipments.filter(
    (s) => s.status === 'shipped' || s.status === 'delivered',
  ).length;
  const deliveredCount = order.shipments.filter((s) => s.status === 'delivered').length;

  const isPaidOrLater = order.status === 'paid' || order.status === 'delivered';

  const handlePay = async () => {
    setActionError('');
    setPayBusy(true);
    try {
      const session = await createCheckoutSession(order.id);
      window.location.assign(session.checkout_url);
    } catch (err) {
      setActionError(getErrorText(err));
    } finally {
      setPayBusy(false);
    }
  };

  const handleConfirmCancel = async () => {
    setActionError('');
    setCancelBusy(true);
    try {
      const updated = await cancelOrder(order.id);
      queryClient.setQueryData(['order', updated.id], updated);
      await queryClient.invalidateQueries({ queryKey: ['orders'] });
      setCancelModalOpen(false);
      showToast(
        updated.status === 'refund_pending'
          ? `Заказ ${updated.id} отменён. Возвращаем деньги.`
          : `Заказ ${updated.id} отменён`,
      );
    } catch (err) {
      setCancelModalOpen(false);
      setActionError(getErrorText(err));
    } finally {
      setCancelBusy(false);
    }
  };

  const handleDeliver = async (shipmentId: number, idx: number) => {
    setActionError('');
    setDeliverBusyId(shipmentId);
    try {
      const updated = await confirmShipmentDelivery(order.id, shipmentId);
      queryClient.setQueryData(['order', updated.id], updated);
      await queryClient.invalidateQueries({ queryKey: ['orders'] });
      showToast(`Посылка ${idx + 1} получена`);
    } catch (err) {
      setActionError(getErrorText(err));
    } finally {
      setDeliverBusyId(null);
    }
  };

  return (
    <>
      <Link to="/orders" className="polka-back-link">
        Назад к заказам
      </Link>
      <div className="polka-order-head">
        <h1 className="polka-h1 polka-order-head-title">Заказ {order.id}</h1>
        <span className={`polka-badge polka-badge-${statusInfo.tone}`}>
          {statusInfo.label}
        </span>
      </div>

      {isPaidOrLater ? (
        <ol className="polka-order-steps" aria-label="Ход выполнения заказа">
          <li className="polka-order-step">
            <span className="polka-step-bar polka-step-bar-green" />
            <span className="polka-step-name">Оплачен</span>
            <span className="polka-step-desc">{createdDate}</span>
          </li>
          <li className="polka-order-step">
            <span
              className={[
                'polka-step-bar',
                shippedCount === totalShipments && totalShipments > 0
                  ? 'polka-step-bar-green'
                  : shippedCount > 0
                    ? 'polka-step-bar-yellow'
                    : '',
              ]
                .filter(Boolean)
                .join(' ')}
            />
            <span className="polka-step-name">Отправлен</span>
            <span className="polka-step-desc">
              {totalShipments > 0
                ? `${shippedCount} из ${totalShipments} посылок`
                : 'Готовится к отправке'}
            </span>
          </li>
          <li className="polka-order-step">
            <span
              className={[
                'polka-step-bar',
                deliveredCount === totalShipments && totalShipments > 0
                  ? 'polka-step-bar-green'
                  : deliveredCount > 0
                    ? 'polka-step-bar-yellow'
                    : '',
              ]
                .filter(Boolean)
                .join(' ')}
            />
            <span className="polka-step-name">Доставлен</span>
            <span className="polka-step-desc">
              {deliveredCount > 0 && totalShipments > 0
                ? `${deliveredCount} из ${totalShipments} посылок`
                : 'Пока в пути'}
            </span>
          </li>
        </ol>
      ) : null}

      {order.has_payment_discrepancy ? (
        <div role="status" className="polka-info-banner polka-mb-20">
          {PAYMENT_DISCREPANCY_NOTICE}
        </div>
      ) : null}

      {actionError ? (
        <div role="alert" className="polka-auth-error polka-mb-20">
          {actionError}
        </div>
      ) : null}

      <div className="polka-order-detail-layout">
        <div className="polka-order-shipments">
          {order.shipments.length > 0 ? (
            order.shipments.map((shipment, idx) => {
              const shStatus = getShipmentStatusDisplay(shipment.status);
              const canConfirm = canConfirmShipmentDelivery(order, shipment.status);

              return (
                <article key={shipment.id} className="polka-shipment-card">
                  <div className="polka-shipment-head">
                    <h2 className="polka-h2-sub">Посылка {idx + 1}</h2>
                    <span className={`polka-badge polka-badge-${shStatus.tone}`}>
                      {shStatus.label}
                    </span>
                  </div>

                  {shipment.items.map((item) => (
                    <div key={item.id} className="polka-shipment-item">
                      <Link
                        to={`/products/${item.product_id}`}
                        className="polka-shipment-thumb"
                        aria-label={item.product_title}
                      >
                        <ProductImage
                          src={imageByProductId.get(item.product_id) ?? null}
                          alt={item.product_title}
                          className="polka-shipment-thumb-img"
                        />
                      </Link>
                      <div className="polka-shipment-item-info">
                        <Link
                          to={`/products/${item.product_id}`}
                          className="polka-shipment-item-title"
                        >
                          {item.product_title}
                        </Link>
                        <div className="polka-shipment-item-qty">{item.quantity} шт.</div>
                      </div>
                      <span className="polka-shipment-item-price">
                        {formatPrice(item.subtotal_minor, order.currency)}
                      </span>
                    </div>
                  ))}

                  {canConfirm ? (
                    <div className="polka-shipment-foot">
                      <p className="polka-auth-muted">{shStatus.description}</p>
                      <Button
                        variant="primary"
                        size="md"
                        disabled={deliverBusyId === shipment.id}
                        onClick={() => void handleDeliver(shipment.id, idx)}
                      >
                        {deliverBusyId === shipment.id ? 'Сохраняем…' : 'Получил'}
                      </Button>
                    </div>
                  ) : (
                    <p className="polka-auth-muted">{shStatus.description}</p>
                  )}
                </article>
              );
            })
          ) : (
            <article className="polka-shipment-card">
              <div className="polka-shipment-head">
                <h2 className="polka-h2-sub">Состав заказа</h2>
                <span className={`polka-badge polka-badge-${statusInfo.tone}`}>
                  {statusInfo.label}
                </span>
              </div>
              {order.items.map((item) => (
                <div key={item.id} className="polka-shipment-item">
                  <Link
                    to={`/products/${item.product_id}`}
                    className="polka-shipment-thumb"
                    aria-label={item.product_title}
                  >
                    <ProductImage
                      src={imageByProductId.get(item.product_id) ?? null}
                      alt={item.product_title}
                      className="polka-shipment-thumb-img"
                    />
                  </Link>
                  <div className="polka-shipment-item-info">
                    <Link
                      to={`/products/${item.product_id}`}
                      className="polka-shipment-item-title"
                    >
                      {item.product_title}
                    </Link>
                    <div className="polka-shipment-item-qty">{item.quantity} шт.</div>
                  </div>
                  <span className="polka-shipment-item-price">
                    {formatPrice(item.subtotal_minor, order.currency)}
                  </span>
                </div>
              ))}
              <p className="polka-auth-muted">{statusInfo.description}</p>
            </article>
          )}
        </div>

        <aside className="polka-summary-card polka-order-aside">
          <div className="polka-summary-row">
            <span className="polka-summary-label">Итого</span>
            <span className="polka-summary-total">
              {formatPrice(order.total_minor, order.currency)}
            </span>
          </div>

          {order.status === 'pending_payment' && expiresLabel ? (
            <div>
              <h2 className="polka-aside-h">Срок оплаты</h2>
              <p className="polka-auth-muted">Оплатите до {expiresLabel}.</p>
            </div>
          ) : null}

          {order.shipping_address ? (
            <div>
              <h2 className="polka-aside-h">Куда едет</h2>
              <p className="polka-auth-muted polka-addr-lines">
                {order.shipping_address.recipient_name}
                <br />
                {order.shipping_address.city}, {order.shipping_address.postal_code},{' '}
                {getCountryName(order.shipping_address.country_code)}
                <br />
                {order.shipping_address.address_line1}
                {order.shipping_address.address_line2 ? (
                  <>
                    <br />
                    {order.shipping_address.address_line2}
                  </>
                ) : null}
                <br />
                {order.shipping_address.phone}
              </p>
            </div>
          ) : null}

          {showPay ? (
            <Button
              variant="primary"
              size="lg"
              disabled={payBusy}
              onClick={() => void handlePay()}
            >
              {payBusy ? 'Открываем оплату…' : 'Оплатить'}
            </Button>
          ) : null}

          <div>
            <h2 className="polka-aside-h">Отмена</h2>
            {showCancel ? (
              <div className="polka-cancel-box">
                <p className="polka-auth-muted">
                  {order.status === 'paid'
                    ? 'Продавец ещё не отправил заказ. Можно отменить и вернуть деньги.'
                    : 'Можно отменить заказ до оплаты.'}
                </p>
                <Button
                  variant="danger"
                  size="md"
                  disabled={cancelBusy}
                  onClick={() => setCancelModalOpen(true)}
                >
                  Отменить заказ
                </Button>
              </div>
            ) : (
              <p className="polka-auth-muted">
                {order.status === 'refund_pending'
                  ? 'Заказ отменён, ждём подтверждение возврата от банка.'
                  : order.status === 'refunded'
                    ? 'Деньги возвращены.'
                    : order.status === 'cancelled'
                      ? 'Заказ отменён.'
                      : order.status === 'expired'
                        ? 'Срок оплаты истёк.'
                        : order.status === 'paid' && order.fulfillment_status !== 'unshipped'
                          ? 'Часть заказа уже отправлена, поэтому отменить его нельзя.'
                          : order.status === 'delivered'
                            ? 'Заказ уже доставлен.'
                            : 'Сейчас отмена недоступна.'}
              </p>
            )}
          </div>
        </aside>
      </div>

      <Modal
        open={cancelModalOpen}
        title={`Отменить заказ ${order.id}?`}
        description={
          order.status === 'paid'
            ? `Вернём ${formatPrice(order.total_minor, order.currency)} на карту, которой вы платили.`
            : 'Товары вернутся в продажу.'
        }
        cancelLabel="Не отменять"
        confirmLabel="Отменить заказ"
        busy={cancelBusy}
        onCancel={() => setCancelModalOpen(false)}
        onConfirm={() => void handleConfirmCancel()}
      />
    </>
  );
}
