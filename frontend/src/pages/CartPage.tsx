import { useCallback, useMemo, useRef, useState } from 'react';
import { useQueries, useQuery, useQueryClient } from '@tanstack/react-query';
import { Link, Navigate, useNavigate } from 'react-router-dom';
import {
  fetchCart,
  removeCartItem,
  setCartItemQuantity,
  type CartItem,
  type CartResponse,
} from '../api/cart';
import { fetchProduct, type Product } from '../api/catalog';
import {
  createCheckoutSession,
  createOrder,
  type ShippingAddress,
} from '../api/orders';
import { useAuth } from '../auth/AuthContext';
import { Button, ButtonLink } from '../components/Button';
import { Input } from '../components/Input';
import { ProductImage } from '../components/ProductImage';
import { Select } from '../components/Select';
import { ErrorBlock } from '../components/StateBlocks';
import { useToast } from '../components/Toast';
import { usePageTitle } from '../hooks/usePageTitle';
import {
  buildCheckoutFingerprint,
  CheckoutIdempotencyManager,
} from '../utils/checkoutIdempotency';
import { ApiError, getErrorText } from '../utils/errors';
import { formatPrice } from '../utils/format';
import { COUNTRY_OPTIONS } from '../utils/orderStatus';

type AddressFieldErrors = Partial<Record<keyof ShippingAddress, string>>;

type CartMutationAction =
  | { type: 'set'; quantity: number }
  | { type: 'remove'; title: string; previousQty: number };

const EMPTY_ADDRESS: ShippingAddress = {
  recipient_name: '',
  phone: '',
  country_code: 'BG',
  city: '',
  postal_code: '',
  address_line1: '',
  address_line2: '',
};

function validateAddress(address: ShippingAddress): AddressFieldErrors {
  const errors: AddressFieldErrors = {};
  if (!address.recipient_name.trim()) {
    errors.recipient_name = 'Укажите имя и фамилию получателя.';
  } else if (address.recipient_name.trim().length > 255) {
    errors.recipient_name = 'Слишком длинное имя (до 255 символов).';
  }

  const phone = address.phone.trim();
  if (!phone) {
    errors.phone = 'Укажите телефон для связи по доставке.';
  } else if (phone.length > 50) {
    errors.phone = 'Слишком длинный номер телефона (до 50 символов).';
  }

  if (!/^[A-Za-z]{2}$/.test(address.country_code.trim())) {
    errors.country_code = 'Выберите страну из списка.';
  }

  if (!address.city.trim()) {
    errors.city = 'Укажите город доставки.';
  } else if (address.city.trim().length > 100) {
    errors.city = 'Слишком длинное название города (до 100 символов).';
  }

  if (!address.address_line1.trim()) {
    errors.address_line1 = 'Укажите улицу и номер дома.';
  } else if (address.address_line1.trim().length > 255) {
    errors.address_line1 = 'Слишком длинный адрес (до 255 символов).';
  }

  if (!address.postal_code.trim()) {
    errors.postal_code = 'Укажите почтовый индекс.';
  } else if (address.postal_code.trim().length > 20) {
    errors.postal_code = 'Слишком длинный индекс (до 20 символов).';
  }

  if ((address.address_line2 ?? '').trim().length > 255) {
    errors.address_line2 = 'Слишком длинная строка (до 255 символов).';
  }

  return errors;
}

export function CartPage() {
  usePageTitle('Корзина');
  const { isAuthenticated, isInitializing } = useAuth();
  const { showToast } = useToast();
  const navigate = useNavigate();
  const queryClient = useQueryClient();

  const [address, setAddress] = useState<ShippingAddress>(EMPTY_ADDRESS);
  const [fieldErrors, setFieldErrors] = useState<AddressFieldErrors>({});
  const [submitError, setSubmitError] = useState('');
  const [submitting, setSubmitting] = useState(false);

  // Оптимистичное отображаемое состояние для мгновенной реакции на быстрые клики +/- и удаления.
  const [optimisticQty, setOptimisticQty] = useState<Record<number, number>>({});
  const [optimisticRemoved, setOptimisticRemoved] = useState<Set<number>>(() => new Set());
  const [lineErrors, setLineErrors] = useState<Record<number, string>>({});
  const [isQueueBusy, setIsQueueBusy] = useState(false);

  // Единая последовательная очередь изменений: для одного товара и между разными товарами
  // запросы идут строго по очереди, последнее действие побеждает, старые ответы не перезаписывают новое состояние.
  const pendingActionsRef = useRef<Map<number, CartMutationAction>>(new Map());
  const workerRunningRef = useRef(false);
  const mutationVersionRef = useRef(0);
  const submitLockRef = useRef(false);
  const idempotencyRef = useRef(new CheckoutIdempotencyManager());

  const cartQuery = useQuery({
    queryKey: ['cart'],
    queryFn: fetchCart,
    enabled: isAuthenticated,
    staleTime: 10_000,
  });

  const items = useMemo(() => cartQuery.data?.items ?? [], [cartQuery.data?.items]);

  // Дедупликация product_id, чтобы не отправлять повторные запросы в Catalog.
  const uniqueProductIds = useMemo(() => {
    const ids = new Set<number>();
    for (const item of items) {
      ids.add(item.product_id);
    }
    return Array.from(ids).sort((a, b) => a - b);
  }, [items]);

  const productQueries = useQueries({
    queries: uniqueProductIds.map((productId) => ({
      queryKey: ['product', productId],
      queryFn: () => fetchProduct(productId),
      enabled: isAuthenticated,
      staleTime: 30_000,
      retry: (failureCount: number, error: unknown) => {
        if (error instanceof ApiError && error.status === 404) return false;
        return failureCount < 1;
      },
    })),
  });

  const productMetaById = useMemo(() => {
    const map = new Map<
      number,
      { product?: Product; notFound: boolean; isError: boolean; isLoading: boolean }
    >();
    uniqueProductIds.forEach((id, idx) => {
      const q = productQueries[idx];
      const err = q?.error;
      const notFound = err instanceof ApiError && err.status === 404;
      map.set(id, {
        product: q?.data,
        notFound,
        isError: Boolean(q?.isError && !notFound),
        isLoading: Boolean(q?.isLoading),
      });
    });
    return map;
  }, [productQueries, uniqueProductIds]);

  const flushCartQueue = useCallback(async () => {
    if (workerRunningRef.current) return;
    workerRunningRef.current = true;
    setIsQueueBusy(true);
    try {
      while (pendingActionsRef.current.size > 0) {
        const nextEntry = pendingActionsRef.current.entries().next();
        if (nextEntry.done) break;
        const [productId, action] = nextEntry.value;
        pendingActionsRef.current.delete(productId);
        const actionVersion = mutationVersionRef.current;

        if (action.type === 'set') {
          try {
            const updated: CartResponse = await setCartItemQuantity(productId, action.quantity);
            if (mutationVersionRef.current === actionVersion) {
              queryClient.setQueryData(['cart'], updated);
              setOptimisticQty((prev) => {
                if (prev[productId] === undefined) return prev;
                const next = { ...prev };
                delete next[productId];
                return next;
              });
              setOptimisticRemoved((prev) => {
                if (!prev.has(productId)) return prev;
                const next = new Set(prev);
                next.delete(productId);
                return next;
              });
            }
            setLineErrors((prev) => {
              if (!prev[productId]) return prev;
              const next = { ...prev };
              delete next[productId];
              return next;
            });
          } catch (err) {
            if (!pendingActionsRef.current.has(productId) && mutationVersionRef.current === actionVersion) {
              setOptimisticQty((prev) => {
                if (prev[productId] === undefined) return prev;
                const next = { ...prev };
                delete next[productId];
                return next;
              });
              setOptimisticRemoved((prev) => {
                if (!prev.has(productId)) return prev;
                const next = new Set(prev);
                next.delete(productId);
                return next;
              });
            }
            const msg = getErrorText(err);
            setLineErrors((prev) => ({ ...prev, [productId]: msg }));
            showToast(msg);
          }
        } else {
          try {
            await removeCartItem(productId);
            if (
              !pendingActionsRef.current.has(productId) &&
              mutationVersionRef.current === actionVersion
            ) {
              queryClient.setQueryData<CartResponse>(['cart'], (prev) => {
                if (!prev) return prev;
                const filtered = prev.items.filter((it) => it.product_id !== productId);
                const total = filtered.reduce((sum, it) => sum + it.subtotal_minor, 0);
                return { ...prev, items: filtered, total_minor: total };
              });
              setOptimisticRemoved((prev) => {
                if (!prev.has(productId)) return prev;
                const next = new Set(prev);
                next.delete(productId);
                return next;
              });
              try {
                const fresh = await fetchCart();
                if (mutationVersionRef.current === actionVersion) {
                  queryClient.setQueryData(['cart'], fresh);
                }
              } catch {
                // Локальный кэш уже обновлён после успешного DELETE.
              }
            }
            setLineErrors((prev) => {
              if (!prev[productId]) return prev;
              const next = { ...prev };
              delete next[productId];
              return next;
            });
          } catch (err) {
            if (
              !pendingActionsRef.current.has(productId) &&
              mutationVersionRef.current === actionVersion
            ) {
              setOptimisticRemoved((prev) => {
                if (!prev.has(productId)) return prev;
                const next = new Set(prev);
                next.delete(productId);
                return next;
              });
            }
            showToast(getErrorText(err));
          }
        }
      }
    } finally {
      workerRunningRef.current = false;
      if (pendingActionsRef.current.size > 0) {
        void flushCartQueue();
      } else {
        setIsQueueBusy(false);
      }
    }
  }, [queryClient, showToast]);

  const enqueueCartAction = useCallback(
    (productId: number, action: CartMutationAction) => {
      mutationVersionRef.current += 1;
      void queryClient.cancelQueries({ queryKey: ['cart'] });
      pendingActionsRef.current.set(productId, action);

      if (action.type === 'set') {
        setOptimisticRemoved((prev) => {
          if (!prev.has(productId)) return prev;
          const next = new Set(prev);
          next.delete(productId);
          return next;
        });
        setOptimisticQty((prev) => ({ ...prev, [productId]: action.quantity }));
      } else {
        setOptimisticQty((prev) => {
          if (prev[productId] === undefined) return prev;
          const next = { ...prev };
          delete next[productId];
          return next;
        });
        setOptimisticRemoved((prev) => {
          const next = new Set(prev);
          next.add(productId);
          return next;
        });
      }

      setLineErrors((prev) => {
        if (!prev[productId]) return prev;
        const next = { ...prev };
        delete next[productId];
        return next;
      });
      setIsQueueBusy(true);
      void flushCartQueue();
    },
    [flushCartQueue, queryClient],
  );

  const handleAdjustQuantity = useCallback(
    (item: CartItem, delta: number) => {
      const pending = pendingActionsRef.current.get(item.product_id);
      const current =
        pending?.type === 'set'
          ? pending.quantity
          : (optimisticQty[item.product_id] ?? item.quantity);
      const meta = productMetaById.get(item.product_id);
      const maxAllowed =
        meta?.product && meta.product.stock > 0
          ? Math.min(99, meta.product.stock)
          : 99;
      const next = Math.max(1, Math.min(delta > 0 ? maxAllowed : 99, current + delta));
      if (delta > 0 && current >= maxAllowed && meta?.product && meta.product.stock < current + 1) {
        setLineErrors((prev) => ({
          ...prev,
          [item.product_id]: `На складе осталось только ${meta.product!.stock} шт.`,
        }));
        return;
      }
      if (next === current) return;
      enqueueCartAction(item.product_id, { type: 'set', quantity: next });
    },
    [enqueueCartAction, optimisticQty, productMetaById],
  );

  const handleRemoveItem = useCallback(
    (item: CartItem) => {
      const pending = pendingActionsRef.current.get(item.product_id);
      const previousQty =
        pending?.type === 'set'
          ? pending.quantity
          : (optimisticQty[item.product_id] ?? item.quantity);
      enqueueCartAction(item.product_id, {
        type: 'remove',
        title: item.title,
        previousQty,
      });
      showToast(
        `Удалено: ${item.title}`,
        {
          label: 'Вернуть',
          onClick: () => {
            enqueueCartAction(item.product_id, { type: 'set', quantity: previousQty });
          },
        },
        { durationMs: 5000 },
      );
    },
    [enqueueCartAction, optimisticQty, showToast],
  );

  const getItemIssue = useCallback(
    (item: CartItem): { message: string; blocking: boolean } | null => {
      const meta = productMetaById.get(item.product_id);
      const displayQty = optimisticQty[item.product_id] ?? item.quantity;

      if (meta?.notFound) {
        return { message: 'Товар больше недоступен. Удалите его из корзины.', blocking: true };
      }
      if (meta?.product) {
        if (!meta.product.active || meta.product.is_archived) {
          return { message: 'Товар снят с продажи. Удалите его из корзины.', blocking: true };
        }
        if (meta.product.stock <= 0) {
          return { message: 'Нет в наличии. Удалите товар, чтобы оформить заказ.', blocking: true };
        }
        if (displayQty > meta.product.stock) {
          return {
            message: `Осталось ${meta.product.stock} шт. Уменьшите количество, чтобы оформить заказ.`,
            blocking: true,
          };
        }
      }
      if (!item.available) {
        return {
          message: 'Товар недоступен или его не хватает на складе. Удалите или уменьшите количество.',
          blocking: true,
        };
      }
      return null;
    },
    [optimisticQty, productMetaById],
  );

  const visibleItems = useMemo(
    () => items.filter((item) => !optimisticRemoved.has(item.product_id)),
    [items, optimisticRemoved],
  );

  const hasBlockingIssues = useMemo(
    () => visibleItems.some((item) => Boolean(getItemIssue(item)?.blocking)),
    [getItemIssue, visibleItems],
  );

  const hasPendingUpdates = isQueueBusy;

  const updateAddressField = <K extends keyof ShippingAddress>(
    field: K,
    value: ShippingAddress[K],
  ) => {
    setAddress((prev) => ({ ...prev, [field]: value }));
    setFieldErrors((prev) => {
      if (!prev[field]) return prev;
      const next = { ...prev };
      delete next[field];
      return next;
    });
    if (submitError) setSubmitError('');
  };

  const handleCheckout = async () => {
    if (submitLockRef.current || submitting) return;
    if (!cartQuery.data || visibleItems.length === 0) {
      setSubmitError('Корзина пуста. Добавьте товар, чтобы оформить заказ.');
      return;
    }
    if (hasBlockingIssues) {
      setSubmitError('Исправьте позиции с пометкой выше, прежде чем оформлять заказ.');
      return;
    }
    if (hasPendingUpdates || workerRunningRef.current || pendingActionsRef.current.size > 0) {
      setSubmitError('Подождите секунду — обновляем количество товаров.');
      return;
    }

    const errors = validateAddress(address);
    setFieldErrors(errors);
    if (Object.keys(errors).length > 0) {
      setSubmitError('Проверьте выделенные поля адреса доставки.');
      return;
    }

    submitLockRef.current = true;
    setSubmitting(true);
    setSubmitError('');

    try {
      const fingerprint = buildCheckoutFingerprint(cartQuery.data, address);
      const idempotencyKey = idempotencyRef.current.getKeyForAttempt(fingerprint);

      const order = await createOrder(address, idempotencyKey);
      idempotencyRef.current.reset();
      await queryClient.invalidateQueries({ queryKey: ['cart'] });
      await queryClient.invalidateQueries({ queryKey: ['orders'] });
      queryClient.setQueryData(['order', order.id], order);

      try {
        const session = await createCheckoutSession(order.id);
        window.location.assign(session.checkout_url);
      } catch (payErr) {
        // Второй заказ не создаём: ведём на страницу созданного заказа с кнопкой «Оплатить».
        navigate(`/orders/${order.id}`, {
          replace: true,
          state: { paymentError: getErrorText(payErr) },
        });
      }
    } catch (err) {
      setSubmitError(getErrorText(err));
      if (
        err instanceof ApiError &&
        (err.code === 'CART_EMPTY' ||
          err.code === 'CART_PRODUCT_UNAVAILABLE' ||
          err.code === 'INSUFFICIENT_STOCK')
      ) {
        await queryClient.invalidateQueries({ queryKey: ['cart'] });
        for (const q of productQueries) {
          void q.refetch();
        }
      }
    } finally {
      submitLockRef.current = false;
      setSubmitting(false);
    }
  };

  if (isInitializing) {
    return (
      <div className="polka-state-box" aria-busy="true">
        <p className="polka-auth-muted">Загружаем корзину…</p>
      </div>
    );
  }

  if (!isAuthenticated) {
    return <Navigate to="/login?returnTo=%2Fcart" replace />;
  }

  if (cartQuery.isLoading) {
    return (
      <>
        <h1 className="polka-h1 polka-page-title">Корзина</h1>
        <div className="polka-state-box" aria-busy="true">
          <p className="polka-auth-muted">Загружаем товары…</p>
        </div>
      </>
    );
  }

  if (cartQuery.isError) {
    return (
      <>
        <h1 className="polka-h1 polka-page-title">Корзина</h1>
        <ErrorBlock
          message={getErrorText(cartQuery.error)}
          onRetry={() => {
            void cartQuery.refetch();
          }}
        />
      </>
    );
  }

  const cart = cartQuery.data;
  const displayTotalMinor = visibleItems.reduce(
    (sum, item) => sum + (optimisticQty[item.product_id] ?? item.quantity) * item.unit_price_minor,
    0,
  );
  const totalMinor = hasPendingUpdates ? displayTotalMinor : (cart?.total_minor ?? displayTotalMinor);
  const currency = cart?.currency ?? 'EUR';

  return (
    <>
      <h1 className="polka-h1 polka-page-title">Корзина</h1>

      <div className="polka-cart-layout">
        <div className="polka-cart-main">
          {visibleItems.length === 0 ? (
            <div className="polka-cart-empty">
              <p className="polka-cart-empty-text">
                В корзине пусто. Добавьте товар, чтобы оформить заказ.
              </p>
              <ButtonLink to="/catalog" size="lg">
                Открыть каталог
              </ButtonLink>
            </div>
          ) : (
            <div className="polka-cart-list">
              {visibleItems.map((item) => {
                const meta = productMetaById.get(item.product_id);
                const displayQty = optimisticQty[item.product_id] ?? item.quantity;
                const displaySubtotal = displayQty * item.unit_price_minor;
                const issue = getItemIssue(item);
                const lineErr = lineErrors[item.product_id];
                const imageUrl = meta?.product?.image_url ?? null;

                return (
                  <article
                    key={item.product_id}
                    className={[
                      'polka-cart-item',
                      issue?.blocking ? 'polka-cart-item-issue' : '',
                    ]
                      .filter(Boolean)
                      .join(' ')}
                  >
                    <Link
                      to={`/products/${item.product_id}`}
                      className="polka-cart-thumb"
                      aria-label={item.title}
                    >
                      <ProductImage
                        src={imageUrl}
                        alt={item.title}
                        className="polka-cart-thumb-img"
                      />
                    </Link>

                    <div className="polka-cart-info">
                      <Link
                        to={`/products/${item.product_id}`}
                        className="polka-cart-title"
                      >
                        {item.title}
                      </Link>
                      <div className="polka-cart-unit">
                        {formatPrice(item.unit_price_minor, currency)} за штуку
                      </div>
                      {issue ? (
                        <p className="polka-cart-warn" role="alert">
                          {issue.message}
                        </p>
                      ) : lineErr ? (
                        <p className="polka-cart-warn" role="alert">
                          {lineErr}
                        </p>
                      ) : null}
                      <button
                        type="button"
                        className="polka-cart-remove"
                        aria-label={`Удалить: ${item.title}`}
                        onClick={() => void handleRemoveItem(item)}
                      >
                        <svg
                          width="16"
                          height="17"
                          viewBox="0 0 16 17"
                          fill="none"
                          stroke="currentColor"
                          strokeWidth="1.8"
                          strokeLinecap="round"
                          strokeLinejoin="round"
                          aria-hidden="true"
                        >
                          <path d="M1 4h14M5.5 4V1.5h5V4M3 4l.8 11.5h8.4L13 4M6.5 7.5v4.5M9.5 7.5v4.5" />
                        </svg>
                        Удалить
                      </button>
                    </div>

                    <div className="polka-qty" role="group" aria-label={`Количество: ${item.title}`}>
                      <button
                        type="button"
                        className="polka-qty-btn"
                        aria-label={`Меньше: ${item.title}`}
                        disabled={displayQty <= 1}
                        onClick={() => handleAdjustQuantity(item, -1)}
                      >
                        −
                      </button>
                      <span className="polka-qty-val">{displayQty}</span>
                      <button
                        type="button"
                        className="polka-qty-btn"
                        aria-label={`Больше: ${item.title}`}
                        onClick={() => handleAdjustQuantity(item, 1)}
                      >
                        +
                      </button>
                    </div>

                    <div className="polka-cart-sum">
                      {formatPrice(displaySubtotal, currency)}
                    </div>
                  </article>
                );
              })}
            </div>
          )}

          <h2 className="polka-checkout-heading">Куда доставить</h2>
          <form
            className="polka-address-form"
            noValidate
            onSubmit={(e) => {
              e.preventDefault();
              void handleCheckout();
            }}
          >
            <div className="polka-addr-col-half">
              <Input
                id="checkout-recipient"
                label="Имя и фамилия получателя"
                autoComplete="name"
                value={address.recipient_name}
                error={fieldErrors.recipient_name}
                onChange={(e) => updateAddressField('recipient_name', e.target.value)}
              />
            </div>
            <div className="polka-addr-col-half">
              <Input
                id="checkout-phone"
                label="Телефон"
                type="tel"
                autoComplete="tel"
                value={address.phone}
                error={fieldErrors.phone}
                onChange={(e) => updateAddressField('phone', e.target.value)}
              />
            </div>
            <div className="polka-addr-col-half">
              <div className="polka-field">
                <label htmlFor="checkout-country" className="polka-label">
                  Страна
                </label>
                <Select
                  id="checkout-country"
                  labelPrefix="Страна"
                  value={address.country_code}
                  options={COUNTRY_OPTIONS}
                  fullWidth
                  invalid={Boolean(fieldErrors.country_code)}
                  describedBy={fieldErrors.country_code ? 'checkout-country-err' : undefined}
                  onChange={(val) => updateAddressField('country_code', val)}
                />
                {fieldErrors.country_code ? (
                  <p id="checkout-country-err" role="alert" className="polka-field-error">
                    {fieldErrors.country_code}
                  </p>
                ) : null}
              </div>
            </div>
            <div className="polka-addr-col-half">
              <Input
                id="checkout-city"
                label="Город"
                autoComplete="address-level2"
                value={address.city}
                error={fieldErrors.city}
                onChange={(e) => updateAddressField('city', e.target.value)}
              />
            </div>
            <div className="polka-addr-col-wide">
              <Input
                id="checkout-line1"
                label="Улица, дом"
                autoComplete="address-line1"
                value={address.address_line1}
                error={fieldErrors.address_line1}
                onChange={(e) => updateAddressField('address_line1', e.target.value)}
              />
            </div>
            <div className="polka-addr-col-narrow">
              <Input
                id="checkout-postal"
                label="Индекс"
                autoComplete="postal-code"
                value={address.postal_code}
                error={fieldErrors.postal_code}
                onChange={(e) => updateAddressField('postal_code', e.target.value)}
              />
            </div>
            <div className="polka-addr-col-full">
              <Input
                id="checkout-line2"
                label="Квартира, этаж (необязательно)"
                autoComplete="address-line2"
                value={address.address_line2 ?? ''}
                error={fieldErrors.address_line2}
                onChange={(e) => updateAddressField('address_line2', e.target.value)}
              />
            </div>
          </form>
        </div>

        <aside className="polka-summary-card">
          <div className="polka-summary-row">
            <span className="polka-summary-label">Итого</span>
            <span className="polka-summary-total">{formatPrice(totalMinor, currency)}</span>
          </div>

          {hasBlockingIssues ? (
            <div role="alert" className="polka-auth-error polka-mt-16">
              В корзине есть недоступные товары или нехватка остатка. Исправьте их перед оформлением.
            </div>
          ) : null}

          {submitError ? (
            <div role="alert" className="polka-auth-error polka-mt-16">
              {submitError}
            </div>
          ) : null}

          <Button
            type="button"
            size="lg"
            className="polka-summary-btn"
            disabled={visibleItems.length === 0 || hasBlockingIssues || hasPendingUpdates || submitting}
            onClick={() => void handleCheckout()}
          >
            {submitting ? 'Оформляем…' : 'Оформить и оплатить'}
          </Button>
          <p className="polka-summary-note">
            Откроется защищённая страница оплаты Stripe. Товары останутся за вами, пока действует время на оплату.
          </p>
        </aside>
      </div>
    </>
  );
}
