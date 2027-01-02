import type { ReactNode } from 'react';
import { useAuth } from '../auth/AuthContext';
import { BottomNav } from './BottomNav';
import { Footer } from './Footer';
import { Header } from './Header';
import { ErrorBlock } from './StateBlocks';

export function Layout({ children }: { children: ReactNode }) {
  const { authCheckError, retryAuthCheck } = useAuth();

  return (
    <div className="polka-shell">
      <div className="polka-container">
        <Header />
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
      <BottomNav />
    </div>
  );
}
