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
  INSUFFICIENT_STOCK: 'Недостаточно товара на складе. Уменьшите количество и попробуйте снова.',
  PRODUCT_NOT_FOUND: 'Товар не найден или снят с продажи.',
  INVALID_PRICE_RANGE: 'Проверьте диапазон цен.',
  CART_EMPTY: 'Корзина пуста. Добавьте товар, чтобы оформить заказ.',
  CART_PRODUCT_UNAVAILABLE: 'Один из товаров в корзине больше недоступен. Удалите его, чтобы продолжить.',
  PAYMENTS_NOT_CONFIGURED: 'Оплата сейчас не настроена. Попробуйте позже или обратитесь в помощь.',
  PAYMENT_GATEWAY_ERROR: 'Не удалось открыть страницу оплаты. Заказ сохранён — попробуйте оплатить позже со страницы заказа.',
  ORDER_NOT_FOUND: 'Заказ не найден.',
  ORDER_ALREADY_PAID: 'Заказ уже оплачен, его нельзя отменить как неоплаченный.',
  ORDER_ALREADY_SHIPPED: 'Часть заказа уже отправлена, поэтому отменить его нельзя.',
  ORDER_STATUS_CONFLICT: 'Сейчас это действие недоступно для текущего статуса заказа. Обновите страницу.',
  ORDER_NOT_PAID: 'Заказ ещё не оплачен. Отправить посылку можно только после оплаты.',
  MISSING_SHIPPING_DATA: 'В заказе нет адреса доставки. Отправить посылку нельзя.',
  PRODUCT_ARCHIVED: 'Товар удалён, изменить его нельзя.',
  CANNOT_REVIEW_OWN_PRODUCT: 'Нельзя оценить свой товар.',
  REVIEW_ALREADY_EXISTS: 'Вы уже оставили отзыв на этот товар.',
  REVIEW_NOT_FOUND: 'Отзыв не найден.',
  INVALID_CATEGORY: 'Выберите существующую категорию из списка.',
  PAYLOAD_TOO_LARGE: 'Файл слишком большой. Максимальный размер — 10 МБ.',
  MEDIA_FILE_TOO_LARGE: 'Фото больше 10 МБ. Выберите файл поменьше.',
  MEDIA_UNSUPPORTED_TYPE: 'Подойдёт фото JPEG, PNG или WebP.',
  MEDIA_INVALID_IMAGE: 'Не получилось открыть этот файл. Попробуйте другое фото.',
  MEDIA_IMAGE_TOO_LARGE_DIMENSIONS: 'У фото слишком большое разрешение. Выберите файл поменьше.',
  MEDIA_STORAGE_UNAVAILABLE: 'Хранилище фото временно недоступно. Попробуйте позже.',
  SHIPMENT_NOT_FOUND: 'Посылка не найдена.',
  SHIPMENT_NOT_SHIPPED: 'Подтвердить получение можно только после отправки посылки.',
  IDEMPOTENCY_KEY_PAYLOAD_MISMATCH: 'Корзина или адрес изменились. Проверьте данные и нажмите «Оформить и оплатить» ещё раз.',
  USERS_SERVICE_UNAVAILABLE: 'Сервис временно недоступен. Попробуйте повторить через минуту.',
  FORBIDDEN: 'Недостаточно прав для этого действия.',
  SELF_MODERATION_FORBIDDEN: 'Свой аккаунт заблокировать или закрыть нельзя.',
  LAST_ADMIN_PROTECTED: 'Нельзя заблокировать или закрыть единственного активного администратора.',
  TECHNICAL_ACCOUNT_PROTECTED: 'Служебный системный аккаунт изменить нельзя.',
  INVALID_ACCOUNT_STATE: 'Это действие недоступно для текущего статуса аккаунта.',
  USER_NOT_FOUND: 'Пользователь не найден.',
  CATEGORY_NAME_EXISTS: 'Такая категория уже есть.',
  CATEGORY_IN_USE: 'Нельзя удалить категорию: в ней есть товары.',
  CATEGORY_NOT_FOUND: 'Категория не найдена.',
  REFUND_NOT_FOUND: 'Возврат по этому заказу не найден.',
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
