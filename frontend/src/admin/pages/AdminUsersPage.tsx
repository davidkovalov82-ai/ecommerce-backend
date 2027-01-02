import { useEffect, useRef, useState, type KeyboardEvent } from 'react';
import { useQuery, useQueryClient } from '@tanstack/react-query';
import { useSearchParams } from 'react-router-dom';
import { useAuth } from '../../auth/AuthContext';
import { Button } from '../../components/Button';
import { Input } from '../../components/Input';
import { ErrorBlock } from '../../components/StateBlocks';
import { useToast } from '../../components/Toast';
import { usePageTitle } from '../../hooks/usePageTitle';
import { getErrorText } from '../../utils/errors';
import {
  blockUser,
  closeUser,
  fetchAdminUsers,
  unblockUser,
  type AdminRole,
  type AdminUserItem,
  type AdminUserStatus,
} from '../api';

const PAGE_SIZE = 20;

type ModerationAction = 'block' | 'unblock' | 'close';

const STATUS_CHIPS: ReadonlyArray<{ value: AdminUserStatus | ''; label: string }> = [
  { value: '', label: 'Все' },
  { value: 'active', label: 'Активные' },
  { value: 'blocked', label: 'Заблокированные' },
  { value: 'closed', label: 'Закрытые' },
];

const ROLE_CHIPS: ReadonlyArray<{ value: AdminRole | ''; label: string }> = [
  { value: '', label: 'Все роли' },
  { value: 'customer', label: 'Покупатели' },
  { value: 'admin', label: 'Админы' },
];

function parseStatus(raw: string | null): AdminUserStatus | '' {
  if (raw === 'active' || raw === 'blocked' || raw === 'closed') return raw;
  return '';
}

function parseRole(raw: string | null): AdminRole | '' {
  if (raw === 'customer' || raw === 'admin') return raw;
  return '';
}

function parsePage(raw: string | null): number {
  if (!raw) return 1;
  const n = Number(raw);
  if (!Number.isInteger(n) || n < 1) return 1;
  return n;
}

function getStatusBadge(status: string): { label: string; className: string } {
  if (status === 'blocked') {
    return { label: 'Заблокирован', className: 'polka-badge polka-badge-danger' };
  }
  if (status === 'closed') {
    return { label: 'Закрыт', className: 'polka-badge polka-badge-neutral' };
  }
  return { label: 'Активен', className: 'polka-badge polka-badge-green' };
}

function getRoleLabel(role: string): string {
  return role === 'admin' ? 'Админ' : 'Покупатель';
}

interface ModerationModalProps {
  user: AdminUserItem | null;
  action: ModerationAction | null;
  busy: boolean;
  error: string;
  onCancel: () => void;
  onConfirm: (reason: string) => void;
}

function ModerationConfirmModal({
  user,
  action,
  busy,
  error,
  onCancel,
  onConfirm,
}: ModerationModalProps) {
  const [reason, setReason] = useState('');
  const [validationError, setValidationError] = useState('');
  const dialogRef = useRef<HTMLDivElement>(null);
  const previousFocusRef = useRef<HTMLElement | null>(null);

  useEffect(() => {
    if (!user || !action) return;
    setReason('');
    setValidationError('');
    previousFocusRef.current = document.activeElement as HTMLElement | null;
    const input = dialogRef.current?.querySelector<HTMLElement>('input, button');
    input?.focus();
    return () => {
      previousFocusRef.current?.focus();
    };
  }, [user, action]);

  if (!user || !action) return null;

  const isReasonRequired = action === 'block' || action === 'close';
  const title =
    action === 'block'
      ? `Заблокировать ${user.email}?`
      : action === 'close'
        ? `Закрыть аккаунт ${user.email}?`
        : `Разблокировать ${user.email}?`;

  const description =
    action === 'block'
      ? 'Пользователь сразу выйдет на всех устройствах и не сможет войти. Блокировку можно будет снять позже.'
      : action === 'close'
        ? 'Пользователь сразу выйдет на всех устройствах и больше никогда не сможет войти.'
        : 'Пользователь сможет снова войти в аккаунт. Старые сессии останутся завершёнными.';

  const confirmLabel =
    action === 'block'
      ? 'Заблокировать'
      : action === 'close'
        ? 'Закрыть аккаунт'
        : 'Разблокировать';

  const confirmVariant = action === 'unblock' ? 'primary' : 'danger';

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
    if (isReasonRequired && !trimmed) {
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
        aria-labelledby="polka-mod-confirm-title"
        onKeyDown={handleKeyDown}
      >
        <h2 id="polka-mod-confirm-title" className="polka-h2-sub">
          {title}
        </h2>
        <p className="polka-auth-muted">{description}</p>
        {action === 'close' ? (
          <div role="note" className="polka-admin-warning-box">
            Это действие нельзя отменить. Разблокировать закрытый аккаунт невозможно.
          </div>
        ) : null}

        <Input
          id="admin-moderation-reason"
          label={isReasonRequired ? 'Причина' : 'Причина (необязательно)'}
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
            Отмена
          </Button>
          <Button variant={confirmVariant} size="md" disabled={busy} onClick={handleSubmit}>
            {busy ? 'Сохраняем…' : confirmLabel}
          </Button>
        </div>
      </div>
    </div>
  );
}

export function AdminUsersPage() {
  usePageTitle('Пользователи');
  const { user: currentUser } = useAuth();
  const { showToast } = useToast();
  const queryClient = useQueryClient();
  const [searchParams, setSearchParams] = useSearchParams();

  const emailParam = searchParams.get('email') ?? '';
  const roleFilter = parseRole(searchParams.get('role'));
  const statusFilter = parseStatus(searchParams.get('status'));
  const page = parsePage(searchParams.get('page'));
  const offset = (page - 1) * PAGE_SIZE;

  const [selectedUser, setSelectedUser] = useState<AdminUserItem | null>(null);
  const [pendingAction, setPendingAction] = useState<ModerationAction | null>(null);
  const [actionBusy, setActionBusy] = useState(false);
  const [actionError, setActionError] = useState('');
  const actionLockRef = useRef(false);

  const usersQuery = useQuery({
    queryKey: ['admin-users', { email: emailParam, role: roleFilter, status: statusFilter, page }],
    queryFn: () =>
      fetchAdminUsers({
        limit: PAGE_SIZE,
        offset,
        email: emailParam,
        role: roleFilter,
        status: statusFilter,
      }),
  });

  const activeAdminsQuery = useQuery({
    queryKey: ['admin-active-admins'],
    queryFn: () => fetchAdminUsers({ limit: 1, offset: 0, role: 'admin', status: 'active' }),
    staleTime: 30_000,
  });

  const updateFilters = (patch: {
    email?: string;
    role?: AdminRole | '';
    status?: AdminUserStatus | '';
    page?: number;
  }) => {
    const next = new URLSearchParams(searchParams);
    if (patch.email !== undefined) {
      if (patch.email) next.set('email', patch.email);
      else next.delete('email');
    }
    if (patch.role !== undefined) {
      if (patch.role) next.set('role', patch.role);
      else next.delete('role');
    }
    if (patch.status !== undefined) {
      if (patch.status) next.set('status', patch.status);
      else next.delete('status');
    }
    if (patch.page !== undefined) {
      if (patch.page > 1) next.set('page', String(patch.page));
      else next.delete('page');
    }
    setSearchParams(next, { replace: true });
  };

  const rows = usersQuery.data?.items ?? [];
  const total = usersQuery.data?.total ?? 0;
  const totalPages = Math.max(1, Math.ceil(total / PAGE_SIZE));
  const activeAdminsTotal = activeAdminsQuery.data?.total;

  const isSelf = (u: AdminUserItem) => currentUser?.id === u.id;
  const isLastActiveAdmin = (u: AdminUserItem) =>
    u.role === 'admin' &&
    u.status === 'active' &&
    activeAdminsTotal !== undefined &&
    activeAdminsTotal <= 1;

  const handleDrawerKeyDown = (event: KeyboardEvent<HTMLDivElement>) => {
    if (event.key === 'Escape' && !pendingAction) {
      event.preventDefault();
      setSelectedUser(null);
    }
  };

  const handleConfirmModeration = async (reason: string) => {
    if (!selectedUser || !pendingAction || actionLockRef.current) return;
    actionLockRef.current = true;
    setActionBusy(true);
    setActionError('');
    const target = selectedUser;
    const action = pendingAction;
    try {
      const updated =
        action === 'block'
          ? await blockUser(target.id, reason)
          : action === 'close'
            ? await closeUser(target.id, reason)
            : await unblockUser(target.id, reason);

      setSelectedUser({ ...target, status: updated.status });
      setPendingAction(null);
      await queryClient.invalidateQueries({ queryKey: ['admin-users'] });
      await queryClient.invalidateQueries({ queryKey: ['admin-active-admins'] });

      const message =
        action === 'block'
          ? `Заблокирован: ${target.email}`
          : action === 'close'
            ? `Аккаунт закрыт: ${target.email}`
            : `Разблокирован: ${target.email}`;
      showToast(message, undefined, { durationMs: 3600 });
    } catch (err) {
      setActionError(getErrorText(err));
    } finally {
      actionLockRef.current = false;
      setActionBusy(false);
    }
  };

  const startFrom = total === 0 ? 0 : offset + 1;
  const endTo = Math.min(total, offset + rows.length);

  return (
    <>
      <div className="polka-admin-head">
        <h1 className="polka-admin-title">Пользователи</h1>
      </div>

      <div className="polka-admin-toolbar">
        <div className="polka-admin-search-wrap">
          <Input
            id="admin-users-search"
            type="search"
            label="Поиск по email"
            value={emailParam}
            onChange={(e) => updateFilters({ email: e.target.value, page: 1 })}
          />
        </div>

        <div className="polka-admin-filter-groups">
          <div className="polka-admin-chips" role="group" aria-label="Фильтр по статусу">
            {STATUS_CHIPS.map((chip) => {
              const active = statusFilter === chip.value;
              return (
                <button
                  key={chip.value || 'all'}
                  type="button"
                  aria-pressed={active}
                  className={['polka-admin-chip', active ? 'polka-admin-chip-active' : '']
                    .filter(Boolean)
                    .join(' ')}
                  onClick={() => updateFilters({ status: chip.value, page: 1 })}
                >
                  {chip.label}
                </button>
              );
            })}
          </div>

          <div className="polka-admin-chips" role="group" aria-label="Фильтр по роли">
            {ROLE_CHIPS.map((chip) => {
              const active = roleFilter === chip.value;
              return (
                <button
                  key={chip.value || 'all-roles'}
                  type="button"
                  aria-pressed={active}
                  className={['polka-admin-chip', active ? 'polka-admin-chip-active' : '']
                    .filter(Boolean)
                    .join(' ')}
                  onClick={() => updateFilters({ role: chip.value, page: 1 })}
                >
                  {chip.label}
                </button>
              );
            })}
          </div>
        </div>
      </div>

      {usersQuery.isLoading ? (
        <div className="polka-state-box polka-mt-16" aria-busy="true">
          <p className="polka-auth-muted">Загружаем пользователей…</p>
        </div>
      ) : usersQuery.isError ? (
        <div className="polka-mt-16">
          <ErrorBlock
            message={getErrorText(usersQuery.error)}
            onRetry={() => {
              void usersQuery.refetch();
            }}
          />
        </div>
      ) : rows.length === 0 ? (
        <div className="polka-admin-empty polka-mt-16">
          Никого не нашли. Проверьте адрес или снимите фильтр.
        </div>
      ) : (
        <>
          <div className="polka-admin-table-wrap">
            <table className="polka-admin-table">
              <thead>
                <tr>
                  <th scope="col">Email</th>
                  <th scope="col">Имя</th>
                  <th scope="col">Роль</th>
                  <th scope="col">Статус</th>
                  <th scope="col" aria-label="Действия" />
                </tr>
              </thead>
              <tbody>
                {rows.map((row) => {
                  const badge = getStatusBadge(row.status);
                  return (
                    <tr key={row.id}>
                      <th scope="row" className="polka-admin-user-email">
                        {row.email}
                      </th>
                      <td className="polka-admin-user-name">
                        {row.display_name?.trim() || 'Без имени'}
                      </td>
                      <td className="polka-admin-user-role">
                        {getRoleLabel(row.role)}
                      </td>
                      <td className="polka-admin-user-status">
                        <span className={badge.className}>{badge.label}</span>
                      </td>
                      <td className="polka-admin-user-actions">
                        <div className="polka-admin-row-actions">
                          <Button
                            type="button"
                            variant="soft"
                            size="md"
                            onClick={() => {
                              setActionError('');
                              setPendingAction(null);
                              setSelectedUser(row);
                            }}
                          >
                            Открыть
                          </Button>
                        </div>
                      </td>
                    </tr>
                  );
                })}
              </tbody>
            </table>
          </div>

          <div className="polka-admin-pagination">
            <span className="polka-admin-page-info">
              Показаны {startFrom}–{endTo} из {total}
            </span>
            {totalPages > 1 ? (
              <div className="polka-admin-page-btns">
                <Button
                  type="button"
                  variant="soft"
                  size="md"
                  disabled={page <= 1}
                  onClick={() => updateFilters({ page: page - 1 })}
                >
                  Назад
                </Button>
                <Button
                  type="button"
                  variant="soft"
                  size="md"
                  disabled={page >= totalPages}
                  onClick={() => updateFilters({ page: page + 1 })}
                >
                  Вперёд
                </Button>
              </div>
            ) : null}
          </div>
        </>
      )}

      {selectedUser ? (
        <div
          className="polka-admin-drawer-backdrop"
          role="presentation"
          onClick={(e) => {
            if (e.target === e.currentTarget && !pendingAction) {
              setSelectedUser(null);
            }
          }}
          onKeyDown={handleDrawerKeyDown}
        >
          <div
            className="polka-admin-drawer"
            role="dialog"
            aria-modal="true"
            aria-label={selectedUser.email}
          >
            <div className="polka-admin-drawer-head">
              <div>
                <h2 className="polka-admin-drawer-title">
                  {selectedUser.display_name?.trim() || 'Без имени'}
                </h2>
                <p className="polka-admin-drawer-email">{selectedUser.email}</p>
              </div>
              <button
                type="button"
                className="polka-admin-icon-close"
                aria-label="Закрыть карточку"
                onClick={() => setSelectedUser(null)}
              >
                <svg
                  width="18"
                  height="18"
                  viewBox="0 0 18 18"
                  fill="none"
                  stroke="currentColor"
                  strokeWidth="2"
                  strokeLinecap="round"
                  aria-hidden="true"
                >
                  <path d="M3 3l12 12M15 3L3 15" />
                </svg>
              </button>
            </div>

            <div>
              <div className="polka-admin-kv">
                <span className="polka-admin-kv-label">Статус</span>
                <span className="polka-admin-kv-val">
                  <span className={getStatusBadge(selectedUser.status).className}>
                    {getStatusBadge(selectedUser.status).label}
                  </span>
                </span>
              </div>
              <div className="polka-admin-kv">
                <span className="polka-admin-kv-label">Роль</span>
                <span className="polka-admin-kv-val">{getRoleLabel(selectedUser.role)}</span>
              </div>
              <div className="polka-admin-kv">
                <span className="polka-admin-kv-label">Номер</span>
                <span className="polka-admin-kv-val">{selectedUser.id}</span>
              </div>
            </div>

            {isSelf(selectedUser) ? (
              <p className="polka-auth-muted">
                Это вы. Свой аккаунт заблокировать или закрыть нельзя.
              </p>
            ) : selectedUser.status === 'closed' ? (
              <p className="polka-auth-muted">
                Аккаунт закрыт. Войти в него нельзя.
              </p>
            ) : isLastActiveAdmin(selectedUser) ? (
              <p className="polka-auth-muted">
                Это единственный активный администратор. Заблокировать или закрыть его нельзя.
              </p>
            ) : selectedUser.status === 'blocked' ? (
              <div className="polka-admin-drawer-actions">
                <p className="polka-auth-muted">Войти в аккаунт сейчас нельзя.</p>
                <div className="polka-admin-drawer-btns">
                  <Button
                    type="button"
                    variant="primary"
                    size="md"
                    onClick={() => {
                      setActionError('');
                      setPendingAction('unblock');
                    }}
                  >
                    Разблокировать
                  </Button>
                </div>
              </div>
            ) : (
              <div className="polka-admin-drawer-actions">
                <div className="polka-admin-drawer-btns">
                  <Button
                    type="button"
                    variant="danger"
                    size="md"
                    onClick={() => {
                      setActionError('');
                      setPendingAction('block');
                    }}
                  >
                    Заблокировать
                  </Button>
                  <Button
                    type="button"
                    variant="soft"
                    size="md"
                    onClick={() => {
                      setActionError('');
                      setPendingAction('close');
                    }}
                  >
                    Закрыть аккаунт
                  </Button>
                </div>
                <p className="polka-auth-muted">
                  Пользователь сразу выйдет на всех устройствах. Блокировку можно снять, а закрытие — нет.
                </p>
              </div>
            )}
          </div>
        </div>
      ) : null}

      <ModerationConfirmModal
        user={pendingAction ? selectedUser : null}
        action={pendingAction}
        busy={actionBusy}
        error={actionError}
        onCancel={() => {
          if (actionBusy) return;
          setPendingAction(null);
          setActionError('');
        }}
        onConfirm={(reason) => void handleConfirmModeration(reason)}
      />
    </>
  );
}
