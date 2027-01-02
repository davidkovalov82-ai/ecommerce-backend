import { apiFetch } from './client';

export interface Category {
  id: number;
  name: string;
}

export interface Product {
  id: number;
  seller_id: number;
  category_id: number | null;
  title: string;
  description: string | null;
  image_url: string | null;
  price_minor: number;
  currency: string;
  stock: number;
  active: boolean;
  created_at: string;
  is_archived: boolean;
  archived_at: string | null;
  favorites_count?: number;
  reviews_count?: number;
  rating_average?: number | null;
}

export interface ProductListResponse {
  items: Product[];
  limit: number;
  offset: number;
}

export type ProductSort = 'newest' | 'price_asc' | 'price_desc';

export interface ProductQueryParams {
  limit?: number;
  offset?: number;
  category_id?: number;
  q?: string;
  price_min?: number;
  price_max?: number;
  sort?: ProductSort;
}

export function fetchCategories(): Promise<Category[]> {
  return apiFetch<Category[]>('/api/categories', { auth: false });
}

export function fetchProducts(params: ProductQueryParams): Promise<ProductListResponse> {
  const qs = new URLSearchParams();
  if (params.limit !== undefined) qs.set('limit', String(params.limit));
  if (params.offset !== undefined) qs.set('offset', String(params.offset));
  if (params.category_id !== undefined) qs.set('category_id', String(params.category_id));
  if (params.q) qs.set('q', params.q);
  if (params.price_min !== undefined) qs.set('price_min', String(params.price_min));
  if (params.price_max !== undefined) qs.set('price_max', String(params.price_max));
  if (params.sort) qs.set('sort', params.sort);
  const query = qs.toString();
  return apiFetch<ProductListResponse>(`/api/products${query ? `?${query}` : ''}`, {
    auth: false,
  });
}

export function fetchProduct(id: number): Promise<Product> {
  return apiFetch<Product>(`/api/products/${id}`, { auth: false });
}

export type ArchivedFilter = 'false' | 'true' | 'all';

export interface ProductCreatePayload {
  title: string;
  description: string | null;
  image_url: string | null;
  price_minor: number;
  currency: 'EUR';
  stock: number;
  active: boolean;
  category_id: number | null;
}

export type ProductUpdatePayload = Partial<ProductCreatePayload>;

export function fetchMyProducts(params: {
  limit?: number;
  offset?: number;
  archived?: ArchivedFilter;
} = {}): Promise<ProductListResponse> {
  const qs = new URLSearchParams();
  if (params.limit !== undefined) qs.set('limit', String(params.limit));
  if (params.offset !== undefined) qs.set('offset', String(params.offset));
  if (params.archived) qs.set('archived', params.archived);
  const query = qs.toString();
  return apiFetch<ProductListResponse>(`/api/users/me/products${query ? `?${query}` : ''}`, {
    auth: true,
  });
}

export function fetchMyProduct(productId: number): Promise<Product> {
  return apiFetch<Product>(`/api/users/me/products/${productId}`, {
    auth: true,
  });
}

export function createProduct(payload: ProductCreatePayload): Promise<Product> {
  return apiFetch<Product>('/api/products', {
    method: 'POST',
    auth: true,
    body: JSON.stringify(payload),
  });
}

export function updateProduct(
  productId: number,
  payload: ProductUpdatePayload,
): Promise<Product> {
  return apiFetch<Product>(`/api/products/${productId}`, {
    method: 'PATCH',
    auth: true,
    body: JSON.stringify(payload),
  });
}

export function archiveProduct(productId: number): Promise<void> {
  return apiFetch<void>(`/api/products/${productId}`, {
    method: 'DELETE',
    auth: true,
  });
}

// --- Избранное ---

export interface FavoriteToggleResponse {
  product_id: number;
  is_favorite: boolean;
  favorites_count: number;
}

export interface FavoriteIdsResponse {
  product_ids: number[];
  total: number;
}

export interface FavoriteListResponse {
  items: Product[];
  limit: number;
  offset: number;
  total: number;
}

export function fetchFavoriteIds(): Promise<FavoriteIdsResponse> {
  return apiFetch<FavoriteIdsResponse>('/api/users/me/favorites/ids', {
    auth: true,
  });
}

export function fetchFavorites(
  params: { limit?: number; offset?: number } = {},
): Promise<FavoriteListResponse> {
  const qs = new URLSearchParams();
  if (params.limit !== undefined) qs.set('limit', String(params.limit));
  if (params.offset !== undefined) qs.set('offset', String(params.offset));
  const query = qs.toString();
  return apiFetch<FavoriteListResponse>(
    `/api/users/me/favorites${query ? `?${query}` : ''}`,
    { auth: true },
  );
}

export function addFavorite(productId: number): Promise<FavoriteToggleResponse> {
  return apiFetch<FavoriteToggleResponse>(`/api/users/me/favorites/${productId}`, {
    method: 'PUT',
    auth: true,
  });
}

export function removeFavorite(productId: number): Promise<FavoriteToggleResponse> {
  return apiFetch<FavoriteToggleResponse>(`/api/users/me/favorites/${productId}`, {
    method: 'DELETE',
    auth: true,
  });
}

// --- Отзывы ---

export interface ReviewItem {
  id: number;
  product_id: number;
  author_id: number;
  rating: number;
  comment: string | null;
  created_at: string;
  updated_at: string;
}

export interface ProductReviewListResponse {
  items: ReviewItem[];
  limit: number;
  offset: number;
  total: number;
  rating_average: number | null;
  rating_counts: Record<string, number>;
}

export interface MyReviewResponse {
  review: ReviewItem | null;
}

export interface ReviewPayload {
  rating: number;
  comment: string | null;
}

export function fetchProductReviews(
  productId: number,
  params: { limit?: number; offset?: number } = {},
): Promise<ProductReviewListResponse> {
  const qs = new URLSearchParams();
  if (params.limit !== undefined) qs.set('limit', String(params.limit));
  if (params.offset !== undefined) qs.set('offset', String(params.offset));
  const query = qs.toString();
  return apiFetch<ProductReviewListResponse>(
    `/api/products/${productId}/reviews${query ? `?${query}` : ''}`,
    { auth: false },
  );
}

export function fetchMyProductReview(productId: number): Promise<MyReviewResponse> {
  return apiFetch<MyReviewResponse>(`/api/products/${productId}/reviews/me`, {
    auth: true,
  });
}

export function createProductReview(
  productId: number,
  payload: ReviewPayload,
): Promise<ReviewItem> {
  return apiFetch<ReviewItem>(`/api/products/${productId}/reviews`, {
    method: 'POST',
    auth: true,
    body: JSON.stringify(payload),
  });
}

export function updateProductReview(
  productId: number,
  reviewId: number,
  payload: ReviewPayload,
): Promise<ReviewItem> {
  return apiFetch<ReviewItem>(`/api/products/${productId}/reviews/${reviewId}`, {
    method: 'PATCH',
    auth: true,
    body: JSON.stringify(payload),
  });
}

export function deleteProductReview(
  productId: number,
  reviewId: number,
): Promise<void> {
  return apiFetch<void>(`/api/products/${productId}/reviews/${reviewId}`, {
    method: 'DELETE',
    auth: true,
  });
}
