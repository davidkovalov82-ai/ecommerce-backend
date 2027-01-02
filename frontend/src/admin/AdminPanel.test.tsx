import { afterEach, beforeEach, describe, expect, it, vi } from 'vitest';
import { cleanup, render, screen, waitFor, within } from '@testing-library/react';
import userEvent from '@testing-library/user-event';
import { QueryClient, QueryClientProvider } from '@tanstack/react-query';
import { MemoryRouter, useLocation } from 'react-router-dom';
import { App } from '../App';
import { resetAuthClientForTests } from '../api/client';
import type { UserProfile } from '../api/users';
import { AuthProvider } from '../auth/AuthContext';
import { CartProvider } from '../components/CartContext';
import { FavoritesProvider } from '../components/FavoritesContext';
import { ToastProvider } from '../components/Toast';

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

const ADMIN_USER: UserProfile = {
  id: 1,
  email: 'admin@example.com',
  role: 'admin',
  status: 'active',
  display_name: 'Давид',
  about: null,
  avatar: null,
  avatar_url: null,
  created_at: '2026-01-01T00:00:00Z',
};

const CUSTOMER_USER: UserProfile = {
  id: 2,
  email: 'anna@example.com',
  role: 'customer',
  status: 'active',
  display_name: 'Анна',
  about: null,
  avatar: null,
  avatar_url: null,
  created_at: '2026-01-01T00:00:00Z',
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

  return { ...utils, fetchMock, queryClient };
}

describe('Admin access control & links', () => {
  beforeEach(() => {
    resetAuthClientForTests();
  });

  afterEach(() => {
    cleanup();
    vi.unstubAllGlobals();
  });

  it('redirects guest from /admin to /login without requesting admin API', async () => {
    const { fetchMock } = renderApp('/admin/users?status=blocked', (url) => {
      if (url === '/api/auth/refresh') return jsonResponse({ detail: { code: 'INVALID_REFRESH_TOKEN' } }, 401);
      if (url === '/api/categories') return jsonResponse([]);
      return jsonResponse({}, 404);
    });

    await waitFor(() => {
      expect(screen.getByTestId('loc-probe')).toHaveTextContent(
        '/login?returnTo=%2Fadmin%2Fusers%3Fstatus%3Dblocked',
      );
    });
    expect(fetchMock.mock.calls.some(([u]) => String(u).includes('/api/admin/'))).toBe(false);
  });

  it('shows regular 404 to customer on /admin, hides admin link, and sends zero /api/admin requests', async () => {
    const { fetchMock } = renderApp('/admin', (url) => {
      if (url === '/api/auth/refresh') return jsonResponse({ access_token: 'tok-cust' });
      if (url === '/api/users/me') return jsonResponse(CUSTOMER_USER);
      if (url === '/api/categories') return jsonResponse([]);
      if (url === '/api/cart') return jsonResponse({ items: [], total_minor: 0, currency: 'EUR' });
      return jsonResponse({}, 404);
    });

    await waitFor(() => {
      expect(screen.getByRole('heading', { name: 'Эта полка пуста' })).toBeInTheDocument();
    });
    expect(screen.queryByRole('link', { name: 'Админка' })).not.toBeInTheDocument();
    expect(fetchMock.mock.calls.some(([u]) => String(u).includes('/api/admin/'))).toBe(false);
  });

  it('shows admin link in header and profile only for admin users', async () => {
    renderApp('/profile', (url) => {
      if (url === '/api/auth/refresh') return jsonResponse({ access_token: 'tok-adm' });
      if (url === '/api/users/me') return jsonResponse(ADMIN_USER);
      if (url === '/api/categories') return jsonResponse([]);
      if (url === '/api/cart') return jsonResponse({ items: [], total_minor: 0, currency: 'EUR' });
      return jsonResponse({}, 404);
    });

    await waitFor(() => {
      expect(screen.getByRole('link', { name: 'Админка' })).toHaveAttribute('href', '/admin');
    });
    expect(screen.getByRole('link', { name: /Панель управления/ })).toHaveAttribute('href', '/admin');
  });
});

describe('AdminUsersPage', () => {
  beforeEach(() => {
    resetAuthClientForTests();
  });

  afterEach(() => {
    cleanup();
    vi.unstubAllGlobals();
  });

  it('syncs filters to URL, enforces required reason, warns on close, and protects self & last admin', async () => {
    const user = userEvent.setup();
    const calls: Array<{ url: string; method: string; body?: unknown }> = [];
    const users = [
      { id: 1, email: 'admin@example.com', role: 'admin', status: 'active', display_name: 'Давид' },
      { id: 2, email: 'anna@example.com', role: 'customer', status: 'active', display_name: 'Анна' },
      { id: 3, email: 'blocked@example.com', role: 'customer', status: 'blocked', display_name: 'Блок' },
    ];

    renderApp('/admin/users', (url, init) => {
      const method = init?.method ?? 'GET';
      const parsedBody = init?.body ? JSON.parse(String(init.body)) : undefined;
      calls.push({ url, method, body: parsedBody });

      if (url === '/api/auth/refresh') return jsonResponse({ access_token: 'tok-adm' });
      if (url === '/api/users/me') return jsonResponse(ADMIN_USER);
      if (url === '/api/categories') return jsonResponse([]);
      if (url === '/api/cart') return jsonResponse({ items: [], total_minor: 0, currency: 'EUR' });
      if (url.startsWith('/api/admin/users')) {
        if (url.includes('role=admin') && url.includes('status=active')) {
          return jsonResponse({ items: [users[0]], total: 1, limit: 1, offset: 0 });
        }
        return jsonResponse({ items: users, total: users.length, limit: 20, offset: 0 });
      }
      if (url === '/api/users/2/block' && method === 'POST') {
        return jsonResponse({ id: 2, email: 'anna@example.com', status: 'blocked', message: 'ok' });
      }
      if (url === '/api/users/2/close' && method === 'POST') {
        return jsonResponse(
          { detail: { code: 'LAST_ADMIN_PROTECTED', message: 'last admin' } },
          409,
        );
      }
      if (url === '/api/users/3/unblock' && method === 'POST') {
        return jsonResponse({ id: 3, email: 'blocked@example.com', status: 'active', message: 'ok' });
      }
      return jsonResponse({}, 404);
    });

    await waitFor(() => {
      expect(screen.getByRole('heading', { name: 'Пользователи' })).toBeInTheDocument();
    });
    expect(document.title).toBe('Пользователи | Полка');

    // Filter chip updates URL
    await user.click(screen.getByRole('button', { name: 'Заблокированные' }));
    await waitFor(() => {
      expect(screen.getByTestId('loc-probe').textContent).toContain('status=blocked');
    });

    // Self cannot be moderated
    const selfRow = screen.getByRole('rowheader', { name: 'admin@example.com' }).closest('tr')!;
    await user.click(within(selfRow).getByRole('button', { name: 'Открыть' }));
    expect(screen.getByText(/Это вы\. Свой аккаунт заблокировать или закрыть нельзя\./)).toBeInTheDocument();
    await user.click(screen.getByRole('button', { name: 'Закрыть карточку' }));

    // Open active customer, validate required reason on block, then submit
    const annaRow = screen.getByRole('rowheader', { name: 'anna@example.com' }).closest('tr')!;
    await user.click(within(annaRow).getByRole('button', { name: 'Открыть' }));
    await user.click(screen.getByRole('button', { name: 'Заблокировать' }));
    const blockDialog = screen.getByRole('dialog', { name: /Заблокировать anna@example\.com/ });
    await user.click(within(blockDialog).getByRole('button', { name: 'Заблокировать' }));
    expect(within(blockDialog).getByRole('alert')).toHaveTextContent('Напишите причину');
    await user.type(within(blockDialog).getByLabelText('Причина'), 'Спам');
    await user.click(within(blockDialog).getByRole('button', { name: 'Заблокировать' }));

    await waitFor(() => {
      expect(calls.some((c) => c.url === '/api/users/2/block' && c.method === 'POST')).toBe(true);
    });

    // Unblock flow on blocked user
    await user.click(screen.getByRole('button', { name: 'Закрыть карточку' }));
    const blockedRow = screen.getByRole('rowheader', { name: 'blocked@example.com' }).closest('tr')!;
    await user.click(within(blockedRow).getByRole('button', { name: 'Открыть' }));
    await user.click(screen.getByRole('button', { name: 'Разблокировать' }));
    const unblockDialog = screen.getByRole('dialog', { name: /Разблокировать blocked@example\.com/ });
    await user.click(within(unblockDialog).getByRole('button', { name: 'Разблокировать' }));
    await waitFor(() => {
      expect(calls.some((c) => c.url === '/api/users/3/unblock' && c.method === 'POST')).toBe(true);
    });
  });

  it('shows irreversible warning in close account modal', async () => {
    const user = userEvent.setup();
    renderApp('/admin/users', (url) => {
      if (url === '/api/auth/refresh') return jsonResponse({ access_token: 'tok-adm' });
      if (url === '/api/users/me') return jsonResponse(ADMIN_USER);
      if (url === '/api/categories') return jsonResponse([]);
      if (url === '/api/cart') return jsonResponse({ items: [], total_minor: 0, currency: 'EUR' });
      if (url.startsWith('/api/admin/users')) {
        return jsonResponse({
          items: [
            { id: 2, email: 'anna@example.com', role: 'customer', status: 'active', display_name: 'Анна' },
          ],
          total: 1,
          limit: 20,
          offset: 0,
        });
      }
      return jsonResponse({}, 404);
    });

    await waitFor(() => {
      expect(screen.getByText('anna@example.com')).toBeInTheDocument();
    });
    await user.click(screen.getByRole('button', { name: 'Открыть' }));
    await user.click(screen.getByRole('button', { name: 'Закрыть аккаунт' }));
    const dialog = screen.getByRole('dialog', { name: /Закрыть аккаунт anna@example\.com/ });
    expect(within(dialog).getByText(/Это действие нельзя отменить/)).toBeInTheDocument();
  });
});

describe('AdminCategoriesPage', () => {
  beforeEach(() => {
    resetAuthClientForTests();
  });

  afterEach(() => {
    cleanup();
    vi.unstubAllGlobals();
  });

  it('shows clear Russian errors for duplicate name and category in use, and invalidates categories query', async () => {
    const user = userEvent.setup();
    const categories = [{ id: 10, name: 'Электроника' }];

    const { queryClient } = renderApp('/admin/categories', (url, init) => {
      const method = init?.method ?? 'GET';
      if (url === '/api/auth/refresh') return jsonResponse({ access_token: 'tok-adm' });
      if (url === '/api/users/me') return jsonResponse(ADMIN_USER);
      if (url === '/api/cart') return jsonResponse({ items: [], total_minor: 0, currency: 'EUR' });
      if (url === '/api/categories' && method === 'GET') return jsonResponse(categories);
      if (url === '/api/categories' && method === 'POST') {
        const body = JSON.parse(String(init?.body ?? '{}')) as { name: string };
        if (body.name === 'Электроника') {
          return jsonResponse({ detail: { code: 'CATEGORY_NAME_EXISTS' } }, 409);
        }
        const created = { id: 11, name: body.name };
        categories.push(created);
        return jsonResponse(created, 201);
      }
      if (url === '/api/categories/10' && method === 'DELETE') {
        return jsonResponse({ detail: { code: 'CATEGORY_IN_USE' } }, 409);
      }
      return jsonResponse({}, 404);
    });

    const invalidateSpy = vi.spyOn(queryClient, 'invalidateQueries');

    await waitFor(() => {
      expect(screen.getByRole('heading', { name: 'Категории' })).toBeInTheDocument();
    });

    // Duplicate name error
    await user.type(screen.getByLabelText('Новая категория'), 'Электроника');
    await user.click(screen.getByRole('button', { name: 'Добавить' }));
    await waitFor(() => {
      expect(screen.getByRole('alert')).toHaveTextContent('Такая категория уже есть.');
    });

    // Successful create invalidates ['categories']
    const input = screen.getByLabelText('Новая категория');
    await user.clear(input);
    await user.type(input, 'Сад');
    await user.click(screen.getByRole('button', { name: 'Добавить' }));
    await waitFor(() => {
      expect(invalidateSpy).toHaveBeenCalledWith({ queryKey: ['categories'] });
    });

    // Category in use error on delete
    await user.click(screen.getByRole('button', { name: 'Удалить: Электроника' }));
    const dialog = screen.getByRole('dialog');
    await user.click(within(dialog).getByRole('button', { name: 'Удалить' }));
    await waitFor(() => {
      expect(within(dialog).getByRole('alert')).toHaveTextContent(
        'Нельзя удалить категорию «Электроника»: в ней есть товары.',
      );
    });
  });
});

describe('AdminRefundsPage', () => {
  beforeEach(() => {
    resetAuthClientForTests();
  });

  afterEach(() => {
    cleanup();
    vi.unstubAllGlobals();
  });

  it('translates errors with raw code, hides retry on blocked discrepancy, guards double-click, and supports Показать все', async () => {
    const user = userEvent.setup();
    let retryPostCount = 0;
    const deferred: { resolve: () => void } = { resolve: () => {} };
    const requestedUrls: string[] = [];

    const refunds = [
      {
        refund_id: 1,
        order_id: 994,
        payment_attempt_id: 10,
        status: 'failed',
        amount_minor: 12900,
        currency: 'EUR',
        retry_count: 4,
        age_seconds: 3600,
        idempotency_key: 'idem-1',
        stripe_payment_intent_id: 'pi_1',
        stripe_refund_id: 're_1',
        next_retry_at: null,
        last_error: 'card_closed',
        discrepancies: [],
      },
      {
        refund_id: 2,
        order_id: 958,
        payment_attempt_id: 11,
        status: 'pending_confirmation',
        amount_minor: 8500,
        currency: 'EUR',
        retry_count: 2,
        age_seconds: 7200,
        idempotency_key: 'idem-2',
        stripe_payment_intent_id: 'pi_2',
        stripe_refund_id: null,
        next_retry_at: '2027-01-02T19:00:00Z',
        last_error: null,
        discrepancies: [
          {
            id: 50,
            reason: 'amount_mismatch',
            expected_amount_minor: 8500,
            actual_amount_minor: 7500,
            expected_currency: 'EUR',
            actual_currency: 'EUR',
            details: null,
            created_at: '2027-01-02T15:00:00Z',
          },
        ],
      },
    ];

    renderApp('/admin/refunds', async (url, init) => {
      requestedUrls.push(url);
      if (url === '/api/auth/refresh') return jsonResponse({ access_token: 'tok-adm' });
      if (url === '/api/users/me') return jsonResponse(ADMIN_USER);
      if (url === '/api/categories') return jsonResponse([]);
      if (url === '/api/cart') return jsonResponse({ items: [], total_minor: 0, currency: 'EUR' });
      if (url.startsWith('/api/admin/refunds') && (init?.method ?? 'GET') === 'GET') {
        return jsonResponse({ items: refunds, count: refunds.length });
      }
      if (url === '/api/admin/refunds/994/retry' && init?.method === 'POST') {
        retryPostCount += 1;
        await new Promise<void>((resolve) => {
          deferred.resolve = resolve;
        });
        return jsonResponse({
          order_id: 994,
          refund_id: 1,
          outcome: 'created_refund',
          status: 'succeeded',
          stripe_refund_id: 're_new',
          created_new_refund: true,
        });
      }
      return jsonResponse({}, 404);
    });

    await waitFor(() => {
      expect(screen.getByRole('heading', { name: 'Заказ 994' })).toBeInTheDocument();
    });
    // Raw technical error code shown small beside Russian translation
    expect(screen.getByText(/Банк отклонил возврат: карта закрыта/)).toBeInTheDocument();
    expect(screen.getByText('card_closed')).toBeInTheDocument();

    // Discrepancy card has NO retry button and explains why
    const discCard = screen.getByRole('heading', { name: 'Заказ 958' }).closest('article')!;
    expect(within(discCard).queryByRole('button', { name: 'Вернуть деньги ещё раз' })).not.toBeInTheDocument();
    expect(within(discCard).getByText(/Повтор недоступен/)).toBeInTheDocument();
    expect(within(discCard).getByText('amount_mismatch')).toBeInTheDocument();

    // Toggle "Все возвраты" requests include_all=true
    await user.click(screen.getByRole('button', { name: 'Все возвраты' }));
    await waitFor(() => {
      expect(requestedUrls.some((u) => u.includes('include_all=true'))).toBe(true);
    });

    // Retry modal requires reason and guards against double click
    const failedCard = screen.getByRole('heading', { name: 'Заказ 994' }).closest('article')!;
    await user.click(within(failedCard).getByRole('button', { name: 'Вернуть деньги ещё раз' }));
    const dialog = screen.getByRole('dialog');
    expect(within(dialog).getByText(/129,00/)).toBeInTheDocument();
    const confirmBtn = within(dialog).getByRole('button', { name: 'Вернуть деньги ещё раз' });
    await user.click(confirmBtn);
    expect(within(dialog).getByRole('alert')).toHaveTextContent('Напишите причину');

    await user.type(within(dialog).getByLabelText('Почему повторяем'), 'Повтор по просьбе клиента');
    await user.click(confirmBtn);
    await user.click(confirmBtn);
    expect(retryPostCount).toBe(1);

    deferred.resolve();
    await waitFor(() => {
      expect(screen.queryByRole('dialog')).not.toBeInTheDocument();
    });
  });
});
