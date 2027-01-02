import { useEffect } from 'react';

export function formatPageTitle(title?: string | null): string {
  const cleaned = title?.trim();
  return cleaned ? `${cleaned} | Полка` : 'Полка';
}

export function usePageTitle(title?: string | null): void {
  useEffect(() => {
    document.title = formatPageTitle(title);
  }, [title]);
}
