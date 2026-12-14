import { act, renderHook } from '@testing-library/react';
import { afterEach, beforeEach, describe, expect, it, vi } from 'vitest';
import { useNow } from './useNow';

describe('useNow', () => {
  beforeEach(() => {
    vi.useFakeTimers();
    vi.setSystemTime(new Date('2026-11-13T09:00:20Z'));
  });
  afterEach(() => vi.useRealTimers());

  it('is the current time rounded down to the minute', () => {
    const { result } = renderHook(() => useNow());
    expect(new Date(result.current).toISOString()).toBe('2026-11-13T09:00:00.000Z');
  });

  it('stays the same within the minute and does not render again', () => {
    let renders = 0;
    renderHook(() => {
      renders++;
      return useNow();
    });
    const before = renders;
    act(() => vi.advanceTimersByTime(30_000));
    expect(renders).toBe(before);
  });

  it('moves on when the minute changes', () => {
    const { result } = renderHook(() => useNow());
    act(() => vi.advanceTimersByTime(60_000));
    expect(new Date(result.current).toISOString()).toBe('2026-11-13T09:01:00.000Z');
  });

  it('stops its timer when the component goes away', () => {
    const { unmount } = renderHook(() => useNow());
    expect(vi.getTimerCount()).toBe(1);
    unmount();
    expect(vi.getTimerCount()).toBe(0);
  });
});
