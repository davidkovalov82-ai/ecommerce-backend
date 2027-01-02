import type { AvatarPreset } from '../config/avatars';
import { apiFetch } from './client';

export interface UserProfile {
  id: number;
  email: string;
  role: string;
  status?: string;
  display_name: string | null;
  about: string | null;
  avatar: AvatarPreset | null;
  avatar_url: string | null;
  created_at: string | null;
}

export interface UserProfilePatch {
  display_name?: string | null;
  about?: string | null;
  avatar?: AvatarPreset | null;
  avatar_url?: string | null;
}

export interface PublicUserProfile {
  id: number;
  display_name: string | null;
  about: string | null;
  avatar: AvatarPreset | null;
  avatar_url: string | null;
  registered_year: number | null;
  registered_month: number | null;
}

export interface CookieTokenResponse {
  access_token: string;
  token_type: string;
  expires_in: number;
  refresh_expires_in: number;
}

export function registerUser(email: string, password: string): Promise<UserProfile> {
  return apiFetch<UserProfile>('/api/users', {
    method: 'POST',
    auth: false,
    body: JSON.stringify({ email, password }),
  });
}

export function loginUser(email: string, password: string): Promise<CookieTokenResponse> {
  return apiFetch<CookieTokenResponse>('/api/auth/login', {
    method: 'POST',
    auth: false,
    headers: { 'X-Auth-Mode': 'cookie' },
    body: JSON.stringify({ email, password }),
  });
}

export function logoutUser(): Promise<void> {
  return apiFetch<void>('/api/auth/logout', {
    method: 'POST',
    auth: false,
    headers: { 'X-Auth-Mode': 'cookie' },
  });
}

export function logoutAllDevices(): Promise<void> {
  return apiFetch<void>('/api/auth/logout-all', {
    method: 'POST',
    auth: true,
    headers: { 'X-Auth-Mode': 'cookie' },
  });
}

export function fetchMe(): Promise<UserProfile> {
  return apiFetch<UserProfile>('/api/users/me', { auth: true });
}

export function updateProfile(patch: UserProfilePatch): Promise<UserProfile> {
  return apiFetch<UserProfile>('/api/users/me', {
    method: 'PATCH',
    auth: true,
    body: JSON.stringify(patch),
  });
}

export function fetchPublicProfile(userId: number): Promise<PublicUserProfile> {
  return apiFetch<PublicUserProfile>(`/api/users/${userId}/profile`, {
    auth: false,
  });
}

export function updateProfileName(displayName: string | null): Promise<UserProfile> {
  return updateProfile({ display_name: displayName });
}

export function changePassword(
  currentPassword: string,
  newPassword: string,
): Promise<void> {
  return apiFetch<void>('/api/users/me/change-password', {
    method: 'POST',
    auth: true,
    body: JSON.stringify({
      current_password: currentPassword,
      new_password: newPassword,
    }),
  });
}

export function requestPasswordReset(email: string): Promise<{ message: string }> {
  return apiFetch<{ message: string }>('/api/auth/password-reset/request', {
    method: 'POST',
    auth: false,
    body: JSON.stringify({ email }),
  });
}

export function confirmPasswordReset(token: string, newPassword: string): Promise<void> {
  return apiFetch<void>('/api/auth/password-reset/confirm', {
    method: 'POST',
    auth: false,
    body: JSON.stringify({ token, new_password: newPassword }),
  });
}
