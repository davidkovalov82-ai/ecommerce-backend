import { describe, expect, it } from 'vitest';
import {
  canCancelOrder,
  canConfirmShipmentDelivery,
  canPayOrder,
  FULFILLMENT_STATUS_MAP,
  getOrderDisplayStatus,
  getShipmentStatusDisplay,
  isIntermediateOrderStatus,
  ORDER_STATUS_MAP,
} from './orderStatus';
import { getUserErrorMessage } from './errors';

describe('orderStatus helpers', () => {
  it('has Russian labels for every Order, Fulfillment, and Shipment status', () => {
    for (const entry of Object.values(ORDER_STATUS_MAP)) {
      expect(entry.label.length).toBeGreaterThan(0);
      expect(entry.description.length).toBeGreaterThan(0);
    }
    for (const entry of Object.values(FULFILLMENT_STATUS_MAP)) {
      expect(entry.label.length).toBeGreaterThan(0);
    }
    expect(getShipmentStatusDisplay('unshipped').label).toBe('Собирают');
    expect(getShipmentStatusDisplay('shipped').label).toBe('В пути');
    expect(getShipmentStatusDisplay('delivered').label).toBe('Доставлена');
    expect(ORDER_STATUS_MAP.refund_pending.label).toBe('Возвращаем деньги');
    expect(ORDER_STATUS_MAP.refunded.label).toBe('Деньги возвращены');
  });

  it('shows fulfillment status for paid orders once shipments progress', () => {
    expect(getOrderDisplayStatus({ status: 'paid', fulfillment_status: 'unshipped' }).label).toBe('Оплачен');
    expect(getOrderDisplayStatus({ status: 'paid', fulfillment_status: 'partially_shipped' }).label).toBe('Частично отправлен');
    expect(getOrderDisplayStatus({ status: 'paid', fulfillment_status: 'shipped' }).label).toBe('В пути');
    expect(getOrderDisplayStatus({ status: 'paid', fulfillment_status: 'delivered' }).label).toBe('Доставлен');
  });

  it('controls available actions strictly by status', () => {
    expect(canPayOrder({ status: 'pending_payment' })).toBe(true);
    expect(canPayOrder({ status: 'paid' })).toBe(false);
    expect(canPayOrder({ status: 'cancelled' })).toBe(false);

    expect(canCancelOrder({ status: 'pending_payment', fulfillment_status: 'unshipped' })).toBe(true);
    expect(canCancelOrder({ status: 'paid', fulfillment_status: 'unshipped' })).toBe(true);
    expect(canCancelOrder({ status: 'paid', fulfillment_status: 'partially_shipped' })).toBe(false);
    expect(canCancelOrder({ status: 'paid', fulfillment_status: 'shipped' })).toBe(false);
    expect(canCancelOrder({ status: 'refund_pending', fulfillment_status: 'unshipped' })).toBe(false);
    expect(canCancelOrder({ status: 'delivered', fulfillment_status: 'delivered' })).toBe(false);

    expect(canConfirmShipmentDelivery({ status: 'paid' }, 'shipped')).toBe(true);
    expect(canConfirmShipmentDelivery({ status: 'paid' }, 'unshipped')).toBe(false);
    expect(canConfirmShipmentDelivery({ status: 'paid' }, 'delivered')).toBe(false);
    expect(canConfirmShipmentDelivery({ status: 'refunded' }, 'shipped')).toBe(false);

    expect(isIntermediateOrderStatus('pending_payment')).toBe(true);
    expect(isIntermediateOrderStatus('payment_processing')).toBe(true);
    expect(isIntermediateOrderStatus('refund_pending')).toBe(true);
    expect(isIntermediateOrderStatus('paid')).toBe(false);
    expect(isIntermediateOrderStatus('refunded')).toBe(false);
  });

  it('provides friendly Russian messages for checkout and payment errors', () => {
    expect(getUserErrorMessage('CART_EMPTY')).toContain('пуста');
    expect(getUserErrorMessage('CART_PRODUCT_UNAVAILABLE')).toContain('недоступен');
    expect(getUserErrorMessage('INSUFFICIENT_STOCK')).toContain('Недостаточно');
    expect(getUserErrorMessage('PAYMENTS_NOT_CONFIGURED')).toContain('не настроена');
    expect(getUserErrorMessage('PAYMENT_GATEWAY_ERROR')).toContain('Заказ сохранён');
  });
});
