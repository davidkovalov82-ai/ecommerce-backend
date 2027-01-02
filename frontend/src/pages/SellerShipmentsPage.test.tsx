import { afterEach, beforeEach, describe, expect, it, vi } from 'vitest';
import { cleanup, render, screen, waitFor, within } from '@testing-library/react';
import userEvent from '@testing-library/user-event';
import { QueryClient, QueryClientProvider } from '@tanstack/react-query';
import { MemoryRouter, Route, Routes } from 'react-router-dom';
import { resetAuthClientForTests } from '../api/client';
import { AuthProvider } from '../auth/AuthContext';
import { ToastProvider } from '../components/Toast';
import { SellerShipmentsPage } from './SellerShipmentsPage';

function jsonResponse(body: unknown, status = 200): Response {
  return new Response(JSON.stringify(body), {
    status,
    headers: { 'Content-Type': 'application/json' },
  });
}

describe('SellerShipmentsPage', () => {
  beforeEach(() => {
    resetAuthClientForTests();
  });

  afterEach(() => {
    cleanup();
    vi.unstubAllGlobals();
  });

  it('renders country name, hides PII/action for cancelled orders, and filters server-side', async () => {
    const user = userEvent.setup();
    const calls: string[] = [];

    const shipments = [
      {
        id: 1,
        order_id: 101,
        seller_id: 5,
        buyer_id: 7,
        status: 'unshipped',
        order_status: 'paid',
        order_cancelled: false,
        created_at: '2027-01-01T10:00:00Z',
        shipped_at: null,
        delivered_at: null,
        items_count: 1,
        items: [
          {
            id: 1,
            product_id: 55,
            product_title: 'Плёночный фотоаппарат',
            quantity: 1,
            unit_price_minor: 5000,
            subtotal_minor: 5000,
          },
        ],
      },
      {
        id: 2,
        order_id: 102,
        seller_id: 5,
        buyer_id: 8,
        status: 'unshipped',
        order_status: 'refunded',
        order_cancelled: true,
        created_at: '2027-01-01T09:00:00Z',
        shipped_at: null,
        delivered_at: null,
        items_count: 1,
        items: [
          {
            id: 2,
            product_id: 56,
            product_title: 'Отменённый товар',
            quantity: 1,
            unit_price_minor: 3000,
            subtotal_minor: 3000,
          },
        ],
      },
    ];

    vi.stubGlobal(
      'fetch',
      vi.fn(async (input: RequestInfo | URL) => {
        const url = String(input);
        calls.push(url);
        if (url === '/api/auth/refresh') return jsonResponse({ access_token: 'tok-seller' });
        if (url === '/api/users/me') {
          return jsonResponse({
            id: 5,
            email: 'seller@example.com',
            role: 'customer',
            display_name: 'Продавец',
            about: null,
            avatar: null,
            avatar_url: null,
            created_at: null,
          });
        }
        if (url.startsWith('/api/seller/shipments?')) {
          return jsonResponse({ items: shipments, total: shipments.length, limit: 20, offset: 0 });
        }
        if (url === '/api/seller/shipments/1') {
          return jsonResponse({
            ...shipments[0],
            shipping_address: {
              recipient_name: 'Мария Иванова',
              phone: '+359 887 555 010',
              country_code: 'BG',
              city: 'Пловдив',
              postal_code: '4000',
              address_line1: 'ул. Ивана Вазова, 24',
              address_line2: null,
            },
          });
        }
        if (url.startsWith('/api/products/')) {
          return jsonResponse({
            id: 55,
            seller_id: 5,
            category_id: 1,
            title: 'Плёночный фотоаппарат',
            description: null,
            image_url: null,
            price_minor: 5000,
            currency: 'EUR',
            stock: 5,
            active: true,
            created_at: '2026-01-01T00:00:00Z',
            is_archived: false,
            archived_at: null,
          });
        }
        if (url === '/api/users/7/profile') {
          return jsonResponse({
            id: 7,
            display_name: 'Мария Иванова',
            about: null,
            avatar: null,
            avatar_url: null,
            registered_year: 2026,
            registered_month: 1,
          });
        }
        return jsonResponse({}, 404);
      }),
    );

    const queryClient = new QueryClient({
      defaultOptions: { queries: { retry: false } },
    });

    render(
      <QueryClientProvider client={queryClient}>
        <MemoryRouter initialEntries={['/seller/shipments']}>
          <ToastProvider>
            <AuthProvider>
              <Routes>
                <Route path="/seller/shipments" element={<SellerShipmentsPage />} />
              </Routes>
            </AuthProvider>
          </ToastProvider>
        </MemoryRouter>
      </QueryClientProvider>,
    );

    await waitFor(() => {
      expect(screen.getByText(/Болгария/)).toBeInTheDocument();
    });
    expect(screen.queryByText(/, BG,/)).not.toBeInTheDocument();

    // Cancelled shipment has badge, no address/phone/ship button, and did NOT request detail
    const cancelledCard = screen.getByText('Отменённый товар').closest('article')!;
    expect(within(cancelledCard).getByText('Заказ отменён')).toBeInTheDocument();
    expect(within(cancelledCard).queryByRole('button', { name: 'Отметить отправленным' })).not.toBeInTheDocument();
    expect(within(cancelledCard).getByText(/адрес и телефон покупателя скрыты/i)).toBeInTheDocument();
    expect(calls.includes('/api/seller/shipments/2')).toBe(false);

    // Tab clicks pass server-side status query parameter
    await user.click(screen.getByRole('button', { name: 'Ждут отправки' }));
    await waitFor(() => {
      expect(calls.some((u) => u.includes('/api/seller/shipments?') && u.includes('status=unshipped'))).toBe(true);
    });
  });
});
