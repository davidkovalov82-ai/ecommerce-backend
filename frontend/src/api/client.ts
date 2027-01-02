import { ApiError, extractErrorCode } from '../utils/errors';

let accessToken: string | null = null;
let refreshPromise: Promise<RefreshResult> | null = null;
let authChannel: BroadcastChannel | null = null;

export type TokenEventSource = 'local' | 'remote';
export type TokenListener = (
  token: string | null,
  meta: { source: TokenEventSource },
) => void;

export type RefreshResult =
  | { status: 'ok'; token: string }
  | { status: 'unauthorized'; httpStatus: 401 | 403 }
  | { status: 'transient_error'; error: ApiError };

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
      if (msg.type === 'token' && typeof msg.token === 'string' && msg.token) {
        accessToken = msg.token;
        notifyListeners(accessToken, 'remote');
      } else if (msg.type === 'logout' || (msg.type === 'token' && msg.token === null)) {
        accessToken = null;
        notifyListeners(null, 'remote');
      }
    });
  }
  return authChannel;
}

function notifyListeners(token: string | null, source: TokenEventSource): void {
  for (const listener of listeners) {
    listener(token, { source });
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
  notifyListeners(token, 'local');
  if (broadcast) {
    getChannel()?.postMessage({ type: token ? 'token' : 'logout', token });
  }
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

async function performRefreshRequest(): Promise<RefreshResult> {
  let response: Response;
  try {
    response = await fetch('/api/auth/refresh', {
      method: 'POST',
      credentials: 'include',
      headers: {
        'X-Auth-Mode': 'cookie',
        Accept: 'application/json',
      },
    });
  } catch {
    // Обрыв сети: сессию не сбрасываем и другие вкладки не разлогиниваем.
    return { status: 'transient_error', error: new ApiError(0, 'NETWORK_ERROR') };
  }

  if (response.status === 401 || response.status === 403) {
    setAccessToken(null, true);
    return { status: 'unauthorized', httpStatus: response.status };
  }

  const body = await parseJsonSafe(response);

  if (!response.ok) {
    // 429, 5xx и прочие временные ошибки: сессию не сбрасываем и logout не рассылаем.
    const code = extractErrorCode(body, response.status);
    return { status: 'transient_error', error: new ApiError(response.status, code) };
  }

  const data = (body ?? {}) as { access_token?: unknown };
  if (typeof data.access_token === 'string' && data.access_token) {
    setAccessToken(data.access_token, true);
    return { status: 'ok', token: data.access_token };
  }

  return {
    status: 'transient_error',
    error: new ApiError(502, 'SERVER_ERROR'),
  };
}

async function runLockedRefresh(previousToken: string | null): Promise<RefreshResult> {
  // Если другая вкладка уже обновила токен, пока мы ждали lock — переиспользуем его.
  if (accessToken && accessToken !== previousToken) {
    return { status: 'ok', token: accessToken };
  }
  return performRefreshRequest();
}

export function refreshAccessToken(): Promise<RefreshResult> {
  if (refreshPromise) return refreshPromise;
  const previousToken = accessToken;
  const exec = async (): Promise<RefreshResult> => {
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

export async function apiFetch<T>(
  path: string,
  options: ApiFetchOptions = {},
): Promise<T> {
  const { auth = true, _retried = false, headers: rawHeaders, ...rest } = options;
  const headers = new Headers(rawHeaders);
  if (!headers.has('Accept')) {
    headers.set('Accept', 'application/json');
  }
  if (rest.body && !(rest.body instanceof FormData) && !headers.has('Content-Type')) {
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
    const refreshed = await refreshAccessToken();
    if (refreshed.status === 'ok') {
      return apiFetch<T>(path, { ...options, _retried: true });
    }
    if (refreshed.status === 'transient_error') {
      throw refreshed.error;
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
  if (authChannel) {
    authChannel.close();
    authChannel = null;
  }
}
