import { afterEach, beforeEach, describe, expect, it, vi } from 'vitest';
import { cleanup, render, screen, waitFor, within } from '@testing-library/react';
import userEvent from '@testing-library/user-event';
import { QueryClient, QueryClientProvider } from '@tanstack/react-query';
import { MemoryRouter, Route, Routes } from 'react-router-dom';
import { AuthProvider } from '../auth/AuthContext';
import { resetAuthClientForTests } from '../api/client';
import { CartProvider } from './CartContext';
import { FavoritesProvider } from './FavoritesContext';
import { Layout } from './Layout';
import { ToastProvider } from './Toast';

function jsonResponse(body: unknown, status = 200): Response {
  return new Response(JSON.stringify(body), {
    status,
    headers: { 'Content-Type': 'application/json' },
  });
}

const CATEGORIES = [
  { id: 1, name: 'Электроника' },
  { id: 2, name: 'Дом' },
  { id: 7, name: 'Музыка' },
];

function renderApp(initialPath = '/') {
  const queryClient = new QueryClient({
    defaultOptions: { queries: { retry: false } },
  });

  return render(
    <QueryClientProvider client={queryClient}>
      <MemoryRouter initialEntries={[initialPath]}>
        <ToastProvider>
          <AuthProvider>
            <FavoritesProvider>
              <CartProvider>
                <Routes>
                  <Route
                    path="*"
                    element={
                      <Layout>
                        <div>
                          <h1>Тест</h1>
                          <button type="button">Кнопка на странице</button>
                        </div>
                      </Layout>
                    }
                  />
                </Routes>
              </CartProvider>
            </FavoritesProvider>
          </AuthProvider>
        </ToastProvider>
      </MemoryRouter>
    </QueryClientProvider>,
  );
}

describe('Catalog menu in Header', () => {
  beforeEach(() => {
    resetAuthClientForTests();
    vi.stubGlobal(
      'fetch',
      vi.fn(async (input: RequestInfo | URL) => {
        const url = String(input);
        if (url.includes('/api/auth/refresh')) {
          return jsonResponse({ detail: { code: 'INVALID_REFRESH_TOKEN' } }, 401);
        }
        if (url.includes('/api/categories')) {
          return jsonResponse(CATEGORIES, 200);
        }
        if (url.includes('/api/cart')) {
          return jsonResponse({ items: [], total_minor: 0, currency: 'EUR' }, 200);
        }
        return jsonResponse({}, 404);
      }),
    );
  });

  afterEach(() => {
    cleanup();
    vi.restoreAllMocks();
    resetAuthClientForTests();
  });

  it('opens and closes catalog menu by button, backdrop, category link, all-products link, and Esc with focus return', async () => {
    const user = userEvent.setup();
    renderApp('/');

    const menu = document.getElementById('polka-catalog-menu')!;
    expect(menu).not.toBeNull();
    const headerCatalogBtn = screen
      .getAllByRole('button', { name: 'Каталог' })
      .find((el) => el.classList.contains('polka-catalog-btn'))!;

    await waitFor(() => {
      expect(menu.querySelectorAll('.polka-menu-cat')).toHaveLength(3);
    });

    // Closed menu links are not tabbable
    expect(menu).toHaveAttribute('aria-hidden', 'true');
    expect(menu).toHaveAttribute('inert');
    for (const link of menu.querySelectorAll('a')) {
      expect(link).toHaveAttribute('tabindex', '-1');
    }

    // Open via button click
    await user.click(headerCatalogBtn);
    expect(headerCatalogBtn).toHaveAttribute('aria-expanded', 'true');
    expect(menu).toHaveAttribute('aria-hidden', 'false');
    expect(menu).not.toHaveAttribute('inert');

    // Known category has subtitle and artwork; unknown category "Музыка" has no artwork or subtitle
    const domLink = within(menu).getByRole('link', { name: /Дом/ });
    expect(domLink).toHaveTextContent('Свет, мебель, зелень');
    expect(domLink.querySelector('img')).not.toBeNull();

    const musicLink = within(menu).getByRole('link', { name: 'Музыка' });
    expect(musicLink).toHaveClass('polka-tone-peach');
    expect(musicLink.querySelector('img')).toBeNull();
    expect(musicLink.querySelector('.polka-menu-cat-sub')).toBeNull();

    // Focus stays trapped inside trigger + menu when pressing Tab
    headerCatalogBtn.focus();
    const allProductsLink = within(menu).getByRole('link', { name: 'Все товары' });
    await user.tab();
    expect(menu.contains(document.activeElement)).toBe(true);
    allProductsLink.focus();
    await user.tab();
    expect(document.activeElement).toBe(headerCatalogBtn);
    await user.tab({ shift: true });
    expect(document.activeElement).toBe(allProductsLink);

    // Close via Escape -> returns focus to trigger
    await user.keyboard('{Escape}');
    expect(headerCatalogBtn).toHaveAttribute('aria-expanded', 'false');
    await waitFor(() => {
      expect(document.activeElement).toBe(headerCatalogBtn);
    });

    // Close via clicking button again
    await user.click(headerCatalogBtn);
    expect(headerCatalogBtn).toHaveAttribute('aria-expanded', 'true');
    await user.click(headerCatalogBtn);
    expect(headerCatalogBtn).toHaveAttribute('aria-expanded', 'false');

    // Close via clicking backdrop
    await user.click(headerCatalogBtn);
    expect(headerCatalogBtn).toHaveAttribute('aria-expanded', 'true');
    await user.click(screen.getByTestId('catalog-menu-backdrop'));
    expect(headerCatalogBtn).toHaveAttribute('aria-expanded', 'false');

    // Close via clicking category link
    await user.click(headerCatalogBtn);
    await user.click(within(menu).getByRole('link', { name: /Электроника/ }));
    expect(headerCatalogBtn).toHaveAttribute('aria-expanded', 'false');

    // Close via clicking "Все товары"
    await user.click(headerCatalogBtn);
    await user.click(within(menu).getByRole('link', { name: 'Все товары' }));
    expect(headerCatalogBtn).toHaveAttribute('aria-expanded', 'false');
  });
});
