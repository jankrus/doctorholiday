import { useSyncExternalStore } from 'react';

const MINUTE = 60_000;

/** Checks four times a minute whether the minute has changed; React re-renders only if it did. */
function subscribe(onChange: () => void): () => void {
  const timer = setInterval(onChange, MINUTE / 4);
  return () => clearInterval(timer);
}

const currentMinute = () => Math.floor(Date.now() / MINUTE);

/**
 * The current time in milliseconds, rounded down to the minute. It re-renders the component when
 * the minute changes, so a deadline that passes while the page is open is noticed.
 *
 * `Date.now()` must not be called while rendering (`react-hooks/purity`): two renders would show
 * different results. Reading the clock as an external store keeps the render pure, because the
 * snapshot is the same for the whole minute.
 */
export function useNow(): number {
  return useSyncExternalStore(subscribe, currentMinute) * MINUTE;
}
