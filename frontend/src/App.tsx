import { Route, Routes } from 'react-router-dom';
import { AdminGate } from './components/AdminGate';
import { Layout } from './components/Layout';
import { ScrollManager } from './components/ScrollManager';
import { CartPage } from './pages/CartPage';
import { CatalogPage } from './pages/CatalogPage';
import { CheckoutCancelPage } from './pages/CheckoutCancelPage';
import { CheckoutSuccessPage } from './pages/CheckoutSuccessPage';
import { CollectionPage } from './pages/CollectionPage';
import { FavoritesPage } from './pages/FavoritesPage';
import { ForgotPasswordPage } from './pages/ForgotPasswordPage';
import { HelpPage } from './pages/HelpPage';
import { HomePage } from './pages/HomePage';
import { LoginPage } from './pages/LoginPage';
import { NotFoundPage } from './pages/NotFoundPage';
import { OrderDetailsPage } from './pages/OrderDetailsPage';
import { OrdersPage } from './pages/OrdersPage';
import { ProductPage } from './pages/ProductPage';
import { ProfilePage } from './pages/ProfilePage';
import { RegisterPage } from './pages/RegisterPage';
import { ResetPasswordPage } from './pages/ResetPasswordPage';
import { SellerProductFormPage } from './pages/SellerProductFormPage';
import { SellerProductsPage } from './pages/SellerProductsPage';
import {
  SellerShipmentDetailPage,
  SellerShipmentsPage,
} from './pages/SellerShipmentsPage';

export function App() {
  return (
    <>
      <ScrollManager />
      <Routes>
      <Route path="/login" element={<LoginPage />} />
      <Route path="/register" element={<RegisterPage />} />
      <Route path="/forgot-password" element={<ForgotPasswordPage />} />
      <Route path="/reset-password" element={<ResetPasswordPage />} />
      <Route
        path="/"
        element={
          <Layout>
            <HomePage />
          </Layout>
        }
      />
      <Route
        path="/catalog"
        element={
          <Layout>
            <CatalogPage />
          </Layout>
        }
      />
      <Route
        path="/category/:categoryId"
        element={
          <Layout>
            <CatalogPage />
          </Layout>
        }
      />
      <Route
        path="/search"
        element={
          <Layout>
            <CatalogPage />
          </Layout>
        }
      />
      <Route
        path="/favorites"
        element={
          <Layout>
            <FavoritesPage />
          </Layout>
        }
      />
      <Route
        path="/products/:id"
        element={
          <Layout>
            <ProductPage />
          </Layout>
        }
      />
      <Route
        path="/collections/:slug"
        element={
          <Layout>
            <CollectionPage />
          </Layout>
        }
      />
      <Route
        path="/profile"
        element={
          <Layout>
            <ProfilePage />
          </Layout>
        }
      />
      <Route
        path="/help"
        element={
          <Layout>
            <HelpPage />
          </Layout>
        }
      />
      <Route
        path="/cart"
        element={
          <Layout>
            <CartPage />
          </Layout>
        }
      />
      <Route
        path="/checkout/success"
        element={
          <Layout>
            <CheckoutSuccessPage />
          </Layout>
        }
      />
      <Route
        path="/checkout/cancel"
        element={
          <Layout>
            <CheckoutCancelPage />
          </Layout>
        }
      />
      <Route
        path="/orders"
        element={
          <Layout>
            <OrdersPage />
          </Layout>
        }
      />
      <Route
        path="/orders/:id"
        element={
          <Layout>
            <OrderDetailsPage />
          </Layout>
        }
      />
      <Route
        path="/seller/products"
        element={
          <Layout>
            <SellerProductsPage />
          </Layout>
        }
      />
      <Route
        path="/seller/products/new"
        element={
          <Layout>
            <SellerProductFormPage />
          </Layout>
        }
      />
      <Route
        path="/seller/products/:id/edit"
        element={
          <Layout>
            <SellerProductFormPage />
          </Layout>
        }
      />
      <Route
        path="/seller/shipments"
        element={
          <Layout>
            <SellerShipmentsPage />
          </Layout>
        }
      />
      <Route
        path="/seller/shipments/:id"
        element={
          <Layout>
            <SellerShipmentDetailPage />
          </Layout>
        }
      />
      <Route
        path="/admin/*"
        element={<AdminGate />}
      />
      <Route
        path="*"
        element={
          <Layout>
            <NotFoundPage />
          </Layout>
        }
      />
      </Routes>
    </>
  );
}
