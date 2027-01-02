import { describe, expect, it } from 'vitest';
import {
  buildCheckoutFingerprint,
  CheckoutIdempotencyManager,
} from './checkoutIdempotency';

const BASE_CART = {
  currency: 'EUR',
  total_minor: 5870,
  items: [
    { product_id: 1, title: 'Чайник', quantity: 1, unit_price_minor: 3490, subtotal_minor: 3490, available: true, version: 1 },
    { product_id: 2, title: 'Кружка', quantity: 2, unit_price_minor: 1190, subtotal_minor: 2380, available: true, version: 1 },
  ],
};

const BASE_ADDRESS = {
  recipient_name: 'Анна Петрова',
  phone: '+359 888 100 200',
  country_code: 'BG',
  city: 'София',
  postal_code: '1000',
  address_line1: 'ул. Граф Игнатиев, 10',
  address_line2: '',
};

describe('CheckoutIdempotencyManager', () => {
  it('reuses key on retry with identical cart and address', () => {
    let seq = 0;
    const mgr = new CheckoutIdempotencyManager(() => `key-${++seq}`);
    const fp = buildCheckoutFingerprint(BASE_CART, BASE_ADDRESS);

    const k1 = mgr.getKeyForAttempt(fp);
    const k2 = mgr.getKeyForAttempt(fp);
    expect(k1).toBe('key-1');
    expect(k2).toBe('key-1');
  });

  it('generates a new key when address or cart changes', () => {
    let seq = 0;
    const mgr = new CheckoutIdempotencyManager(() => `key-${++seq}`);

    const k1 = mgr.getKeyForAttempt(buildCheckoutFingerprint(BASE_CART, BASE_ADDRESS));
    const k2 = mgr.getKeyForAttempt(
      buildCheckoutFingerprint(BASE_CART, { ...BASE_ADDRESS, city: 'Пловдив' }),
    );
    const k3 = mgr.getKeyForAttempt(
      buildCheckoutFingerprint(
        {
          ...BASE_CART,
          total_minor: 7060,
          items: [
            BASE_CART.items[0]!,
            { ...BASE_CART.items[1]!, quantity: 3, subtotal_minor: 3570, version: 2 },
          ],
        },
        { ...BASE_ADDRESS, city: 'Пловдив' },
      ),
    );

    expect(k1).toBe('key-1');
    expect(k2).toBe('key-2');
    expect(k3).toBe('key-3');
  });

  it('generates a new key after reset()', () => {
    let seq = 0;
    const mgr = new CheckoutIdempotencyManager(() => `key-${++seq}`);
    const fp = buildCheckoutFingerprint(BASE_CART, BASE_ADDRESS);

    expect(mgr.getKeyForAttempt(fp)).toBe('key-1');
    mgr.reset();
    expect(mgr.getKeyForAttempt(fp)).toBe('key-2');
  });
});
