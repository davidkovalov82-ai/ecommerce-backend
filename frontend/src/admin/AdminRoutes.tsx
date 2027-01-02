import { Route, Routes } from 'react-router-dom';
import { NotFoundPage } from '../pages/NotFoundPage';
import { AdminLayout } from './components/AdminLayout';
import { AdminCategoriesPage } from './pages/AdminCategoriesPage';
import { AdminHomePage } from './pages/AdminHomePage';
import { AdminRefundsPage } from './pages/AdminRefundsPage';
import { AdminUsersPage } from './pages/AdminUsersPage';
import './admin.css';

export default function AdminRoutes() {
  return (
    <AdminLayout>
      <Routes>
        <Route index element={<AdminHomePage />} />
        <Route path="users" element={<AdminUsersPage />} />
        <Route path="categories" element={<AdminCategoriesPage />} />
        <Route path="refunds" element={<AdminRefundsPage />} />
        <Route path="*" element={<NotFoundPage />} />
      </Routes>
    </AdminLayout>
  );
}
