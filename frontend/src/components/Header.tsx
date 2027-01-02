import { useEffect, useRef, useState, type FormEvent, type KeyboardEvent as ReactKeyboardEvent } from 'react';
import { useQuery } from '@tanstack/react-query';
import { Link, useLocation, useNavigate, useSearchParams } from 'react-router-dom';
import { fetchCategories } from '../api/catalog';
import { useAuth } from '../auth/AuthContext';
import { getCatalogMenuTileMeta } from '../config/catalogMenu';
import {
  clearSearchHistory,
  loadSearchHistory,
  removeSearchQuery,
  saveSearchQuery,
} from '../utils/searchHistory';
import { AvatarCircle } from './AvatarCircle';
import { useCart } from './CartContext';
import { useFavorites } from './FavoritesContext';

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
  const { totalFavorites } = useFavorites();
  const navigate = useNavigate();
  const [searchParams] = useSearchParams();
  const urlQuery = searchParams.get('q') ?? '';
  const [query, setQuery] = useState(urlQuery);
  const [history, setHistory] = useState<string[]>(() =>
    loadSearchHistory(isAuthenticated ? user?.id : null),
  );
  const [historyOpen, setHistoryOpen] = useState(false);
  const [activeHistIdx, setActiveHistIdx] = useState(-1);
  const catalogBtnRef = useRef<HTMLButtonElement>(null);
  const menuRef = useRef<HTMLDivElement>(null);
  const searchWrapRef = useRef<HTMLDivElement>(null);
  const searchInputRef = useRef<HTMLInputElement>(null);
  const queryRef = useRef(query);
  queryRef.current = query;

  const historyUserId = isAuthenticated ? (user?.id ?? null) : null;

  useEffect(() => {
    setQuery(urlQuery);
  }, [urlQuery]);

  useEffect(() => {
    const fresh = loadSearchHistory(historyUserId);
    setHistory(fresh);
    setActiveHistIdx(-1);
    const inputFocused = document.activeElement === searchInputRef.current;
    setHistoryOpen(
      inputFocused && queryRef.current.trim() === '' && fresh.length > 0,
    );
  }, [historyUserId]);

  useEffect(() => {
    if (!historyOpen) return;
    const handleOutside = (event: MouseEvent) => {
      if (
        searchWrapRef.current &&
        !searchWrapRef.current.contains(event.target as Node)
      ) {
        setHistoryOpen(false);
        setActiveHistIdx(-1);
      }
    };
    document.addEventListener('mousedown', handleOutside);
    return () => document.removeEventListener('mousedown', handleOutside);
  }, [historyOpen]);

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

  const runSearch = (rawTerm: string) => {
    onCloseMenu(false);
    const trimmed = rawTerm.trim();
    setQuery(trimmed);
    setHistoryOpen(false);
    setActiveHistIdx(-1);
    searchInputRef.current?.blur();
    if (!trimmed) {
      navigate('/catalog');
      return;
    }
    setHistory(saveSearchQuery(historyUserId, trimmed));
    navigate(`/search?q=${encodeURIComponent(trimmed)}`);
  };

  const handleSubmit = (event: FormEvent<HTMLFormElement>) => {
    event.preventDefault();
    runSearch(query);
  };

  const handleSearchKeyDown = (event: ReactKeyboardEvent<HTMLInputElement>) => {
    if (event.key === 'Escape') {
      if (historyOpen) {
        event.preventDefault();
        setHistoryOpen(false);
        setActiveHistIdx(-1);
      }
      return;
    }
    if (!historyOpen || history.length === 0) return;
    if (event.key === 'ArrowDown') {
      event.preventDefault();
      setActiveHistIdx((prev) => (prev + 1) % history.length);
    } else if (event.key === 'ArrowUp') {
      event.preventDefault();
      setActiveHistIdx((prev) => (prev <= 0 ? history.length - 1 : prev - 1));
    } else if (event.key === 'Enter' && activeHistIdx >= 0) {
      const selected = history[activeHistIdx];
      if (selected) {
        event.preventDefault();
        runSearch(selected);
      }
    }
  };

  const showHistoryDropdown =
    historyOpen && query.trim() === '' && history.length > 0;

  const categories = categoriesQuery.data ?? [];

  return (
    <div className="polka-header-wrap">
      <div className="polka-container">
        <header className="polka-header">
          <div className="polka-header-brand-row">
            <Link to="/" className="polka-logo" onClick={() => onCloseMenu(false)}>
              Полка
            </Link>
            <Link
              to="/favorites"
              className="polka-mobile-fav-link"
              aria-label={
                totalFavorites > 0
                  ? `Избранное, ${totalFavorites}`
                  : 'Избранное'
              }
              onClick={() => onCloseMenu(false)}
            >
              <svg
                width="22"
                height="22"
                viewBox="0 0 24 24"
                fill="none"
                stroke="currentColor"
                strokeWidth="2"
                strokeLinejoin="round"
                aria-hidden="true"
              >
                <path d="M12 20.5S3 15 3 8.8A4.8 4.8 0 0 1 12 6.5a4.8 4.8 0 0 1 9 2.3C21 15 12 20.5 12 20.5z" />
              </svg>
              {totalFavorites > 0 ? (
                <span className="polka-cart-badge polka-fav-badge">
                  {totalFavorites}
                </span>
              ) : null}
            </Link>
          </div>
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
          <div className="polka-search-wrap" ref={searchWrapRef}>
            <form className="polka-search-form" role="search" onSubmit={handleSubmit}>
              <label htmlFor="polka-search" className="sr-only">
                Поиск товаров
              </label>
              <input
                ref={searchInputRef}
                id="polka-search"
                type="search"
                autoComplete="off"
                className="polka-search-input"
                placeholder="Найти товар"
                value={query}
                aria-expanded={showHistoryDropdown}
                aria-controls="polka-search-history"
                onFocus={() => {
                  const fresh = loadSearchHistory(historyUserId);
                  setHistory(fresh);
                  if (query.trim() === '' && fresh.length > 0) {
                    setHistoryOpen(true);
                    setActiveHistIdx(-1);
                  }
                }}
                onChange={(e) => {
                  const nextVal = e.target.value;
                  setQuery(nextVal);
                  setActiveHistIdx(-1);
                  if (nextVal.trim() === '') {
                    const fresh = loadSearchHistory(historyUserId);
                    setHistory(fresh);
                    setHistoryOpen(fresh.length > 0);
                  } else {
                    setHistoryOpen(false);
                  }
                }}
                onKeyDown={handleSearchKeyDown}
              />
              <button type="submit" className="polka-search-submit">
                Найти
              </button>
            </form>
            {showHistoryDropdown ? (
              <div
                id="polka-search-history"
                className="polka-search-history"
                role="region"
                aria-label="История поиска"
              >
                <div className="polka-search-history-head">
                  <span>Вы искали</span>
                  <button
                    type="button"
                    className="polka-search-history-clear"
                    onClick={() => {
                      setHistory(clearSearchHistory(historyUserId));
                      setHistoryOpen(false);
                      setActiveHistIdx(-1);
                      searchInputRef.current?.focus();
                    }}
                  >
                    Очистить
                  </button>
                </div>
                <ul className="polka-search-history-list">
                  {history.map((item, idx) => (
                    <li
                      key={item}
                      className={[
                        'polka-search-history-row',
                        idx === activeHistIdx ? 'polka-search-history-row-active' : '',
                      ]
                        .filter(Boolean)
                        .join(' ')}
                    >
                      <button
                        type="button"
                        className="polka-search-history-item"
                        onClick={() => runSearch(item)}
                        onMouseEnter={() => setActiveHistIdx(idx)}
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
                          <circle cx="9" cy="9" r="7" />
                          <path d="M9 5v4l2.5 1.5" />
                        </svg>
                        <span className="polka-search-history-text">{item}</span>
                      </button>
                      <button
                        type="button"
                        className="polka-search-history-rm"
                        aria-label={`Убрать из истории: ${item}`}
                        onClick={(e) => {
                          e.stopPropagation();
                          const next = removeSearchQuery(historyUserId, item);
                          setHistory(next);
                          setActiveHistIdx(-1);
                          if (next.length === 0) setHistoryOpen(false);
                          searchInputRef.current?.focus();
                        }}
                      >
                        ×
                      </button>
                    </li>
                  ))}
                </ul>
              </div>
            ) : null}
          </div>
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
              to="/favorites"
              className="polka-icon-link"
              onClick={() => onCloseMenu(false)}
            >
              <svg
                width="22"
                height="22"
                viewBox="0 0 24 24"
                fill="none"
                stroke="currentColor"
                strokeWidth="2"
                strokeLinejoin="round"
                aria-hidden="true"
              >
                <path d="M12 20.5S3 15 3 8.8A4.8 4.8 0 0 1 12 6.5a4.8 4.8 0 0 1 9 2.3C21 15 12 20.5 12 20.5z" />
              </svg>
              <span>Избранное</span>
              {totalFavorites > 0 ? (
                <span className="polka-cart-badge polka-fav-badge">
                  {totalFavorites}
                </span>
              ) : null}
            </Link>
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
