import { afterEach, beforeEach, describe, expect, it, vi } from 'vitest';
import {
  apiFetch,
  getAccessToken,
  refreshAccessToken,
  resetAuthClientForTests,
  setAccessToken,
  subscribeAccessToken,
} from './client';
import { ApiError } from '../utils/errors';

function jsonResponse(body: unknown, status: number): Response {
  return new Response(JSON.stringify(body), {
    status,
    headers: { 'Content-Type': 'application/json' },
  });
}

describe('apiFetch refresh coordination', () => {
  beforeEach(() => {
    resetAuthClientForTests();
  });

  afterEach(() => {
    vi.restoreAllMocks();
  });

  it('performs a single refresh for concurrent 401 responses and retries each once', async () => {
    setAccessToken('expired-token', false);
    let refreshCalls = 0;

    const fetchMock = vi.fn(async (input: RequestInfo | URL, init?: RequestInit) => {
      const url = String(input);
      if (url === '/api/auth/refresh') {
        refreshCalls += 1;
        await new Promise((r) => setTimeout(r, 15));
        return jsonResponse({ access_token: 'fresh-token' }, 200);
      }
      const authHeader = new Headers(init?.headers).get('Authorization');
      if (authHeader === 'Bearer fresh-token') {
        return jsonResponse({ ok: true, url }, 200);
      }
      return jsonResponse({ detail: { code: 'INVALID_TOKEN' } }, 401);
    });
    vi.stubGlobal('fetch', fetchMock);

    const [a, b] = await Promise.all([
      apiFetch<{ ok: boolean; url: string }>('/api/cart'),
      apiFetch<{ ok: boolean; url: string }>('/api/users/me'),
    ]);

    expect(refreshCalls).toBe(1);
    expect(getAccessToken()).toBe('fresh-token');
    expect(a.ok).toBe(true);
    expect(b.ok).toBe(true);
  });

  it('does not loop infinitely if retried request also returns 401', async () => {
    setAccessToken('expired-token', false);
    let refreshCalls = 0;
    let cartCalls = 0;

    const fetchMock = vi.fn(async (input: RequestInfo | URL) => {
      const url = String(input);
      if (url === '/api/auth/refresh') {
        refreshCalls += 1;
        return jsonResponse({ access_token: 'still-bad-token' }, 200);
      }
      cartCalls += 1;
      return jsonResponse({ detail: { code: 'INVALID_TOKEN' } }, 401);
    });
    vi.stubGlobal('fetch', fetchMock);

    await expect(apiFetch('/api/cart')).rejects.toBeInstanceOf(ApiError);
    expect(refreshCalls).toBe(1);
    expect(cartCalls).toBe(2);
  });

  it.each([429, 503])(
    'keeps session and does not broadcast logout when refresh returns %i',
    async (status) => {
      setAccessToken('existing-token', false);
      const events: Array<string | null> = [];
      const unsub = subscribeAccessToken((token) => events.push(token));

      const fetchMock = vi.fn(async (input: RequestInfo | URL) => {
        const url = String(input);
        if (url === '/api/auth/refresh') {
          return jsonResponse({ detail: { code: status === 429 ? 'RATE_LIMIT_EXCEEDED' : 'SERVER_ERROR' } }, status);
        }
        return jsonResponse({ detail: { code: 'INVALID_TOKEN' } }, 401);
      });
      vi.stubGlobal('fetch', fetchMock);

      await expect(apiFetch('/api/cart')).rejects.toMatchObject({ status });
      expect(getAccessToken()).toBe('existing-token');
      expect(events).toEqual([]);
      unsub();
    },
  );

  it('keeps session and returns transient_error when refresh hits network failure', async () => {
    setAccessToken('existing-token', false);
    const events: Array<string | null> = [];
    const unsub = subscribeAccessToken((token) => events.push(token));

    vi.stubGlobal(
      'fetch',
      vi.fn(async () => {
        throw new TypeError('Failed to fetch');
      }),
    );

    const result = await refreshAccessToken();
    expect(result.status).toBe('transient_error');
    if (result.status === 'transient_error') {
      expect(result.error.code).toBe('NETWORK_ERROR');
    }
    expect(getAccessToken()).toBe('existing-token');
    expect(events).toEqual([]);
    unsub();
  });

  it.each([401, 403])(
    'clears session and broadcasts logout when refresh returns %i',
    async (status) => {
      setAccessToken('existing-token', false);
      const events: Array<string | null> = [];
      const unsub = subscribeAccessToken((token) => events.push(token));

      vi.stubGlobal(
        'fetch',
        vi.fn(async () => jsonResponse({ detail: { code: 'INVALID_REFRESH_TOKEN' } }, status)),
      );

      const result = await refreshAccessToken();
      expect(result).toEqual({ status: 'unauthorized', httpStatus: status });
      expect(getAccessToken()).toBeNull();
      expect(events).toEqual([null]);
      unsub();
    },
  );
});
