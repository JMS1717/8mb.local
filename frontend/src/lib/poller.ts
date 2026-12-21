/**
 * Visibility-aware, non-overlapping poller.
 *
 * - Never overlaps in-flight async ticks (schedules next run after current finishes).
 * - Pauses automatically when `document.hidden` is true, and immediately runs on return.
 * - Supports dynamic backoff interval via `getIntervalMs()`.
 */
export interface PollerHandle {
  start: () => void;
  stop: () => void;
  trigger: () => void;
}

export function createVisibilityPoller(
  fn: () => Promise<unknown> | unknown,
  options: {
    intervalMs: number;
    getIntervalMs?: () => number;
    runImmediately?: boolean;
  }
): PollerHandle {
  let active = false;
  let inFlight = false;
  let timer: ReturnType<typeof setTimeout> | null = null;
  let visibilityBound = false;

  const nextDelay = () => {
    const custom = options.getIntervalMs ? options.getIntervalMs() : options.intervalMs;
    return Math.max(250, Number.isFinite(custom) ? custom : options.intervalMs);
  };

  const clearTimer = () => {
    if (timer !== null) {
      clearTimeout(timer);
      timer = null;
    }
  };

  const scheduleNext = () => {
    clearTimer();
    if (!active) return;
    if (typeof document !== 'undefined' && document.hidden) return;
    timer = setTimeout(() => {
      void tick();
    }, nextDelay());
  };

  const tick = async () => {
    if (!active || inFlight) return;
    if (typeof document !== 'undefined' && document.hidden) return;
    inFlight = true;
    clearTimer();
    try {
      await fn();
    } catch {
      // Callers handle/display their own errors; poller must stay alive.
    } finally {
      inFlight = false;
      scheduleNext();
    }
  };

  const handleVisibilityChange = () => {
    if (!active) return;
    if (typeof document !== 'undefined' && !document.hidden) {
      void tick();
    } else {
      clearTimer();
    }
  };

  const start = () => {
    if (active) return;
    active = true;
    if (typeof document !== 'undefined' && !visibilityBound) {
      document.addEventListener('visibilitychange', handleVisibilityChange);
      visibilityBound = true;
    }
    if (options.runImmediately !== false) {
      void tick();
    } else {
      scheduleNext();
    }
  };

  const stop = () => {
    active = false;
    clearTimer();
    if (typeof document !== 'undefined' && visibilityBound) {
      document.removeEventListener('visibilitychange', handleVisibilityChange);
      visibilityBound = false;
    }
  };

  const trigger = () => {
    if (!active) return;
    void tick();
  };

  return { start, stop, trigger };
}
