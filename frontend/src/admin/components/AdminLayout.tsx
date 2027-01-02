import { useState, type ReactNode } from 'react';
import { Link, NavLink, useNavigate } from 'react-router-dom';
import { useAuth } from '../../auth/AuthContext';
import { useToast } from '../../components/Toast';
import { getErrorText } from '../../utils/errors';

const NAV_ITEMS = [
  {
    to: '/admin',
    end: true,
    label: 'Главная',
    icon: (
      <svg width="20" height="20" viewBox="0 0 20 20" fill="none" stroke="currentColor" strokeWidth="1.8" strokeLinecap="round" strokeLinejoin="round" aria-hidden="true">
        <path d="M3 9l7-6 7 6v8H3z" />
      </svg>
    ),
  },
  {
    to: '/admin/users',
    end: false,
    label: 'Пользователи',
    icon: (
      <svg width="20" height="20" viewBox="0 0 20 20" fill="none" stroke="currentColor" strokeWidth="1.8" strokeLinecap="round" strokeLinejoin="round" aria-hidden="true">
        <circle cx="10" cy="6.5" r="3.5" />
        <path d="M3 17.5c1-4 4-5.5 7-5.5s6 1.5 7 5.5" />
      </svg>
    ),
  },
  {
    to: '/admin/categories',
    end: false,
    label: 'Категории',
    icon: (
      <svg width="20" height="20" viewBox="0 0 20 20" fill="none" stroke="currentColor" strokeWidth="1.8" strokeLinecap="round" strokeLinejoin="round" aria-hidden="true">
        <path d="M3 3h5v5H3zM12 3h5v5h-5zM3 12h5v5H3zM12 12h5v5h-5z" />
      </svg>
    ),
  },
  {
    to: '/admin/refunds',
    end: false,
    label: 'Возвраты',
    icon: (
      <svg width="20" height="20" viewBox="0 0 20 20" fill="none" stroke="currentColor" strokeWidth="1.8" strokeLinecap="round" strokeLinejoin="round" aria-hidden="true">
        <path d="M3 8h10a4 4 0 0 1 0 8H7M6 4L2.5 8 6 12" />
      </svg>
    ),
  },
] as const;

export function AdminLayout({ children }: { children: ReactNode }) {
  const { user, logout } = useAuth();
  const { showToast } = useToast();
  const navigate = useNavigate();
  const [loggingOut, setLoggingOut] = useState(false);

  const handleLogout = async () => {
    if (loggingOut) return;
    setLoggingOut(true);
    try {
      await logout();
      navigate('/login', { replace: true });
    } catch (err) {
      showToast(getErrorText(err));
    } finally {
      setLoggingOut(false);
    }
  };

  return (
    <div className="polka-admin-shell">
      <aside className="polka-admin-aside">
        <div className="polka-admin-brand">
          <Link to="/admin" className="polka-admin-logo">
            Полка
          </Link>
          <div className="polka-admin-brand-sub">Панель управления</div>
        </div>

        <nav className="polka-admin-nav" aria-label="Разделы панели">
          {NAV_ITEMS.map((item) => (
            <NavLink
              key={item.to}
              to={item.to}
              end={item.end}
              className="polka-admin-nav-link"
            >
              {item.icon}
              <span>{item.label}</span>
            </NavLink>
          ))}
        </nav>

        <div className="polka-admin-foot">
          {user?.email ? (
            <div className="polka-admin-email">{user.email}</div>
          ) : null}
          <Link to="/" className="polka-admin-nav-link">
            Вернуться в магазин
          </Link>
          <button
            type="button"
            className="polka-admin-nav-link"
            disabled={loggingOut}
            onClick={() => void handleLogout()}
          >
            Выйти
          </button>
        </div>
      </aside>

      <main className="polka-admin-main">{children}</main>
    </div>
  );
}
