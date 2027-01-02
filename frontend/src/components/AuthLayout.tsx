import type { ReactNode } from 'react';
import { Link } from 'react-router-dom';

export interface AuthAsideItem {
  svgPath: string;
  sizeClass: 'sm' | 'md' | 'lg' | 'xl';
  delayClass?: string;
}

export interface AuthLayoutProps {
  tone: 'yellow' | 'blue' | 'peach' | 'green';
  asideTitle: string;
  asideItems: readonly AuthAsideItem[];
  children: ReactNode;
}

export function AuthLayout({ tone, asideTitle, asideItems, children }: AuthLayoutProps) {
  return (
    <div className="polka-shell">
      <div className="polka-container">
        <header className="polka-auth-header">
          <Link to="/" className="polka-logo">
            Полка
          </Link>
        </header>
        <main className="polka-two polka-auth-main">
          <section className="polka-auth-form-col">{children}</section>
          <aside className={`polka-auth-aside polka-auth-aside-${tone}`} aria-hidden="true">
            <div className="polka-auth-aside-title">{asideTitle}</div>
            <div>
              <div className="polka-auth-aside-art">
                {asideItems.map((item) => (
                  <span
                    key={item.svgPath}
                    className={['polka-auth-aside-item polka-drop', item.delayClass ?? '']
                      .filter(Boolean)
                      .join(' ')}
                  >
                    <img
                      src={item.svgPath}
                      alt=""
                      className={`polka-auth-aside-img-${item.sizeClass}`}
                    />
                  </span>
                ))}
              </div>
              <div className="polka-auth-aside-shelf" />
              <div className="polka-auth-aside-base" />
            </div>
          </aside>
        </main>
      </div>
    </div>
  );
}
