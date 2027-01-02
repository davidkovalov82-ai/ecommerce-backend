import { apiFetch } from './client';

export const MEDIA_MAX_BYTES = 10 * 1024 * 1024;
export const ALLOWED_IMAGE_MIME_TYPES = new Set([
  'image/jpeg',
  'image/png',
  'image/webp',
]);

export interface MediaUploadResponse {
  id: string;
  url: string;
  content_type: string;
  size: number;
  width: number;
  height: number;
}

export function validateImageFile(file: File): string | null {
  if (!ALLOWED_IMAGE_MIME_TYPES.has(file.type)) {
    return 'Подойдёт фото JPEG, PNG или WebP.';
  }
  if (file.size === 0) {
    return 'Файл пустой. Выберите другое фото.';
  }
  if (file.size > MEDIA_MAX_BYTES) {
    return 'Фото больше 10 МБ. Выберите файл поменьше.';
  }
  return null;
}

export function uploadMedia(file: File): Promise<MediaUploadResponse> {
  const formData = new FormData();
  formData.append('file', file);
  return apiFetch<MediaUploadResponse>('/api/media', {
    method: 'POST',
    auth: true,
    body: formData,
  });
}
