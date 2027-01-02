import { afterEach, describe, expect, it, vi } from 'vitest';
import { cleanup, render, screen, waitFor } from '@testing-library/react';
import { QueryClient, QueryClientProvider } from '@tanstack/react-query';
import { MemoryRouter, Route, Routes } from 'react-router-dom';
import { resetAuthClientForTests } from '../api/client';
import { AuthProvider } from '../auth/AuthContext';
import { CartProvider } from '../components/CartContext';
import { FavoritesProvider } from '../components/FavoritesContext';
import { ToastProvider } from '../components/Toast';
import { CartPage } from '../pages/CartPage';
import { HomePage } from '../pages/HomePage';
import { NotFoundPage } from '../pages/NotFoundPage';
import { ProductPage } from '../pages/ProductPage';
import { formatPageTitle } from './usePageTitle';

function jsonResponse(body: unknown, status = 200): Response {
  return new Response(JSON.stringify(body), {
    status,
    headers: { 'Content-Type': 'application/json' },
  });
}

function renderWithRoute(path: string) {
  resetAuthClientForTests();
  const queryClient = new QueryClient({
    defaultOptions: { queries: { retry: false } },
  });
  vi.stubGlobal(
    'fetch',
    vi.fn(async (input: RequestInfo | URL) => {
      const url = String(input);
      if (url === '/api/auth/refresh') {
        return jsonResponse({ access_token: 'tok-test' });
      }
      if (url === '/api/users/me') {
        return jsonResponse({
          id: 1,
          email: 'user@example.com',
          role: 'customer',
          display_name: 'Анна',
          about: null,
          avatar: null,
          avatar_url: null,
          created_at: null,
        });
      }
      if (url === '/api/categories') return jsonResponse([]);
      if (url === '/api/cart') return jsonResponse({ items: [], total_minor: 0, currency: 'EUR' });
      if (url === '/api/users/me/favorites/ids') {
        return jsonResponse({ product_ids: [], total: 0 });
      }
      if (url.startsWith('/api/products/42/reviews/me')) {
        return jsonResponse({ review: null });
      }
      if (url.startsWith('/api/products/42/reviews')) {
        return jsonResponse({
          items: [],
          limit: 10,
          offset: 0,
          total: 0,
          rating_average: null,
          rating_counts: { '5': 0, '4': 0, '3': 0, '2': 0, '1': 0 },
        });
      }
      if (url.startsWith('/api/products/42')) {
        return jsonResponse({
          id: 42,
          seller_id: 2,
          category_id: null,
          title: 'Настольная лампа',
          description: 'Тёплый свет',
          image_url: null,
          price_minor: 5900,
          currency: 'EUR',
          stock: 5,
          active: true,
          created_at: '2026-01-01T00:00:00Z',
          is_archived: false,
          archived_at: null,
        });
      }
      if (url.startsWith('/api/products')) return jsonResponse({ items: [], limit: 10, offset: 0 });
      if (url.includes('/profile')) return jsonResponse({}, 404);
      return jsonResponse({}, 404);
    }),
  );

  render(
    <QueryClientProvider client={queryClient}>
      <MemoryRouter initialEntries={[path]}>
        <ToastProvider>
          <AuthProvider>
            <FavoritesProvider>
              <CartProvider>
                <Routes>
                  <Route path="/" element={<HomePage />} />
                  <Route path="/cart" element={<CartPage />} />
                  <Route path="/products/:id" element={<ProductPage />} />
                  <Route path="*" element={<NotFoundPage />} />
                </Routes>
              </CartProvider>
            </FavoritesProvider>
          </AuthProvider>
        </ToastProvider>
      </MemoryRouter>
    </QueryClientProvider>,
  );
}

describe('usePageTitle', () => {
  afterEach(() => {
    cleanup();
    vi.unstubAllGlobals();
  });

  it('formats page titles correctly', () => {
    expect(formatPageTitle()).toBe('Полка');
    expect(formatPageTitle('')).toBe('Полка');
    expect(formatPageTitle('Корзина')).toBe('Корзина | Полка');
  });

  it('sets HomePage title to Полка', async () => {
    renderWithRoute('/');
    await waitFor(() => {
      expect(document.title).toBe('Полка');
    });
  });

  it('sets CartPage title to Корзина | Полка', async () => {
    renderWithRoute('/cart');
    await waitFor(() => {
      expect(document.title).toBe('Корзина | Полка');
    });
  });

  it('sets ProductPage title to product title | Полка', async () => {
    renderWithRoute('/products/42');
    await waitFor(() => {
      expect(screen.getByRole('heading', { name: 'Настольная лампа' })).toBeInTheDocument();
    });
    expect(document.title).toBe('Настольная лампа | Полка');
  });

  it('sets NotFoundPage title to Страница не найдена | Полка', async () => {
    renderWithRoute('/no-such-page');
    await waitFor(() => {
      expect(document.title).toBe('Страница не найдена | Полка');
    });
  });
});
