import { useRef } from 'react';
import { Link, useLocation } from 'react-router-dom';
import { useAuth } from '../auth/AuthContext';
import { AvatarCircle } from './AvatarCircle';
import { useCart } from './CartContext';

export interface BottomNavProps {
  menuOpen: boolean;
  onToggleMenu: (trigger: HTMLButtonElement | null) => void;
  onCloseMenu: () => void;
}

export function BottomNav({ menuOpen, onToggleMenu, onCloseMenu }: BottomNavProps) {
  const { user, previewAvatar, previewAvatarUrl, isAuthenticated } = useAuth();
  const { totalCount, bumpClass } = useCart();
  const { pathname } = useLocation();
  const catalogBtnRef = useRef<HTMLButtonElement>(null);

  const isHome = pathname === '/' && !menuOpen;
  const isCatalog =
    menuOpen ||
    pathname.startsWith('/catalog') ||
    pathname.startsWith('/category') ||
    pathname.startsWith('/search') ||
    pathname.startsWith('/products') ||
    pathname.startsWith('/collections');
  const isCart =
    !menuOpen && (pathname.startsWith('/cart') || pathname.startsWith('/checkout'));
  const isOrders = !menuOpen && pathname.startsWith('/orders');
  const isAccount =
    !menuOpen &&
    (pathname.startsWith('/profile') ||
      pathname.startsWith('/login') ||
      pathname.startsWith('/register'));

  return (
    <nav aria-label="Разделы" className="polka-bottom-nav">
      <Link
        to="/"
        className={['polka-bottom-nav-link', isHome ? 'polka-bottom-nav-active' : '']
          .filter(Boolean)
          .join(' ')}
        aria-current={isHome ? 'page' : undefined}
        onClick={onCloseMenu}
      >
        <svg width="22" height="22" viewBox="0 0 22 22" fill="none" stroke="currentColor" strokeWidth="2" strokeLinejoin="round" aria-hidden="true">
          <path d="M3 10l8-7 8 7v9H3z" />
        </svg>
        <span>Главная</span>
      </Link>
      <button
        ref={catalogBtnRef}
        type="button"
        className={['polka-bottom-nav-link', isCatalog ? 'polka-bottom-nav-active' : '']
          .filter(Boolean)
          .join(' ')}
        aria-expanded={menuOpen}
        aria-controls="polka-catalog-menu"
        onClick={() => onToggleMenu(catalogBtnRef.current)}
      >
        <svg width="22" height="22" viewBox="0 0 22 22" fill="none" stroke="currentColor" strokeWidth="2" strokeLinecap="round" aria-hidden="true">
          {menuOpen ? (
            <path d="M5 5l12 12M17 5L5 17" />
          ) : (
            <path d="M3 5h16M3 11h16M3 17h10" />
          )}
        </svg>
        <span>Каталог</span>
      </button>
      <Link
        to="/cart"
        className={['polka-bottom-nav-link polka-bottom-nav-cart', isCart ? 'polka-bottom-nav-active' : '']
          .filter(Boolean)
          .join(' ')}
        aria-current={isCart ? 'page' : undefined}
        onClick={onCloseMenu}
      >
        <svg width="22" height="22" viewBox="0 0 22 22" fill="none" stroke="currentColor" strokeWidth="2" strokeLinecap="round" strokeLinejoin="round" aria-hidden="true">
          <path d="M2 3h3l2 11h10l2-8H6" />
          <circle cx="8" cy="18.5" r="1" />
          <circle cx="16" cy="18.5" r="1" />
        </svg>
        <span>Корзина</span>
        {totalCount > 0 ? (
          <span className={['polka-bottom-nav-badge', bumpClass].filter(Boolean).join(' ')}>
            {totalCount}
          </span>
        ) : null}
      </Link>
      <Link
        to="/orders"
        className={['polka-bottom-nav-link', isOrders ? 'polka-bottom-nav-active' : '']
          .filter(Boolean)
          .join(' ')}
        aria-current={isOrders ? 'page' : undefined}
        onClick={onCloseMenu}
      >
        <svg width="22" height="22" viewBox="0 0 22 22" fill="none" stroke="currentColor" strokeWidth="2" strokeLinejoin="round" aria-hidden="true">
          <path d="M3 7l8-4 8 4v8l-8 4-8-4zM3 7l8 4 8-4M11 11v8" />
        </svg>
        <span>Заказы</span>
      </Link>
      <Link
        to={isAuthenticated ? '/profile' : '/login'}
        className={['polka-bottom-nav-link', isAccount ? 'polka-bottom-nav-active' : '']
          .filter(Boolean)
          .join(' ')}
        aria-current={isAccount ? 'page' : undefined}
        onClick={onCloseMenu}
      >
        {isAuthenticated ? (
          <AvatarCircle
            avatar={previewAvatar ?? user?.avatar}
            avatarUrl={
              previewAvatarUrl !== undefined ? previewAvatarUrl : user?.avatar_url
            }
            size="bottom"
          />
        ) : (
          <svg width="22" height="22" viewBox="0 0 22 22" fill="none" stroke="currentColor" strokeWidth="2" strokeLinecap="round" aria-hidden="true">
            <circle cx="11" cy="7" r="4" />
            <path d="M3 20c1-5 4-7 8-7s7 2 8 7" />
          </svg>
        )}
        <span>{isAuthenticated ? 'Профиль' : 'Войти'}</span>
      </Link>
    </nav>
  );
}
