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

type RefundTab = 'all' | Exclude<RefundCategory, 'done'>;

const FILTER_CHIPS: ReadonlyArray<{ id: RefundTab; label: string }> = [
  { id: 'all', label: 'Все' },
  { id: 'failed', label: 'Не прошли' },
  { id: 'stuck', label: 'Зависли' },
  { id: 'check', label: 'Нужна проверка' },
];

export function AdminRefundsPage() {
  usePageTitle('Возвраты');
  const { showToast } = useToast();
  const queryClient = useQueryClient();
  const [searchParams, setSearchParams] = useSearchParams();

  const includeAll = searchParams.get('all') === '1';
  const [tab, setTab] = useState<RefundTab>('all');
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
    tab === 'all'
      ? allItems
      : allItems.filter((item) => getRefundBadge(item).category === tab);

  const toggleIncludeAll = () => {
    const next = new URLSearchParams(searchParams);
    if (includeAll) next.delete('all');
    else next.set('all', '1');
    setSearchParams(next, { replace: true });
    setTab('all');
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
            ? 'Показаны все возвраты, включая завершённые.'
            : 'Только те, что не завершились сами. Остальные проходят автоматически.'}
        </p>
      </div>

      <div className="polka-admin-toggle-row">
        <div className="polka-admin-chips" role="group" aria-label="Фильтр возвратов">
          {FILTER_CHIPS.map((chip) => {
            const active = chip.id === tab;
            return (
              <button
                key={chip.id}
                type="button"
                aria-pressed={active}
                className={['polka-admin-chip', active ? 'polka-admin-chip-active' : '']
                  .filter(Boolean)
                  .join(' ')}
                onClick={() => setTab(chip.id)}
              >
                {chip.label}
              </button>
            );
          })}
        </div>

        <button
          type="button"
          aria-pressed={includeAll}
          className={['polka-admin-chip', includeAll ? 'polka-admin-chip-active' : '']
            .filter(Boolean)
            .join(' ')}
          onClick={toggleIncludeAll}
        >
          Показать все
        </button>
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
