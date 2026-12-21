/**
 * Single layout-scoped EventSource multiplexer for the active compression job.
 *
 * Prevents opening duplicate SSE connections when both `+layout.svelte` and
 * `+page.svelte` monitor the same `activeJobId`.
 */
import { writable, type Readable } from 'svelte/store';
import { openProgressStream } from './sse';

export interface JobStreamListener {
  onOpen?: () => void;
  onMessage?: (data: any) => void;
  onError?: (err: Event) => void;
}

export interface ActiveJobStreamSnapshot {
  taskId: string | null;
  progress: number;
  phase: string | null;
  isActive: boolean;
}

const snapshotStore = writable<ActiveJobStreamSnapshot>({
  taskId: null,
  progress: 0,
  phase: null,
  isActive: false,
});

export const activeJobStreamState: Readable<ActiveJobStreamSnapshot> = {
  subscribe: snapshotStore.subscribe,
};

let currentTaskId: string | null = null;
let currentSource: EventSource | null = null;
let isTerminal = false;
const listeners = new Set<{ taskId: string; listener: JobStreamListener }>();

function closeSource(): void {
  if (currentSource) {
    try { currentSource.close(); } catch {}
    currentSource = null;
  }
}

function resetSnapshot(taskId: string | null, isActive: boolean): void {
  snapshotStore.set({ taskId, progress: 0, phase: null, isActive });
}

function ensureConnection(taskId: string): void {
  if (!taskId) return;
  if (currentTaskId === taskId && currentSource) return;

  closeSource();
  currentTaskId = taskId;
  isTerminal = false;
  resetSnapshot(taskId, true);

  const es = openProgressStream(taskId);
  currentSource = es;

  es.onopen = () => {
    if (currentSource !== es || currentTaskId !== taskId) return;
    for (const entry of Array.from(listeners)) {
      if (entry.taskId === taskId) {
        try { entry.listener.onOpen?.(); } catch {}
      }
    }
  };

  es.onmessage = (ev) => {
    if (currentSource !== es || currentTaskId !== taskId) return;
    let data: any;
    try {
      data = JSON.parse(ev.data);
    } catch {
      return;
    }

    if (data?.type === 'progress') {
      const pct = typeof data.progress === 'number' ? Math.max(0, Math.min(100, data.progress)) : 0;
      const phase = typeof data.phase === 'string' ? data.phase : null;
      snapshotStore.set({ taskId, progress: pct, phase, isActive: true });
    } else if (data?.type === 'retry') {
      snapshotStore.set({ taskId, progress: 1, phase: 'encoding', isActive: true });
    } else if (data?.type === 'done' || data?.type === 'error' || data?.type === 'canceled') {
      isTerminal = true;
      snapshotStore.set({
        taskId,
        progress: data.type === 'done' ? 100 : 0,
        phase: data.type,
        isActive: false,
      });
    }

    for (const entry of Array.from(listeners)) {
      if (entry.taskId === taskId) {
        try { entry.listener.onMessage?.(data); } catch {}
      }
    }

    if (isTerminal && currentSource === es) {
      closeSource();
      currentTaskId = null;
    }
  };

  es.onerror = (err) => {
    if (currentSource !== es || currentTaskId !== taskId) return;
    for (const entry of Array.from(listeners)) {
      if (entry.taskId === taskId) {
        try { entry.listener.onError?.(err); } catch {}
      }
    }
  };
}

function maybeCloseIdleSource(): void {
  if (!currentTaskId) return;
  const hasSubscriber = Array.from(listeners).some((entry) => entry.taskId === currentTaskId);
  if (!hasSubscriber) {
    closeSource();
    currentTaskId = null;
    isTerminal = false;
    resetSnapshot(null, false);
  }
}

/**
 * Subscribe to the shared EventSource for `taskId`.
 * Returns an unsubscribe function. The underlying EventSource is only closed
 * when the last subscriber for that task unsubscribes or a terminal event arrives.
 */
export function subscribeJobStream(taskId: string, listener: JobStreamListener): () => void {
  const entry = { taskId, listener };
  listeners.add(entry);
  ensureConnection(taskId);

  return () => {
    listeners.delete(entry);
    maybeCloseIdleSource();
  };
}

/** Force-close the shared stream for `taskId` (or any active task if omitted). */
export function closeJobStream(taskId?: string): void {
  if (taskId && currentTaskId !== taskId) return;
  closeSource();
  currentTaskId = null;
  isTerminal = false;
  resetSnapshot(null, false);
}
