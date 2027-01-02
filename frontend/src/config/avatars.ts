export type AvatarPreset = 'plant' | 'camera' | 'mug' | 'headphones' | 'sneaker';

export type SurfaceTone = 'green' | 'blue' | 'peach' | 'yellow';

export interface AvatarMeta {
  id: AvatarPreset;
  label: string;
  svg: string;
  tone: SurfaceTone;
}

export const DEFAULT_AVATAR: AvatarPreset = 'plant';

export const AVATAR_PRESETS: readonly AvatarMeta[] = [
  { id: 'plant', label: 'Картинка: фикус', svg: '/images/shelf/plant.svg', tone: 'green' },
  { id: 'camera', label: 'Картинка: фотоаппарат', svg: '/images/shelf/camera.svg', tone: 'blue' },
  { id: 'mug', label: 'Картинка: кружка', svg: '/images/shelf/mug.svg', tone: 'peach' },
  { id: 'headphones', label: 'Картинка: наушники', svg: '/images/shelf/headphones.svg', tone: 'yellow' },
  { id: 'sneaker', label: 'Картинка: кроссовка', svg: '/images/shelf/sneaker.svg', tone: 'blue' },
] as const;

const AVATAR_MAP = new Map<string, AvatarMeta>(AVATAR_PRESETS.map((item) => [item.id, item]));

export function getAvatarMeta(avatar: string | null | undefined): AvatarMeta {
  if (avatar) {
    const found = AVATAR_MAP.get(avatar);
    if (found) return found;
  }
  return AVATAR_PRESETS[0]!;
}
