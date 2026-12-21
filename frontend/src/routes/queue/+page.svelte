<script lang="ts">
  import { onMount, onDestroy } from 'svelte';
  import { apiFetch, cancelJob, downloadUrl, extractApiError, openProgressStream } from '$lib/api';
  import { downloadFile } from '$lib/activeJob';
  import { createVisibilityPoller, type PollerHandle } from '$lib/poller';

  interface Job {
    task_id: string;
    job_id: string;
    filename: string;
    target_size_mb: number;
    video_codec: string;
    state: 'queued' | 'running' | 'completed' | 'failed' | 'canceled';
    progress: number;
    phase?: 'queued' | 'encoding' | 'finalizing' | 'done';
    created_at: number;
    started_at?: number;
    completed_at?: number;
    error?: string;
    output_path?: string;
    final_size_mb?: number;
    last_progress_update?: number;
    estimated_completion_time?: number;
  }

  interface QueueStatus {
    active_jobs: Job[];
    queued_count: number;
    running_count: number;
    completed_count: number;
  }

  const MAX_CONCURRENT_LOG_STREAMS = 2;
  const STALL_THRESHOLD_SECONDS = 30;

  let queueStatus: QueueStatus = {
    active_jobs: [],
    queued_count: 0,
    running_count: 0,
    completed_count: 0
  };
  let loading = true;
  let error: string | null = null;
  let actionMessage: string | null = null;
  let cancellingIds: Set<string> = new Set();
  let poller: PollerHandle | null = null;
  let nowSec = Date.now() / 1000;
  let clockTimer: ReturnType<typeof setInterval> | null = null;

  // On-demand SSE connections ONLY for expanded live log drawers (max 2)
  let sseConnections: Map<string, EventSource> = new Map();
  let sseOrder: string[] = []; // oldest first
  let jobLogs: Map<string, string[]> = new Map();
  let expandedJobs: Set<string> = new Set();
  let closeTimers: Map<string, ReturnType<typeof setTimeout>> = new Map();

  function disconnectSSE(taskId: string) {
    const t = closeTimers.get(taskId);
    if (t) {
      clearTimeout(t);
      closeTimers.delete(taskId);
    }
    const es = sseConnections.get(taskId);
    if (es) {
      try { es.close(); } catch {}
      sseConnections.delete(taskId);
    }
    sseOrder = sseOrder.filter((id) => id !== taskId);
  }

  function disconnectAllSSE() {
    for (const taskId of Array.from(sseConnections.keys())) {
      disconnectSSE(taskId);
    }
    for (const t of closeTimers.values()) clearTimeout(t);
    closeTimers.clear();
  }

  function toggleJobExpansion(taskId: string) {
    if (expandedJobs.has(taskId)) {
      expandedJobs.delete(taskId);
      disconnectSSE(taskId);
    } else {
      expandedJobs.add(taskId);
      const job = queueStatus.active_jobs.find((j) => j.task_id === taskId);
      if (job && job.state === 'running') {
        connectSSE(taskId);
      }
    }
    expandedJobs = new Set(expandedJobs);
  }

  function connectSSE(taskId: string) {
    if (sseConnections.has(taskId)) return;

    // Enforce max concurrent expanded streams by closing the oldest stream
    while (sseConnections.size >= MAX_CONCURRENT_LOG_STREAMS && sseOrder.length > 0) {
      const oldest = sseOrder[0];
      expandedJobs.delete(oldest);
      disconnectSSE(oldest);
      expandedJobs = new Set(expandedJobs);
    }

    try {
      const es = openProgressStream(taskId);
      sseConnections.set(taskId, es);
      sseOrder = [...sseOrder, taskId];

      if (!jobLogs.has(taskId)) {
        jobLogs.set(taskId, []);
        jobLogs = new Map(jobLogs);
      }

      es.onmessage = (ev) => {
        try {
          const data = JSON.parse(ev.data);
          const logs = jobLogs.get(taskId) || [];

          if (data.type === 'log' && data.message) {
            jobLogs.set(taskId, [...logs, data.message].slice(-100));
            jobLogs = new Map(jobLogs);
          } else if (data.type === 'progress') {
            const job = queueStatus.active_jobs.find((j) => j.task_id === taskId);
            if (job) {
              job.progress = typeof data.progress === 'number' ? data.progress : job.progress;
              job.phase = data.phase || job.phase;
              job.last_progress_update = Date.now() / 1000;
              queueStatus = { ...queueStatus };
            }
          } else if (data.type === 'retry') {
            const over = typeof data.overage_percent === 'number' ? data.overage_percent.toFixed(1) : '?';
            jobLogs.set(taskId, [...logs, `Retry: File exceeded target by ${over}%, adjusting bitrate...`].slice(-100));
            jobLogs = new Map(jobLogs);
          } else if (data.type === 'done' || data.type === 'error' || data.type === 'canceled') {
            const timer = setTimeout(() => {
              disconnectSSE(taskId);
            }, 500);
            closeTimers.set(taskId, timer);
            poller?.trigger();
          }
        } catch {}
      };

      es.onerror = () => {
        const logs = jobLogs.get(taskId) || [];
        if (!logs.includes('Progress stream reconnecting...')) {
          jobLogs.set(taskId, [...logs, 'Progress stream reconnecting...'].slice(-100));
          jobLogs = new Map(jobLogs);
        }
      };
    } catch (e) {
      console.error('Failed to connect SSE:', e);
    }
  }

  function pruneStaleJobs() {
    const activeIds = new Set(queueStatus.active_jobs.map((j) => j.task_id));
    let logsChanged = false;
    for (const id of Array.from(jobLogs.keys())) {
      if (!activeIds.has(id)) {
        jobLogs.delete(id);
        logsChanged = true;
      }
    }
    if (logsChanged) jobLogs = new Map(jobLogs);

    let expandedChanged = false;
    for (const id of Array.from(expandedJobs.values())) {
      if (!activeIds.has(id)) {
        expandedJobs.delete(id);
        expandedChanged = true;
      }
    }
    if (expandedChanged) expandedJobs = new Set(expandedJobs);

    for (const id of Array.from(sseConnections.keys())) {
      const job = queueStatus.active_jobs.find((j) => j.task_id === id);
      if (!job || job.state !== 'running' || !expandedJobs.has(id)) {
        disconnectSSE(id);
      }
    }
  }

  async function fetchQueueStatus() {
    try {
      const res = await apiFetch('/api/queue/status', { cache: 'no-store' });
      if (!res.ok) throw new Error(extractApiError(await res.text(), res.status));
      const data = await res.json();
      queueStatus = data;
      nowSec = Date.now() / 1000;
      pruneStaleJobs();
      loading = false;
      error = null;
    } catch (e: any) {
      error = `Failed to load queue: ${e?.message || e}`;
      loading = false;
    }
  }

  async function handleCancelJob(taskId: string) {
    if (cancellingIds.has(taskId)) return;
    cancellingIds.add(taskId);
    cancellingIds = new Set(cancellingIds);
    error = null;
    try {
      await cancelJob(taskId);
      actionMessage = 'Cancellation requested.';
      setTimeout(() => { actionMessage = null; }, 3000);
      await fetchQueueStatus();
    } catch (e: any) {
      error = `Cancel failed: ${e?.message || e}`;
    } finally {
      cancellingIds.delete(taskId);
      cancellingIds = new Set(cancellingIds);
    }
  }

  async function clearQueue() {
    if (!confirm('Clear all jobs from the queue? This will cancel running jobs and remove all entries.')) {
      return;
    }

    try {
      const res = await apiFetch('/api/queue/clear', { method: 'POST' });
      if (!res.ok) throw new Error(extractApiError(await res.text(), res.status));
      const result = await res.json();
      disconnectAllSSE();
      jobLogs = new Map();
      expandedJobs = new Set();
      actionMessage = `Queue cleared: ${result.cancelled} job(s) cancelled, ${result.removed} total removed.`;
      await fetchQueueStatus();
    } catch (e: any) {
      error = `Clear queue failed: ${e?.message || e}`;
    }
  }

  function isJobStalled(job: Job, currentNow: number): boolean {
    if (job.state !== 'running') return false;
    const refTs = job.last_progress_update || job.started_at;
    if (!refTs) return false;
    return currentNow - refTs > STALL_THRESHOLD_SECONDS;
  }

  function formatTimestamp(ts?: number): string {
    if (!ts) return '—';
    return new Date(ts * 1000).toLocaleTimeString();
  }

  function formatDuration(startTs?: number, endTs?: number): string {
    if (!startTs) return '—';
    const end = endTs || nowSec;
    const sec = Math.max(0, Math.round(end - startTs));
    const m = Math.floor(sec / 60);
    const s = sec % 60;
    return m > 0 ? `${m}m ${s}s` : `${s}s`;
  }

  function formatTimeEstimate(job: Job): string {
    if (job.state !== 'running' || !job.started_at || job.progress <= 0) return '—';
    const elapsed = nowSec - job.started_at;

    if (job.estimated_completion_time && job.estimated_completion_time > nowSec) {
      const remaining = Math.round(job.estimated_completion_time - nowSec);
      const m = Math.floor(remaining / 60);
      const s = remaining % 60;
      return m > 0 ? `~${m}m ${s}s remaining` : `~${s}s remaining`;
    }

    if (job.progress < 100) {
      const estimatedTotal = elapsed / (job.progress / 100.0);
      const remaining = Math.max(0, Math.round(estimatedTotal - elapsed));
      const m = Math.floor(remaining / 60);
      const s = remaining % 60;
      return m > 0 ? `~${m}m ${s}s remaining` : `~${s}s remaining`;
    }

    return 'Finishing…';
  }

  function getPhaseDisplay(job: Job): string {
    if (job.state === 'completed') return 'Complete';
    if (job.state === 'failed') return 'Failed';
    if (job.state === 'canceled') return 'Canceled';
    if (job.state === 'queued') return 'Waiting in queue';

    switch (job.phase) {
      case 'encoding': return 'Encoding video';
      case 'finalizing': return 'Finalizing output';
      case 'done': return 'Complete';
      default: return 'Processing';
    }
  }

  function getStateColor(state: string): string {
    switch (state) {
      case 'queued': return 'text-amber-400';
      case 'running': return 'text-sky-400';
      case 'completed': return 'text-emerald-400';
      case 'failed': return 'text-red-400';
      case 'canceled': return 'text-gray-400';
      default: return 'text-gray-400';
    }
  }

  function getStateIcon(state: string): string {
    switch (state) {
      case 'queued': return '⏳';
      case 'running': return '▶️';
      case 'completed': return '✅';
      case 'failed': return '❌';
      case 'canceled': return '🚫';
      default: return '•';
    }
  }

  function getStateBadgeClass(state: string): string {
    switch (state) {
      case 'queued': return 'bg-amber-950/60 text-amber-300 border-amber-500/40';
      case 'running': return 'bg-indigo-950/70 text-sky-300 border-indigo-500/45';
      case 'completed': return 'bg-emerald-950/60 text-emerald-300 border-emerald-500/40';
      case 'failed': return 'bg-red-950/60 text-red-300 border-red-500/40';
      case 'canceled': return 'bg-gray-800/80 text-gray-300 border-gray-600/40';
      default: return 'bg-gray-800/80 text-gray-300 border-gray-600/40';
    }
  }

  function getStateDotClass(state: string): string {
    switch (state) {
      case 'queued': return 'bg-amber-400';
      case 'running': return 'bg-sky-400 animate-pulse';
      case 'completed': return 'bg-emerald-400';
      case 'failed': return 'bg-red-400';
      default: return 'bg-gray-400';
    }
  }

  onMount(() => {
    poller = createVisibilityPoller(fetchQueueStatus, {
      intervalMs: 2000,
      getIntervalMs: () => (queueStatus.running_count > 0 || queueStatus.queued_count > 0 ? 2000 : 8000),
      runImmediately: true,
    });
    poller.start();
    clockTimer = setInterval(() => {
      if (typeof document === 'undefined' || !document.hidden) {
        nowSec = Date.now() / 1000;
      }
    }, 5000);
  });

  onDestroy(() => {
    poller?.stop();
    if (clockTimer) clearInterval(clockTimer);
    disconnectAllSSE();
  });
</script>

<svelte:head>
  <title>Compression Queue - 8mb.local</title>
</svelte:head>

<div class="max-w-5xl mx-auto space-y-6">
  <div class="flex items-center justify-between gap-4 flex-wrap">
    <div>
      <h1 class="page-title">Compression Queue</h1>
      <p class="text-sm text-gray-400 mt-0.5">Live logs open on demand (up to {MAX_CONCURRENT_LOG_STREAMS} concurrent streams).</p>
    </div>
    {#if queueStatus.active_jobs.length > 0}
      <div class="flex gap-2">
        <button on:click={clearQueue} class="btn-danger text-sm">
          Clear Queue
        </button>
      </div>
    {/if}
  </div>

  {#if actionMessage}
    <div class="card border-emerald-500/40 bg-emerald-950/30 text-sm text-emerald-200" role="status" aria-live="polite">
      {actionMessage}
    </div>
  {/if}

  <!-- Queue Summary -->
  <div class="card">
    <h2 class="section-title mb-3">Queue Summary</h2>
    <div class="grid grid-cols-3 gap-3 sm:gap-4">
      <div class="inner-box p-3 text-center">
        <div class="text-2xl font-bold text-amber-400 tabular-nums">{queueStatus.queued_count}</div>
        <div class="text-xs sm:text-sm text-gray-400 mt-0.5">Queued</div>
      </div>
      <div class="inner-box p-3 text-center">
        <div class="text-2xl font-bold text-sky-400 tabular-nums">{queueStatus.running_count}</div>
        <div class="text-xs sm:text-sm text-gray-400 mt-0.5">Running</div>
      </div>
      <div class="inner-box p-3 text-center">
        <div class="text-2xl font-bold text-emerald-400 tabular-nums">{queueStatus.completed_count}</div>
        <div class="text-xs sm:text-sm text-gray-400 mt-0.5">Completed (1h)</div>
      </div>
    </div>
  </div>

  {#if loading}
    <div class="card text-center text-gray-400">Loading queue…</div>
  {:else if error}
    <div class="card border-red-500/60 bg-red-950/25 space-y-2" role="alert">
      <p class="text-red-300">{error}</p>
      <button class="btn-secondary text-sm" on:click={fetchQueueStatus}>Retry</button>
    </div>
  {:else if queueStatus.active_jobs.length === 0}
    <div class="card py-12 px-6 text-center flex flex-col items-center gap-3">
      <div class="flex h-14 w-14 items-center justify-center rounded-2xl bg-indigo-500/10 border border-indigo-500/25 text-indigo-300" aria-hidden="true">
        <svg viewBox="0 0 24 24" class="h-7 w-7" fill="none" stroke="currentColor" stroke-width="1.7" stroke-linecap="round" stroke-linejoin="round">
          <rect x="3" y="4" width="18" height="5" rx="1.5" />
          <rect x="3" y="12" width="18" height="4" rx="1.5" class="opacity-70" />
          <path d="M5 19.5h14" class="opacity-50" />
        </svg>
      </div>
      <div>
        <h3 class="text-base font-semibold text-white">Your queue is clear</h3>
        <p class="text-sm text-gray-400 mt-1 max-w-sm">No active or queued compression jobs right now. Start a single encode or queue up a batch.</p>
      </div>
      <div class="flex items-center justify-center gap-2.5 flex-wrap pt-1">
        <a href="/" class="btn-primary text-sm px-4">Compress a video</a>
        <a href="/batch" class="btn-secondary text-sm px-4">Batch compress</a>
      </div>
    </div>
  {:else}
    <!-- Active Jobs List -->
    <div class="space-y-4">
      {#each queueStatus.active_jobs as job (job.task_id)}
        {@const stalled = isJobStalled(job, nowSec)}
        {@const pct = Math.max(0, Math.min(100, Number(job.progress || 0)))}
        <div class={`card ${job.state === 'running' ? 'border-indigo-500/60 bg-indigo-950/20 hover:border-indigo-400/70' : 'hover:border-gray-700/90'}`}>
          <div class="flex items-start justify-between gap-4 flex-wrap sm:flex-nowrap">
            <div class="flex-1 min-w-0">
              <!-- Job header -->
              <div class="flex items-center gap-2 mb-2 flex-wrap">
                <span class={`badge uppercase ${getStateBadgeClass(job.state)}`}>
                  <span class={`h-1.5 w-1.5 rounded-full ${getStateDotClass(job.state)}`} aria-hidden="true"></span>
                  <span>{job.state}</span>
                </span>
                <span class={`text-sm ${job.state === 'running' ? 'text-sky-300 font-medium' : 'text-gray-300'}`}>{getPhaseDisplay(job)}</span>
                {#if stalled}
                  <span class="badge bg-amber-900/50 border-amber-500/50 text-amber-200">
                    Stalled (&gt;{STALL_THRESHOLD_SECONDS}s since last update)
                  </span>
                {/if}
                <span class="text-xs text-gray-500">•</span>
                <span class="text-sm text-gray-200 font-medium truncate">{job.filename}</span>
              </div>

              <!-- Progress bar for running/queued -->
              {#if job.state === 'running' || job.state === 'queued'}
                <div class="mb-3">
                  <div class="flex items-center justify-between text-xs text-gray-400 mb-1">
                    <span class="tabular-nums">{pct.toFixed(1)}%</span>
                    {#if job.state === 'running'}
                      <span class="flex gap-3 flex-wrap">
                        <span>Elapsed: {formatDuration(job.started_at, undefined)}</span>
                        <span class="text-sky-300">{formatTimeEstimate(job)}</span>
                      </span>
                    {/if}
                  </div>
                  <div
                    class="h-2 bg-gray-800/90 rounded-full overflow-hidden"
                    role="progressbar"
                    aria-label={`Progress for ${job.filename}`}
                    aria-valuenow={Math.round(pct)}
                    aria-valuemin="0"
                    aria-valuemax="100"
                  >
                    <div class="h-2 bg-gradient-to-r from-indigo-500 to-sky-400 rounded-full transition-[width] duration-300 ease-out motion-reduce:transition-none" style={`width:${pct}%`}></div>
                  </div>
                </div>
              {/if}

              <!-- Job details -->
              <div class="grid grid-cols-2 sm:grid-cols-4 gap-2 text-xs text-gray-400">
                <div>Target: {job.target_size_mb} MB</div>
                <div>Codec: {job.video_codec}</div>
                <div>Created: {formatTimestamp(job.created_at)}</div>
                {#if job.started_at}
                  <div>Started: {formatTimestamp(job.started_at)}</div>
                {/if}
                {#if job.completed_at}
                  <div>Completed: {formatTimestamp(job.completed_at)}</div>
                {/if}
                {#if job.final_size_mb}
                  <div>Final: {job.final_size_mb.toFixed(2)} MB</div>
                {/if}
              </div>

              <!-- Error message -->
              {#if job.error}
                <div class="mt-2 p-2.5 bg-red-950/40 border border-red-600/40 rounded-lg text-sm text-red-300" role="alert">
                  {job.error}
                </div>
              {/if}

              <!-- Expandable logs (opens SSE ONLY when expanded) -->
              {#if job.state === 'running'}
                <button
                  type="button"
                  class="mt-3 text-xs text-indigo-400 hover:text-indigo-300 underline"
                  aria-expanded={expandedJobs.has(job.task_id)}
                  on:click={() => toggleJobExpansion(job.task_id)}
                >
                  {expandedJobs.has(job.task_id) ? '▼ Hide live logs' : '▶ Show live logs'}
                </button>
                {#if expandedJobs.has(job.task_id)}
                  {@const lines = jobLogs.get(job.task_id) || []}
                  <div class="mt-2 p-3 bg-gray-950/70 border border-gray-800/80 rounded-xl max-h-48 overflow-y-auto">
                    <pre class="text-xs text-gray-300 whitespace-pre-wrap font-mono">{lines.length ? lines.join('\n') : 'Connecting to live stream…'}</pre>
                  </div>
                {/if}
              {/if}
            </div>

            <!-- Actions -->
            <div class="flex sm:flex-col gap-2 shrink-0">
              {#if job.state === 'queued' || job.state === 'running'}
                <button
                  type="button"
                  class="btn-danger text-xs py-1.5 px-3"
                  disabled={cancellingIds.has(job.task_id)}
                  on:click={() => handleCancelJob(job.task_id)}
                >
                  {cancellingIds.has(job.task_id) ? 'Canceling…' : 'Cancel'}
                </button>
              {/if}
              {#if job.state === 'completed' && job.progress >= 100 && job.output_path}
                <button
                  type="button"
                  class="btn-success text-xs py-1.5 px-3"
                  on:click={async () => {
                    try {
                      await downloadFile(downloadUrl(job.task_id), job.filename);
                    } catch (err: any) {
                      error = err?.message || 'Download failed. Try again.';
                    }
                  }}
                >
                  Download
                </button>
              {/if}
            </div>
          </div>
        </div>
      {/each}
    </div>
  {/if}
</div>
