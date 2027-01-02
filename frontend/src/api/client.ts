import { ApiError, extractErrorCode } from '../utils/errors';

let accessToken: string | null = null;
let refreshPromise: Promise<string | null> | null = null;
let authChannel: BroadcastChannel | null = null;

type TokenListener = (token: string | null) => void;
const listeners = new Set<TokenListener>();

const AUTH_NO_RETRY_PATHS = new Set([
  '/api/auth/login',
  '/api/auth/refresh',
  '/api/auth/logout',
  '/api/auth/logout-all',
  '/api/auth/password-reset/request',
  '/api/auth/password-reset/confirm',
  '/api/users',
]);

function getChannel(): BroadcastChannel | null {
  if (typeof BroadcastChannel === 'undefined') return null;
  if (!authChannel) {
    authChannel = new BroadcastChannel('polka-auth');
    authChannel.addEventListener('message', (event: MessageEvent<unknown>) => {
      const data = event.data;
      if (!data || typeof data !== 'object') return;
      const msg = data as { type?: string; token?: string | null };
      if (msg.type === 'token' && (typeof msg.token === 'string' || msg.token === null)) {
        accessToken = msg.token;
        notifyListeners(accessToken);
      } else if (msg.type === 'logout') {
        accessToken = null;
        notifyListeners(null);
      }
    });
  }
  return authChannel;
}

function notifyListeners(token: string | null): void {
  for (const listener of listeners) {
    listener(token);
  }
}

export function subscribeAccessToken(listener: TokenListener): () => void {
  getChannel();
  listeners.add(listener);
  return () => {
    listeners.delete(listener);
  };
}

export function getAccessToken(): string | null {
  return accessToken;
}

export function setAccessToken(token: string | null, broadcast = false): void {
  accessToken = token;
  notifyListeners(token);
  if (broadcast) {
    getChannel()?.postMessage({ type: token ? 'token' : 'logout', token });
  }
}

async function performRefreshRequest(): Promise<string | null> {
  try {
    const response = await fetch('/api/auth/refresh', {
      method: 'POST',
      credentials: 'include',
      headers: {
        'X-Auth-Mode': 'cookie',
        Accept: 'application/json',
      },
    });
    if (!response.ok) {
      setAccessToken(null, true);
      return null;
    }
    const data = (await response.json()) as { access_token?: unknown };
    if (typeof data.access_token === 'string' && data.access_token) {
      setAccessToken(data.access_token, true);
      return data.access_token;
    }
    setAccessToken(null, true);
    return null;
  } catch {
    return null;
  }
}

async function runLockedRefresh(previousToken: string | null): Promise<string | null> {
  // If another tab already refreshed while we waited for the lock, reuse it.
  if (accessToken && accessToken !== previousToken) {
    return accessToken;
  }
  return performRefreshRequest();
}

export function refreshAccessToken(): Promise<string | null> {
  if (refreshPromise) return refreshPromise;
  const previousToken = accessToken;
  const exec = async (): Promise<string | null> => {
    if (typeof navigator !== 'undefined' && navigator.locks?.request) {
      return navigator.locks.request('polka-auth-refresh', async () =>
        runLockedRefresh(previousToken),
      );
    }
    return runLockedRefresh(previousToken);
  };
  refreshPromise = exec().finally(() => {
    refreshPromise = null;
  });
  return refreshPromise;
}

export interface ApiFetchOptions extends RequestInit {
  auth?: boolean;
  _retried?: boolean;
}

async function parseJsonSafe(response: Response): Promise<unknown> {
  if (response.status === 204) return null;
  const text = await response.text();
  if (!text) return null;
  try {
    return JSON.parse(text) as unknown;
  } catch {
    return null;
  }
}

export async function apiFetch<T>(
  path: string,
  options: ApiFetchOptions = {},
): Promise<T> {
  const { auth = true, _retried = false, headers: rawHeaders, ...rest } = options;
  const headers = new Headers(rawHeaders);
  if (!headers.has('Accept')) {
    headers.set('Accept', 'application/json');
  }
  if (rest.body && !headers.has('Content-Type')) {
    headers.set('Content-Type', 'application/json');
  }
  if (auth && accessToken) {
    headers.set('Authorization', `Bearer ${accessToken}`);
  }

  let response: Response;
  try {
    response = await fetch(path, {
      ...rest,
      headers,
      credentials: rest.credentials ?? 'include',
    });
  } catch {
    throw new ApiError(0, 'NETWORK_ERROR');
  }

  const basePath = path.split('?')[0] ?? path;
  if (
    response.status === 401 &&
    auth &&
    !_retried &&
    !AUTH_NO_RETRY_PATHS.has(basePath)
  ) {
    const newToken = await refreshAccessToken();
    if (newToken) {
      return apiFetch<T>(path, { ...options, _retried: true });
    }
  }

  const body = await parseJsonSafe(response);
  if (!response.ok) {
    throw new ApiError(response.status, extractErrorCode(body, response.status));
  }
  return body as T;
}

export function resetAuthClientForTests(): void {
  accessToken = null;
  refreshPromise = null;
  listeners.clear();
}
