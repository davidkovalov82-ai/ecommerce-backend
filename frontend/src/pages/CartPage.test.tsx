import { afterEach, beforeEach, describe, expect, it, vi } from 'vitest';
import { cleanup, render, screen, waitFor } from '@testing-library/react';
import userEvent from '@testing-library/user-event';
import { QueryClient, QueryClientProvider } from '@tanstack/react-query';
import { MemoryRouter, Route, Routes } from 'react-router-dom';
import type { CartResponse } from '../api/cart';
import { resetAuthClientForTests } from '../api/client';
import { AuthProvider } from '../auth/AuthContext';
import { ToastProvider } from '../components/Toast';
import { CartPage } from '../pages/CartPage';

function jsonResponse(body: unknown, status = 200): Response {
  return new Response(JSON.stringify(body), {
    status,
    headers: { 'Content-Type': 'application/json' },
  });
}

function createDeferred<T>() {
  let resolve!: (value: T) => void;
  let reject!: (reason?: unknown) => void;
  const promise = new Promise<T>((res, rej) => {
    resolve = res;
    reject = rej;
  });
  return { promise, resolve, reject };
}

function renderCartPage(
  fetchImpl: (input: RequestInfo | URL, init?: RequestInit) => Promise<Response>,
) {
  const queryClient = new QueryClient({
    defaultOptions: { queries: { retry: false } },
  });
  const fetchMock = vi.fn(fetchImpl);
  vi.stubGlobal('fetch', fetchMock);

  render(
    <QueryClientProvider client={queryClient}>
      <MemoryRouter initialEntries={['/cart']}>
        <ToastProvider>
          <AuthProvider>
            <Routes>
              <Route path="/cart" element={<CartPage />} />
              <Route path="/login" element={<div>Login</div>} />
            </Routes>
          </AuthProvider>
        </ToastProvider>
      </MemoryRouter>
    </QueryClientProvider>,
  );

  return { fetchMock, queryClient };
}

const ITEM_A = {
  product_id: 1,
  title: 'Фотоаппарат',
  unit_price_minor: 1000,
  quantity: 1,
  subtotal_minor: 1000,
  available: true,
  version: 1,
};

const ITEM_B = {
  product_id: 2,
  title: 'Лампа',
  unit_price_minor: 2000,
  quantity: 1,
  subtotal_minor: 2000,
  available: true,
  version: 1,
};

describe('CartPage mutation queue', () => {
  beforeEach(() => {
    resetAuthClientForTests();
  });

  afterEach(() => {
    cleanup();
    vi.restoreAllMocks();
    resetAuthClientForTests();
  });

  it('queues DELETE after in-flight PUT, never restores deleted item, and disables checkout until queue drains', async () => {
    const user = userEvent.setup();
    const putDeferred = createDeferred<Response>();
    const deleteDeferred = createDeferred<Response>();
    const order: string[] = [];
    let currentCart: CartResponse = {
      items: [ITEM_A, ITEM_B],
      total_minor: 3000,
      currency: 'EUR',
    };

    renderCartPage(async (input, init) => {
      const url = String(input);
      const method = init?.method ?? 'GET';
      if (url === '/api/auth/refresh') return jsonResponse({ access_token: 'tok-test' });
      if (url === '/api/users/me') {
        return jsonResponse({
          id: 1,
          email: 'buyer@example.com',
          role: 'customer',
          display_name: 'Buyer',
          about: null,
          avatar: null,
          created_at: null,
        });
      }
      if (url === '/api/products/1') {
        return jsonResponse({
          id: 1,
          seller_id: 2,
          category_id: 1,
          title: ITEM_A.title,
          description: null,
          image_url: null,
          price_minor: 1000,
          currency: 'EUR',
          stock: 10,
          active: true,
          created_at: '2027-01-01T00:00:00Z',
          is_archived: false,
          archived_at: null,
        });
      }
      if (url === '/api/products/2') {
        return jsonResponse({
          id: 2,
          seller_id: 2,
          category_id: 1,
          title: ITEM_B.title,
          description: null,
          image_url: null,
          price_minor: 2000,
          currency: 'EUR',
          stock: 10,
          active: true,
          created_at: '2027-01-01T00:00:00Z',
          is_archived: false,
          archived_at: null,
        });
      }
      if (url === '/api/cart' && method === 'GET') {
        return jsonResponse(currentCart);
      }
      if (url === '/api/cart/items/1' && method === 'PUT') {
        order.push('PUT:1');
        return putDeferred.promise;
      }
      if (url === '/api/cart/items/1' && method === 'DELETE') {
        order.push('DELETE:1');
        return deleteDeferred.promise;
      }
      return jsonResponse({}, 404);
    });

    await waitFor(() => {
      expect(screen.getByText('Фотоаппарат')).toBeInTheDocument();
      expect(screen.getByText('Лампа')).toBeInTheDocument();
    });

    const checkoutBtn = screen.getByRole('button', { name: 'Оформить и оплатить' });
    expect(checkoutBtn).toBeEnabled();

    // Нажимаем «+» — PUT уходит и зависает.
    await user.click(screen.getByRole('button', { name: 'Больше: Фотоаппарат' }));
    expect(order).toEqual(['PUT:1']);
    expect(checkoutBtn).toBeDisabled();

    // Сразу нажимаем «Удалить», пока PUT ещё не ответил.
    await user.click(screen.getByRole('button', { name: 'Удалить: Фотоаппарат' }));
    expect(screen.queryByText('Фотоаппарат')).not.toBeInTheDocument();
    expect(order).toEqual(['PUT:1']);
    expect(checkoutBtn).toBeDisabled();

    // Теперь отвечает старый PUT (возвращает товар с quantity=2). Товар НЕ должен вернуться!
    currentCart = {
      items: [{ ...ITEM_A, quantity: 2, subtotal_minor: 2000 }, ITEM_B],
      total_minor: 4000,
      currency: 'EUR',
    };
    putDeferred.resolve(jsonResponse(currentCart));

    await waitFor(() => {
      expect(order).toEqual(['PUT:1', 'DELETE:1']);
    });
    expect(screen.queryByText('Фотоаппарат')).not.toBeInTheDocument();
    expect(checkoutBtn).toBeDisabled();

    // Завершаем DELETE.
    currentCart = { items: [ITEM_B], total_minor: 2000, currency: 'EUR' };
    deleteDeferred.resolve(new Response(null, { status: 204 }));

    await waitFor(() => {
      expect(checkoutBtn).toBeEnabled();
    });
    expect(screen.queryByText('Фотоаппарат')).not.toBeInTheDocument();
    expect(screen.getByText('Лампа')).toBeInTheDocument();
  });

  it('runs undo strictly after DELETE and restores previous quantity', async () => {
    const user = userEvent.setup();
    const deleteDeferred = createDeferred<Response>();
    const order: string[] = [];
    let currentCart: CartResponse = { items: [ITEM_A], total_minor: 1000, currency: 'EUR' };

    renderCartPage(async (input, init) => {
      const url = String(input);
      const method = init?.method ?? 'GET';
      if (url === '/api/auth/refresh') return jsonResponse({ access_token: 'tok-test' });
      if (url === '/api/users/me') {
        return jsonResponse({
          id: 1,
          email: 'buyer@example.com',
          role: 'customer',
          display_name: 'Buyer',
          about: null,
          avatar: null,
          created_at: null,
        });
      }
      if (url === '/api/products/1') {
        return jsonResponse({
          id: 1,
          seller_id: 2,
          category_id: 1,
          title: ITEM_A.title,
          description: null,
          image_url: null,
          price_minor: 1000,
          currency: 'EUR',
          stock: 10,
          active: true,
          created_at: '2027-01-01T00:00:00Z',
          is_archived: false,
          archived_at: null,
        });
      }
      if (url === '/api/cart' && method === 'GET') return jsonResponse(currentCart);
      if (url === '/api/cart/items/1' && method === 'DELETE') {
        order.push('DELETE:1');
        return deleteDeferred.promise;
      }
      if (url === '/api/cart/items/1' && method === 'PUT') {
        const body = JSON.parse(String(init?.body ?? '{}')) as { quantity: number };
        order.push(`PUT:1:${body.quantity}`);
        currentCart = {
          items: [{ ...ITEM_A, quantity: body.quantity, subtotal_minor: 1000 * body.quantity }],
          total_minor: 1000 * body.quantity,
          currency: 'EUR',
        };
        return jsonResponse(currentCart);
      }
      return jsonResponse({}, 404);
    });

    await waitFor(() => {
      expect(screen.getByText('Фотоаппарат')).toBeInTheDocument();
    });

    await user.click(screen.getByRole('button', { name: 'Удалить: Фотоаппарат' }));
    expect(order).toEqual(['DELETE:1']);
    const undoBtn = await screen.findByRole('button', { name: 'Вернуть' });
    await user.click(undoBtn);

    // Пока DELETE не завершился, PUT восстановления не отправляется.
    expect(order).toEqual(['DELETE:1']);

    deleteDeferred.resolve(new Response(null, { status: 204 }));
    await waitFor(() => {
      expect(order).toEqual(['DELETE:1', 'PUT:1:1']);
    });
    await waitFor(() => {
      expect(screen.getByText('Фотоаппарат')).toBeInTheDocument();
    });
  });

  it('prevents stale response for product A from overwriting newer change for product B', async () => {
    const user = userEvent.setup();
    const putADeferred = createDeferred<Response>();
    const putBDeferred = createDeferred<Response>();
    const order: string[] = [];
    const currentCart: CartResponse = {
      items: [ITEM_A, ITEM_B],
      total_minor: 3000,
      currency: 'EUR',
    };

    renderCartPage(async (input, init) => {
      const url = String(input);
      const method = init?.method ?? 'GET';
      if (url === '/api/auth/refresh') return jsonResponse({ access_token: 'tok-test' });
      if (url === '/api/users/me') {
        return jsonResponse({
          id: 1,
          email: 'buyer@example.com',
          role: 'customer',
          display_name: 'Buyer',
          about: null,
          avatar: null,
          created_at: null,
        });
      }
      if (url === '/api/products/1' || url === '/api/products/2') {
        const id = url.endsWith('/1') ? 1 : 2;
        return jsonResponse({
          id,
          seller_id: 2,
          category_id: 1,
          title: id === 1 ? ITEM_A.title : ITEM_B.title,
          description: null,
          image_url: null,
          price_minor: id === 1 ? 1000 : 2000,
          currency: 'EUR',
          stock: 10,
          active: true,
          created_at: '2027-01-01T00:00:00Z',
          is_archived: false,
          archived_at: null,
        });
      }
      if (url === '/api/cart' && method === 'GET') return jsonResponse(currentCart);
      if (url === '/api/cart/items/1' && method === 'PUT') {
        order.push('PUT:1');
        return putADeferred.promise;
      }
      if (url === '/api/cart/items/2' && method === 'PUT') {
        order.push('PUT:2');
        return putBDeferred.promise;
      }
      return jsonResponse({}, 404);
    });

    await waitFor(() => {
      expect(screen.getByText('Фотоаппарат')).toBeInTheDocument();
      expect(screen.getByText('Лампа')).toBeInTheDocument();
    });

    await user.click(screen.getByRole('button', { name: 'Больше: Фотоаппарат' }));
    await user.click(screen.getByRole('button', { name: 'Больше: Лампа' }));

    // PUT:2 не должен стартовать, пока PUT:1 в полёте.
    expect(order).toEqual(['PUT:1']);

    // Старый ответ PUT:1 не знает про qty=2 у лампы.
    putADeferred.resolve(
      jsonResponse({
        items: [{ ...ITEM_A, quantity: 2, subtotal_minor: 2000 }, ITEM_B],
        total_minor: 4000,
        currency: 'EUR',
      }),
    );

    await waitFor(() => {
      expect(order).toEqual(['PUT:1', 'PUT:2']);
    });

    const lampGroup = screen.getByRole('group', { name: 'Количество: Лампа' });
    expect(lampGroup.querySelector('.polka-qty-val')).toHaveTextContent('2');

    putBDeferred.resolve(
      jsonResponse({
        items: [
          { ...ITEM_A, quantity: 2, subtotal_minor: 2000 },
          { ...ITEM_B, quantity: 2, subtotal_minor: 4000 },
        ],
        total_minor: 6000,
        currency: 'EUR',
      }),
    );

    await waitFor(() => {
      expect(screen.getByRole('button', { name: 'Оформить и оплатить' })).toBeEnabled();
    });
    expect(lampGroup.querySelector('.polka-qty-val')).toHaveTextContent('2');
  });
});
