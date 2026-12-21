<script lang="ts">
  import { onDestroy } from 'svelte';

  export let file: File | null = null;
  export let startTime: string = '';
  export let endTime: string = '';
  export let durationHint: number = 0;

  let videoEl: HTMLVideoElement | null = null;
  let objectUrl: string | null = null;
  let currentFileRef: File | null = null;
  let videoDuration = 0;
  let currentTime = 0;
  let metadataError = false;

  function revokeUrl() {
    if (objectUrl) {
      try { URL.revokeObjectURL(objectUrl); } catch {}
      objectUrl = null;
    }
  }

  $: if (file !== currentFileRef) {
    revokeUrl();
    currentFileRef = file;
    videoDuration = 0;
    currentTime = 0;
    metadataError = false;
    if (file && typeof URL !== 'undefined') {
      objectUrl = URL.createObjectURL(file);
    }
  }

  onDestroy(() => {
    revokeUrl();
  });

  function parseSec(raw: string): number | null {
    if (!raw || !raw.trim()) return null;
    const str = raw.trim();
    if (str.includes(':')) {
      const parts = str.split(':').map((p) => Number(p.trim()));
      if (parts.some((n) => !Number.isFinite(n) || n < 0)) return null;
      if (parts.length === 3) return parts[0] * 3600 + parts[1] * 60 + parts[2];
      if (parts.length === 2) return parts[0] * 60 + parts[1];
      return null;
    }
    const n = Number(str);
    return Number.isFinite(n) && n >= 0 ? n : null;
  }

  function formatTimestamp(sec: number): string {
    if (!Number.isFinite(sec) || sec < 0) return '0:00';
    const clamped = Math.max(0, sec);
    const total = Math.floor(clamped);
    const h = Math.floor(total / 3600);
    const m = Math.floor((total % 3600) / 60);
    const s = total % 60;
    const frac = Math.floor((clamped - total) * 10);
    const base = h > 0
      ? `${h}:${String(m).padStart(2, '0')}:${String(s).padStart(2, '0')}`
      : `${m}:${String(s).padStart(2, '0')}`;
    return frac > 0 ? `${base}.${frac}` : base;
  }

  function formatTrimInput(sec: number): string {
    const rounded = Math.max(0, Math.round(sec * 10) / 10);
    return String(rounded);
  }

  $: totalDuration = videoDuration > 0 ? videoDuration : (durationHint > 0 ? durationHint : 0);
  $: parsedStart = parseSec(startTime);
  $: parsedEnd = parseSec(endTime);
  $: sliderStart = totalDuration > 0
    ? Math.max(0, Math.min(totalDuration, parsedStart ?? 0))
    : 0;
  $: sliderEnd = totalDuration > 0
    ? Math.max(sliderStart, Math.min(totalDuration, parsedEnd ?? totalDuration))
    : 0;
  $: startPct = totalDuration > 0 ? (sliderStart / totalDuration) * 100 : 0;
  $: endPct = totalDuration > 0 ? (sliderEnd / totalDuration) * 100 : 100;
  $: playheadPct = totalDuration > 0 ? Math.max(0, Math.min(100, (currentTime / totalDuration) * 100)) : 0;
  $: isTrimmed = totalDuration > 0 && (sliderStart > 0.05 || sliderEnd < totalDuration - 0.05);
  $: trimmedDuration = totalDuration > 0 ? Math.max(0, sliderEnd - sliderStart) : 0;

  function onLoadedMetadata() {
    if (!videoEl) return;
    const d = videoEl.duration;
    if (Number.isFinite(d) && d > 0) {
      videoDuration = d;
    }
    metadataError = false;
  }

  function onTimeUpdate() {
    if (videoEl) currentTime = videoEl.currentTime || 0;
  }

  function onVideoError() {
    metadataError = true;
  }

  function onStartSlider(e: Event) {
    const val = Number((e.target as HTMLInputElement).value);
    if (!Number.isFinite(val)) return;
    const maxStart = Math.max(0, sliderEnd - 0.1);
    const next = Math.min(val, maxStart);
    startTime = next <= 0.05 ? '' : formatTrimInput(next);
    if (videoEl && Number.isFinite(videoEl.duration)) {
      try { videoEl.currentTime = next; } catch {}
    }
  }

  function onEndSlider(e: Event) {
    const val = Number((e.target as HTMLInputElement).value);
    if (!Number.isFinite(val)) return;
    const minEnd = Math.min(totalDuration, sliderStart + 0.1);
    const next = Math.max(val, minEnd);
    endTime = next >= totalDuration - 0.05 ? '' : formatTrimInput(next);
    if (videoEl && Number.isFinite(videoEl.duration)) {
      try { videoEl.currentTime = next; } catch {}
    }
  }

  function setStartFromCurrent() {
    const t = videoEl ? videoEl.currentTime : currentTime;
    if (!Number.isFinite(t) || t < 0) return;
    const clamped = totalDuration > 0 ? Math.min(t, Math.max(0, sliderEnd - 0.1)) : t;
    startTime = clamped <= 0.05 ? '' : formatTrimInput(clamped);
  }

  function setEndFromCurrent() {
    const t = videoEl ? videoEl.currentTime : currentTime;
    if (!Number.isFinite(t) || t < 0) return;
    const clamped = totalDuration > 0 ? Math.max(Math.min(t, totalDuration), Math.min(totalDuration, sliderStart + 0.1)) : t;
    endTime = totalDuration > 0 && clamped >= totalDuration - 0.05 ? '' : formatTrimInput(clamped);
  }

  function clearTrim() {
    startTime = '';
    endTime = '';
  }

  function handleKeydown(e: KeyboardEvent) {
    const target = e.target as HTMLElement | null;
    const tag = target?.tagName?.toLowerCase();
    // Allow range slider arrows to adjust handle natively; ignore text inputs
    if (tag === 'input' || tag === 'textarea' || tag === 'select') return;
    const key = e.key.toLowerCase();
    if (key === ' ') {
      if (!videoEl) return;
      e.preventDefault();
      if (videoEl.paused) void videoEl.play().catch(() => {});
      else videoEl.pause();
    } else if (key === 'i') {
      e.preventDefault();
      setStartFromCurrent();
    } else if (key === 'o') {
      e.preventDefault();
      setEndFromCurrent();
    } else if (e.key === 'ArrowLeft') {
      if (!videoEl) return;
      e.preventDefault();
      videoEl.currentTime = Math.max(0, (videoEl.currentTime || 0) - (e.shiftKey ? 5 : 1));
    } else if (e.key === 'ArrowRight') {
      if (!videoEl) return;
      e.preventDefault();
      const maxT = totalDuration > 0 ? totalDuration : Number.MAX_SAFE_INTEGER;
      videoEl.currentTime = Math.min(maxT, (videoEl.currentTime || 0) + (e.shiftKey ? 5 : 1));
    }
  }
</script>

{#if objectUrl}
  <!-- svelte-ignore a11y_no_noninteractive_tabindex -->
  <!-- svelte-ignore a11y_no_noninteractive_element_interactions -->
  <div
    class="rounded-xl border border-gray-800/80 bg-gray-950/50 p-3.5 space-y-3 focus-visible:outline-none focus-visible:ring-2 focus-visible:ring-indigo-400"
    tabindex="0"
    role="region"
    aria-label="Video preview and trim controls. Press Space to play or pause, I to set start, O to set end, Left or Right arrows to seek."
    on:keydown={handleKeydown}
  >
    <div class="flex items-center justify-between gap-2 flex-wrap">
      <h3 class="text-sm font-semibold text-gray-200">Preview &amp; Trim</h3>
      <span class="text-xs text-gray-400">
        Shortcuts: <kbd class="px-1.5 py-0.5 rounded bg-gray-800 text-gray-300 border border-gray-700">Space</kbd>
        <kbd class="px-1.5 py-0.5 rounded bg-gray-800 text-gray-300 border border-gray-700">I</kbd>
        <kbd class="px-1.5 py-0.5 rounded bg-gray-800 text-gray-300 border border-gray-700">O</kbd>
        <kbd class="px-1.5 py-0.5 rounded bg-gray-800 text-gray-300 border border-gray-700">←/→</kbd>
      </span>
    </div>

    {#if metadataError}
      <p class="text-xs text-amber-300 bg-amber-950/30 border border-amber-700/40 rounded-lg px-3 py-2">
        Browser cannot preview this codec/container inline, but you can still compress it and enter trim times in Advanced Options.
      </p>
    {:else}
      <!-- svelte-ignore a11y_media_has_caption -->
      <video
        bind:this={videoEl}
        src={objectUrl}
        controls
        preload="metadata"
        class="w-full max-h-72 rounded-lg bg-black"
        on:loadedmetadata={onLoadedMetadata}
        on:timeupdate={onTimeUpdate}
        on:error={onVideoError}
      ></video>
    {/if}

    {#if totalDuration > 0}
      <div class="space-y-2">
        <div class="relative h-7 flex items-center select-none" aria-label="Trim range timeline">
          <div class="w-full h-2 rounded-full bg-gray-800 relative overflow-hidden">
            <div
              class="absolute top-0 bottom-0 bg-gradient-to-r from-indigo-500/85 to-sky-400/85"
              style={`left:${startPct}%; width:${Math.max(0, endPct - startPct)}%;`}
            ></div>
            <div
              class="absolute top-0 bottom-0 w-0.5 bg-white/90"
              style={`left:${playheadPct}%;`}
            ></div>
          </div>
          <input
            type="range"
            min="0"
            max={totalDuration}
            step="0.1"
            value={sliderStart}
            aria-label="Trim start time in seconds"
            class="dual-range"
            on:input={onStartSlider}
          />
          <input
            type="range"
            min="0"
            max={totalDuration}
            step="0.1"
            value={sliderEnd}
            aria-label="Trim end time in seconds"
            class="dual-range"
            on:input={onEndSlider}
          />
        </div>

        <div class="flex items-center justify-between gap-2 flex-wrap text-xs">
          <div class="flex items-center gap-2 flex-wrap">
            <button type="button" class="btn-secondary text-xs py-1 px-2.5" on:click={setStartFromCurrent}>
              Set Start (I)
            </button>
            <button type="button" class="btn-secondary text-xs py-1 px-2.5" on:click={setEndFromCurrent}>
              Set End (O)
            </button>
            {#if isTrimmed}
              <button type="button" class="btn-secondary text-xs py-1 px-2.5" on:click={clearTrim}>
                Clear Trim
              </button>
            {/if}
          </div>
          <div class="text-gray-300 tabular-nums">
            {#if isTrimmed}
              <span class="text-indigo-300 font-medium">Trimmed: {formatTimestamp(trimmedDuration)}</span>
              <span class="text-gray-400"> ({formatTimestamp(sliderStart)} → {formatTimestamp(sliderEnd)})</span>
            {:else}
              <span class="text-gray-400">Full duration: {formatTimestamp(totalDuration)}</span>
            {/if}
          </div>
        </div>
      </div>
    {/if}
  </div>
{/if}

<style>
  .dual-range {
    position: absolute;
    left: 0;
    right: 0;
    width: 100%;
    height: 100%;
    margin: 0;
    background: transparent;
    pointer-events: none;
    -webkit-appearance: none;
    appearance: none;
  }

  .dual-range::-webkit-slider-thumb {
    pointer-events: auto;
    -webkit-appearance: none;
    appearance: none;
    width: 14px;
    height: 14px;
    border-radius: 9999px;
    background: #6366f1;
    border: 2px solid #e0e7ff;
    cursor: ew-resize;
    box-shadow: 0 1px 4px rgba(0, 0, 0, 0.5);
  }

  .dual-range::-moz-range-thumb {
    pointer-events: auto;
    width: 14px;
    height: 14px;
    border-radius: 9999px;
    background: #6366f1;
    border: 2px solid #e0e7ff;
    cursor: ew-resize;
    box-shadow: 0 1px 4px rgba(0, 0, 0, 0.5);
  }

  .dual-range:focus-visible {
    outline: none;
  }

  .dual-range:focus-visible::-webkit-slider-thumb {
    box-shadow: 0 0 0 3px rgba(129, 140, 248, 0.65);
  }
</style>
