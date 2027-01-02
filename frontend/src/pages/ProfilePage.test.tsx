import { afterEach, beforeEach, describe, expect, it, vi } from 'vitest';
import { cleanup, fireEvent, render, screen, waitFor } from '@testing-library/react';
import userEvent from '@testing-library/user-event';
import { QueryClient, QueryClientProvider } from '@tanstack/react-query';
import { MemoryRouter, Route, Routes } from 'react-router-dom';
import { resetAuthClientForTests } from '../api/client';
import type { UserProfile } from '../api/users';
import { AuthProvider } from '../auth/AuthContext';
import { ProfilePage } from '../pages/ProfilePage';
import { ToastProvider } from '../components/Toast';

function jsonResponse(body: unknown, status = 200): Response {
  return new Response(JSON.stringify(body), {
    status,
    headers: { 'Content-Type': 'application/json' },
  });
}

function renderProfile(
  initialUser: UserProfile,
  patchHandler?: (body: unknown) => Response,
  mediaHandler?: () => Response,
) {
  const queryClient = new QueryClient({
    defaultOptions: { queries: { retry: false } },
  });

  const fetchMock = vi.fn(async (input: RequestInfo | URL, init?: RequestInit) => {
    const url = String(input);
    const method = init?.method ?? 'GET';
    if (url === '/api/auth/refresh') {
      return jsonResponse({ access_token: 'tok-test' }, 200);
    }
    if (url === '/api/users/me' && method === 'GET') {
      return jsonResponse(initialUser, 200);
    }
    if (url === '/api/users/me' && method === 'PATCH') {
      const parsed = JSON.parse(String(init?.body ?? '{}'));
      if (patchHandler) return patchHandler(parsed);
      return jsonResponse({ ...initialUser, ...parsed }, 200);
    }
    if (url === '/api/media' && method === 'POST') {
      if (mediaHandler) return mediaHandler();
      return jsonResponse(
        {
          id: 'a'.repeat(32),
          url: `/media/${'a'.repeat(32)}.webp`,
          content_type: 'image/webp',
          size: 1234,
          width: 400,
          height: 400,
        },
        201,
      );
    }
    return jsonResponse({}, 404);
  });
  vi.stubGlobal('fetch', fetchMock);

  render(
    <QueryClientProvider client={queryClient}>
      <MemoryRouter initialEntries={['/profile']}>
        <ToastProvider>
          <AuthProvider>
            <Routes>
              <Route path="/profile" element={<ProfilePage />} />
              <Route path="/login" element={<div>Login</div>} />
            </Routes>
          </AuthProvider>
        </ToastProvider>
      </MemoryRouter>
    </QueryClientProvider>,
  );

  return { fetchMock };
}

describe('ProfilePage', () => {
  beforeEach(() => {
    resetAuthClientForTests();
  });

  afterEach(() => {
    cleanup();
    vi.restoreAllMocks();
    resetAuthClientForTests();
  });

  it('shows default plant avatar, hides member-since when created_at is null, and exposes upload controls', async () => {
    renderProfile({
      id: 1,
      email: 'legacy@example.com',
      role: 'customer',
      display_name: null,
      about: null,
      avatar: null,
      avatar_url: null,
      created_at: null,
    });

    await waitFor(() => {
      expect(screen.getByRole('heading', { name: 'Без имени' })).toBeInTheDocument();
    });

    expect(screen.queryByText(/На Полке с/)).not.toBeInTheDocument();
    expect(screen.getByRole('button', { name: 'Загрузить своё' })).toBeInTheDocument();
    expect(screen.getByText('Сменить')).toBeInTheDocument();
    expect(screen.queryByRole('button', { name: 'Убрать фото' })).not.toBeInTheDocument();
    expect(screen.queryByText(/продавцы/)).not.toBeInTheDocument();
    expect(screen.getByText('Его видят на странице ваших товаров')).toBeInTheDocument();

    const plantBtn = screen.getByRole('button', { name: 'Картинка: фикус' });
    expect(plantBtn).toHaveAttribute('aria-pressed', 'true');
    expect(screen.getByTestId('about-counter')).toHaveTextContent('0 из 300');
  });

  it('uploads custom photo, clears it on preset select or remove button, and handles upload errors', async () => {
    const user = userEvent.setup();
    let failUpload = false;
    const { fetchMock } = renderProfile(
      {
        id: 4,
        email: 'photo@example.com',
        role: 'customer',
        display_name: 'Анна',
        about: null,
        avatar: 'plant',
        avatar_url: null,
        created_at: '2027-01-02T10:00:00Z',
      },
      undefined,
      () =>
        failUpload
          ? jsonResponse({ detail: { code: 'MEDIA_UNSUPPORTED_TYPE' } }, 415)
          : jsonResponse(
              {
                id: 'b'.repeat(32),
                url: `/media/${'b'.repeat(32)}.webp`,
                content_type: 'image/webp',
                size: 512,
                width: 300,
                height: 300,
              },
              201,
            ),
    );

    await waitFor(() => {
      expect(screen.getByRole('button', { name: 'Загрузить своё' })).toBeInTheDocument();
    });

    const fileInput = screen.getByTestId('profile-avatar-file-input');
    const goodFile = new File([new Uint8Array([1, 2, 3])], 'avatar.png', {
      type: 'image/png',
    });
    await user.upload(fileInput, goodFile);

    await waitFor(() => {
      expect(screen.getByRole('button', { name: 'Убрать фото' })).toBeInTheDocument();
    });

    await user.click(screen.getByRole('button', { name: 'Сохранить' }));
    await waitFor(() => {
      expect(screen.getByText('Профиль сохранён')).toBeInTheDocument();
    });
    const patchCall = fetchMock.mock.calls.find(
      ([url, init]) => String(url) === '/api/users/me' && init?.method === 'PATCH',
    );
    expect(JSON.parse(String(patchCall?.[1]?.body))).toMatchObject({
      avatar: 'plant',
      avatar_url: `/media/${'b'.repeat(32)}.webp`,
    });

    // Выбор рисунка убирает фото
    await user.click(screen.getByRole('button', { name: 'Картинка: фотоаппарат' }));
    expect(screen.queryByRole('button', { name: 'Убрать фото' })).not.toBeInTheDocument();

    // Ошибка загрузки показывается пользователю
    failUpload = true;
    fireEvent.change(fileInput, { target: { files: [goodFile] } });
    await waitFor(() => {
      expect(screen.getByRole('alert')).toHaveTextContent('JPEG, PNG или WebP');
    });
  });

  it('updates live preview, counter, renders plain text safely, and saves profile', async () => {
    const user = userEvent.setup();
    const { fetchMock } = renderProfile({
      id: 2,
      email: 'anna@example.com',
      role: 'customer',
      display_name: 'Анна',
      about: 'Привет',
      avatar: 'plant',
      avatar_url: null,
      created_at: '2027-01-02T10:00:00Z',
    });

    await waitFor(() => {
      expect(screen.getByText('На Полке с января 2027')).toBeInTheDocument();
    });

    expect(screen.getByTestId('about-counter')).toHaveTextContent('6 из 300');

    await user.click(screen.getByRole('button', { name: 'Картинка: фотоаппарат' }));
    expect(screen.getByRole('button', { name: 'Картинка: фотоаппарат' })).toHaveAttribute(
      'aria-pressed',
      'true',
    );

    const nameInput = screen.getByLabelText('Имя');
    const aboutInput = screen.getByLabelText('Про себя');
    fireEvent.change(nameInput, { target: { value: 'Ольга' } });
    fireEvent.change(aboutInput, { target: { value: '<b>Тест</b> без HTML!' } });

    expect(screen.getByTestId('about-counter')).toHaveTextContent('21 из 300');
    const preview = screen.getByTestId('profile-preview');
    expect(preview).toHaveTextContent('Ольга');
    expect(preview).toHaveTextContent('<b>Тест</b> без HTML!');
    expect(preview.querySelector('b.polka-seller-name')?.textContent).toBe('Ольга');
    expect(preview.querySelector('.polka-seller-about b')).toBeNull();

    await user.click(screen.getByRole('button', { name: 'Сохранить' }));

    await waitFor(() => {
      expect(screen.getByText('Профиль сохранён')).toBeInTheDocument();
    });

    const patchCall = fetchMock.mock.calls.find(
      ([url, init]) => String(url) === '/api/users/me' && init?.method === 'PATCH',
    );
    expect(patchCall).toBeDefined();
    expect(JSON.parse(String(patchCall?.[1]?.body))).toEqual({
      display_name: 'Ольга',
      about: '<b>Тест</b> без HTML!',
      avatar: 'camera',
      avatar_url: null,
    });
  });

  it('keeps entered values when save request fails', async () => {
    const user = userEvent.setup();
    renderProfile(
      {
        id: 3,
        email: 'err@example.com',
        role: 'customer',
        display_name: 'Анна',
        about: 'Старый текст',
        avatar: 'plant',
        avatar_url: null,
        created_at: '2027-01-02T10:00:00Z',
      },
      () => jsonResponse({ detail: { code: 'SERVER_ERROR' } }, 500),
    );

    await waitFor(() => {
      expect(screen.getByLabelText('Имя')).toBeInTheDocument();
    });

    const nameInput = screen.getByLabelText('Имя');
    const aboutInput = screen.getByLabelText('Про себя');
    fireEvent.change(nameInput, { target: { value: 'Новое имя' } });
    fireEvent.change(aboutInput, { target: { value: 'Несохранённый рассказ' } });
    await user.click(screen.getByRole('button', { name: 'Сохранить' }));

    await waitFor(() => {
      expect(screen.getByRole('alert')).toBeInTheDocument();
    });
    expect(nameInput).toHaveValue('Новое имя');
    expect(aboutInput).toHaveValue('Несохранённый рассказ');
  });
});
