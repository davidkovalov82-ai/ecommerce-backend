import { useEffect, useRef, useState, type KeyboardEvent } from 'react';
import { Button } from '../../components/Button';
import { Input } from '../../components/Input';
import { formatPrice } from '../../utils/format';
import type { AdminRefundItem } from '../api';

export interface RefundRetryModalProps {
  refund: AdminRefundItem | null;
  busy: boolean;
  error: string;
  onCancel: () => void;
  onConfirm: (reason: string) => void;
}

export function RefundRetryModal({
  refund,
  busy,
  error,
  onCancel,
  onConfirm,
}: RefundRetryModalProps) {
  const [reason, setReason] = useState('');
  const [validationError, setValidationError] = useState('');
  const dialogRef = useRef<HTMLDivElement>(null);
  const previousFocusRef = useRef<HTMLElement | null>(null);

  useEffect(() => {
    if (!refund) return;
    setReason('');
    setValidationError('');
    previousFocusRef.current = document.activeElement as HTMLElement | null;
    const input = dialogRef.current?.querySelector<HTMLElement>('input');
    input?.focus();
    return () => {
      previousFocusRef.current?.focus();
    };
  }, [refund]);

  if (!refund) return null;

  const handleKeyDown = (event: KeyboardEvent<HTMLDivElement>) => {
    if (event.key === 'Escape' && !busy) {
      event.preventDefault();
      onCancel();
      return;
    }
    if (event.key !== 'Tab') return;
    const focusables = Array.from(
      dialogRef.current?.querySelectorAll<HTMLElement>(
        'button:not(:disabled), input:not(:disabled), [tabindex]:not([tabindex="-1"])',
      ) ?? [],
    );
    if (focusables.length === 0) return;
    const first = focusables[0];
    const last = focusables[focusables.length - 1];
    if (event.shiftKey && document.activeElement === first) {
      event.preventDefault();
      last?.focus();
    } else if (!event.shiftKey && document.activeElement === last) {
      event.preventDefault();
      first?.focus();
    }
  };

  const handleSubmit = () => {
    if (busy) return;
    const trimmed = reason.trim();
    if (!trimmed) {
      setValidationError('Напишите причину, она сохранится в журнале.');
      return;
    }
    setValidationError('');
    onConfirm(trimmed);
  };

  return (
    <div
      className="polka-modal-backdrop"
      role="presentation"
      onClick={(e) => {
        if (e.target === e.currentTarget && !busy) onCancel();
      }}
    >
      <div
        ref={dialogRef}
        className="polka-modal-dialog"
        role="dialog"
        aria-modal="true"
        aria-labelledby="polka-refund-retry-title"
        onKeyDown={handleKeyDown}
      >
        <h2 id="polka-refund-retry-title" className="polka-h2-sub">
          Вернуть деньги ещё раз по заказу {refund.order_id}?
        </h2>

        <div className="polka-admin-summary-line">
          <span>Заказ {refund.order_id}</span>
          <strong>{formatPrice(refund.amount_minor, refund.currency)}</strong>
        </div>

        <p className="polka-auth-muted">
          Сначала проверим состояние в Stripe. Если деньги уже вернулись, второго возврата не будет.
        </p>

        <Input
          id="refund-retry-reason"
          label="Почему повторяем"
          maxLength={500}
          value={reason}
          error={validationError}
          disabled={busy}
          onChange={(e) => {
            setReason(e.target.value);
            if (validationError) setValidationError('');
          }}
        />

        {error ? (
          <div role="alert" className="polka-auth-error">
            {error}
          </div>
        ) : null}

        <div className="polka-modal-actions">
          <Button variant="soft" size="md" disabled={busy} onClick={onCancel}>
            Не сейчас
          </Button>
          <Button variant="primary" size="md" disabled={busy} onClick={handleSubmit}>
            {busy ? 'Отправляем…' : 'Вернуть деньги ещё раз'}
          </Button>
        </div>
      </div>
    </div>
  );
}
