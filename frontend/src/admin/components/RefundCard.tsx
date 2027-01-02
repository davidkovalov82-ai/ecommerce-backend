import { Button } from '../../components/Button';
import { formatPrice, formatRuDateTime } from '../../utils/format';
import type { AdminRefundItem } from '../api';
import {
  formatAgeSeconds,
  getRefundBadge,
  getRefundRetryability,
  translateDiscrepancyReason,
  translateRefundError,
} from '../refundErrors';

export interface RefundCardProps {
  refund: AdminRefundItem;
  onRetryRequest: (refund: AdminRefundItem) => void;
}

export function RefundCard({ refund, onRetryRequest }: RefundCardProps) {
  const badge = getRefundBadge(refund);
  const retryability = getRefundRetryability(refund);
  const errorInfo = translateRefundError(refund.last_error);

  const metaParts: string[] = [];
  metaParts.push(`Попыток: ${refund.retry_count}`);
  if (refund.next_retry_at && refund.status !== 'succeeded' && refund.status !== 'failed') {
    metaParts.push(`следующая попытка: ${formatRuDateTime(refund.next_retry_at)}`);
  }
  if (refund.status !== 'succeeded') {
    metaParts.push(`в работе: ${formatAgeSeconds(refund.age_seconds)}`);
  }

  return (
    <article className="polka-admin-refund-card">
      <div className="polka-admin-refund-body">
        <span className={badge.className}>{badge.label}</span>
        <h2 className="polka-admin-refund-title">Заказ {refund.order_id}</h2>

        {errorInfo.message ? (
          <p className="polka-admin-refund-why">
            {errorInfo.message}
            {errorInfo.rawCode ? (
              <code className="polka-admin-raw-code">{errorInfo.rawCode}</code>
            ) : null}
          </p>
        ) : refund.discrepancies.length === 0 ? (
          <p className="polka-admin-refund-why">
            {refund.status === 'succeeded'
              ? 'Возврат успешно завершён.'
              : 'Stripe ещё не подтвердил возврат.'}
          </p>
        ) : null}

        {refund.discrepancies.length > 0 ? (
          <ul className="polka-admin-disc-list">
            {refund.discrepancies.map((disc) => (
              <li key={disc.id}>
                <div className="polka-admin-disc-row">
                  <span>{translateDiscrepancyReason(disc.reason)}</span>
                  <code className="polka-admin-raw-code">{disc.reason}</code>
                </div>
                {disc.expected_amount_minor !== null && disc.actual_amount_minor !== null ? (
                  <div className="polka-admin-refund-meta">
                    Ожидали {formatPrice(disc.expected_amount_minor, disc.expected_currency ?? refund.currency)}
                    {' · '}
                    в Stripe {formatPrice(disc.actual_amount_minor, disc.actual_currency ?? refund.currency)}
                    {' · '}
                    {formatRuDateTime(disc.created_at)}
                  </div>
                ) : (
                  <div className="polka-admin-refund-meta">
                    Найдено: {formatRuDateTime(disc.created_at)}
                  </div>
                )}
              </li>
            ))}
          </ul>
        ) : null}

        <p className="polka-admin-refund-meta">{metaParts.join(', ')}</p>
      </div>

      <div className="polka-admin-refund-side">
        <span className="polka-admin-refund-sum">
          {formatPrice(refund.amount_minor, refund.currency)}
        </span>
        {retryability.canRetry ? (
          <Button
            type="button"
            variant="primary"
            size="md"
            onClick={() => onRetryRequest(refund)}
          >
            Вернуть деньги ещё раз
          </Button>
        ) : retryability.blockedReason ? (
          <p className="polka-admin-blocked-note">{retryability.blockedReason}</p>
        ) : null}
      </div>
    </article>
  );
}
