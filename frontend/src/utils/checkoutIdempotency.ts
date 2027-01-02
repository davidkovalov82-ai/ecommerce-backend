import type { CartResponse } from '../api/cart';
import type { ShippingAddress } from '../api/orders';

export function buildCheckoutFingerprint(
  cart: Pick<CartResponse, 'items' | 'total_minor' | 'currency'>,
  address: ShippingAddress,
): string {
  const itemsKey = [...cart.items]
    .sort((a, b) => a.product_id - b.product_id)
    .map((item) => `${item.product_id}:${item.quantity}:${item.version}:${item.unit_price_minor}`)
    .join('|');

  const addressKey = [
    address.recipient_name.trim(),
    address.phone.trim(),
    address.country_code.trim().toUpperCase(),
    address.city.trim(),
    address.postal_code.trim(),
    address.address_line1.trim(),
    address.address_line2?.trim() ?? '',
  ].join('\u001F');

  return `${cart.currency}:${cart.total_minor}:${itemsKey}#${addressKey}`;
}

export function generateUuid(): string {
  if (typeof crypto !== 'undefined' && typeof crypto.randomUUID === 'function') {
    return crypto.randomUUID();
  }
  const bytes = new Uint8Array(16);
  if (typeof crypto !== 'undefined' && typeof crypto.getRandomValues === 'function') {
    crypto.getRandomValues(bytes);
  } else {
    for (let i = 0; i < 16; i += 1) {
      bytes[i] = Math.floor(Math.random() * 256);
    }
  }
  bytes[6] = ((bytes[6] ?? 0) & 0x0f) | 0x40;
  bytes[8] = ((bytes[8] ?? 0) & 0x3f) | 0x80;
  const hex = Array.from(bytes, (b) => b.toString(16).padStart(2, '0')).join('');
  return `${hex.slice(0, 8)}-${hex.slice(8, 12)}-${hex.slice(12, 16)}-${hex.slice(16, 20)}-${hex.slice(20)}`;
}

export class CheckoutIdempotencyManager {
  private lastFingerprint: string | null = null;
  private lastKey: string | null = null;
  private readonly keyFactory: () => string;

  constructor(keyFactory: () => string = generateUuid) {
    this.keyFactory = keyFactory;
  }

  getKeyForAttempt(fingerprint: string): string {
    if (this.lastFingerprint === fingerprint && this.lastKey) {
      return this.lastKey;
    }
    this.lastFingerprint = fingerprint;
    this.lastKey = this.keyFactory();
    return this.lastKey;
  }

  reset(): void {
    this.lastFingerprint = null;
    this.lastKey = null;
  }
}
