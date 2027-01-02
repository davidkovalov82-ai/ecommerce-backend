import { useEffect, useRef, useState, type FormEvent } from 'react';
import { useQuery } from '@tanstack/react-query';
import { Link, useLocation, useNavigate, useSearchParams } from 'react-router-dom';
import { fetchCategories } from '../api/catalog';
import { useAuth } from '../auth/AuthContext';
import { getCatalogMenuTileMeta } from '../config/catalogMenu';
import { AvatarCircle } from './AvatarCircle';
import { useCart } from './CartContext';

export interface HeaderProps {
  menuOpen: boolean;
  onToggleMenu: (trigger: HTMLButtonElement | null) => void;
  onCloseMenu: (restoreFocus?: boolean) => void;
  getActiveTrigger: () => HTMLButtonElement | null;
}

export function Header({
  menuOpen,
  onToggleMenu,
  onCloseMenu,
  getActiveTrigger,
}: HeaderProps) {
  const { user, previewAvatar, previewAvatarUrl, isAuthenticated } = useAuth();
  const { totalCount, bumpClass } = useCart();
  const navigate = useNavigate();
  const [searchParams] = useSearchParams();
  const urlQuery = searchParams.get('q') ?? '';
  const [query, setQuery] = useState(urlQuery);
  const catalogBtnRef = useRef<HTMLButtonElement>(null);
  const menuRef = useRef<HTMLDivElement>(null);

  useEffect(() => {
    setQuery(urlQuery);
  }, [urlQuery]);

  const categoriesQuery = useQuery({
    queryKey: ['categories'],
    queryFn: fetchCategories,
    staleTime: 60_000,
  });

  useEffect(() => {
    if (!menuOpen) return;

    const handleKeyDown = (event: KeyboardEvent) => {
      if (event.key === 'Escape') {
        event.preventDefault();
        onCloseMenu(true);
        return;
      }

      if (event.key !== 'Tab') return;
      const menuEl = menuRef.current;
      if (!menuEl) return;

      const menuFocusables = Array.from(
        menuEl.querySelectorAll<HTMLElement>('a[href], button:not([disabled])'),
      );
      const trigger = getActiveTrigger() ?? catalogBtnRef.current;
      const focusables: HTMLElement[] = trigger
        ? [trigger, ...menuFocusables]
        : menuFocusables;

      if (focusables.length === 0) return;

      const active = document.activeElement as HTMLElement | null;
      const currentIdx = active ? focusables.indexOf(active) : -1;

      event.preventDefault();
      if (event.shiftKey) {
        const prevIdx = currentIdx <= 0 ? focusables.length - 1 : currentIdx - 1;
        focusables[prevIdx]?.focus();
      } else {
        const nextIdx =
          currentIdx === -1 || currentIdx >= focusables.length - 1
            ? 0
            : currentIdx + 1;
        focusables[nextIdx]?.focus();
      }
    };

    document.addEventListener('keydown', handleKeyDown);
    return () => document.removeEventListener('keydown', handleKeyDown);
  }, [menuOpen, onCloseMenu, getActiveTrigger]);

  const handleSubmit = (event: FormEvent<HTMLFormElement>) => {
    event.preventDefault();
    onCloseMenu(false);
    const trimmed = query.trim();
    if (!trimmed) {
      navigate('/catalog');
      return;
    }
    navigate(`/search?q=${encodeURIComponent(trimmed)}`);
  };

  const categories = categoriesQuery.data ?? [];

  return (
    <div className="polka-header-wrap">
      <div className="polka-container">
        <header className="polka-header">
          <Link to="/" className="polka-logo" onClick={() => onCloseMenu(false)}>
            Полка
          </Link>
          <button
            ref={catalogBtnRef}
            type="button"
            className="polka-catalog-btn"
            aria-expanded={menuOpen}
            aria-controls="polka-catalog-menu"
            onClick={() => onToggleMenu(catalogBtnRef.current)}
          >
            <span className="polka-burger" aria-hidden="true">
              <span className="polka-burger-mid" />
            </span>
            <span>Каталог</span>
          </button>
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
            {isAuthenticated && user?.role === 'admin' ? (
              <Link
                to="/admin"
                className="polka-icon-link"
                onClick={() => onCloseMenu(false)}
              >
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
                  <path d="M4 4h6v6H4zM12 4h6v6h-6zM4 12h6v6H4zM12 12h6v6h-6z" />
                </svg>
                <span>Админка</span>
              </Link>
            ) : null}
            <Link
              to={isAuthenticated ? '/profile' : '/login'}
              className="polka-icon-link"
              onClick={() => onCloseMenu(false)}
            >
              {isAuthenticated ? (
                <AvatarCircle
                  avatar={previewAvatar ?? user?.avatar}
                  avatarUrl={
                    previewAvatarUrl !== undefined ? previewAvatarUrl : user?.avatar_url
                  }
                  size="header"
                />
              ) : (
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
              )}
              <span>{isAuthenticated ? 'Профиль' : 'Войти'}</span>
            </Link>
            <Link
              to="/orders"
              className="polka-icon-link"
              onClick={() => onCloseMenu(false)}
            >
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
              <span>Заказы</span>
            </Link>
            <Link
              to="/cart"
              className="polka-icon-link"
              onClick={() => onCloseMenu(false)}
            >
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
      </div>

      <div
        id="polka-catalog-menu"
        ref={menuRef}
        className={[
          'polka-catalog-menu',
          menuOpen ? 'polka-catalog-menu-on' : '',
        ]
          .filter(Boolean)
          .join(' ')}
        role="region"
        aria-label="Меню каталога"
        aria-hidden={!menuOpen}
        inert={!menuOpen}
      >
        <div className="polka-container">
          <div className="polka-menu-grid">
            {categories.map((cat, idx) => {
              const meta = getCatalogMenuTileMeta(cat.name, idx);
              const delayIdx = Math.min(idx, 11);
              return (
                <Link
                  key={cat.id}
                  to={`/category/${cat.id}`}
                  tabIndex={menuOpen ? undefined : -1}
                  className={`polka-menu-cat polka-tone-${meta.tone} polka-menu-delay-${delayIdx}`}
                  onClick={() => onCloseMenu(false)}
                >
                  <span className="polka-menu-cat-copy">
                    <span className="polka-menu-cat-title">{cat.name}</span>
                    {meta.subtitle ? (
                      <span className="polka-menu-cat-sub">{meta.subtitle}</span>
                    ) : null}
                  </span>
                  {meta.svg ? (
                    <span className="polka-menu-art" aria-hidden="true">
                      <img src={meta.svg} alt="" className="polka-menu-art-img" />
                    </span>
                  ) : null}
                </Link>
              );
            })}
          </div>
          <div className="polka-menu-foot">
            <Link
              to="/catalog"
              tabIndex={menuOpen ? undefined : -1}
              className="polka-btn polka-btn-dark polka-btn-md"
              onClick={() => onCloseMenu(false)}
            >
              Все товары
            </Link>
          </div>
        </div>
      </div>
    </div>
  );
}

export function CategoryNav() {
  const location = useLocation();
  const [searchParams] = useSearchParams();

  const categoriesQuery = useQuery({
    queryKey: ['categories'],
    queryFn: fetchCategories,
    staleTime: 60_000,
  });

  const activeCategoryParam = location.pathname.startsWith('/category/')
    ? location.pathname.replace('/category/', '')
    : searchParams.get('category_id');

  const isCatalogHome =
    location.pathname === '/' ||
    (location.pathname === '/catalog' && !activeCategoryParam);

  return (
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
  );
}
