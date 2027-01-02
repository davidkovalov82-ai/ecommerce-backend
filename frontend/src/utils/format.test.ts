import { describe, expect, it } from 'vitest';
import {
  formatCentsToInput,
  formatPrice,
  formatProductDetailStock,
  formatStock,
  parseEuroToCents,
  sanitizeReturnTo,
} from './format';
import { ApiError, extractErrorCode, getUserErrorMessage } from './errors';

describe('formatPrice', () => {
  it('formats integer cents with comma decimal and euro symbol', () => {
    expect(formatPrice(8900)).toBe('89,00\u00A0€');
    expect(formatPrice(0)).toBe('0,00\u00A0€');
    expect(formatPrice(1190)).toBe('11,90\u00A0€');
    expect(formatPrice(7450)).toBe('74,50\u00A0€');
    expect(formatPrice(5)).toBe('0,05\u00A0€');
  });
});

describe('formatStock', () => {
  it('handles out of stock, low stock, and available states', () => {
    expect(formatStock(0)).toEqual({
      label: 'Нет в наличии',
      tone: 'out',
      disabled: true,
    });
    expect(formatStock(1)).toEqual({
      label: 'Осталось 1',
      tone: 'low',
      disabled: false,
    });
    expect(formatStock(5)).toEqual({
      label: 'Осталось 5',
      tone: 'low',
      disabled: false,
    });
    expect(formatStock(6)).toEqual({
      label: 'В наличии',
      tone: 'in',
      disabled: false,
    });
  });

  it('formats product detail stock with Russian plurals', () => {
    expect(formatProductDetailStock(9).label).toBe('В наличии 9 штук');
    expect(formatProductDetailStock(21).label).toBe('В наличии 21 штука');
    expect(formatProductDetailStock(24).label).toBe('В наличии 24 штуки');
  });
});

describe('sanitizeReturnTo', () => {
  it('allows safe internal paths', () => {
    expect(sanitizeReturnTo('/products/42?ref=home')).toBe('/products/42?ref=home');
    expect(sanitizeReturnTo('/profile')).toBe('/profile');
    expect(sanitizeReturnTo('/collections/sound')).toBe('/collections/sound');
  });

  it('blocks external URLs, protocol-relative URLs, backslashes, and auth pages', () => {
    expect(sanitizeReturnTo('https://evil.com/phish')).toBe('/');
    expect(sanitizeReturnTo('//evil.com')).toBe('/');
    expect(sanitizeReturnTo('/\\evil.com')).toBe('/');
    expect(sanitizeReturnTo('javascript:alert(1)')).toBe('/');
    expect(sanitizeReturnTo('/login')).toBe('/');
    expect(sanitizeReturnTo('/register')).toBe('/');
    expect(sanitizeReturnTo(null)).toBe('/');
  });
});

describe('error mapping', () => {
  it('translates known API codes without leaking raw backend messages', () => {
    const code = extractErrorCode(
      { detail: { code: 'INVALID_CREDENTIALS', message: 'raw internal english text' } },
      401,
    );
    expect(code).toBe('INVALID_CREDENTIALS');
    const err = new ApiError(401, code);
    expect(err.message).toBe('Неверный email или пароль. Проверьте данные и попробуйте снова.');
    expect(err.message).not.toContain('raw internal');
  });

  it('falls back safely on unknown codes and 429/5xx', () => {
    expect(getUserErrorMessage('SOMETHING_NEW', 429)).toContain('Слишком много запросов');
    expect(getUserErrorMessage('SOMETHING_NEW', 503)).toContain('временно недоступен');
    expect(getUserErrorMessage('SOMETHING_NEW', 400)).not.toContain('SOMETHING_NEW');
  });
});

describe('parseEuroToCents', () => {
  it('converts decimal strings without floating-point errors', () => {
    expect(parseEuroToCents('159,00')).toBe(15900);
    expect(parseEuroToCents('159.00')).toBe(15900);
    expect(parseEuroToCents('19.99')).toBe(1999);
    expect(parseEuroToCents('1.15')).toBe(115);
    expect(parseEuroToCents('2.30')).toBe(230);
    expect(parseEuroToCents('0,5')).toBe(50);
    expect(parseEuroToCents('0.01')).toBe(1);
    expect(parseEuroToCents('42')).toBe(4200);
    expect(parseEuroToCents('0')).toBe(0);
    expect(formatCentsToInput(15900)).toBe('159,00');
  });

  it('rejects malformed or overflowing values', () => {
    expect(parseEuroToCents('')).toBeNull();
    expect(parseEuroToCents('-5')).toBeNull();
    expect(parseEuroToCents('12.345')).toBeNull();
    expect(parseEuroToCents('abc')).toBeNull();
    expect(parseEuroToCents('99999999999')).toBeNull();
  });
});
