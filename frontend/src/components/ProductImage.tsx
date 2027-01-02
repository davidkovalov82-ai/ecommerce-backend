import { useState } from 'react';

export interface ProductImageProps {
  src: string | null | undefined;
  alt: string;
  className?: string;
}

export function ProductImage({ src, alt, className }: ProductImageProps) {
  const [failedSrc, setFailedSrc] = useState<string | null>(null);
  const validSrc = src && src !== failedSrc ? src : null;

  if (!validSrc) {
    return (
      <div className="polka-img-placeholder" role="img" aria-label={alt}>
        <svg
          width="52"
          height="52"
          viewBox="0 0 24 24"
          fill="none"
          stroke="currentColor"
          strokeWidth="1.5"
          strokeLinecap="round"
          strokeLinejoin="round"
          aria-hidden="true"
        >
          <rect x="3" y="4" width="18" height="16" rx="3" />
          <circle cx="9" cy="10" r="1.5" />
          <path d="M21 15l-4.5-4.5L7 20" />
        </svg>
      </div>
    );
  }

  return (
    <img
      src={validSrc}
      alt={alt}
      className={className}
      loading="lazy"
      onError={() => setFailedSrc(validSrc)}
    />
  );
}
