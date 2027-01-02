export class ApiError extends Error {
  readonly status: number;
  readonly code: string;

  constructor(status: number, code: string) {
    super(getUserErrorMessage(code, status));
    this.name = 'ApiError';
    this.status = status;
    this.code = code;
  }
}

const ERROR_MESSAGES: Record<string, string> = {
  INVALID_CREDENTIALS: 'Неверный email или пароль. Проверьте данные и попробуйте снова.',
  EMAIL_ALREADY_EXISTS: 'Аккаунт с этим email уже существует. Попробуйте войти.',
  ACCOUNT_BLOCKED: 'Этот аккаунт заблокирован.',
  ACCOUNT_CLOSED: 'Этот аккаунт закрыт.',
  INVALID_CURRENT_PASSWORD: 'Текущий пароль указан неверно.',
  SAME_PASSWORD: 'Новый пароль должен отличаться от текущего.',
  INVALID_RESET_TOKEN: 'Ссылка недействительна или уже истекла. Запросите новую.',
  INVALID_REFRESH_TOKEN: 'Сессия завершилась. Войдите снова.',
  INVALID_TOKEN: 'Сессия завершилась. Войдите снова.',
  AUTHENTICATION_REQUIRED: 'Войдите, чтобы продолжить.',
  RATE_LIMIT_EXCEEDED: 'Слишком много запросов. Подождите немного и попробуйте снова.',
  INSUFFICIENT_STOCK: 'Недостаточно товара на складе. Уменьшите количество.',
  PRODUCT_NOT_FOUND: 'Товар не найден или снят с продажи.',
  INVALID_PRICE_RANGE: 'Проверьте диапазон цен.',
  NETWORK_ERROR: 'Не удалось связаться с сервером. Проверьте соединение и повторите.',
  SERVER_ERROR: 'Сервер временно недоступен. Попробуйте повторить позже.',
};

export function getUserErrorMessage(code: string, status?: number): string {
  const mapped = ERROR_MESSAGES[code];
  if (mapped) return mapped;
  if (status === 429) return ERROR_MESSAGES.RATE_LIMIT_EXCEEDED!;
  if (status === 401) return ERROR_MESSAGES.INVALID_TOKEN!;
  if (status === 404) return 'Ничего не найдено.';
  if (status !== undefined && status >= 500) return ERROR_MESSAGES.SERVER_ERROR!;
  if (status === 0) return ERROR_MESSAGES.NETWORK_ERROR!;
  return 'Не удалось выполнить запрос. Попробуйте ещё раз.';
}

export function extractErrorCode(body: unknown, status: number): string {
  if (body && typeof body === 'object') {
    const detail = (body as { detail?: unknown }).detail;
    if (detail && typeof detail === 'object') {
      const code = (detail as { code?: unknown }).code;
      if (typeof code === 'string' && code) return code;
    }
    const directCode = (body as { code?: unknown }).code;
    if (typeof directCode === 'string' && directCode) return directCode;
  }
  if (status === 429) return 'RATE_LIMIT_EXCEEDED';
  if (status === 401) return 'INVALID_TOKEN';
  if (status >= 500) return 'SERVER_ERROR';
  return 'UNKNOWN_ERROR';
}

export function getErrorText(error: unknown): string {
  if (error instanceof ApiError) {
    return error.message;
  }
  return ERROR_MESSAGES.NETWORK_ERROR!;
}
