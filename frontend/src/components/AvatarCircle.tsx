import { getAvatarMeta } from '../config/avatars';

export interface AvatarCircleProps {
  avatar: string | null | undefined;
  size: 'header' | 'bottom' | 'seller' | 'profile';
  className?: string;
}

export function AvatarCircle({ avatar, size, className }: AvatarCircleProps) {
  const meta = getAvatarMeta(avatar);
  const bgClass = size === 'profile' ? 'polka-ava-white' : `polka-tone-${meta.tone}`;
  return (
    <span
      className={['polka-ava', `polka-ava-${size}`, bgClass, className ?? '']
        .filter(Boolean)
        .join(' ')}
      aria-hidden="true"
    >
      <img src={meta.svg} alt="" className="polka-ava-img" />
    </span>
  );
}
