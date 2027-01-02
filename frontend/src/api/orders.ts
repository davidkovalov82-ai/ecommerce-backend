import { apiFetch } from './client';

export interface ShippingAddress {
  recipient_name: string;
  phone: string;
  country_code: string;
  city: string;
  postal_code: string;
  address_line1: string;
  address_line2?: string | null;
}

export type OrderStatus =
  | 'pending_payment'
  | 'payment_processing'
  | 'paid'
  | 'refund_pending'
  | 'refunded'
  | 'delivered'
  | 'cancelled'
  | 'expired';

export type FulfillmentStatus =
  | 'unshipped'
  | 'partially_shipped'
  | 'shipped'
  | 'partially_delivered'
  | 'delivered';

export type ShipmentStatus = 'unshipped' | 'shipped' | 'delivered';

export interface OrderItem {
  id: number;
  order_id: number;
  product_id: number;
  seller_id: number | null;
  product_title: string;
  quantity: number;
  unit_price_minor: number;
  subtotal_minor: number;
}

export interface OrderShipment {
  id: number;
  order_id: number;
  seller_id: number;
  status: ShipmentStatus;
  created_at: string;
  shipped_at: string | null;
  delivered_at: string | null;
  items: OrderItem[];
}

export interface OrderSummary {
  id: number;
  status: OrderStatus;
  fulfillment_status: FulfillmentStatus;
  currency: string;
  total_minor: number;
  created_at: string;
  expires_at: string | null;
}

export interface OrderDetail {
  id: number;
  status: OrderStatus;
  fulfillment_status: FulfillmentStatus;
  currency: string;
  total_minor: number;
  created_at: string;
  expires_at: string | null;
  shipping_address: ShippingAddress | null;
  items: OrderItem[];
  shipments: OrderShipment[];
  has_payment_discrepancy: boolean;
}

export interface OrderListResponse {
  items: OrderSummary[];
  total: number;
  limit: number;
  offset: number;
}

export interface CheckoutSessionResponse {
  checkout_url: string;
  session_id: string;
}

export function createOrder(
  shippingAddress: ShippingAddress,
  idempotencyKey: string,
): Promise<OrderDetail> {
  return apiFetch<OrderDetail>('/api/orders', {
    method: 'POST',
    auth: true,
    headers: {
      'Idempotency-Key': idempotencyKey,
    },
    body: JSON.stringify({
      shipping_address: {
        recipient_name: shippingAddress.recipient_name.trim(),
        phone: shippingAddress.phone.trim(),
        country_code: shippingAddress.country_code.trim().toUpperCase(),
        city: shippingAddress.city.trim(),
        postal_code: shippingAddress.postal_code.trim(),
        address_line1: shippingAddress.address_line1.trim(),
        address_line2: shippingAddress.address_line2?.trim() || null,
      },
    }),
  });
}

export function fetchOrders(params: {
  limit?: number;
  offset?: number;
} = {}): Promise<OrderListResponse> {
  const qs = new URLSearchParams();
  if (params.limit !== undefined) qs.set('limit', String(params.limit));
  if (params.offset !== undefined) qs.set('offset', String(params.offset));
  const query = qs.toString();
  return apiFetch<OrderListResponse>(`/api/orders${query ? `?${query}` : ''}`, {
    auth: true,
  });
}

export function fetchOrder(orderId: number): Promise<OrderDetail> {
  return apiFetch<OrderDetail>(`/api/orders/${orderId}`, {
    auth: true,
  });
}

export function createCheckoutSession(
  orderId: number,
): Promise<CheckoutSessionResponse> {
  return apiFetch<CheckoutSessionResponse>(`/api/orders/${orderId}/checkout-session`, {
    method: 'POST',
    auth: true,
  });
}

export function cancelOrder(orderId: number): Promise<OrderDetail> {
  return apiFetch<OrderDetail>(`/api/orders/${orderId}/cancel`, {
    method: 'POST',
    auth: true,
  });
}

export function confirmShipmentDelivery(
  orderId: number,
  shipmentId: number,
): Promise<OrderDetail> {
  return apiFetch<OrderDetail>(
    `/api/orders/${orderId}/shipments/${shipmentId}/deliver`,
    {
      method: 'POST',
      auth: true,
    },
  );
}

export interface SellerShipmentItem {
  id: number;
  product_id: number;
  product_title: string;
  quantity: number;
  unit_price_minor: number;
  subtotal_minor: number;
}

export type SellerShipmentStatusFilter = ShipmentStatus | 'cancelled';

export interface SellerShipmentSummary {
  id: number;
  order_id: number;
  seller_id: number;
  buyer_id: number;
  status: ShipmentStatus;
  order_status: OrderStatus;
  order_cancelled: boolean;
  created_at: string;
  shipped_at: string | null;
  delivered_at: string | null;
  items_count: number;
  items: SellerShipmentItem[];
}

export interface SellerShipmentDetail {
  id: number;
  order_id: number;
  seller_id: number;
  buyer_id: number;
  status: ShipmentStatus;
  order_status: OrderStatus;
  order_cancelled: boolean;
  created_at: string;
  shipped_at: string | null;
  delivered_at: string | null;
  shipping_address: ShippingAddress | null;
  items: SellerShipmentItem[];
}

export interface SellerShipmentListResponse {
  items: SellerShipmentSummary[];
  total: number;
  limit: number;
  offset: number;
}

export function fetchSellerShipments(params: {
  limit?: number;
  offset?: number;
  status?: SellerShipmentStatusFilter;
} = {}): Promise<SellerShipmentListResponse> {
  const qs = new URLSearchParams();
  if (params.limit !== undefined) qs.set('limit', String(params.limit));
  if (params.offset !== undefined) qs.set('offset', String(params.offset));
  if (params.status) qs.set('status', params.status);
  const query = qs.toString();
  return apiFetch<SellerShipmentListResponse>(
    `/api/seller/shipments${query ? `?${query}` : ''}`,
    { auth: true },
  );
}

export function fetchSellerShipment(shipmentId: number): Promise<SellerShipmentDetail> {
  return apiFetch<SellerShipmentDetail>(`/api/seller/shipments/${shipmentId}`, {
    auth: true,
  });
}

export function shipSellerShipment(shipmentId: number): Promise<SellerShipmentDetail> {
  return apiFetch<SellerShipmentDetail>(`/api/seller/shipments/${shipmentId}/ship`, {
    method: 'POST',
    auth: true,
  });
}
