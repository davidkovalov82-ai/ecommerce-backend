import { afterEach, beforeEach, describe, expect, it, vi } from 'vitest';
import { cleanup, fireEvent, render, screen, waitFor } from '@testing-library/react';
import userEvent from '@testing-library/user-event';
import { QueryClient, QueryClientProvider } from '@tanstack/react-query';
import { MemoryRouter, Route, Routes } from 'react-router-dom';
import { resetAuthClientForTests } from '../api/client';
import { AuthProvider } from '../auth/AuthContext';
import { ToastProvider } from '../components/Toast';
import { SellerProductFormPage } from '../pages/SellerProductFormPage';

function jsonResponse(body: unknown, status = 200): Response {
  return new Response(JSON.stringify(body), {
    status,
    headers: { 'Content-Type': 'application/json' },
  });
}

function renderForm(
  handlers: {
    postProduct?: (body: unknown) => Promise<Response> | Response;
    postMedia?: () => Promise<Response> | Response;
  } = {},
) {
  const queryClient = new QueryClient({
    defaultOptions: { queries: { retry: false } },
  });
  const fetchMock = vi.fn(async (input: RequestInfo | URL, init?: RequestInit) => {
    const url = String(input);
    const method = init?.method ?? 'GET';
    if (url === '/api/auth/refresh') return jsonResponse({ access_token: 'tok-seller' });
    if (url === '/api/users/me') {
      return jsonResponse({
        id: 10,
        email: 'seller@example.com',
        role: 'customer',
        display_name: 'Продавец',
        about: null,
        avatar: 'plant',
        avatar_url: null,
        created_at: '2027-01-01T00:00:00Z',
      });
    }
    if (url === '/api/categories') {
      return jsonResponse([
        { id: 1, name: 'Электроника' },
        { id: 2, name: 'Дом' },
      ]);
    }
    if (url === '/api/media' && method === 'POST') {
      if (handlers.postMedia) return handlers.postMedia();
      return jsonResponse(
        {
          id: 'c'.repeat(32),
          url: `/media/${'c'.repeat(32)}.webp`,
          content_type: 'image/webp',
          size: 2048,
          width: 800,
          height: 600,
        },
        201,
      );
    }
    if (url === '/api/products' && method === 'POST') {
      const parsed = JSON.parse(String(init?.body ?? '{}'));
      if (handlers.postProduct) return handlers.postProduct(parsed);
      return jsonResponse(
        {
          id: 99,
          seller_id: 10,
          ...parsed,
          created_at: '2027-01-02T00:00:00Z',
          is_archived: false,
          archived_at: null,
        },
        201,
      );
    }
    return jsonResponse({}, 404);
  });
  vi.stubGlobal('fetch', fetchMock);

  render(
    <QueryClientProvider client={queryClient}>
      <MemoryRouter initialEntries={['/seller/products/new']}>
        <ToastProvider>
          <AuthProvider>
            <Routes>
              <Route path="/seller/products/new" element={<SellerProductFormPage />} />
              <Route path="/seller/products" element={<div>SellerProductsList</div>} />
              <Route path="/login" element={<div>Login</div>} />
            </Routes>
          </AuthProvider>
        </ToastProvider>
      </MemoryRouter>
    </QueryClientProvider>,
  );

  return { fetchMock };
}

describe('SellerProductFormPage', () => {
  beforeEach(() => {
    resetAuthClientForTests();
  });

  afterEach(() => {
    cleanup();
    vi.restoreAllMocks();
    resetAuthClientForTests();
  });

  it('validates fields, converts euro price to integer cents, uploads photo, and guards double click', async () => {
    const user = userEvent.setup();
    let createCalls = 0;
    let capturedBody: unknown = null;
    let resolvePost!: (res: Response) => void;

    renderForm({
      postProduct: (body) => {
        createCalls += 1;
        capturedBody = body;
        return new Promise<Response>((resolve) => {
          resolvePost = resolve;
        });
      },
    });

    await waitFor(() => {
      expect(screen.getByLabelText('Название')).toBeInTheDocument();
    });

    // Пустая форма показывает ошибки валидации
    await user.click(screen.getByRole('button', { name: 'Сохранить товар' }));
    expect(screen.getByText('Добавьте название')).toBeInTheDocument();
    expect(screen.getByText('Укажите цену')).toBeInTheDocument();

    fireEvent.change(screen.getByLabelText('Название'), {
      target: { value: 'Виниловый проигрыватель' },
    });
    fireEvent.change(screen.getByLabelText('Цена, €'), {
      target: { value: '19,99' },
    });
    fireEvent.change(screen.getByLabelText('Остаток, шт.'), {
      target: { value: '4' },
    });

    // Загрузка фото
    const fileInput = screen.getByTestId('product-image-file-input');
    const file = new File([new Uint8Array([137, 80, 78, 71])], 'turntable.png', {
      type: 'image/png',
    });
    fireEvent.change(fileInput, { target: { files: [file] } });
    await waitFor(() => {
      expect(screen.getByLabelText('Ссылка на картинку')).toHaveValue(
        `/media/${'c'.repeat(32)}.webp`,
      );
    });

    // Двойное нажатие создаёт только 1 товар
    const submitBtn = screen.getByRole('button', { name: 'Сохранить товар' });
    await user.dblClick(submitBtn);
    expect(createCalls).toBe(1);
    expect(capturedBody).toEqual({
      title: 'Виниловый проигрыватель',
      description: null,
      image_url: `/media/${'c'.repeat(32)}.webp`,
      price_minor: 1999,
      currency: 'EUR',
      stock: 4,
      active: true,
      category_id: null,
    });

    resolvePost(
      jsonResponse(
        {
          id: 99,
          seller_id: 10,
          title: 'Виниловый проигрыватель',
          description: null,
          image_url: `/media/${'c'.repeat(32)}.webp`,
          price_minor: 1999,
          currency: 'EUR',
          stock: 4,
          active: true,
          category_id: null,
          created_at: '2027-01-02T00:00:00Z',
          is_archived: false,
          archived_at: null,
        },
        201,
      ),
    );
    await waitFor(() => {
      expect(screen.getByText('SellerProductsList')).toBeInTheDocument();
    });
  });

  it('preserves entered values on API failure and reports invalid upload type', async () => {
    renderForm({
      postMedia: () => jsonResponse({ detail: { code: 'MEDIA_UNSUPPORTED_TYPE' } }, 415),
      postProduct: () => jsonResponse({ detail: { code: 'SERVER_ERROR' } }, 500),
    });

    await waitFor(() => {
      expect(screen.getByLabelText('Название')).toBeInTheDocument();
    });

    const titleInput = screen.getByLabelText('Название');
    const priceInput = screen.getByLabelText('Цена, €');
    fireEvent.change(titleInput, { target: { value: 'Керамическая кружка' } });
    fireEvent.change(priceInput, { target: { value: '12,50' } });

    const fileInput = screen.getByTestId('product-image-file-input');
    const svg = new File(['<svg></svg>'], 'bad.svg', { type: 'image/svg+xml' });
    fireEvent.change(fileInput, { target: { files: [svg] } });
    await waitFor(() => {
      expect(screen.getByText('Подойдёт фото JPEG, PNG или WebP.')).toBeInTheDocument();
    });

    fireEvent.click(screen.getByRole('button', { name: 'Сохранить товар' }));
    await waitFor(() => {
      expect(screen.getByText(/Сервер временно недоступен/)).toBeInTheDocument();
    });
    expect(titleInput).toHaveValue('Керамическая кружка');
    expect(priceInput).toHaveValue('12,50');
  });
});
