import type {
  FulfillmentStatus,
  OrderDetail,
  OrderStatus,
  OrderSummary,
  ShipmentStatus,
} from '../api/orders';

export type BadgeTone = 'yellow' | 'blue' | 'green' | 'neutral' | 'danger';

export interface StatusDisplay {
  label: string;
  tone: BadgeTone;
  description: string;
}

export const ORDER_STATUS_MAP: Record<OrderStatus, StatusDisplay> = {
  pending_payment: {
    label: 'Ждёт оплаты',
    tone: 'yellow',
    description: 'Оплатите, пока товары закреплены за вами.',
  },
  payment_processing: {
    label: 'Проверяем оплату',
    tone: 'yellow',
    description: 'Ждём подтверждение от платёжной системы.',
  },
  paid: {
    label: 'Оплачен',
    tone: 'blue',
    description: 'Продавец готовит отправку. Заказ ещё можно отменить.',
  },
  refund_pending: {
    label: 'Возвращаем деньги',
    tone: 'yellow',
    description: 'Заказ отменён, ждём подтверждение от банка.',
  },
  refunded: {
    label: 'Деньги возвращены',
    tone: 'neutral',
    description: 'Вы отменили заказ, возврат выполнен.',
  },
  delivered: {
    label: 'Доставлен',
    tone: 'green',
    description: 'Все посылки получены.',
  },
  cancelled: {
    label: 'Отменён',
    tone: 'neutral',
    description: 'Заказ отменён.',
  },
  expired: {
    label: 'Срок оплаты истёк',
    tone: 'neutral',
    description: 'Время на оплату вышло. Оформите новый заказ при необходимости.',
  },
};

export const FULFILLMENT_STATUS_MAP: Record<FulfillmentStatus, StatusDisplay> = {
  unshipped: {
    label: 'Собирают',
    tone: 'yellow',
    description: 'Продавец готовит отправку.',
  },
  partially_shipped: {
    label: 'Частично отправлен',
    tone: 'blue',
    description: 'Часть посылок уже в пути.',
  },
  shipped: {
    label: 'В пути',
    tone: 'blue',
    description: 'Все посылки отправлены.',
  },
  partially_delivered: {
    label: 'Частично доставлен',
    tone: 'blue',
    description: 'Часть посылок уже у вас.',
  },
  delivered: {
    label: 'Доставлен',
    tone: 'green',
    description: 'Все посылки получены.',
  },
};

export const SHIPMENT_STATUS_MAP: Record<ShipmentStatus, StatusDisplay> = {
  unshipped: {
    label: 'Собирают',
    tone: 'yellow',
    description: 'Продавец ещё не отправил этот товар. Мы напишем, когда отправит.',
  },
  shipped: {
    label: 'В пути',
    tone: 'blue',
    description: 'Посылка у вас? Подтвердите, чтобы закрыть её.',
  },
  delivered: {
    label: 'Доставлена',
    tone: 'green',
    description: 'Посылка получена.',
  },
};

export const PAYMENT_DISCREPANCY_NOTICE =
  'По этому заказу есть уточнение по оплате. Если деньги были списаны, мы проверим операцию и поможем с решением.';

const UNKNOWN_STATUS_DISPLAY: StatusDisplay = {
  label: 'Статус уточняется',
  tone: 'neutral',
  description: 'Мы обновляем информацию о заказе.',
};

export function getOrderDisplayStatus(
  order: Pick<OrderSummary, 'status' | 'fulfillment_status'>,
): StatusDisplay {
  if (order.status === 'paid') {
    if (order.fulfillment_status === 'partially_shipped') {
      return FULFILLMENT_STATUS_MAP.partially_shipped;
    }
    if (order.fulfillment_status === 'shipped') {
      return FULFILLMENT_STATUS_MAP.shipped;
    }
    if (order.fulfillment_status === 'partially_delivered') {
      return FULFILLMENT_STATUS_MAP.partially_delivered;
    }
    if (order.fulfillment_status === 'delivered') {
      return FULFILLMENT_STATUS_MAP.delivered;
    }
  }
  return ORDER_STATUS_MAP[order.status] ?? UNKNOWN_STATUS_DISPLAY;
}

export function getOrderStatusLabel(status: string): string {
  return (ORDER_STATUS_MAP as Record<string, StatusDisplay>)[status]?.label ?? 'Статус уточняется';
}

export function getFulfillmentStatusLabel(status: string): string {
  return (
    (FULFILLMENT_STATUS_MAP as Record<string, StatusDisplay>)[status]?.label ??
    'Статус уточняется'
  );
}

export function getShipmentStatusDisplay(status: string): StatusDisplay {
  return (
    (SHIPMENT_STATUS_MAP as Record<string, StatusDisplay>)[status] ??
    UNKNOWN_STATUS_DISPLAY
  );
}

export function canPayOrder(order: Pick<OrderSummary, 'status'>): boolean {
  return order.status === 'pending_payment';
}

export function canCancelOrder(
  order: Pick<OrderSummary, 'status' | 'fulfillment_status'>,
): boolean {
  if (order.status === 'pending_payment') return true;
  if (order.status === 'paid' && order.fulfillment_status === 'unshipped') {
    return true;
  }
  return false;
}

export function canConfirmShipmentDelivery(
  order: Pick<OrderDetail, 'status'>,
  shipmentStatus: string,
): boolean {
  return order.status === 'paid' && shipmentStatus === 'shipped';
}

export function isIntermediateOrderStatus(status: string): boolean {
  return (
    status === 'pending_payment' ||
    status === 'payment_processing' ||
    status === 'refund_pending'
  );
}

export const COUNTRY_OPTIONS = [
  { value: 'BG', label: 'Болгария' },
  { value: 'DE', label: 'Германия' },
  { value: 'GR', label: 'Греция' },
  { value: 'ES', label: 'Испания' },
  { value: 'IT', label: 'Италия' },
  { value: 'PL', label: 'Польша' },
  { value: 'RO', label: 'Румыния' },
  { value: 'FR', label: 'Франция' },
] as const;

export function getCountryName(code: string): string {
  const upper = code.trim().toUpperCase();
  const match = COUNTRY_OPTIONS.find((item) => item.value === upper);
  return match?.label ?? upper;
}
