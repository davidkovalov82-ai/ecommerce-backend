import { useState } from 'react';
import { useInfiniteQuery, useQueryClient } from '@tanstack/react-query';
import { Link, Navigate } from 'react-router-dom';
import {
  archiveProduct,
  fetchMyProducts,
  type ArchivedFilter,
  type Product,
} from '../api/catalog';
import { useAuth } from '../auth/AuthContext';
import { Button, ButtonLink } from '../components/Button';
import { Modal } from '../components/Modal';
import { ProductImage } from '../components/ProductImage';
import { ErrorBlock } from '../components/StateBlocks';
import { useToast } from '../components/Toast';
import { usePageTitle } from '../hooks/usePageTitle';
import { getErrorText } from '../utils/errors';
import { formatPrice } from '../utils/format';

type ProductFilterTab = 'all' | 'active' | 'hidden' | 'archived';

const PAGE_SIZE = 20;

const FILTER_TABS: ReadonlyArray<{ id: ProductFilterTab; label: string }> = [
  { id: 'all', label: 'Все' },
  { id: 'active', label: 'В магазине' },
  { id: 'hidden', label: 'Скрытые' },
  { id: 'archived', label: 'Архив' },
];

function archivedParamForTab(tab: ProductFilterTab): ArchivedFilter {
  return tab === 'archived' ? 'true' : 'false';
}

function getStatusBadge(product: Product): { label: string; className: string } {
  if (product.is_archived) {
    return { label: 'В архиве', className: 'polka-badge polka-badge-neutral' };
  }
  if (product.active) {
    return { label: 'В магазине', className: 'polka-badge polka-badge-green' };
  }
  return { label: 'Скрыт', className: 'polka-badge polka-badge-neutral' };
}

export function SellerProductsPage() {
  usePageTitle('Мои товары');
  const { isAuthenticated, isInitializing } = useAuth();
  const { showToast } = useToast();
  const queryClient = useQueryClient();

  const [tab, setTab] = useState<ProductFilterTab>('all');
  const [archivingTarget, setArchivingTarget] = useState<Product | null>(null);
  const [archiving, setArchiving] = useState(false);
  const [archiveError, setArchiveError] = useState('');

  const archivedParam = archivedParamForTab(tab);

  const productsQuery = useInfiniteQuery({
    queryKey: ['seller-products', archivedParam],
    initialPageParam: 0,
    enabled: isAuthenticated,
    queryFn: ({ pageParam }) =>
      fetchMyProducts({
        limit: PAGE_SIZE,
        offset: pageParam,
        archived: archivedParam,
      }),
    getNextPageParam: (lastPage, allPages) => {
      if (lastPage.items.length < PAGE_SIZE) return undefined;
      return allPages.reduce((sum, page) => sum + page.items.length, 0);
    },
  });

  if (isInitializing) {
    return (
      <div className="polka-state-box" aria-busy="true">
        <p className="polka-auth-muted">Загружаем товары…</p>
      </div>
    );
  }

  if (!isAuthenticated) {
    return <Navigate to="/login?returnTo=%2Fseller%2Fproducts" replace />;
  }

  const rawItems = productsQuery.data?.pages.flatMap((page) => page.items) ?? [];
  const items = rawItems.filter((product) => {
    if (tab === 'active') return !product.is_archived && product.active;
    if (tab === 'hidden') return !product.is_archived && !product.active;
    if (tab === 'archived') return product.is_archived;
    return !product.is_archived;
  });

  const handleConfirmArchive = async () => {
    if (!archivingTarget || archiving) return;
    setArchiving(true);
    setArchiveError('');
    const target = archivingTarget;
    try {
      await archiveProduct(target.id);
      setArchivingTarget(null);
      await queryClient.invalidateQueries({ queryKey: ['seller-products'] });
      await queryClient.invalidateQueries({ queryKey: ['products'] });
      showToast(`В архиве: ${target.title}`, undefined, { durationMs: 3200 });
    } catch (err) {
      setArchiveError(getErrorText(err));
    } finally {
      setArchiving(false);
    }
  };

  return (
    <>
      <div className="polka-seller-head">
        <div className="polka-seller-head-left">
          <h1 className="polka-h1">Продажи</h1>
          <nav aria-label="Разделы" className="polka-seller-tabs">
            <Link
              to="/seller/products"
              aria-current="page"
              className="polka-btn polka-btn-dark polka-btn-md"
            >
              Товары
            </Link>
            <Link
              to="/seller/shipments"
              className="polka-btn polka-btn-soft polka-btn-md"
            >
              Отправления
            </Link>
          </nav>
        </div>
        <ButtonLink to="/seller/products/new" size="lg">
          Добавить товар
        </ButtonLink>
      </div>

      <div className="polka-seller-chips" role="group" aria-label="Фильтр товаров">
        {FILTER_TABS.map((chip) => {
          const active = chip.id === tab;
          return (
            <button
              key={chip.id}
              type="button"
              aria-pressed={active}
              className={[
                'polka-seller-chip',
                active ? 'polka-seller-chip-active' : '',
              ]
                .filter(Boolean)
                .join(' ')}
              onClick={() => setTab(chip.id)}
            >
              {chip.label}
            </button>
          );
        })}
      </div>

      {productsQuery.isLoading ? (
        <div className="polka-state-box polka-mt-16" aria-busy="true">
          <p className="polka-auth-muted">Загружаем ваши товары…</p>
        </div>
      ) : productsQuery.isError ? (
        <div className="polka-mt-16">
          <ErrorBlock
            message={getErrorText(productsQuery.error)}
            onRetry={() => {
              void productsQuery.refetch();
            }}
          />
        </div>
      ) : items.length === 0 ? (
        <div className="polka-state-box polka-mt-16">
          <p className="polka-auth-muted">
            {productsQuery.hasNextPage
              ? 'На загруженной странице таких товаров нет. Нажмите «Показать ещё».'
              : 'Здесь пока пусто.'}
          </p>
          {tab === 'all' && !productsQuery.hasNextPage ? (
            <ButtonLink to="/seller/products/new" size="md">
              Добавить первый товар
            </ButtonLink>
          ) : null}
        </div>
      ) : (
        <div className="polka-seller-table-wrap">
          <table className="polka-seller-table">
            <thead>
              <tr>
                <th scope="col" className="polka-col-product">Товар</th>
                <th scope="col" className="polka-col-price">Цена</th>
                <th scope="col" className="polka-col-stock">Остаток</th>
                <th scope="col" className="polka-col-status">Статус</th>
                <th scope="col" className="polka-col-actions">
                  <span className="sr-only">Действия</span>
                </th>
              </tr>
            </thead>
            <tbody>
              {items.map((product) => {
                const badge = getStatusBadge(product);
                const lowStock = product.stock < 3;
                return (
                  <tr key={product.id}>
                    <th scope="row" className="polka-seller-prod-cell">
                      <div className="polka-seller-prod-info">
                        <span className="polka-seller-thumb">
                          <ProductImage
                            src={product.image_url}
                            alt={product.title}
                            className="polka-seller-thumb-img"
                          />
                        </span>
                        <span className="polka-seller-prod-title">{product.title}</span>
                      </div>
                    </th>
                    <td className="polka-seller-price-cell">
                      {formatPrice(product.price_minor, product.currency)}
                    </td>
                    <td
                      className={
                        lowStock ? 'polka-seller-stock-low' : 'polka-seller-stock-ok'
                      }
                    >
                      {product.stock === 0 ? 'Закончился' : product.stock}
                    </td>
                    <td>
                      <span className={badge.className}>{badge.label}</span>
                    </td>
                    <td>
                      {!product.is_archived ? (
                        <div className="polka-seller-row-actions">
                          <ButtonLink
                            to={`/seller/products/${product.id}/edit`}
                            variant="soft"
                            size="sm"
                          >
                            Изменить
                          </ButtonLink>
                          <Button
                            type="button"
                            variant="danger"
                            size="sm"
                            onClick={() => {
                              setArchiveError('');
                              setArchivingTarget(product);
                            }}
                          >
                            В архив
                          </Button>
                        </div>
                      ) : null}
                    </td>
                  </tr>
                );
              })}
            </tbody>
          </table>
        </div>
      )}

      {productsQuery.hasNextPage ? (
        <div className="polka-load-more">
          <Button
            type="button"
            variant="soft"
            size="lg"
            disabled={productsQuery.isFetchingNextPage}
            onClick={() => {
              void productsQuery.fetchNextPage();
            }}
          >
            {productsQuery.isFetchingNextPage ? 'Загрузка…' : 'Показать ещё'}
          </Button>
        </div>
      ) : null}

      <Modal
        open={Boolean(archivingTarget)}
        title="Убрать товар в архив?"
        description={
          archivingTarget
            ? `«${archivingTarget.title}» пропадёт из магазина. Вернуть его из архива нельзя, но старые заказы останутся.`
            : ''
        }
        cancelLabel="Оставить"
        confirmLabel="Убрать в архив"
        busy={archiving}
        onCancel={() => {
          if (archiving) return;
          setArchivingTarget(null);
          setArchiveError('');
        }}
        onConfirm={() => void handleConfirmArchive()}
      >
        {archiveError ? (
          <div role="alert" className="polka-auth-error">
            {archiveError}
          </div>
        ) : null}
      </Modal>
    </>
  );
}
