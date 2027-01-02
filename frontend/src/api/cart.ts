import { apiFetch } from './client';

export interface CartItem {
  product_id: number;
  title: string;
  quantity: number;
  unit_price_minor: number;
  subtotal_minor: number;
  available: boolean;
  version: number;
}

export interface CartResponse {
  items: CartItem[];
  total_minor: number;
  currency: string;
}

export function fetchCart(): Promise<CartResponse> {
  return apiFetch<CartResponse>('/api/cart', { auth: true });
}

export function setCartItemQuantity(
  productId: number,
  quantity: number,
): Promise<CartResponse> {
  return apiFetch<CartResponse>(`/api/cart/items/${productId}`, {
    method: 'PUT',
    auth: true,
    body: JSON.stringify({ quantity }),
  });
}

export function removeCartItem(productId: number): Promise<void> {
  return apiFetch<void>(`/api/cart/items/${productId}`, {
    method: 'DELETE',
    auth: true,
  });
}
