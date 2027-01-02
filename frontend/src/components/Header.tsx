import { useEffect, useState, type FormEvent } from 'react';
import { useQuery } from '@tanstack/react-query';
import { Link, useLocation, useNavigate, useSearchParams } from 'react-router-dom';
import { fetchCategories } from '../api/catalog';
import { useAuth } from '../auth/AuthContext';
import { useCart } from './CartContext';

export function Header() {
  const { isAuthenticated } = useAuth();
  const { totalCount, bumpClass } = useCart();
  const navigate = useNavigate();
  const location = useLocation();
  const [searchParams] = useSearchParams();
  const urlQuery = searchParams.get('q') ?? '';
  const [query, setQuery] = useState(urlQuery);

  useEffect(() => {
    setQuery(urlQuery);
  }, [urlQuery]);

  const categoriesQuery = useQuery({
    queryKey: ['categories'],
    queryFn: fetchCategories,
    staleTime: 60_000,
  });

  const handleSubmit = (event: FormEvent<HTMLFormElement>) => {
    event.preventDefault();
    const trimmed = query.trim();
    if (!trimmed) {
      navigate('/catalog');
      return;
    }
    navigate(`/search?q=${encodeURIComponent(trimmed)}`);
  };

  const activeCategoryParam =
    location.pathname.startsWith('/category/')
      ? location.pathname.replace('/category/', '')
      : searchParams.get('category_id');

  const isCatalogHome =
    location.pathname === '/' ||
    (location.pathname === '/catalog' && !activeCategoryParam);

  return (
    <>
      <header className="polka-header">
        <Link to="/" className="polka-logo">
          Полка
        </Link>
        <Link to="/catalog" className="polka-catalog-btn">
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
            <path d="M2 4h14M2 9h14M2 14h9" />
          </svg>
          Каталог
        </Link>
        <form className="polka-search-form" role="search" onSubmit={handleSubmit}>
          <label htmlFor="polka-search" className="sr-only">
            Поиск товаров
          </label>
          <input
            id="polka-search"
            type="search"
            className="polka-search-input"
            placeholder="Найти товар"
            value={query}
            onChange={(e) => setQuery(e.target.value)}
          />
          <button type="submit" className="polka-search-submit">
            Найти
          </button>
        </form>
        <nav aria-label="Аккаунт" className="polka-account-nav">
          <Link
            to={isAuthenticated ? '/profile' : '/login'}
            className="polka-icon-link"
          >
            <svg
              width="22"
              height="22"
              viewBox="0 0 22 22"
              fill="none"
              stroke="currentColor"
              strokeWidth="2"
              strokeLinecap="round"
              aria-hidden="true"
            >
              <circle cx="11" cy="7" r="4" />
              <path d="M3 20c1-5 4-7 8-7s7 2 8 7" />
            </svg>
            {isAuthenticated ? 'Профиль' : 'Войти'}
          </Link>
          <Link to="/orders" className="polka-icon-link">
            <svg
              width="22"
              height="22"
              viewBox="0 0 22 22"
              fill="none"
              stroke="currentColor"
              strokeWidth="2"
              strokeLinejoin="round"
              aria-hidden="true"
            >
              <path d="M3 7l8-4 8 4v8l-8 4-8-4zM3 7l8 4 8-4M11 11v8" />
            </svg>
            Заказы
          </Link>
          <Link to="/cart" className="polka-icon-link">
            <svg
              width="22"
              height="22"
              viewBox="0 0 22 22"
              fill="none"
              stroke="currentColor"
              strokeWidth="2"
              strokeLinecap="round"
              strokeLinejoin="round"
              aria-hidden="true"
            >
              <path d="M2 3h3l2 11h10l2-8H6" />
              <circle cx="8" cy="18.5" r="1" />
              <circle cx="16" cy="18.5" r="1" />
            </svg>
            <span>Корзина</span>
            {totalCount > 0 ? (
              <span className={['polka-cart-badge', bumpClass].filter(Boolean).join(' ')}>
                {totalCount}
              </span>
            ) : null}
          </Link>
        </nav>
      </header>
      <nav aria-label="Категории" className="polka-cat-nav">
        <Link
          to="/catalog"
          className={[
            'polka-cat-link',
            isCatalogHome ? 'polka-cat-link-active' : '',
          ]
            .filter(Boolean)
            .join(' ')}
        >
          Новинки
        </Link>
        {(categoriesQuery.data ?? []).map((cat) => {
          const active = activeCategoryParam === String(cat.id);
          return (
            <Link
              key={cat.id}
              to={`/category/${cat.id}`}
              className={[
                'polka-cat-link',
                active ? 'polka-cat-link-active' : '',
              ]
                .filter(Boolean)
                .join(' ')}
            >
              {cat.name}
            </Link>
          );
        })}
      </nav>
    </>
  );
}
