import { useInfiniteQuery, useQuery } from '@tanstack/react-query';
import { useParams, useSearchParams } from 'react-router-dom';
import {
  fetchCategories,
  fetchProducts,
  type ProductSort,
} from '../api/catalog';
import { Button, ButtonLink } from '../components/Button';
import { ProductCard } from '../components/ProductCard';
import { Select, type SelectOption } from '../components/Select';
import { ErrorBlock, ProductGridSkeleton } from '../components/StateBlocks';
import { getCardRevealClass, useCardReveal } from '../hooks/useCardReveal';
import { usePageTitle } from '../hooks/usePageTitle';
import { getErrorText } from '../utils/errors';

const PAGE_SIZE = 12;

interface PricePreset {
  id: string;
  label: string;
  priceMin?: number;
  priceMax?: number;
}

const PRICE_PRESETS: readonly PricePreset[] = [
  { id: 'any', label: 'Любая' },
  { id: 'under30', label: 'До 30 €', priceMax: 3000 },
  { id: 'mid', label: 'От 30 до 75 €', priceMin: 3000, priceMax: 7500 },
  { id: 'over75', label: 'От 75 €', priceMin: 7500 },
];

const SORT_OPTIONS: readonly SelectOption<ProductSort>[] = [
  { value: 'newest', label: 'Сначала новые' },
  { value: 'price_asc', label: 'Сначала дешевле' },
  { value: 'price_desc', label: 'Сначала дороже' },
];

function parseNonNegInt(raw: string | null): number | undefined {
  if (!raw) return undefined;
  const n = Number(raw);
  if (!Number.isInteger(n) || n < 0) return undefined;
  return n;
}

function parseSort(raw: string | null): ProductSort {
  if (raw === 'price_asc' || raw === 'price_desc') return raw;
  return 'newest';
}

export function CatalogPage() {
  const { categoryId: routeCategoryId } = useParams<{ categoryId: string }>();
  const [searchParams, setSearchParams] = useSearchParams();

  const q = (searchParams.get('q') ?? '').trim();
  const categoryId =
    parseNonNegInt(routeCategoryId ?? null) ??
    parseNonNegInt(searchParams.get('category_id'));
  const priceMin = parseNonNegInt(searchParams.get('price_min'));
  const priceMax = parseNonNegInt(searchParams.get('price_max'));
  const sort = parseSort(searchParams.get('sort'));

  const categoriesQuery = useQuery({
    queryKey: ['categories'],
    queryFn: fetchCategories,
    staleTime: 60_000,
  });

  const productsQuery = useInfiniteQuery({
    queryKey: ['products', 'catalog', { q, categoryId, priceMin, priceMax, sort }],
    initialPageParam: 0,
    queryFn: ({ pageParam }) =>
      fetchProducts({
        limit: PAGE_SIZE,
        offset: pageParam,
        category_id: categoryId,
        q: q || undefined,
        price_min: priceMin,
        price_max: priceMax,
        sort,
      }),
    getNextPageParam: (lastPage, allPages) => {
      if (lastPage.items.length < PAGE_SIZE) return undefined;
      return allPages.reduce((sum, page) => sum + page.items.length, 0);
    },
  });

  const newestFallbackQuery = useQuery({
    queryKey: ['products', 'empty-fallback'],
    queryFn: () => fetchProducts({ limit: 5, offset: 0, sort: 'newest' }),
    enabled: Boolean(
      q &&
        productsQuery.isSuccess &&
        productsQuery.data.pages.every((page) => page.items.length === 0),
    ),
  });

  const items = productsQuery.data?.pages.flatMap((p) => p.items) ?? [];
  const fallbackItems = newestFallbackQuery.data?.items ?? [];
  const catalogKey = JSON.stringify({ q, categoryId, priceMin, priceMax, sort });
  const revealMap = useCardReveal(
    catalogKey,
    items.map((p) => p.id),
  );
  const fallbackRevealMap = useCardReveal(
    `empty-fallback:${q}`,
    fallbackItems.map((p) => p.id),
  );
  const activeCategory = categoriesQuery.data?.find((c) => c.id === categoryId);
  const pageTitle = activeCategory
    ? activeCategory.name
    : q
      ? `Поиск: ${q}`
      : 'Каталог';
  usePageTitle(pageTitle);

  const activePresetId =
    PRICE_PRESETS.find(
      (preset) => preset.priceMin === priceMin && preset.priceMax === priceMax,
    )?.id ?? 'any';

  const applyPreset = (preset: PricePreset) => {
    const next = new URLSearchParams(searchParams);
    if (preset.priceMin !== undefined) next.set('price_min', String(preset.priceMin));
    else next.delete('price_min');
    if (preset.priceMax !== undefined) next.set('price_max', String(preset.priceMax));
    else next.delete('price_max');
    setSearchParams(next, { replace: false });
  };

  const applySort = (nextSort: ProductSort) => {
    const next = new URLSearchParams(searchParams);
    if (nextSort === 'newest') next.delete('sort');
    else next.set('sort', nextSort);
    setSearchParams(next, { replace: false });
  };

  const heading = q
    ? `Поиск: «${q}»`
    : activeCategory
      ? activeCategory.name
      : 'Все товары';

  if (productsQuery.isSuccess && items.length === 0 && q) {
    return (
      <section>
        <h1 className="polka-h1">По запросу «{q}» ничего нет</h1>
        <p className="polka-empty-search-text">
          Проверьте написание или попробуйте слово короче.
        </p>
        <div className="polka-shelf-tabs polka-empty-search-actions">
          <ButtonLink to="/catalog" variant="primary" size="md">
            Все товары
          </ButtonLink>
          <ButtonLink to="/collections/home" variant="soft" size="md">
            Для дома
          </ButtonLink>
          <ButtonLink to="/collections/sound" variant="soft" size="md">
            Звук
          </ButtonLink>
          <ButtonLink to="/collections/travel" variant="soft" size="md">
            В дорогу
          </ButtonLink>
        </div>
        {fallbackItems.length > 0 ? (
          <section className="polka-section">
            <h2 className="polka-h2">Новинки</h2>
            <div className="polka-grid-5">
              {fallbackItems.map((product) => (
                <ProductCard
                  key={product.id}
                  product={product}
                  compact
                  revealClass={getCardRevealClass(fallbackRevealMap.get(product.id))}
                />
              ))}
            </div>
          </section>
        ) : null}
      </section>
    );
  }

  return (
    <div className="polka-catalog-layout">
      <aside className="polka-catalog-aside">
        <fieldset className="polka-catalog-fieldset">
          <legend className="polka-catalog-legend">Цена</legend>
          <div className="polka-price-chips">
            {PRICE_PRESETS.map((preset) => {
              const selected = preset.id === activePresetId;
              return (
                <Button
                  key={preset.id}
                  size="sm"
                  variant={selected ? 'dark' : 'soft'}
                  className="polka-price-chip"
                  aria-pressed={selected}
                  onClick={() => applyPreset(preset)}
                >
                  {preset.label}
                </Button>
              );
            })}
          </div>
        </fieldset>
      </aside>
      <div className="polka-catalog-body">
        <div className="polka-catalog-head">
          <h1 className="polka-h1">{heading}</h1>
          <Select<ProductSort>
            id="catalog-sort"
            labelPrefix="Порядок"
            value={sort}
            options={SORT_OPTIONS}
            onChange={applySort}
          />
        </div>
        {productsQuery.isLoading ? (
          <ProductGridSkeleton count={8} columns={4} />
        ) : productsQuery.isError ? (
          <ErrorBlock
            message={getErrorText(productsQuery.error)}
            onRetry={() => {
              void productsQuery.refetch();
            }}
          />
        ) : items.length === 0 ? (
          <div className="polka-state-box">
            <p className="polka-auth-muted">По выбранным параметрам товаров не найдено.</p>
            <Button
              variant="soft"
              size="md"
              onClick={() => setSearchParams(new URLSearchParams(), { replace: false })}
            >
              Сбросить фильтры
            </Button>
          </div>
        ) : (
          <>
            <div className="polka-grid-4">
              {items.map((product) => (
                <ProductCard
                  key={product.id}
                  product={product}
                  revealClass={getCardRevealClass(revealMap.get(product.id))}
                />
              ))}
            </div>
            {productsQuery.hasNextPage ? (
              <div className="polka-load-more">
                <Button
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
          </>
        )}
      </div>
    </div>
  );
}
