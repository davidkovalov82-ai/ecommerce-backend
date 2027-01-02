import { lazy, Suspense } from 'react';
import { Navigate, useLocation } from 'react-router-dom';
import { useAuth } from '../auth/AuthContext';
import { NotFoundPage } from '../pages/NotFoundPage';
import { Layout } from './Layout';
import { ErrorBlock } from './StateBlocks';

const AdminRoutes = lazy(() => import('../admin/AdminRoutes'));

export function AdminGate() {
  const { user, isAuthenticated, isInitializing, authCheckError, retryAuthCheck } = useAuth();
  const location = useLocation();

  if (isInitializing) {
    return (
      <Layout>
        <div className="polka-state-box" aria-busy="true">
          <p className="polka-auth-muted">Загружаем…</p>
        </div>
      </Layout>
    );
  }

  if (authCheckError) {
    return (
      <Layout>
        <ErrorBlock
          message={authCheckError}
          onRetry={() => {
            void retryAuthCheck();
          }}
        />
      </Layout>
    );
  }

  if (!isAuthenticated || !user) {
    const returnTo = `${location.pathname}${location.search}`;
    return <Navigate to={`/login?returnTo=${encodeURIComponent(returnTo)}`} replace />;
  }

  if (user.role !== 'admin') {
    return (
      <Layout>
        <NotFoundPage />
      </Layout>
    );
  }

  return (
    <Suspense
      fallback={
        <div className="polka-state-box" aria-busy="true">
          <p className="polka-auth-muted">Загружаем панель управления…</p>
        </div>
      }
    >
      <AdminRoutes />
    </Suspense>
  );
}
