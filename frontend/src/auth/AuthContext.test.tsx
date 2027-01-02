import { afterEach, beforeEach, describe, expect, it, vi } from 'vitest';
import { act, cleanup, render, screen, waitFor } from '@testing-library/react';
import { QueryClient, QueryClientProvider } from '@tanstack/react-query';
import { AuthProvider, useAuth } from './AuthContext';
import { resetAuthClientForTests } from '../api/client';

function jsonResponse(body: unknown, status: number): Response {
  return new Response(JSON.stringify(body), {
    status,
    headers: { 'Content-Type': 'application/json' },
  });
}

class MockBroadcastChannel {
  static instances = new Set<MockBroadcastChannel>();
  readonly name: string;
  private listeners = new Set<(event: MessageEvent<unknown>) => void>();

  constructor(name: string) {
    this.name = name;
    MockBroadcastChannel.instances.add(this);
  }

  addEventListener(_type: string, listener: (event: MessageEvent<unknown>) => void): void {
    this.listeners.add(listener);
  }

  postMessage(data: unknown): void {
    for (const ch of MockBroadcastChannel.instances) {
      if (ch !== this && ch.name === this.name) {
        const evt = { data } as MessageEvent<unknown>;
        for (const l of ch.listeners) l(evt);
      }
    }
  }

  close(): void {
    MockBroadcastChannel.instances.delete(this);
  }

  static reset(): void {
    MockBroadcastChannel.instances.clear();
  }
}

function AuthProbe({ onCapture }: { onCapture: (ctx: ReturnType<typeof useAuth>) => void }) {
  const ctx = useAuth();
  onCapture(ctx);
  return (
    <div>
      <div data-testid="init">{String(ctx.isInitializing)}</div>
      <div data-testid="user">{ctx.user ? `${ctx.user.id}:${ctx.user.email}` : 'guest'}</div>
      <div data-testid="auth-err">{ctx.authCheckError ?? ''}</div>
    </div>
  );
}

describe('AuthContext', () => {
  beforeEach(() => {
    resetAuthClientForTests();
    MockBroadcastChannel.reset();
    vi.stubGlobal('BroadcastChannel', MockBroadcastChannel);
  });

  afterEach(() => {
    cleanup();
    vi.restoreAllMocks();
    resetAuthClientForTests();
    MockBroadcastChannel.reset();
  });

  it('shows auth check error instead of guest state when bootstrap refresh fails with 503', async () => {
    const queryClient = new QueryClient({
      defaultOptions: { queries: { retry: false } },
    });

    vi.stubGlobal(
      'fetch',
      vi.fn(async (input: RequestInfo | URL) => {
        if (String(input) === '/api/auth/refresh') {
          return jsonResponse({ detail: { code: 'SERVER_ERROR' } }, 503);
        }
        return jsonResponse({}, 500);
      }),
    );

    let captured!: ReturnType<typeof useAuth>;
    render(
      <QueryClientProvider client={queryClient}>
        <AuthProvider>
          <AuthProbe onCapture={(ctx) => { captured = ctx; }} />
        </AuthProvider>
      </QueryClientProvider>,
    );

    await waitFor(() => expect(screen.getByTestId('init').textContent).toBe('false'));
    expect(screen.getByTestId('auth-err').textContent).toBe('Не удалось проверить вход');
    expect(captured.isAuthenticated).toBe(false);
  });

  it('keeps user logged in when logout or logoutAll fails on server', async () => {
    const queryClient = new QueryClient({
      defaultOptions: { queries: { retry: false } },
    });

    vi.stubGlobal(
      'fetch',
      vi.fn(async (input: RequestInfo | URL) => {
        const url = String(input);
        if (url === '/api/auth/refresh') {
          return jsonResponse({ access_token: 'tok-user-1' }, 200);
        }
        if (url === '/api/users/me') {
          return jsonResponse({ id: 1, email: 'anna@example.com', display_name: 'Анна', role: 'customer' }, 200);
        }
        if (url === '/api/auth/logout' || url === '/api/auth/logout-all') {
          return jsonResponse({ detail: { code: 'SERVER_ERROR' } }, 500);
        }
        return jsonResponse({}, 404);
      }),
    );

    let captured!: ReturnType<typeof useAuth>;
    render(
      <QueryClientProvider client={queryClient}>
        <AuthProvider>
          <AuthProbe onCapture={(ctx) => { captured = ctx; }} />
        </AuthProvider>
      </QueryClientProvider>,
    );

    await waitFor(() => expect(screen.getByTestId('user').textContent).toBe('1:anna@example.com'));

    let logoutErr: unknown;
    await act(async () => {
      try {
        await captured.logout();
      } catch (e) {
        logoutErr = e;
      }
    });
    expect(logoutErr).toBeTruthy();
    expect(screen.getByTestId('user').textContent).toBe('1:anna@example.com');

    let logoutAllErr: unknown;
    await act(async () => {
      try {
        await captured.logoutAll();
      } catch (e) {
        logoutAllErr = e;
      }
    });
    expect(logoutAllErr).toBeTruthy();
    expect(screen.getByTestId('user').textContent).toBe('1:anna@example.com');
  });

  it('updates profile and clears previous user cache when another tab logs in as a different user', async () => {
    const queryClient = new QueryClient({
      defaultOptions: { queries: { retry: false } },
    });
    queryClient.setQueryData(['cart'], { items: [{ product_id: 99, quantity: 1 }], total_minor: 1000, currency: 'EUR' });
    queryClient.setQueryData(['orders'], { pages: [{ items: [{ id: 10 }], total: 1 }], pageParams: [0] });

    let currentProfile = { id: 1, email: 'user1@example.com', display_name: 'Один', role: 'customer' };

    vi.stubGlobal(
      'fetch',
      vi.fn(async (input: RequestInfo | URL) => {
        const url = String(input);
        if (url === '/api/auth/refresh') {
          return jsonResponse({ access_token: 'tok-user-1' }, 200);
        }
        if (url === '/api/users/me') {
          return jsonResponse(currentProfile, 200);
        }
        return jsonResponse({}, 404);
      }),
    );

    render(
      <QueryClientProvider client={queryClient}>
        <AuthProvider>
          <AuthProbe onCapture={() => {}} />
        </AuthProvider>
      </QueryClientProvider>,
    );

    await waitFor(() => expect(screen.getByTestId('user').textContent).toBe('1:user1@example.com'));
    expect(queryClient.getQueryData(['cart'])).toBeDefined();
    expect(queryClient.getQueryData(['orders'])).toBeDefined();

    // Симулируем вход другого пользователя в соседней вкладке.
    currentProfile = { id: 2, email: 'user2@example.com', display_name: 'Два', role: 'customer' };
    const otherTab = new MockBroadcastChannel('polka-auth');
    await act(async () => {
      otherTab.postMessage({ type: 'token', token: 'tok-user-2' });
    });

    await waitFor(() => expect(screen.getByTestId('user').textContent).toBe('2:user2@example.com'));
    expect(queryClient.getQueryData(['cart'])).toBeUndefined();
    expect(queryClient.getQueryData(['orders'])).toBeUndefined();
    otherTab.close();
  });
});
