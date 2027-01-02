import { useRef } from 'react';

interface RevealState {
  resetKey: string;
  map: Map<number, number | null>;
}

/**
 * Tracks which product card IDs should play the staggered reveal animation.
 * - If IDs are already present on the first render for `resetKey` (cache / Back navigation),
 *   they are marked `null` so they appear immediately with no animation.
 * - When IDs arrive later (network response or «Показать ещё»), only the newly arrived IDs
 *   receive stagger steps 0..8 (max 8 steps, 50ms each).
 */
export function useCardReveal(
  resetKey: string,
  ids: readonly number[],
): ReadonlyMap<number, number | null> {
  const stateRef = useRef<RevealState | null>(null);

  if (stateRef.current === null || stateRef.current.resetKey !== resetKey) {
    const map = new Map<number, number | null>();
    if (ids.length > 0) {
      for (const id of ids) {
        map.set(id, null);
      }
    }
    stateRef.current = { resetKey, map };
  } else {
    const map = stateRef.current.map;
    let batchIdx = 0;
    for (const id of ids) {
      if (!map.has(id)) {
        map.set(id, Math.min(batchIdx, 8));
        batchIdx += 1;
      }
    }
  }

  return stateRef.current.map;
}

export function getCardRevealClass(step: number | null | undefined): string {
  if (step === null || step === undefined) return '';
  const clamped = Math.min(Math.max(0, step), 8);
  return `polka-card-enter polka-stagger-${clamped}`;
}
