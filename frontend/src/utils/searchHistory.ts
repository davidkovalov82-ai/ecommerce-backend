const MAX_HISTORY_ITEMS = 8;

export function getSearchHistoryKey(userId: number | null | undefined): string {
  return userId ? `polka:search-history:user:${userId}` : 'polka:search-history:guest';
}

export function loadSearchHistory(userId: number | null | undefined): string[] {
  try {
    const raw = window.localStorage.getItem(getSearchHistoryKey(userId));
    if (!raw) return [];
    const parsed: unknown = JSON.parse(raw);
    if (!Array.isArray(parsed)) return [];
    return parsed
      .filter((item): item is string => typeof item === 'string')
      .map((item) => item.trim())
      .filter(Boolean)
      .slice(0, MAX_HISTORY_ITEMS);
  } catch {
    return [];
  }
}

function writeHistory(userId: number | null | undefined, items: string[]): string[] {
  const normalized = items.slice(0, MAX_HISTORY_ITEMS);
  try {
    if (normalized.length === 0) {
      window.localStorage.removeItem(getSearchHistoryKey(userId));
    } else {
      window.localStorage.setItem(
        getSearchHistoryKey(userId),
        JSON.stringify(normalized),
      );
    }
  } catch {
    // Поиск продолжает работать при сбое или отключённом localStorage.
  }
  return normalized;
}

export function saveSearchQuery(
  userId: number | null | undefined,
  query: string,
): string[] {
  const trimmed = query.trim();
  const current = loadSearchHistory(userId);
  if (!trimmed) return current;
  const lowered = trimmed.toLocaleLowerCase('ru');
  const next = [
    trimmed,
    ...current.filter((item) => item.toLocaleLowerCase('ru') !== lowered),
  ].slice(0, MAX_HISTORY_ITEMS);
  return writeHistory(userId, next);
}

export function removeSearchQuery(
  userId: number | null | undefined,
  query: string,
): string[] {
  const lowered = query.trim().toLocaleLowerCase('ru');
  const current = loadSearchHistory(userId);
  const next = current.filter((item) => item.toLocaleLowerCase('ru') !== lowered);
  return writeHistory(userId, next);
}

export function clearSearchHistory(userId: number | null | undefined): string[] {
  return writeHistory(userId, []);
}
