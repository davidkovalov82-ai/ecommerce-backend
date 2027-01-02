import type { ReactNode } from 'react';
import { Footer } from './Footer';
import { Header } from './Header';

export function Layout({ children }: { children: ReactNode }) {
  return (
    <div className="polka-shell">
      <div className="polka-container">
        <Header />
        <main className="polka-main">{children}</main>
        <Footer />
      </div>
    </div>
  );
}
