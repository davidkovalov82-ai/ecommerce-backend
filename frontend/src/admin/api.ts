import type { Category } from '../api/catalog';
import { apiFetch } from '../api/client';

export type AdminRole = 'customer' | 'admin';
export type AdminUserStatus = 'active' | 'blocked' | 'closed';

export interface AdminUserItem {
  id: number;
  email: string;
  role: AdminRole | string;
  status: AdminUserStatus | string;
  display_name: string | null;
}

export interface AdminUserListResponse {
  items: AdminUserItem[];
  total: number;
  limit: number;
  offset: number;
}

export interface ModerationActionResponse {
  id: number;
  email: string;
  status: AdminUserStatus | string;
  message: string;
}

export interface AdminRefundDiscrepancyItem {
  id: number;
  reason: string;
  expected_amount_minor: number | null;
  actual_amount_minor: number | null;
  expected_currency: string | null;
  actual_currency: string | null;
  details: Record<string, unknown> | null;
  created_at: string;
}

export interface AdminRefundItem {
  refund_id: number;
  order_id: number;
  payment_attempt_id: number;
  status: 'pending' | 'submitting' | 'pending_confirmation' | 'succeeded' | 'failed' | string;
  amount_minor: number;
  currency: string;
  retry_count: number;
  age_seconds: number;
  idempotency_key: string;
  stripe_payment_intent_id: string | null;
  stripe_refund_id: string | null;
  next_retry_at: string | null;
  last_error: string | null;
  discrepancies: AdminRefundDiscrepancyItem[];
}

export interface AdminRefundListResponse {
  items: AdminRefundItem[];
  count: number;
}

export interface AdminRefundRetryResponse {
  order_id: number;
  refund_id: number | null;
  outcome: string;
  status: string | null;
  stripe_refund_id: string | null;
  created_new_refund: boolean;
}

export function fetchAdminUsers(params: {
  limit?: number;
  offset?: number;
  email?: string;
  role?: AdminRole | '';
  status?: AdminUserStatus | '';
} = {}): Promise<AdminUserListResponse> {
  const qs = new URLSearchParams();
  if (params.limit !== undefined) qs.set('limit', String(params.limit));
  if (params.offset !== undefined) qs.set('offset', String(params.offset));
  if (params.email && params.email.trim()) qs.set('email', params.email.trim());
  if (params.role) qs.set('role', params.role);
  if (params.status) qs.set('status', params.status);
  const query = qs.toString();
  return apiFetch<AdminUserListResponse>(`/api/admin/users${query ? `?${query}` : ''}`, {
    auth: true,
  });
}

export function blockUser(
  userId: number,
  reason: string,
): Promise<ModerationActionResponse> {
  return apiFetch<ModerationActionResponse>(`/api/users/${userId}/block`, {
    method: 'POST',
    auth: true,
    body: JSON.stringify({ reason: reason.trim() || null }),
  });
}

export function unblockUser(
  userId: number,
  reason: string,
): Promise<ModerationActionResponse> {
  return apiFetch<ModerationActionResponse>(`/api/users/${userId}/unblock`, {
    method: 'POST',
    auth: true,
    body: JSON.stringify({ reason: reason.trim() || null }),
  });
}

export function closeUser(
  userId: number,
  reason: string,
): Promise<ModerationActionResponse> {
  return apiFetch<ModerationActionResponse>(`/api/users/${userId}/close`, {
    method: 'POST',
    auth: true,
    body: JSON.stringify({ reason: reason.trim() || null }),
  });
}

export function createCategory(name: string): Promise<Category> {
  return apiFetch<Category>('/api/categories', {
    method: 'POST',
    auth: true,
    body: JSON.stringify({ name: name.trim() }),
  });
}

export function renameCategory(categoryId: number, name: string): Promise<Category> {
  return apiFetch<Category>(`/api/categories/${categoryId}`, {
    method: 'PATCH',
    auth: true,
    body: JSON.stringify({ name: name.trim() }),
  });
}

export function deleteCategory(categoryId: number): Promise<void> {
  return apiFetch<void>(`/api/categories/${categoryId}`, {
    method: 'DELETE',
    auth: true,
  });
}

export function fetchAdminRefunds(params: {
  includeAll?: boolean;
  orderId?: number;
} = {}): Promise<AdminRefundListResponse> {
  const qs = new URLSearchParams();
  if (params.includeAll) qs.set('include_all', 'true');
  if (params.orderId !== undefined) qs.set('order_id', String(params.orderId));
  const query = qs.toString();
  return apiFetch<AdminRefundListResponse>(`/api/admin/refunds${query ? `?${query}` : ''}`, {
    auth: true,
  });
}

export function retryAdminRefund(
  orderId: number,
  reason: string,
): Promise<AdminRefundRetryResponse> {
  return apiFetch<AdminRefundRetryResponse>(`/api/admin/refunds/${orderId}/retry`, {
    method: 'POST',
    auth: true,
    body: JSON.stringify({ reason: reason.trim() }),
  });
}
