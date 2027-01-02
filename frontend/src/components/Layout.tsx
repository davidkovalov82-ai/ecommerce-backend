import { useCallback, useEffect, useRef, useState, type ReactNode } from 'react';
import { useLocation } from 'react-router-dom';
import { useAuth } from '../auth/AuthContext';
import { BottomNav } from './BottomNav';
import { Footer } from './Footer';
import { CategoryNav, Header } from './Header';
import { ErrorBlock } from './StateBlocks';

export function Layout({ children }: { children: ReactNode }) {
  const { authCheckError, retryAuthCheck } = useAuth();
  const location = useLocation();
  const [catalogMenuOpen, setCatalogMenuOpen] = useState(false);
  const lastMenuTriggerRef = useRef<HTMLButtonElement | null>(null);

  useEffect(() => {
    setCatalogMenuOpen(false);
  }, [location.pathname, location.search]);

  const handleToggleMenu = useCallback((trigger: HTMLButtonElement | null) => {
    if (trigger) lastMenuTriggerRef.current = trigger;
    setCatalogMenuOpen((prev) => !prev);
  }, []);

  const handleCloseMenu = useCallback((restoreFocus = false) => {
    setCatalogMenuOpen(false);
    if (restoreFocus) {
      window.setTimeout(() => {
        lastMenuTriggerRef.current?.focus();
      }, 0);
    }
  }, []);

  const getActiveTrigger = useCallback(() => lastMenuTriggerRef.current, []);

  return (
    <div className="polka-shell">
      <Header
        menuOpen={catalogMenuOpen}
        onToggleMenu={handleToggleMenu}
        onCloseMenu={handleCloseMenu}
        getActiveTrigger={getActiveTrigger}
      />
      <div
        className={[
          'polka-menu-backdrop',
          catalogMenuOpen ? 'polka-menu-backdrop-on' : '',
        ]
          .filter(Boolean)
          .join(' ')}
        aria-hidden="true"
        data-testid="catalog-menu-backdrop"
        onClick={() => handleCloseMenu(false)}
      />
      <div
        className="polka-container polka-content-wrap"
        inert={catalogMenuOpen}
      >
        <CategoryNav />
        <main className="polka-main">
          {authCheckError ? (
            <ErrorBlock
              message={authCheckError}
              onRetry={() => {
                void retryAuthCheck();
              }}
            />
          ) : (
            children
          )}
        </main>
        <Footer />
      </div>
      <BottomNav
        menuOpen={catalogMenuOpen}
        onToggleMenu={handleToggleMenu}
        onCloseMenu={() => handleCloseMenu(false)}
      />
    </div>
  );
}
