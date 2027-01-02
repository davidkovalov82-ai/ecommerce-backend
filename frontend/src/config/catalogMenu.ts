import type { SurfaceTone } from './avatars';

export interface CatalogMenuTileMeta {
  svg: string | null;
  tone: SurfaceTone;
  subtitle: string | null;
}

const FALLBACK_TONES: readonly SurfaceTone[] = ['blue', 'yellow', 'peach', 'green'];

const KNOWN_CATEGORY_TILES: Readonly<Record<string, { svg: string; tone: SurfaceTone; subtitle: string }>> = {
  'электроника': {
    svg: '/images/shelf/camera.svg',
    tone: 'blue',
    subtitle: 'Звук, фото, радио',
  },
  'дом': {
    svg: '/images/shelf/chair.svg',
    tone: 'yellow',
    subtitle: 'Свет, мебель, зелень',
  },
  'кухня': {
    svg: '/images/shelf/kettle.svg',
    tone: 'peach',
    subtitle: 'Чай, кофе, посуда',
  },
  'одежда и обувь': {
    svg: '/images/shelf/suitcase.svg',
    tone: 'green',
    subtitle: 'Сумки, рюкзаки, зонты',
  },
  'спорт': {
    svg: '/images/shelf/sneaker.svg',
    tone: 'blue',
    subtitle: 'Бег и тренировки',
  },
  'книги': {
    svg: '/images/shelf/books.svg',
    tone: 'yellow',
    subtitle: 'Читать и дарить',
  },
};

export function getCatalogMenuTileMeta(name: string, index: number): CatalogMenuTileMeta {
  const known = KNOWN_CATEGORY_TILES[name.trim().toLowerCase()];
  if (known) return known;
  return {
    svg: null,
    tone: FALLBACK_TONES[Math.abs(index) % FALLBACK_TONES.length] ?? 'blue',
    subtitle: null,
  };
}
