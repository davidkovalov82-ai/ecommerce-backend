import type { AdminRefundItem } from './api';

export type RefundCategory = 'failed' | 'stuck' | 'check' | 'done';

const BLOCKING_DISCREPANCY_REASONS = new Set([
  'partial_succeeded',
  'partial_refund_amount_mismatch',
  'over_refunded',
  'amount_mismatch',
  'currency_mismatch',
  'refund_amount_mismatch',
  'refund_currency_mismatch',
  'mode_mismatch',
  'attempt_mode_mismatch',
]);

const DISCREPANCY_LABELS: Record<string, string> = {
  partial_succeeded: 'В Stripe прошла только часть возврата. Проверьте платёж вручную.',
  partial_refund_amount_mismatch: 'В Stripe прошла только часть возврата. Проверьте платёж вручную.',
  over_refunded: 'В Stripe возвращено больше суммы заказа. Проверьте платёж вручную.',
  amount_mismatch: 'Сумма в Stripe не совпала с суммой заказа. Проверьте платёж вручную.',
  currency_mismatch: 'Валюта в Stripe не совпала с валютой заказа. Проверьте платёж вручную.',
  refund_amount_mismatch: 'Сумма возврата не совпала с суммой заказа. Проверьте платёж вручную.',
  refund_currency_mismatch: 'Валюта возврата не совпала с валютой заказа. Проверьте платёж вручную.',
  mode_mismatch: 'Не совпал режим Stripe (test/live). Проверьте настройки вручную.',
  attempt_mode_mismatch: 'Режим оплаты не совпал с текущим режимом Stripe.',
  refund_failed_after_succeeded: 'Stripe сообщил об ошибке после успешного возврата.',
  late_refund_succeeded_after_failure: 'Возврат прошёл позже после предыдущей ошибки.',
  stripe_refund_failed: 'Stripe отклонил возврат. Можно попробовать отправить его ещё раз.',
};

export function translateDiscrepancyReason(reason: string): string {
  return (
    DISCREPANCY_LABELS[reason] ??
    'Обнаружено расхождение при сверке со Stripe. Проверьте платёж вручную.'
  );
}

export function translateRefundError(rawError: string | null | undefined): {
  message: string;
  rawCode: string | null;
} {
  const raw = rawError?.trim();
  if (!raw) {
    return { message: '', rawCode: null };
  }
  const lower = raw.toLowerCase();
  if (lower.includes('card_closed') || lower.includes('expired_or_canceled_card')) {
    return { message: 'Банк отклонил возврат: карта закрыта или истекла.', rawCode: raw };
  }
  if (lower.includes('declined')) {
    return { message: 'Банк отклонил возврат по карте покупателя.', rawCode: raw };
  }
  if (lower.includes('charge_already_refunded')) {
    return {
      message: 'В Stripe платёж уже возвращён. При повторе мы просто синхронизируем статус.',
      rawCode: raw,
    };
  }
  if (lower.includes('refund_failed_after_succeeded')) {
    return {
      message: 'Stripe сообщил об ошибке после того, как возврат считался завершённым.',
      rawCode: raw,
    };
  }
  if (lower.includes('partial_succeeded')) {
    return {
      message: 'В Stripe прошла только часть возврата. Проверьте платёж вручную.',
      rawCode: raw,
    };
  }
  if (lower.includes('over_refunded')) {
    return {
      message: 'В Stripe возвращено больше суммы заказа. Проверьте платёж вручную.',
      rawCode: raw,
    };
  }
  if (lower.includes('amount_mismatch')) {
    return {
      message: 'Сумма возврата в Stripe не совпала с суммой заказа.',
      rawCode: raw,
    };
  }
  if (lower.includes('currency_mismatch')) {
    return {
      message: 'Валюта возврата в Stripe не совпала с валютой заказа.',
      rawCode: raw,
    };
  }
  if (lower.includes('mode_mismatch')) {
    return {
      message: 'Не совпал режим Stripe (test/live).',
      rawCode: raw,
    };
  }
  if (lower.includes('timeout') || lower.includes('apiconnectionerror') || lower.includes('connection')) {
    return { message: 'Stripe не ответил вовремя. Можно повторить попытку.', rawCode: raw };
  }
  if (lower.includes('rate_limit') || lower.includes('ratelimiterror')) {
    return {
      message: 'Слишком много запросов к Stripe. Подождите немного и попробуйте снова.',
      rawCode: raw,
    };
  }
  if (lower.includes('missing payment_intent') || lower.includes('invalidrequesterror')) {
    return {
      message: 'Stripe не принял параметры запроса на возврат. Проверьте платёж.',
      rawCode: raw,
    };
  }
  if (lower.includes('failed')) {
    return { message: 'Не удалось завершить возврат в Stripe.', rawCode: raw };
  }
  return { message: 'Возникла техническая ошибка при возврате через Stripe.', rawCode: raw };
}

export function getRefundBadge(item: AdminRefundItem): {
  label: string;
  className: string;
  category: RefundCategory;
} {
  const hasBlockingDisc = item.discrepancies.some((d) =>
    BLOCKING_DISCREPANCY_REASONS.has(d.reason),
  );
  if (hasBlockingDisc) {
    return {
      label: 'Нужна проверка',
      className: 'polka-badge polka-badge-blue',
      category: 'check',
    };
  }
  if (item.status === 'failed') {
    return {
      label: 'Не прошёл',
      className: 'polka-badge polka-badge-danger',
      category: 'failed',
    };
  }
  if (item.status === 'succeeded') {
    const hasUnresolvedFailedAfterSucceeded =
      Boolean(item.last_error?.toLowerCase().includes('refund_failed_after_succeeded')) &&
      item.discrepancies.some((d) => d.reason === 'refund_failed_after_succeeded');
    if (hasUnresolvedFailedAfterSucceeded) {
      return {
        label: 'Не прошёл',
        className: 'polka-badge polka-badge-danger',
        category: 'failed',
      };
    }
    return {
      label: 'Выполнен',
      className: 'polka-badge polka-badge-green',
      category: 'done',
    };
  }
  return {
    label: 'Завис',
    className: 'polka-badge polka-badge-yellow',
    category: 'stuck',
  };
}

export function getRefundRetryability(item: AdminRefundItem): {
  canRetry: boolean;
  blockedReason: string | null;
} {
  const blockingDisc = item.discrepancies.find((d) =>
    BLOCKING_DISCREPANCY_REASONS.has(d.reason),
  );
  if (blockingDisc) {
    return {
      canRetry: false,
      blockedReason: `Повтор недоступен: ${translateDiscrepancyReason(blockingDisc.reason)}`,
    };
  }

  const hasUnresolvedFailedAfterSucceeded =
    Boolean(item.last_error?.toLowerCase().includes('refund_failed_after_succeeded')) &&
    item.discrepancies.some((d) => d.reason === 'refund_failed_after_succeeded');
  if (item.status === 'succeeded' && !hasUnresolvedFailedAfterSucceeded) {
    return {
      canRetry: false,
      blockedReason: 'Деньги уже возвращены — повтор не требуется.',
    };
  }

  return { canRetry: true, blockedReason: null };
}

export function translateRetryOutcome(outcome: string, orderId: number): string {
  switch (outcome) {
    case 'created_refund':
      return `Возврат по заказу ${orderId} успешно выполнен.`;
    case 'synced_succeeded':
      return `Возврат по заказу ${orderId} уже был выполнен в Stripe — статус обновлён.`;
    case 'already_succeeded':
      return `По заказу ${orderId} деньги уже возвращены, повтор не потребовался.`;
    case 'retry_pending':
      return `Возврат по заказу ${orderId} отправлен ещё раз — ждём подтверждение Stripe.`;
    case 'still_pending':
      return `Возврат по заказу ${orderId} всё ещё ждёт подтверждение в Stripe.`;
    case 'blocked_discrepancy':
      return `Повтор по заказу ${orderId} остановлен: найдено расхождение в Stripe. Проверьте вручную.`;
    case 'stripe_failed':
      return `Stripe снова отклонил возврат по заказу ${orderId}.`;
    case 'retry_failed':
      return `Не удалось повторить возврат по заказу ${orderId}. Попробуйте позже.`;
    case 'no_refund_created':
      return `Новый возврат по заказу ${orderId} не создан. Проверьте данные платежа.`;
    default:
      return `Запрос по заказу ${orderId} обработан.`;
  }
}

export function formatAgeSeconds(ageSeconds: number): string {
  if (!Number.isFinite(ageSeconds) || ageSeconds < 60) {
    return 'меньше минуты';
  }
  const minutes = Math.floor(ageSeconds / 60);
  if (minutes < 60) {
    return `${minutes} мин.`;
  }
  const hours = Math.floor(minutes / 60);
  if (hours < 24) {
    return `${hours} ч.`;
  }
  const days = Math.floor(hours / 24);
  return `${days} дн.`;
}

export function formatAttentionSubtitle(count: number): string {
  if (count <= 0) {
    return 'Сейчас все возвраты обработаны автоматически.';
  }
  const mod10 = count % 10;
  const mod100 = count % 100;
  if (mod10 === 1 && mod100 !== 11) {
    return `${count} возврат ждёт вашего решения`;
  }
  if (mod10 >= 2 && mod10 <= 4 && (mod100 < 12 || mod100 > 14)) {
    return `${count} возврата ждут вашего решения`;
  }
  return `${count} возвратов ждут вашего решения`;
}
