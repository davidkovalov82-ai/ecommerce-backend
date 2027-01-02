import { useState } from 'react';
import { getAvatarMeta } from '../config/avatars';

export interface AvatarCircleProps {
  avatar: string | null | undefined;
  avatarUrl?: string | null;
  size: 'header' | 'bottom' | 'seller' | 'profile';
  className?: string;
}

export function AvatarCircle({ avatar, avatarUrl, size, className }: AvatarCircleProps) {
  const [failedUrl, setFailedUrl] = useState<string | null>(null);
  const meta = getAvatarMeta(avatar);
  const showPhoto = Boolean(avatarUrl && avatarUrl !== failedUrl);
  const bgClass = size === 'profile' ? 'polka-ava-white' : `polka-tone-${meta.tone}`;
  return (
    <span
      className={['polka-ava', `polka-ava-${size}`, bgClass, className ?? '']
        .filter(Boolean)
        .join(' ')}
      aria-hidden="true"
    >
      {showPhoto ? (
        <img
          src={avatarUrl!}
          alt=""
          className="polka-ava-photo"
          onError={() => setFailedUrl(avatarUrl!)}
        />
      ) : (
        <img src={meta.svg} alt="" className="polka-ava-img" />
      )}
    </span>
  );
}
