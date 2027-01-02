export function formatPrice(minor: number, currency = 'EUR'): string {
  const safeMinor = Number.isFinite(minor) ? Math.round(minor) : 0;
  const sign = safeMinor < 0 ? '-' : '';
  const abs = Math.abs(safeMinor);
  const whole = Math.floor(abs / 100);
  const frac = String(abs % 100).padStart(2, '0');
  const symbol = currency === 'EUR' ? '€' : currency;
  return `${sign}${whole},${frac}\u00A0${symbol}`;
}

export interface StockPresentation {
  label: string;
  tone: 'out' | 'low' | 'in';
  disabled: boolean;
}

export function formatStock(stock: number): StockPresentation {
  if (stock <= 0) {
    return { label: 'Нет в наличии', tone: 'out', disabled: true };
  }
  if (stock <= 5) {
    return { label: `Осталось ${stock}`, tone: 'low', disabled: false };
  }
  return { label: 'В наличии', tone: 'in', disabled: false };
}

function pluralPieces(n: number): string {
  const mod10 = n % 10;
  const mod100 = n % 100;
  if (mod10 === 1 && mod100 !== 11) return 'штука';
  if (mod10 >= 2 && mod10 <= 4 && (mod100 < 12 || mod100 > 14)) return 'штуки';
  return 'штук';
}

export function formatProductDetailStock(stock: number): StockPresentation {
  if (stock <= 0) {
    return { label: 'Нет в наличии', tone: 'out', disabled: true };
  }
  if (stock <= 5) {
    return { label: `Осталось ${stock}`, tone: 'low', disabled: false };
  }
  return {
    label: `В наличии ${stock} ${pluralPieces(stock)}`,
    tone: 'in',
    disabled: false,
  };
}

const AUTH_PATHS = new Set(['/login', '/register', '/forgot-password', '/reset-password']);

export function sanitizeReturnTo(raw: string | null | undefined): string {
  if (!raw) return '/';
  const trimmed = raw.trim();
  if (!trimmed.startsWith('/')) return '/';
  if (trimmed.startsWith('//')) return '/';
  if (trimmed.includes('\\')) return '/';
  for (let i = 0; i < trimmed.length; i += 1) {
    const code = trimmed.charCodeAt(i);
    if (code < 0x20 || code === 0x7f) return '/';
  }
  try {
    const parsed = new URL(trimmed, 'http://localhost');
    if (parsed.origin !== 'http://localhost') return '/';
    if (AUTH_PATHS.has(parsed.pathname)) return '/';
    return `${parsed.pathname}${parsed.search}${parsed.hash}`;
  } catch {
    return '/';
  }
}

export function passwordMeterClass(length: number): string {
  const clamped = Math.max(0, Math.min(15, length));
  const steps = [0, 7, 13, 20, 27, 33, 40, 47, 53, 60, 67, 73, 80, 87, 93, 100];
  return `pw-w-${steps[clamped] ?? 0}`;
}

export function isValidEmail(value: string): boolean {
  return /^[^\s@]+@[^\s@]+\.[^\s@]+$/.test(value.trim());
}

export function formatRuDate(iso: string): string {
  const date = new Date(iso);
  if (Number.isNaN(date.getTime())) return '';
  return new Intl.DateTimeFormat('ru-RU', {
    day: 'numeric',
    month: 'long',
  }).format(date);
}

export function formatRuDateTime(iso: string): string {
  const date = new Date(iso);
  if (Number.isNaN(date.getTime())) return '';
  return new Intl.DateTimeFormat('ru-RU', {
    day: 'numeric',
    month: 'long',
    hour: '2-digit',
    minute: '2-digit',
  }).format(date);
}

export function parsePositiveIntId(raw: string | null | undefined): number | null {
  if (!raw) return null;
  if (!/^[1-9]\d*$/.test(raw)) return null;
  const parsed = Number(raw);
  if (!Number.isSafeInteger(parsed) || parsed <= 0) return null;
  return parsed;
}

const RU_MONTHS_GENITIVE = [
  'января',
  'февраля',
  'марта',
  'апреля',
  'мая',
  'июня',
  'июля',
  'августа',
  'сентября',
  'октября',
  'ноября',
  'декабря',
] as const;

export function formatMemberSince(
  year: number | null | undefined,
  month: number | null | undefined,
): string | null {
  if (
    typeof year !== 'number' ||
    typeof month !== 'number' ||
    !Number.isInteger(year) ||
    !Number.isInteger(month) ||
    month < 1 ||
    month > 12
  ) {
    return null;
  }
  const monthName = RU_MONTHS_GENITIVE[month - 1];
  if (!monthName) return null;
  return `На Полке с ${monthName} ${year}`;
}

export function formatMemberSinceFromIso(iso: string | null | undefined): string | null {
  if (!iso) return null;
  const date = new Date(iso);
  if (Number.isNaN(date.getTime())) return null;
  return formatMemberSince(date.getUTCFullYear(), date.getUTCMonth() + 1);
}

const MAX_PRICE_MINOR = 2_147_483_647;

/** Точный перевод цены в евро (строка с запятой или точкой) в центы без float. */
export function parseEuroToCents(raw: string): number | null {
  const trimmed = raw.trim().replace(/\s+/g, '');
  if (!/^\d+([.,]\d{1,2})?$/.test(trimmed)) return null;
  const [wholePart = '0', fracPart = ''] = trimmed.split(/[.,]/);
  const whole = Number(wholePart);
  if (!Number.isSafeInteger(whole)) return null;
  const paddedFrac = fracPart.padEnd(2, '0');
  const frac = Number(paddedFrac);
  const total = whole * 100 + frac;
  if (!Number.isSafeInteger(total) || total < 0 || total > MAX_PRICE_MINOR) return null;
  return total;
}

export function formatCentsToInput(minor: number): string {
  const safe = Number.isFinite(minor) ? Math.max(0, Math.round(minor)) : 0;
  const whole = Math.floor(safe / 100);
  const frac = String(safe % 100).padStart(2, '0');
  return `${whole},${frac}`;
}

export function formatRating(avg: number): string {
  return avg.toFixed(1).replace('.', ',');
}

export function formatReviewsCount(count: number): string {
  const safe = Math.max(0, Math.floor(count));
  const mod100 = safe % 100;
  const mod10 = safe % 10;
  if (mod100 > 10 && mod100 < 15) return `${safe} отзывов`;
  if (mod10 === 1) return `${safe} отзыв`;
  if (mod10 >= 2 && mod10 <= 4) return `${safe} отзыва`;
  return `${safe} отзывов`;
}
