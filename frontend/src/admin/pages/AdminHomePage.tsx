import { useRef, useState } from 'react';
import { useQuery, useQueryClient } from '@tanstack/react-query';
import { Link } from 'react-router-dom';
import { fetchCategories } from '../../api/catalog';
import { ErrorBlock } from '../../components/StateBlocks';
import { useToast } from '../../components/Toast';
import { usePageTitle } from '../../hooks/usePageTitle';
import { getErrorText } from '../../utils/errors';
import {
  fetchAdminRefunds,
  fetchAdminUsers,
  retryAdminRefund,
  type AdminRefundItem,
} from '../api';
import { RefundCard } from '../components/RefundCard';
import { RefundRetryModal } from '../components/RefundRetryModal';
import { formatAttentionSubtitle, translateRetryOutcome } from '../refundErrors';

export function AdminHomePage() {
  usePageTitle('Панель управления');
  const { showToast } = useToast();
  const queryClient = useQueryClient();

  const [retryTarget, setRetryTarget] = useState<AdminRefundItem | null>(null);
  const [retryBusy, setRetryBusy] = useState(false);
  const [retryError, setRetryError] = useState('');
  const retryLockRef = useRef(false);

  const refundsQuery = useQuery({
    queryKey: ['admin-refunds', false],
    queryFn: () => fetchAdminRefunds({ includeAll: false }),
  });

  const usersCountQuery = useQuery({
    queryKey: ['admin-users', 'count'],
    queryFn: () => fetchAdminUsers({ limit: 1, offset: 0 }),
  });

  const categoriesQuery = useQuery({
    queryKey: ['categories'],
    queryFn: fetchCategories,
    staleTime: 60_000,
  });

  const items = refundsQuery.data?.items ?? [];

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
        <h1 className="polka-admin-title">Требует внимания</h1>
        {refundsQuery.isSuccess ? (
          <p className="polka-admin-subtitle">{formatAttentionSubtitle(items.length)}</p>
        ) : null}
      </div>

      {refundsQuery.isLoading ? (
        <div className="polka-state-box" aria-busy="true">
          <p className="polka-auth-muted">Загружаем возвраты…</p>
        </div>
      ) : refundsQuery.isError ? (
        <ErrorBlock
          message={getErrorText(refundsQuery.error)}
          onRetry={() => {
            void refundsQuery.refetch();
          }}
        />
      ) : items.length === 0 ? (
        <div className="polka-admin-empty">
          Возвратов, требующих вашего решения, сейчас нет.
        </div>
      ) : (
        <div className="polka-admin-list">
          {items.map((refund) => (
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

      <h2 className="polka-admin-h2">Частые дела</h2>
      <div className="polka-admin-tiles">
        <Link to="/admin/users" className="polka-admin-tile polka-admin-tile-blue">
          <span className="polka-admin-tile-copy">
            <span className="polka-admin-tile-title">Найти пользователя</span>
            <span className="polka-admin-tile-sub">
              {usersCountQuery.isSuccess
                ? `Всего: ${usersCountQuery.data.total}`
                : 'По email'}
            </span>
          </span>
          <img
            src="/images/shelf/headphones.svg"
            alt=""
            className="polka-admin-tile-img"
          />
        </Link>

        <Link to="/admin/categories" className="polka-admin-tile polka-admin-tile-yellow">
          <span className="polka-admin-tile-copy">
            <span className="polka-admin-tile-title">Добавить категорию</span>
            <span className="polka-admin-tile-sub">
              {categoriesQuery.isSuccess
                ? `Категорий: ${categoriesQuery.data.length}`
                : 'Или переименовать'}
            </span>
          </span>
          <img
            src="/images/shelf/books.svg"
            alt=""
            className="polka-admin-tile-img"
          />
        </Link>
      </div>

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
