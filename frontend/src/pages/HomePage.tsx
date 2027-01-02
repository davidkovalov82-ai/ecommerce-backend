import { useQuery } from '@tanstack/react-query';
import { Link } from 'react-router-dom';
import { fetchCategories, fetchProducts } from '../api/catalog';
import { ProductCard } from '../components/ProductCard';
import { ErrorBlock, ProductGridSkeleton } from '../components/StateBlocks';
import { getCardRevealClass, useCardReveal } from '../hooks/useCardReveal';
import { usePageTitle } from '../hooks/usePageTitle';
import { getErrorText } from '../utils/errors';

const MOBILE_CAT_TILES = [
  { label: 'Техника', categoryName: 'Электроника', svg: '/images/shelf/speaker.svg', cls: 'polka-mob-cat-blue' },
  { label: 'Дом', categoryName: 'Дом', svg: '/images/shelf/chair.svg', cls: 'polka-mob-cat-yellow' },
  { label: 'Кухня', categoryName: 'Кухня', svg: '/images/shelf/kettle.svg', cls: 'polka-mob-cat-peach' },
  { label: 'Одежда', categoryName: 'Одежда и обувь', svg: '/images/shelf/backpack.svg', cls: 'polka-mob-cat-green' },
] as const;

export function HomePage() {
  usePageTitle();
  const newestQuery = useQuery({
    queryKey: ['products', 'home-newest'],
    queryFn: () => fetchProducts({ limit: 10, offset: 0, sort: 'newest' }),
  });

  const categoriesQuery = useQuery({
    queryKey: ['categories'],
    queryFn: fetchCategories,
    staleTime: 60_000,
  });

  const newestItems = newestQuery.data?.items ?? [];
  const revealMap = useCardReveal(
    'home-newest',
    newestItems.map((p) => p.id),
  );

  const categoryIdByName = new Map<string, number>();
  for (const cat of categoriesQuery.data ?? []) {
    categoryIdByName.set(cat.name.trim().toLowerCase(), cat.id);
  }

  return (
    <>
      <section className="polka-hero">
        <Link to="/collections/home" className="polka-tile polka-hero-big">
          <div className="polka-hero-big-copy">
            <h1 className="polka-hero-title">Дом, куда хочется вернуться</h1>
            <p className="polka-hero-subtitle">Свет, мебель и зелень</p>
            <span className="polka-btn polka-btn-dark polka-btn-lg">Товары для дома</span>
          </div>
          <div className="polka-hero-pics" aria-hidden="true">
            <span className="polka-drop polka-hero-lamp-wrap">
              <svg className="polka-glow" viewBox="0 0 240 240" aria-hidden="true">
                <path d="M70 122h100l46 100H24z" fill="#FFF9DC" />
              </svg>
              <img
                src="/images/shelf/lamp.svg"
                alt=""
                className="polka-hero-lamp-img"
              />
            </span>
            <span className="polka-drop polka-hero-chair-wrap">
              <img
                src="/images/shelf/chair.svg"
                alt=""
                className="polka-hop polka-hero-chair-img"
              />
            </span>
            <span className="polka-drop polka-hero-plant-wrap">
              <img
                src="/images/shelf/plant.svg"
                alt=""
                className="polka-sway polka-hero-plant-img"
              />
            </span>
          </div>
        </Link>
        <Link
          to="/collections/sound"
          className="polka-tile polka-hero-small polka-hero-blue"
        >
          <div>
            <h2 className="polka-hero-small-title">Звук</h2>
            <p className="polka-hero-small-text">Наушники и колонки</p>
          </div>
          <span className="polka-drop polka-hero-small-art" aria-hidden="true">
            <img
              src="/images/shelf/headphones.svg"
              alt=""
              className="polka-hop polka-hero-small-img"
            />
          </span>
        </Link>
        <Link
          to="/collections/travel"
          className="polka-tile polka-hero-small polka-hero-peach"
        >
          <div>
            <h2 className="polka-hero-small-title">В дорогу</h2>
            <p className="polka-hero-small-text">Рюкзаки и кроссовки</p>
          </div>
          <span className="polka-drop polka-hero-small-art" aria-hidden="true">
            <img
              src="/images/shelf/backpack.svg"
              alt=""
              className="polka-sway polka-hero-small-img"
            />
          </span>
        </Link>
      </section>

      <nav aria-label="Быстрые категории" className="polka-mob-cats">
        {MOBILE_CAT_TILES.map((tile) => {
          const catId = categoryIdByName.get(tile.categoryName.toLowerCase());
          const to = catId ? `/category/${catId}` : '/catalog';
          return (
            <Link key={tile.label} to={to} className={`polka-tile polka-mob-cat ${tile.cls}`}>
              <img src={tile.svg} alt="" className="polka-mob-cat-img" />
              <span>{tile.label}</span>
            </Link>
          );
        })}
      </nav>

      <section className="polka-section">
        <div className="polka-section-head">
          <h2 className="polka-h2">Новинки</h2>
          <Link to="/catalog" className="polka-section-link">
            Показать все
          </Link>
        </div>
        {newestQuery.isLoading ? (
          <ProductGridSkeleton count={10} columns={5} />
        ) : newestQuery.isError ? (
          <ErrorBlock
            message={getErrorText(newestQuery.error)}
            onRetry={() => {
              void newestQuery.refetch();
            }}
          />
        ) : newestItems.length > 0 ? (
          <div className="polka-grid-5">
            {newestItems.map((product) => (
              <ProductCard
                key={product.id}
                product={product}
                revealClass={getCardRevealClass(revealMap.get(product.id))}
              />
            ))}
          </div>
        ) : (
          <div className="polka-state-box">
            <p className="polka-auth-muted">Пока товаров нет. Загляните чуть позже.</p>
          </div>
        )}
      </section>
    </>
  );
}
