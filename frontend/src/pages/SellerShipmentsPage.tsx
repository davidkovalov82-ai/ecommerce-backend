import { useState } from 'react';
import { useInfiniteQuery, useQuery, useQueryClient } from '@tanstack/react-query';
import { Link, Navigate, useParams } from 'react-router-dom';
import { fetchProduct } from '../api/catalog';
import {
  fetchSellerShipment,
  fetchSellerShipments,
  shipSellerShipment,
  type SellerShipmentDetail,
  type SellerShipmentStatusFilter,
  type SellerShipmentSummary,
  type ShipmentStatus,
  type ShippingAddress,
} from '../api/orders';
import { fetchPublicProfile } from '../api/users';
import { useAuth } from '../auth/AuthContext';
import { AvatarCircle } from '../components/AvatarCircle';
import { Button, ButtonLink } from '../components/Button';
import { Modal } from '../components/Modal';
import { ProductImage } from '../components/ProductImage';
import { ErrorBlock } from '../components/StateBlocks';
import { useToast } from '../components/Toast';
import { usePageTitle } from '../hooks/usePageTitle';
import { ApiError, getErrorText } from '../utils/errors';
import { formatPrice, formatRuDateTime, parsePositiveIntId } from '../utils/format';
import { getCountryName } from '../utils/orderStatus';

type ShipmentTab = 'all' | SellerShipmentStatusFilter;

const PAGE_SIZE = 20;

const SHIPMENT_TABS: ReadonlyArray<{ id: ShipmentTab; label: string }> = [
  { id: 'all', label: 'Все' },
  { id: 'unshipped', label: 'Ждут отправки' },
  { id: 'shipped', label: 'В пути' },
  { id: 'delivered', label: 'Доставлены' },
  { id: 'cancelled', label: 'Отменены' },
];

function getShipmentBadge(
  status: ShipmentStatus,
  orderCancelled?: boolean,
): { label: string; className: string } {
  if (orderCancelled) {
    return { label: 'Заказ отменён', className: 'polka-badge polka-badge-neutral' };
  }
  if (status === 'shipped') {
    return { label: 'В пути', className: 'polka-badge polka-badge-blue' };
  }
  if (status === 'delivered') {
    return { label: 'Доставлена', className: 'polka-badge polka-badge-green' };
  }
  return { label: 'Ждёт отправки', className: 'polka-badge polka-badge-yellow' };
}

function formatAddressLine(address: ShippingAddress): string {
  const parts = [
    address.city,
    address.postal_code,
    getCountryName(address.country_code),
    address.address_line1,
  ];
  if (address.address_line2) parts.push(address.address_line2);
  return parts.filter(Boolean).join(', ');
}

function ShipmentThumb({ productId, title }: { productId?: number; title: string }) {
  const productQuery = useQuery({
    queryKey: ['product', productId],
    queryFn: () => fetchProduct(productId!),
    enabled: Boolean(productId),
    staleTime: 60_000,
    retry: false,
  });

  return (
    <span className="polka-seller-shipment-thumb">
      <ProductImage
        src={productQuery.data?.image_url ?? null}
        alt={title}
        className="polka-seller-shipment-thumb-img"
      />
    </span>
  );
}

function BuyerInfo({
  buyerId,
  recipientName,
  phone,
  address,
}: {
  buyerId: number;
  recipientName?: string;
  phone?: string;
  address: ShippingAddress | null;
}) {
  const profileQuery = useQuery({
    queryKey: ['user-profile', buyerId],
    queryFn: () => fetchPublicProfile(buyerId),
    staleTime: 60_000,
    retry: false,
  });

  const profile = profileQuery.isSuccess ? profileQuery.data : null;
  const buyerName =
    profile?.display_name?.trim() || recipientName?.trim() || 'Покупатель';

  return (
    <div className="polka-seller-shipment-buyer">
      <div className="polka-seller-shipment-buyer-head">
        <AvatarCircle
          avatar={profile?.avatar}
          avatarUrl={profile?.avatar_url}
          size="header"
        />
        <div>
          <div className="polka-seller-shipment-who">
            {buyerName}
            {phone ? `, ${phone}` : ''}
          </div>
          {recipientName && profile?.display_name?.trim() && recipientName.trim() !== profile.display_name.trim() ? (
            <div className="polka-seller-shipment-addr">Получатель: {recipientName}</div>
          ) : null}
          {address ? (
            <div className="polka-seller-shipment-addr">{formatAddressLine(address)}</div>
          ) : (
            <div className="polka-seller-shipment-addr">Адрес загружается…</div>
          )}
        </div>
      </div>
    </div>
  );
}

function ShipmentCard({
  shipment,
  onShipRequest,
  shipError,
}: {
  shipment: SellerShipmentSummary;
  onShipRequest: (shipment: SellerShipmentSummary) => void;
  shipError?: string;
}) {
  const detailQuery = useQuery({
    queryKey: ['seller-shipment', shipment.id],
    queryFn: () => fetchSellerShipment(shipment.id),
    enabled: !shipment.order_cancelled,
    staleTime: 30_000,
  });

  const badge = getShipmentBadge(shipment.status, shipment.order_cancelled);
  const firstItem = shipment.items[0];
  const totalQty = shipment.items.reduce((sum, it) => sum + it.quantity, 0);
  const heading = firstItem
    ? shipment.items.length > 1
      ? `${firstItem.product_title} и ещё ${shipment.items.length - 1}`
      : firstItem.product_title
    : `Отправление ${shipment.id}`;

  return (
    <article className="polka-seller-shipment-card">
      <ShipmentThumb productId={firstItem?.product_id} title={heading} />

      <div className="polka-seller-shipment-main">
        <span className={badge.className}>{badge.label}</span>
        <h2 className="polka-seller-shipment-title">
          <Link to={`/seller/shipments/${shipment.id}`}>{heading}</Link>
        </h2>
        <p className="polka-seller-shipment-meta">
          {totalQty} шт., заказ {shipment.order_id}
        </p>
        {shipError ? (
          <p role="alert" className="polka-cart-warn">
            {shipError}
          </p>
        ) : null}
      </div>

      {shipment.order_cancelled ? (
        <div className="polka-seller-shipment-buyer">
          <p className="polka-seller-shipment-addr">
            Оплаченный заказ отменён, адрес и телефон покупателя скрыты.
          </p>
        </div>
      ) : (
        <BuyerInfo
          buyerId={shipment.buyer_id}
          recipientName={detailQuery.data?.shipping_address?.recipient_name}
          phone={detailQuery.data?.shipping_address?.phone}
          address={detailQuery.data?.shipping_address ?? null}
        />
      )}

      <div className="polka-seller-shipment-actions">
        {!shipment.order_cancelled && shipment.status === 'unshipped' ? (
          <Button
            type="button"
            size="md"
            onClick={() => onShipRequest(shipment)}
          >
            Отметить отправленным
          </Button>
        ) : null}
        <ButtonLink
          to={`/seller/shipments/${shipment.id}`}
          variant="soft"
          size="md"
        >
          Подробнее
        </ButtonLink>
      </div>
    </article>
  );
}

export function SellerShipmentsPage() {
  usePageTitle('Отправления');
  const { isAuthenticated, isInitializing } = useAuth();
  const { showToast } = useToast();
  const queryClient = useQueryClient();

  const [tab, setTab] = useState<ShipmentTab>('all');
  const [confirmTarget, setConfirmTarget] = useState<SellerShipmentSummary | null>(null);
  const [shipping, setShipping] = useState(false);
  const [modalError, setModalError] = useState('');
  const [cardErrors, setCardErrors] = useState<Record<number, string>>({});

  const shipmentsQuery = useInfiniteQuery({
    queryKey: ['seller-shipments', tab],
    initialPageParam: 0,
    enabled: isAuthenticated,
    queryFn: ({ pageParam }) =>
      fetchSellerShipments({
        limit: PAGE_SIZE,
        offset: pageParam,
        status: tab === 'all' ? undefined : tab,
      }),
    getNextPageParam: (lastPage, allPages) => {
      const loaded = allPages.reduce((sum, page) => sum + page.items.length, 0);
      if (loaded >= lastPage.total || lastPage.items.length < PAGE_SIZE) {
        return undefined;
      }
      return loaded;
    },
  });

  if (isInitializing) {
    return (
      <div className="polka-state-box" aria-busy="true">
        <p className="polka-auth-muted">Загружаем отправления…</p>
      </div>
    );
  }

  if (!isAuthenticated) {
    return <Navigate to="/login?returnTo=%2Fseller%2Fshipments" replace />;
  }

  const items = shipmentsQuery.data?.pages.flatMap((page) => page.items) ?? [];

  const handleConfirmShip = async () => {
    if (!confirmTarget || shipping) return;
    setShipping(true);
    setModalError('');
    const target = confirmTarget;
    try {
      await shipSellerShipment(target.id);
      setConfirmTarget(null);
      setCardErrors((prev) => {
        if (!prev[target.id]) return prev;
        const next = { ...prev };
        delete next[target.id];
        return next;
      });
      await queryClient.invalidateQueries({ queryKey: ['seller-shipments'] });
      await queryClient.invalidateQueries({ queryKey: ['seller-shipment', target.id] });
      showToast(`Заказ ${target.order_id} отправлен, покупатель получит письмо`, undefined, {
        durationMs: 3600,
      });
    } catch (err) {
      const msg = getErrorText(err);
      setModalError(msg);
      setCardErrors((prev) => ({ ...prev, [target.id]: msg }));
    } finally {
      setShipping(false);
    }
  };

  return (
    <>
      <div className="polka-seller-head">
        <div className="polka-seller-head-left">
          <h1 className="polka-h1">Продажи</h1>
          <nav aria-label="Разделы" className="polka-seller-tabs">
            <Link
              to="/seller/products"
              className="polka-btn polka-btn-soft polka-btn-md"
            >
              Товары
            </Link>
            <Link
              to="/seller/shipments"
              aria-current="page"
              className="polka-btn polka-btn-dark polka-btn-md"
            >
              Отправления
            </Link>
          </nav>
        </div>
      </div>

      <div className="polka-seller-chips" role="group" aria-label="Фильтр отправлений">
        {SHIPMENT_TABS.map((chip) => {
          const active = chip.id === tab;
          return (
            <button
              key={chip.id}
              type="button"
              aria-pressed={active}
              className={[
                'polka-seller-chip',
                active ? 'polka-seller-chip-active' : '',
              ]
                .filter(Boolean)
                .join(' ')}
              onClick={() => setTab(chip.id)}
            >
              {chip.label}
            </button>
          );
        })}
      </div>

      {shipmentsQuery.isLoading ? (
        <div className="polka-state-box polka-mt-16" aria-busy="true">
          <p className="polka-auth-muted">Загружаем отправления…</p>
        </div>
      ) : shipmentsQuery.isError ? (
        <div className="polka-mt-16">
          <ErrorBlock
            message={getErrorText(shipmentsQuery.error)}
            onRetry={() => {
              void shipmentsQuery.refetch();
            }}
          />
        </div>
      ) : items.length === 0 ? (
        <div className="polka-state-box polka-mt-16">
          <p className="polka-auth-muted">Здесь пока пусто.</p>
        </div>
      ) : (
        <div className="polka-seller-shipment-list">
          {items.map((shipment) => (
            <ShipmentCard
              key={shipment.id}
              shipment={shipment}
              shipError={cardErrors[shipment.id]}
              onShipRequest={(sh) => {
                setModalError('');
                setConfirmTarget(sh);
              }}
            />
          ))}
        </div>
      )}

      {shipmentsQuery.hasNextPage ? (
        <div className="polka-load-more">
          <Button
            type="button"
            variant="soft"
            size="lg"
            disabled={shipmentsQuery.isFetchingNextPage}
            onClick={() => {
              void shipmentsQuery.fetchNextPage();
            }}
          >
            {shipmentsQuery.isFetchingNextPage ? 'Загрузка…' : 'Показать ещё'}
          </Button>
        </div>
      ) : null}

      <Modal
        open={Boolean(confirmTarget)}
        title="Отметить посылку отправленной?"
        description={
          confirmTarget
            ? `Покупатель по заказу ${confirmTarget.order_id} получит уведомление, что посылка в пути.`
            : ''
        }
        cancelLabel="Отмена"
        confirmLabel="Отправил"
        busy={shipping}
        onCancel={() => {
          if (shipping) return;
          setConfirmTarget(null);
          setModalError('');
        }}
        onConfirm={() => void handleConfirmShip()}
      >
        {modalError ? (
          <div role="alert" className="polka-auth-error">
            {modalError}
          </div>
        ) : null}
      </Modal>
    </>
  );
}

export function SellerShipmentDetailPage() {
  const { id } = useParams<{ id: string }>();
  const shipmentId = parsePositiveIntId(id);
  const { isAuthenticated, isInitializing } = useAuth();
  const { showToast } = useToast();
  const queryClient = useQueryClient();

  const [confirmOpen, setConfirmOpen] = useState(false);
  const [shipping, setShipping] = useState(false);
  const [shipError, setShipError] = useState('');

  const detailQuery = useQuery({
    queryKey: ['seller-shipment', shipmentId],
    queryFn: () => fetchSellerShipment(shipmentId!),
    enabled: Boolean(isAuthenticated && shipmentId),
    retry: (failureCount, err) => {
      if (err instanceof ApiError && err.status === 404) return false;
      return failureCount < 1;
    },
  });
  usePageTitle(
    detailQuery.data ? `Отправление по заказу ${detailQuery.data.order_id}` : 'Отправление',
  );

  if (isInitializing) {
    return (
      <div className="polka-state-box" aria-busy="true">
        <p className="polka-auth-muted">Загружаем отправление…</p>
      </div>
    );
  }

  if (!isAuthenticated) {
    return (
      <Navigate
        to={`/login?returnTo=${encodeURIComponent(`/seller/shipments/${id ?? ''}`)}`}
        replace
      />
    );
  }

  if (!shipmentId) {
    return (
      <section className="polka-state-box">
        <h1 className="polka-h2-sub">Отправление не найдено</h1>
        <ButtonLink to="/seller/shipments" variant="soft" size="md">
          Назад к отправлениям
        </ButtonLink>
      </section>
    );
  }

  if (detailQuery.isLoading) {
    return (
      <div className="polka-state-box" aria-busy="true">
        <p className="polka-auth-muted">Загружаем отправление…</p>
      </div>
    );
  }

  if (detailQuery.isError) {
    if (detailQuery.error instanceof ApiError && detailQuery.error.status === 404) {
      return (
        <section className="polka-state-box">
          <h1 className="polka-h2-sub">Отправление не найдено</h1>
          <p className="polka-auth-muted">
            Возможно, это чужое отправление или ссылка неверна.
          </p>
          <ButtonLink to="/seller/shipments" variant="soft" size="md">
            Назад к отправлениям
          </ButtonLink>
        </section>
      );
    }
    return (
      <ErrorBlock
        message={getErrorText(detailQuery.error)}
        onRetry={() => {
          void detailQuery.refetch();
        }}
      />
    );
  }

  const shipment: SellerShipmentDetail = detailQuery.data!;
  const badge = getShipmentBadge(shipment.status, shipment.order_cancelled);
  const totalMinor = shipment.items.reduce((sum, it) => sum + it.subtotal_minor, 0);

  const handleConfirmShip = async () => {
    if (shipping) return;
    setShipping(true);
    setShipError('');
    try {
      const updated = await shipSellerShipment(shipment.id);
      setConfirmOpen(false);
      queryClient.setQueryData(['seller-shipment', shipment.id], updated);
      await queryClient.invalidateQueries({ queryKey: ['seller-shipments'] });
      showToast(`Заказ ${shipment.order_id} отправлен, покупатель получит письмо`, undefined, {
        durationMs: 3600,
      });
    } catch (err) {
      setShipError(getErrorText(err));
    } finally {
      setShipping(false);
    }
  };

  return (
    <>
      <Link to="/seller/shipments" className="polka-back-link">
        Назад к отправлениям
      </Link>
      <div className="polka-seller-head">
        <div className="polka-seller-head-left">
          <h1 className="polka-h1">Заказ {shipment.order_id}</h1>
          <span className={badge.className}>{badge.label}</span>
        </div>
        {!shipment.order_cancelled && shipment.status === 'unshipped' ? (
          <Button
            type="button"
            size="lg"
            onClick={() => {
              setShipError('');
              setConfirmOpen(true);
            }}
          >
            Отметить отправленным
          </Button>
        ) : null}
      </div>

      {shipError ? (
        <div role="alert" className="polka-auth-error polka-mt-12">
          {shipError}
        </div>
      ) : null}

      <div className="polka-seller-shipment-detail-grid">
        <section className="polka-seller-shipment-detail-card">
          <h2 className="polka-h2-sub">Товары</h2>
          <div className="polka-seller-shipment-items">
            {shipment.items.map((item) => (
              <div key={item.id} className="polka-seller-shipment-item-row">
                <ShipmentThumb productId={item.product_id} title={item.product_title} />
                <div className="polka-seller-shipment-item-copy">
                  <div className="polka-seller-prod-title">{item.product_title}</div>
                  <div className="polka-seller-shipment-addr">
                    {item.quantity} шт. × {formatPrice(item.unit_price_minor, 'EUR')}
                  </div>
                </div>
                <div className="polka-seller-price-cell">
                  {formatPrice(item.subtotal_minor, 'EUR')}
                </div>
              </div>
            ))}
          </div>
          <div className="polka-seller-shipment-total-row">
            <span>Сумма товаров</span>
            <strong>{formatPrice(totalMinor, 'EUR')}</strong>
          </div>
        </section>

        <section className="polka-seller-shipment-detail-card">
          <h2 className="polka-h2-sub">Покупатель и доставка</h2>
          {shipment.order_cancelled ? (
            <p className="polka-auth-muted">
              Заказ отменён — адрес и телефон покупателя скрыты.
            </p>
          ) : (
            <BuyerInfo
              buyerId={shipment.buyer_id}
              recipientName={shipment.shipping_address?.recipient_name}
              phone={shipment.shipping_address?.phone}
              address={shipment.shipping_address}
            />
          )}
          <div className="polka-seller-shipment-dates">
            <p className="polka-profile-hint">
              Оформлено: {formatRuDateTime(shipment.created_at)}
            </p>
            {shipment.shipped_at ? (
              <p className="polka-profile-hint">
                Отправлено: {formatRuDateTime(shipment.shipped_at)}
              </p>
            ) : null}
            {shipment.delivered_at ? (
              <p className="polka-profile-hint">
                Доставлено: {formatRuDateTime(shipment.delivered_at)}
              </p>
            ) : null}
          </div>
        </section>
      </div>

      <Modal
        open={confirmOpen}
        title="Отметить посылку отправленной?"
        description={`Покупатель по заказу ${shipment.order_id} получит уведомление, что посылка в пути.`}
        cancelLabel="Отмена"
        confirmLabel="Отправил"
        busy={shipping}
        onCancel={() => {
          if (shipping) return;
          setConfirmOpen(false);
        }}
        onConfirm={() => void handleConfirmShip()}
      >
        {shipError ? (
          <div role="alert" className="polka-auth-error">
            {shipError}
          </div>
        ) : null}
      </Modal>
    </>
  );
}
