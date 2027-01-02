import { useRef, useState } from 'react';
import { useQuery, useQueryClient } from '@tanstack/react-query';
import { useSearchParams } from 'react-router-dom';
import { ErrorBlock } from '../../components/StateBlocks';
import { useToast } from '../../components/Toast';
import { usePageTitle } from '../../hooks/usePageTitle';
import { getErrorText } from '../../utils/errors';
import { fetchAdminRefunds, retryAdminRefund, type AdminRefundItem } from '../api';
import { RefundCard } from '../components/RefundCard';
import { RefundRetryModal } from '../components/RefundRetryModal';
import {
  getRefundBadge,
  translateRetryOutcome,
  type RefundCategory,
} from '../refundErrors';

type RefundStatusFilter = 'any' | RefundCategory;

const ATTENTION_STATUS_CHIPS: ReadonlyArray<{ id: RefundStatusFilter; label: string }> = [
  { id: 'any', label: 'Любой статус' },
  { id: 'failed', label: 'Не прошли' },
  { id: 'stuck', label: 'Зависли' },
  { id: 'check', label: 'Нужна проверка' },
];

const ALL_STATUS_CHIPS: ReadonlyArray<{ id: RefundStatusFilter; label: string }> = [
  ...ATTENTION_STATUS_CHIPS,
  { id: 'done', label: 'Выполненные' },
];

export function AdminRefundsPage() {
  usePageTitle('Возвраты');
  const { showToast } = useToast();
  const queryClient = useQueryClient();
  const [searchParams, setSearchParams] = useSearchParams();

  const includeAll = searchParams.get('all') === '1';
  const [statusFilter, setStatusFilter] = useState<RefundStatusFilter>('any');
  const [retryTarget, setRetryTarget] = useState<AdminRefundItem | null>(null);
  const [retryBusy, setRetryBusy] = useState(false);
  const [retryError, setRetryError] = useState('');
  const retryLockRef = useRef(false);

  const refundsQuery = useQuery({
    queryKey: ['admin-refunds', includeAll],
    queryFn: () => fetchAdminRefunds({ includeAll }),
  });

  const allItems = refundsQuery.data?.items ?? [];
  const filteredItems =
    statusFilter === 'any'
      ? allItems
      : allItems.filter((item) => getRefundBadge(item).category === statusFilter);

  const statusChips = includeAll ? ALL_STATUS_CHIPS : ATTENTION_STATUS_CHIPS;

  const setViewMode = (showAll: boolean) => {
    const next = new URLSearchParams(searchParams);
    if (showAll) next.set('all', '1');
    else next.delete('all');
    setSearchParams(next, { replace: true });
    if (!showAll && statusFilter === 'done') {
      setStatusFilter('any');
    }
  };

  const handleConfirmRetry = async (reason: string) => {
    if (!retryTarget || retryLockRef.current) return;
    retryLockRef.current = true;
    setRetryBusy(true);
    setRetryError('');
    const orderId = retryTarget.order_id;
    try {
      const result = await retryAdminRefund(orderId, reason);
      setRetryTarget(null);
      await queryClient.invalidateQueries({ queryKey: ['admin-refunds'] });
      showToast(translateRetryOutcome(result.outcome, orderId), undefined, {
        durationMs: 4000,
      });
    } catch (err) {
      setRetryError(getErrorText(err));
    } finally {
      retryLockRef.current = false;
      setRetryBusy(false);
    }
  };

  return (
    <>
      <div className="polka-admin-head">
        <h1 className="polka-admin-title">Возвраты</h1>
        <p className="polka-admin-subtitle">
          {includeAll
            ? 'Показаны все возвраты, включая успешно завершённые и их историю.'
            : 'Только возвраты, требующие решения. Завершённые переходят в «Все возвраты».'}
        </p>
      </div>

      <div className="polka-admin-refunds-controls">
        <div className="polka-admin-chips" role="group" aria-label="Режим показа">
          <button
            type="button"
            aria-pressed={!includeAll}
            className={['polka-admin-chip', !includeAll ? 'polka-admin-chip-active' : '']
              .filter(Boolean)
              .join(' ')}
            onClick={() => setViewMode(false)}
          >
            Требуют внимания
          </button>
          <button
            type="button"
            aria-pressed={includeAll}
            className={['polka-admin-chip', includeAll ? 'polka-admin-chip-active' : '']
              .filter(Boolean)
              .join(' ')}
            onClick={() => setViewMode(true)}
          >
            Все возвраты
          </button>
        </div>

        <div className="polka-admin-chips" role="group" aria-label="Фильтр по статусу">
          {statusChips.map((chip) => {
            const active = chip.id === statusFilter;
            return (
              <button
                key={chip.id}
                type="button"
                aria-pressed={active}
                className={['polka-admin-chip', active ? 'polka-admin-chip-active' : '']
                  .filter(Boolean)
                  .join(' ')}
                onClick={() => setStatusFilter(chip.id)}
              >
                {chip.label}
              </button>
            );
          })}
        </div>
      </div>

      {refundsQuery.isLoading ? (
        <div className="polka-state-box polka-mt-16" aria-busy="true">
          <p className="polka-auth-muted">Загружаем возвраты…</p>
        </div>
      ) : refundsQuery.isError ? (
        <div className="polka-mt-16">
          <ErrorBlock
            message={getErrorText(refundsQuery.error)}
            onRetry={() => {
              void refundsQuery.refetch();
            }}
          />
        </div>
      ) : filteredItems.length === 0 ? (
        <div className="polka-admin-empty polka-mt-16">
          {includeAll
            ? 'Возвратов по выбранному фильтру нет.'
            : 'Возвратов, требующих внимания, сейчас нет.'}
        </div>
      ) : (
        <div className="polka-admin-list polka-mt-16">
          {filteredItems.map((refund) => (
            <RefundCard
              key={refund.refund_id}
              refund={refund}
              onRetryRequest={(target) => {
                setRetryError('');
                setRetryTarget(target);
              }}
            />
          ))}
        </div>
      )}

      <RefundRetryModal
        refund={retryTarget}
        busy={retryBusy}
        error={retryError}
        onCancel={() => {
          if (retryBusy) return;
          setRetryTarget(null);
          setRetryError('');
        }}
        onConfirm={(reason) => void handleConfirmRetry(reason)}
      />
    </>
  );
}
