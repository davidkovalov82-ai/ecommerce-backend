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
