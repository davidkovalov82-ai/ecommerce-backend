import { afterEach, beforeEach, describe, expect, it, vi } from 'vitest';
import { cleanup, fireEvent, render, screen, waitFor, within } from '@testing-library/react';
import userEvent from '@testing-library/user-event';
import { QueryClient, QueryClientProvider } from '@tanstack/react-query';
import { MemoryRouter, useLocation } from 'react-router-dom';
import { App } from '../App';
import { resetAuthClientForTests } from '../api/client';
import type { Product, ReviewItem } from '../api/catalog';
import type { UserProfile } from '../api/users';
import { AuthProvider } from '../auth/AuthContext';
import { CartProvider } from '../components/CartContext';
import { FavoritesProvider } from '../components/FavoritesContext';
import { ToastProvider } from '../components/Toast';
import {
  clearSearchHistory,
  getSearchHistoryKey,
  loadSearchHistory,
  removeSearchQuery,
  saveSearchQuery,
} from '../utils/searchHistory';

function jsonResponse(body: unknown, status = 200): Response {
  return new Response(JSON.stringify(body), {
    status,
    headers: { 'Content-Type': 'application/json' },
  });
}

function LocationProbe() {
  const loc = useLocation();
  return <div data-testid="loc-probe">{`${loc.pathname}${loc.search}`}</div>;
}

const BUYER: UserProfile = {
  id: 21,
  email: 'buyer@example.com',
  role: 'customer',
  status: 'active',
  display_name: 'Анна',
  about: null,
  avatar: 'camera',
  avatar_url: null,
  created_at: '2026-01-01T00:00:00Z',
};

const BASE_PRODUCT: Product = {
  id: 7,
  seller_id: 10,
  category_id: 1,
  title: 'Настольная лампа',
  description: 'Тёплый свет',
  image_url: null,
  price_minor: 4200,
  currency: 'EUR',
  stock: 5,
  active: true,
  created_at: '2026-01-01T00:00:00Z',
  is_archived: false,
  archived_at: null,
  favorites_count: 10,
  reviews_count: 1,
  rating_average: 4.0,
};

function renderApp(
  initialPath: string,
  handler: (url: string, init?: RequestInit) => Response | Promise<Response>,
) {
  const queryClient = new QueryClient({
    defaultOptions: { queries: { retry: false } },
  });
  const fetchMock = vi.fn(async (input: RequestInfo | URL, init?: RequestInit) => {
    return handler(String(input), init);
  });
  vi.stubGlobal('fetch', fetchMock);

  const utils = render(
    <QueryClientProvider client={queryClient}>
      <MemoryRouter initialEntries={[initialPath]}>
        <ToastProvider>
          <AuthProvider>
            <FavoritesProvider>
              <CartProvider>
                <App />
                <LocationProbe />
              </CartProvider>
            </FavoritesProvider>
          </AuthProvider>
        </ToastProvider>
      </MemoryRouter>
    </QueryClientProvider>,
  );

  return { ...utils, fetchMock };
}

describe('HeartButton rollback and guest redirect', () => {
  beforeEach(() => {
    resetAuthClientForTests();
    window.localStorage.clear();
  });

  afterEach(() => {
    cleanup();
    vi.unstubAllGlobals();
  });

  it('optimistically toggles heart and rolls back on API failure', async () => {
    const user = userEvent.setup();
    renderApp('/products/7', (url, init) => {
      if (url === '/api/auth/refresh') return jsonResponse({ access_token: 'tok' });
      if (url === '/api/users/me') return jsonResponse(BUYER);
      if (url === '/api/categories') return jsonResponse([]);
      if (url === '/api/cart') return jsonResponse({ items: [], total_minor: 0, currency: 'EUR' });
      if (url === '/api/users/me/favorites/ids') return jsonResponse({ product_ids: [], total: 0 });
      if (url === '/api/products/7') return jsonResponse(BASE_PRODUCT);
      if (url.startsWith('/api/products?')) return jsonResponse({ items: [], limit: 6, offset: 0 });
      if (url === '/api/products/7/reviews/me') return jsonResponse({ review: null });
      if (url.startsWith('/api/products/7/reviews')) {
        return jsonResponse({
          items: [],
          limit: 10,
          offset: 0,
          total: 0,
          rating_average: null,
          rating_counts: { '5': 0, '4': 0, '3': 0, '2': 0, '1': 0 },
        });
      }
      if (url === '/api/users/me/favorites/7' && init?.method === 'PUT') {
        return jsonResponse({ detail: { code: 'SERVER_ERROR' } }, 500);
      }
      return jsonResponse({}, 404);
    });

    const heartBtn = await screen.findByRole('button', { name: /В избранное: Настольная лампа, 10/ });
    await user.click(heartBtn);

    // After server error, heart rolls back to unpressed and count returns to 10
    await waitFor(() => {
      expect(heartBtn).toHaveAttribute('aria-pressed', 'false');
      expect(heartBtn).toHaveTextContent('10');
    });
    expect(screen.getByRole('status')).toHaveTextContent(/Сервер временно недоступен/);
  });

  it('redirects guest to /login with returnTo when clicking heart', async () => {
    const user = userEvent.setup();
    renderApp('/products/7', (url) => {
      if (url === '/api/auth/refresh') return jsonResponse({ detail: { code: 'INVALID_REFRESH_TOKEN' } }, 401);
      if (url === '/api/categories') return jsonResponse([]);
      if (url === '/api/products/7') return jsonResponse(BASE_PRODUCT);
      if (url.startsWith('/api/products?')) return jsonResponse({ items: [], limit: 6, offset: 0 });
      if (url.startsWith('/api/products/7/reviews')) {
        return jsonResponse({
          items: [],
          limit: 10,
          offset: 0,
          total: 0,
          rating_average: null,
          rating_counts: { '5': 0, '4': 0, '3': 0, '2': 0, '1': 0 },
        });
      }
      return jsonResponse({}, 404);
    });

    const heartBtn = await screen.findByRole('button', { name: /В избранное: Настольная лампа/ });
    await user.click(heartBtn);
    await waitFor(() => {
      expect(screen.getByTestId('loc-probe')).toHaveTextContent(
        '/login?returnTo=%2Fproducts%2F7',
      );
    });
  });
});

describe('ProductReviews form, emoji caret insertion, and plain text safety', () => {
  beforeEach(() => {
    resetAuthClientForTests();
  });

  afterEach(() => {
    cleanup();
    vi.unstubAllGlobals();
  });

  it('validates rating, supports emoji insertion at cursor, closes on Esc, and renders HTML as plain text', async () => {
    const user = userEvent.setup();
    let reviews: ReviewItem[] = [
      {
        id: 1,
        product_id: 7,
        author_id: 99,
        rating: 4,
        comment: '<script>alert(1)</script> Хорошая лампа',
        created_at: '2026-12-20T10:00:00Z',
        updated_at: '2026-12-20T10:00:00Z',
      },
    ];
    let myReview: ReviewItem | null = null;

    renderApp('/products/7', (url, init) => {
      const method = init?.method ?? 'GET';
      if (url === '/api/auth/refresh') return jsonResponse({ access_token: 'tok' });
      if (url === '/api/users/me') return jsonResponse(BUYER);
      if (url === '/api/categories') return jsonResponse([]);
      if (url === '/api/cart') return jsonResponse({ items: [], total_minor: 0, currency: 'EUR' });
      if (url === '/api/users/me/favorites/ids') return jsonResponse({ product_ids: [], total: 0 });
      if (url === '/api/products/7') return jsonResponse(BASE_PRODUCT);
      if (url.startsWith('/api/products?')) return jsonResponse({ items: [], limit: 6, offset: 0 });
      if (url === '/api/users/99/profile') {
        return jsonResponse({
          id: 99,
          display_name: null,
          about: null,
          avatar: 'plant',
          avatar_url: null,
          registered_year: 2026,
          registered_month: 5,
        });
      }
      if (url === '/api/users/21/profile') {
        return jsonResponse({
          id: 21,
          display_name: 'Анна',
          about: null,
          avatar: 'camera',
          avatar_url: null,
          registered_year: 2026,
          registered_month: 1,
        });
      }
      if (url === '/api/products/7/reviews/me') return jsonResponse({ review: myReview });
      if (url.startsWith('/api/products/7/reviews') && method === 'GET') {
        const avg = reviews.length
          ? reviews.reduce((s, r) => s + r.rating, 0) / reviews.length
          : null;
        return jsonResponse({
          items: reviews,
          limit: 10,
          offset: 0,
          total: reviews.length,
          rating_average: avg,
          rating_counts: { '5': reviews.filter((r) => r.rating === 5).length, '4': 1, '3': 0, '2': 0, '1': 0 },
        });
      }
      if (url === '/api/products/7/reviews' && method === 'POST') {
        const body = JSON.parse(String(init?.body ?? '{}')) as { rating: number; comment: string | null };
        const created: ReviewItem = {
          id: 2,
          product_id: 7,
          author_id: 21,
          rating: body.rating,
          comment: body.comment,
          created_at: '2027-01-02T12:00:00Z',
          updated_at: '2027-01-02T12:00:00Z',
        };
        myReview = created;
        reviews = [created, ...reviews];
        return jsonResponse(created, 201);
      }
      return jsonResponse({}, 404);
    });

    // Author without display_name renders as "Покупатель", HTML rendered verbatim as text
    await waitFor(() => {
      expect(screen.getByText('Покупатель')).toBeInTheDocument();
    });
    expect(screen.getByText('<script>alert(1)</script> Хорошая лампа')).toBeInTheDocument();
    expect(document.querySelector('#reviews script')).toBeNull();

    // Submitting without rating shows inline error
    await user.click(screen.getByRole('button', { name: 'Отправить' }));
    expect(screen.getByText('Поставьте оценку от 1 до 5 звёзд')).toBeInTheDocument();

    // Pick 5 stars via click
    const star4 = screen.getByRole('radio', { name: '4 из 5, хорошо' });
    await user.click(star4);
    expect(screen.getByText('Хорошо')).toBeInTheDocument();
    await user.keyboard('{ArrowRight}');
    expect(screen.getByText('Отлично')).toBeInTheDocument();

    // Type text, move cursor to the middle, insert emoji via picker
    const textarea = screen.getByLabelText('Комментарий') as HTMLTextAreaElement;
    await user.type(textarea, 'Привет мир');
    textarea.focus();
    textarea.setSelectionRange(6, 6);

    await user.click(screen.getByRole('button', { name: 'Смайлики' }));
    const emojiDialog = screen.getByRole('dialog', { name: 'Выбор смайлика' });
    await user.click(within(emojiDialog).getByRole('button', { name: '🔥' }));
    expect(textarea.value).toBe('Привет🔥 мир');

    // Escape closes emoji panel
    await user.keyboard('{Escape}');
    expect(screen.queryByRole('dialog', { name: 'Выбор смайлика' })).not.toBeInTheDocument();

    // Submit review
    await user.click(screen.getByRole('button', { name: 'Отправить' }));
    await waitFor(() => {
      expect(screen.getByText('Привет🔥 мир')).toBeInTheDocument();
    });
    expect(screen.getByRole('status')).toHaveTextContent('Спасибо за отзыв');
  });
});

describe('Search history utility and header dropdown', () => {
  beforeEach(() => {
    window.localStorage.clear();
    resetAuthClientForTests();
  });

  afterEach(() => {
    cleanup();
    vi.restoreAllMocks();
    vi.unstubAllGlobals();
  });

  it('keeps max 8 items per user/guest, moves repeats to top, removes one, clears all, and survives localStorage failure', () => {
    expect(getSearchHistoryKey(null)).toBe('polka:search-history:guest');
    expect(getSearchHistoryKey(5)).toBe('polka:search-history:user:5');

    for (let i = 1; i <= 10; i += 1) {
      saveSearchQuery(5, `запрос ${i}`);
    }
    expect(loadSearchHistory(5)).toHaveLength(8);
    expect(loadSearchHistory(5)[0]).toBe('запрос 10');

    // Repeat moves to top (case-insensitive)
    saveSearchQuery(5, 'Запрос 5');
    expect(loadSearchHistory(5)[0]).toBe('Запрос 5');
    expect(loadSearchHistory(5)).toHaveLength(8);

    // Guest history is isolated
    saveSearchQuery(null, 'гостевой запрос');
    expect(loadSearchHistory(null)).toEqual(['гостевой запрос']);
    expect(loadSearchHistory(5)).not.toContain('гостевой запрос');

    removeSearchQuery(5, 'запрос 9');
    expect(loadSearchHistory(5)).not.toContain('запрос 9');

    clearSearchHistory(5);
    expect(loadSearchHistory(5)).toEqual([]);

    // localStorage throws -> functions never crash
    vi.spyOn(Storage.prototype, 'getItem').mockImplementation(() => {
      throw new Error('QuotaExceeded');
    });
    vi.spyOn(Storage.prototype, 'setItem').mockImplementation(() => {
      throw new Error('QuotaExceeded');
    });
    expect(loadSearchHistory(null)).toEqual([]);
    expect(() => saveSearchQuery(null, 'лампа')).not.toThrow();
  });

  it('supports keyboard navigation, deleting single query, and clearing in Header', async () => {
    const user = userEvent.setup();
    saveSearchQuery(null, 'кружка');
    saveSearchQuery(null, 'лампа');

    renderApp('/catalog', (url) => {
      if (url === '/api/auth/refresh') return jsonResponse({ detail: { code: 'INVALID_REFRESH_TOKEN' } }, 401);
      if (url === '/api/categories') return jsonResponse([]);
      if (url.startsWith('/api/products')) return jsonResponse({ items: [], limit: 12, offset: 0 });
      return jsonResponse({}, 404);
    });

    const input = await screen.findByLabelText('Поиск товаров');
    fireEvent.focus(input);

    const region = screen.getByRole('region', { name: 'История поиска' });
    expect(within(region).getByText('Вы искали')).toBeInTheDocument();
    expect(within(region).getByRole('button', { name: 'лампа' })).toBeInTheDocument();
    expect(within(region).getByRole('button', { name: 'кружка' })).toBeInTheDocument();

    // Remove one
    await user.click(within(region).getByRole('button', { name: 'Убрать из истории: кружка' }));
    expect(within(region).queryByRole('button', { name: 'кружка' })).not.toBeInTheDocument();

    // Clear all
    await user.click(within(region).getByRole('button', { name: 'Очистить' }));
    expect(screen.queryByRole('region', { name: 'История поиска' })).not.toBeInTheDocument();
  });
});

describe('Seller delete texts', () => {
  beforeEach(() => {
    resetAuthClientForTests();
  });

  afterEach(() => {
    cleanup();
    vi.unstubAllGlobals();
  });

  it('uses Удалить, Удалённые, modal text, and toast Товар удалён instead of archive words', async () => {
    const user = userEvent.setup();
    let deleted = false;

    renderApp('/seller/products', (url, init) => {
      const method = init?.method ?? 'GET';
      if (url === '/api/auth/refresh') return jsonResponse({ access_token: 'tok' });
      if (url === '/api/users/me') return jsonResponse(BUYER);
      if (url === '/api/categories') return jsonResponse([]);
      if (url === '/api/cart') return jsonResponse({ items: [], total_minor: 0, currency: 'EUR' });
      if (url === '/api/users/me/favorites/ids') return jsonResponse({ product_ids: [], total: 0 });
      if (url.startsWith('/api/users/me/products')) {
        if (url.includes('archived=true')) {
          return jsonResponse({ items: deleted ? [{ ...BASE_PRODUCT, is_archived: true, active: false }] : [], limit: 20, offset: 0 });
        }
        return jsonResponse({ items: deleted ? [] : [BASE_PRODUCT], limit: 20, offset: 0 });
      }
      if (url === '/api/products/7' && method === 'DELETE') {
        deleted = true;
        return new Response(null, { status: 204 });
      }
      return jsonResponse({}, 404);
    });

    await waitFor(() => {
      expect(screen.getByText('Настольная лампа')).toBeInTheDocument();
    });
    expect(screen.getByRole('button', { name: 'Удалённые' })).toBeInTheDocument();
    expect(screen.queryByText(/архив/i)).not.toBeInTheDocument();

    await user.click(screen.getByRole('button', { name: 'Удалить' }));
    const dialog = screen.getByRole('dialog', { name: 'Удалить товар?' });
    expect(
      within(dialog).getByText(
        '«Настольная лампа» пропадёт из магазина, вернуть его нельзя. В старых заказах он останется.',
      ),
    ).toBeInTheDocument();
    await user.click(within(dialog).getByRole('button', { name: 'Удалить' }));

    await waitFor(() => {
      expect(screen.getByRole('status')).toHaveTextContent('Товар удалён');
    });

    await user.click(screen.getByRole('button', { name: 'Удалённые' }));
    await waitFor(() => {
      expect(screen.getByText('Удалён')).toBeInTheDocument();
    });
  });
});
