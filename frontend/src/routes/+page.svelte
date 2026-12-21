<script lang="ts">
  import { onMount, onDestroy } from 'svelte';
  import { goto } from '$app/navigation';
  import {
    apiFetch,
    uploadWithProgress,
    startCompress,
    downloadUrl,
    getJobStatus,
    getAvailableCodecs,
    getSystemCapabilities,
    getPresetProfiles,
    getSizeButtons,
    cancelJob,
    getEncoderTestResults,
    getVersion,
    getBatchStatus,
    batchZipDownloadUrl,
    type UploadProgressStats,
  } from '$lib/api';
  import { autoDownloadOnce, clearActiveJobId, downloadFile, getActiveJobId, setActiveJobId } from '$lib/activeJob';
  import { stagePendingBatchFiles } from '$lib/pendingBatch';
  import { FPS_CAP_VALUES, maxFpsFromProfile, parseStoredFpsCap, type FpsCap } from '$lib/fpsCap';
  import {
    availableCodecOptions,
    classifyEncoder,
    CODEC_GROUPS,
    codecColor,
    codecIcon,
    encoderDisplayName,
    formatHardwareType,
    type CodecOption,
  } from '$lib/codecs';
  import { closeJobStream, subscribeJobStream } from '$lib/jobStream';
  import { createVisibilityPoller, type PollerHandle } from '$lib/poller';
  import { APP_VERSION } from '$lib/generated-version';
  import VideoPreviewTrim from '$lib/components/VideoPreviewTrim.svelte';

  const MAX_TARGET_MB = 51200;
  const SUCCESS_SOUND_DATA_URI = 'data:audio/wav;base64,UklGRiQFAABXQVZFZm10IBAAAAABAAEAQB8AAEAfAAABAAgAZGF0YQAFAAB/goSGiIqMjo+RkpOUlZaXmJmam5ydnp+goaKjpKWmp6ipqqusra6vsLGys7S1tre4ubq7vL2+v8DBwsPExcbHyMnKy8zNzs/Q0dLT1NXW19jZ2tvc3d7f4OHi4+Tl5ufo6err7O3u7/Dx8vP09fb3+Pn6+/z9/v+AgYKDhIWGh4iJiouMjY6PkJGSk5SVlpeYmZqbnJ2en6ChoqOkpaanqKmqq6ytrq+wsbKztLW2t7i5uru8vb6/wMHCw8TFxsfIycrLzM3Oz9DR0tPU1dbX2Nna29zd3t/g4eLj5OXm5+jp6uvs7e7v8PHy8/T19vf4+fr7/P3+/4CBgoOEhYaHiImKi4yNjo+QkZKTlJWWl5iZmpucnZ6foKGio6SlpqeoqaqrrK2ur7CxsrO0tba3uLm6u7y9vr/AwcLDxMXGx8jJysvMzc7P0NHS09TV1tfY2drb3N3e3+Dh4uPk5ebn6Onq6+zt7u/w8fLz9PX29/j5+vv8/f7/gIGCg4SFhoeIiYqLjI2Oj5CRkpOUlZaXmJmam5ydnp+goaKjpKWmp6ipqqusra6vsLGys7S1tre4ubq7vL2+v8DBwsPExcbHyMnKy8zNzs/Q0dLT1NXW19jZ2tvc3d7f4OHi4+Tl5ufo6err7O3u7/Dx8vP09fb3+Pn6+/z9/v8=';
  const RETRY_SOUND_DATA_URI = 'data:audio/wav;base64,UklGRiQDAABXQVZFZm10IBAAAAABAAEAQB8AAEAfAAABAAgAZGF0YQADAAB/fn18e3p5eHd2dXRzcnFwb25tbGtqaWhnZmVkY2JhYF9eXVxbWllYV1ZVVFNSUVBPTk1MS0pJSEdGRURDQkFAPz49PDo6OTg3NjU0MzIxMC8uLSwrKikoJyYlJCMiISAfHh0cGxoZGBcWFRQTEhEQDw4NDAsKCQgHBgUEAwIBAACAgYKDhIWGh4iJiouMjY6PkJGSk5SVlpeYmZqbnJ2en6ChoqOkpaanqKmqq6ytrq+wsbKztLW2t7i5uru8vb6/wMHCw8TFxsfIycrLzM3Oz9DR0tPU1dbX2Nna29zd3t/g4eLj5OXm5+jp6uvs7e7v8PHy8/T19vf4+fr7/P3+/4CBgoOEhYaHiImKi4yNjo+QkZKTlJWWl5iZmpucnZ6foKGio6SlpqeoqaqrrK2ur7CxsrO0tba3uLm6u7y9vr/AwcLDxMXGx8jJysvMzc7P0NHS09TV1tfY2drb3N3e3+Dh4uPk5ebn6Onq6+zt7u/w8fLz9PX29/j5+vv8/f7/gIGCg4SFhoeIiYqLjI2Oj5CRkpOUlZaXmJmam5ydnp+goaKjpKWmp6ipqqusra6vsLGys7S1tre4ubq7vL2+v8DBwsPExcbHyMnKy8zNzs/Q0dLT1NXW19jZ2tvc3d7f4OHi4+Tl5ufo6err7O3u7/Dx8vP09fb3+Pn6+/z9/v8=';

  let file: File | null = null;
  let uploadInput: HTMLInputElement | null = null;
  let isDragOver = false;
  let isAnalyzing = false;
  let isUploadTransferred = false;
  let uploadSpeedBps: number | null = null;
  let uploadEtaSec: number | null = null;
  let uploadAbortController: AbortController | null = null;

  let targetMB = 19.7;
  /** 'size' = target output file size (MB); 'bitrate' = fixed video bitrate (kbps). */
  let targetMode: 'size' | 'bitrate' = 'size';
  let targetVideoKbps = 2500;
  let videoCodec: string = 'av1_nvenc';
  let audioCodec: 'libopus' | 'aac' | 'none' = 'libopus';
  let preset: 'p1'|'p2'|'p3'|'p4'|'p5'|'p6'|'p7'|'extraquality' = 'p3';
  let audioKbps: 32|48|64|96|128|160|192|256 = 128;
  let autoAudioBitrate = true;
  let baseAudioKbps: 32|48|64|96|128|160|192|256 = 128;
  let fileSizeLabel: string | null = null;
  let container: 'mp4' | 'mkv' = 'mp4';
  let tune: 'hq'|'ll'|'ull'|'lossless' = 'hq';
  let preferHwDecode = true;
  let fastMp4Finalize = false;
  let maxWidth: number | null = null;
  let maxHeight: number | null = null;
  let autoResolution = false;
  let minAutoHeight: 240|360|480|720 = 240;
  let explicitHeight: 2160|1440|1080|720|480|360|240|null = null;
  let audioOnly = false;
  let maxFpsCap: FpsCap = '';
  let startTime = '';
  let endTime = '';

  // UI preferences (guarded by prefsHydrated so defaults never clobber localStorage)
  let prefsHydrated = false;
  let playSoundWhenDone = true;
  let autoDownload = true;

  let warnText: string | null = null;
  let resolutionSuggestText: string | null = null;
  let resolutionSuggestHeight: 2160|1440|1080|720|480|360|240|null = null;

  // Strict time parser: rejects NaN, negative, invalid segment counts, and out-of-range minutes/seconds
  function parseTimeToSeconds(timeStr: string): number | null {
    if (!timeStr || timeStr.trim() === '') return null;
    const str = timeStr.trim();

    if (str.includes(':')) {
      const rawParts = str.split(':');
      if (rawParts.length !== 2 && rawParts.length !== 3) return null;
      const parts = rawParts.map((p) => Number(p.trim()));
      if (parts.some((n) => !Number.isFinite(n) || n < 0)) return null;
      if (parts.length === 3) {
        if (parts[1] >= 60 || parts[2] >= 60) return null;
        return parts[0] * 3600 + parts[1] * 60 + parts[2];
      }
      if (parts[1] >= 60) return null;
      return parts[0] * 60 + parts[1];
    }

    const num = Number(str);
    return Number.isFinite(num) && num >= 0 ? num : null;
  }

  function parseExplicitHeight(value: string): 2160|1440|1080|720|480|360|240|null {
    const parsed = Number(value);
    if (parsed === 2160 || parsed === 1440 || parsed === 1080 || parsed === 720 || parsed === 480 || parsed === 360 || parsed === 240) {
      return parsed;
    }
    return null;
  }

  $: effectiveDuration = (() => {
    if (!jobInfo) return 0;
    const fullDuration = Number(jobInfo.duration_s || 0);
    if (fullDuration <= 0) return 0;

    const startSec = parseTimeToSeconds(startTime);
    const endSec = parseTimeToSeconds(endTime);

    const effectiveStart = startSec !== null ? Math.min(Math.max(0, startSec), fullDuration) : 0;
    const effectiveEnd = endSec !== null ? Math.min(Math.max(0, endSec), fullDuration) : fullDuration;

    const trimmedDuration = effectiveEnd - effectiveStart;
    return trimmedDuration > 0 ? trimmedDuration : fullDuration;
  })();

  $: trimValidationError = (() => {
    if (!jobInfo) return null;
    const fullDuration = Number(jobInfo.duration_s || 0);
    const sRaw = startTime.trim();
    const eRaw = endTime.trim();
    const s = sRaw ? parseTimeToSeconds(sRaw) : null;
    const e = eRaw ? parseTimeToSeconds(eRaw) : null;
    if (sRaw && s === null) return 'Invalid start time format. Use seconds (e.g. 12.5) or HH:MM:SS.';
    if (eRaw && e === null) return 'Invalid end time format. Use seconds (e.g. 45) or HH:MM:SS.';
    if (s !== null && fullDuration > 0 && s >= fullDuration) return `Start time must be less than video duration (${formatDurationTime(fullDuration)}).`;
    if (e !== null && fullDuration > 0 && e > fullDuration) return `End time cannot exceed video duration (${formatDurationTime(fullDuration)}).`;
    if (s !== null && e !== null && e <= s) return 'End time must be greater than start time.';
    return null;
  })();

  $: containerNote = (container === 'mp4' && audioCodec === 'libopus' && !audioOnly)
    ? 'MP4 does not support Opus; audio will be encoded as AAC automatically.'
    : null;
  $: nvencTuneApplies = videoCodec.endsWith('_nvenc');

  $: estimated = jobInfo ? {
    duration_s: effectiveDuration,
    total_kbps: effectiveDuration > 0
      ? (targetMode === 'bitrate'
          ? (targetVideoKbps + (audioCodec === 'none' ? 0 : audioKbps))
          : (targetMB * 8192.0) / effectiveDuration)
      : 0,
    video_kbps: targetMode === 'bitrate'
      ? targetVideoKbps
      : (effectiveDuration > 0 ? Math.max(((targetMB * 8192.0) / effectiveDuration) - (audioCodec === 'none' ? 0 : audioKbps), 0) : 0),
    final_mb: targetMode === 'bitrate' && effectiveDuration > 0
      ? ((targetVideoKbps + (audioCodec === 'none' ? 0 : audioKbps)) * effectiveDuration) / 8192.0
      : targetMB
  } : null;

  $: warnText = estimated && targetMode === 'size' && estimated.video_kbps < 100
    ? `Warning: Very low video bitrate (${Math.round(estimated.video_kbps)} kbps)`
    : null;

  $: (() => {
    resolutionSuggestText = null;
    resolutionSuggestHeight = null;
    if (!jobInfo || !estimated || audioOnly || autoResolution) return;
    const ow = jobInfo.original_width || 0;
    const oh = jobInfo.original_height || 0;
    if (!ow || !oh) return;
    const currentH = explicitHeight || oh;
    const mpAt = (h: number) => (ow * (h / oh) * h) / 1_000_000.0;
    const mp = mpAt(currentH);
    if (mp <= 0) return;
    const kv = estimated.video_kbps || 0;
    if (kv <= 0) return;
    const kbpsPerMpix = kv / mp;
    const LADDER: Array<2160|1440|1080|720|480|360|240> = [2160, 1440, 1080, 720, 480, 360, 240];
    const MIN_OK = 600;
    const MIN_FALLBACK = 380;
    if (kbpsPerMpix >= MIN_OK) return;
    let rec: 2160|1440|1080|720|480|360|240 | null = null;
    for (const h of LADDER) {
      if (h > oh) continue;
      if (kv / mpAt(h) >= MIN_OK) { rec = h; break; }
    }
    if (!rec) {
      for (const h of LADDER) {
        if (h > oh) continue;
        if (kv / mpAt(h) >= MIN_FALLBACK) { rec = h; break; }
      }
    }
    if (!rec) rec = LADDER[LADDER.length - 1];
    if (currentH <= rec) return;
    if (oh >= 1440 && kv / mpAt(1080) >= MIN_FALLBACK) rec = 1080;
    resolutionSuggestHeight = rec;
    const label = rec === 2160 ? '2160p (4K)' : rec === 1440 ? '1440p' : rec === 1080 ? '1080p' : `${rec}p`;
    resolutionSuggestText = `Recommended: lower resolution to ${label} for better quality at this size.`;
  })();

  let jobInfo: any = null;
  // Explicit staged-input lifecycle (kept in sync with server transient cleanup)
  let stagedFile: File | null = null;
  let stagedInputToken: string | null = null;
  let stagedInputValid = false;
  let taskId: string | null = null;
  let progress = 0;
  let logLines: string[] = [];
  let logsOpen = false;
  let doneStats: any = null;
  let showOutputPreview = false;
  let encoderTelemetry: any = null;
  let isCompressing = false;
  let unsubscribeJobStream: (() => void) | null = null;
  let streamGeneration = 0;
  let streamDisconnected = false;
  let errorText: string | null = null;
  let isUploading = false;
  let uploadProgress = 0;
  let isCancelling = false;
  let isReady = false;
  let showTryDownload = false;
  let tryDownloading = false;

  // ETA / status helpers
  let etaSeconds: number | null = null;
  let etaLabel: string | null = null;
  let currentSpeedX: number | null = null;
  let hasProgress = false;
  let decodeMethod: string | null = null;
  let encodeMethod: string | null = null;
  let isFinalizing = false;
  let isRetrying = false;
  let retryMessage = '';

  // Tracked timers cleaned up in onDestroy
  let finalizePoller: ReturnType<typeof setInterval> | null = null;
  let finalizePollInFlight = false;
  let pendingTimeouts: Set<ReturnType<typeof setTimeout>> = new Set();

  function trackTimeout(fn: () => void, ms: number): ReturnType<typeof setTimeout> {
    const id = setTimeout(() => {
      pendingTimeouts.delete(id);
      fn();
    }, ms);
    pendingTimeouts.add(id);
    return id;
  }

  function clearTrackedTimeouts(): void {
    for (const id of pendingTimeouts) clearTimeout(id);
    pendingTimeouts.clear();
  }

  // Support widget state
  let showSupport = false;
  function toggleSupport() { showSupport = !showSupport; }
  function closeSupport() { showSupport = false; }
  const onKey = (e: KeyboardEvent) => { if (e.key === 'Escape') closeSupport(); };

  let appVersion: string = APP_VERSION;

  // Available codecs from backend
  let availableCodecs: CodecOption[] = [];
  $: groupedCodecs = CODEC_GROUPS
    .map((group) => ({
      ...group,
      options: availableCodecs.filter((c) => c.group === group.key),
    }))
    .filter((group) => group.options.length > 0);
  let codecNotice: string | null = null;
  let hardwareType = 'cpu';
  let sysCaps: any = null;
  let sysCapsError: string | null = null;
  let encoderTests: Array<{
    codec: string;
    actual_encoder: string;
    passed: boolean | null;
    encode_passed: boolean | null;
    encode_message?: string;
    decode_passed?: boolean;
    decode_message?: string;
  }> | null = null;
  let encoderTestsOpen = false;
  let gpuOk = false;

  // Presets and size buttons
  let presetProfiles: Array<any> = [];
  let selectedPreset: string | null = null;
  let sizeButtons: number[] = [4, 5, 8, 9.7, 19.7, 50, 100];

  // Recent history
  let history: any[] = [];
  let historyEnabled = false;

  // Batch progress tracker (shared with /batch page)
  const ACTIVE_BATCH_KEY = 'activeBatchId';
  let activeBatchId: string | null = null;
  let activeBatchStatus: any = null;
  let activeBatchError: string | null = null;
  let activeBatchPoller: PollerHandle | null = null;

  // Completion size comparison
  $: originalSizeBytes = file?.size ?? null;
  $: originalSizeMb = originalSizeBytes != null && originalSizeBytes > 0
    ? originalSizeBytes / (1024 * 1024)
    : null;
  $: finalSizeMb = doneStats && Number.isFinite(Number(doneStats.final_size_mb))
    ? Number(doneStats.final_size_mb)
    : null;
  $: reductionPercent = originalSizeMb && finalSizeMb !== null && originalSizeMb > 0
    ? ((originalSizeMb - finalSizeMb) / originalSizeMb) * 100
    : null;

  // Live estimate quality badge
  $: videoQualityBadge = (() => {
    const kbps = estimated ? Math.round(estimated.video_kbps) : 0;
    if (kbps >= 1200) {
      return { label: 'Great', cls: 'bg-emerald-950/70 text-emerald-300 border-emerald-500/40' };
    }
    if (kbps >= 600) {
      return { label: 'Good', cls: 'bg-sky-950/70 text-sky-300 border-sky-500/40' };
    }
    if (kbps >= 250) {
      return { label: 'Tight', cls: 'bg-amber-950/70 text-amber-300 border-amber-500/40' };
    }
    return { label: 'Very Low', cls: 'bg-red-950/70 text-red-300 border-red-500/40' };
  })();

  $: sourceIsHighFps = Number(jobInfo?.original_video_fps ?? 0) > 30.5;
  $: suggestAutoResForTightBitrate = (
    !audioOnly
    && targetMode === 'size'
    && !!estimated
    && (videoQualityBadge.label === 'Tight' || videoQualityBadge.label === 'Very Low')
    && !autoResolution
  );
  $: suggestFpsCapForTightBitrate = (
    !audioOnly
    && targetMode === 'size'
    && !!estimated
    && (videoQualityBadge.label === 'Tight' || videoQualityBadge.label === 'Very Low')
    && sourceIsHighFps
    && maxFpsCap === ''
  );
  $: showTightBitrateSpeedup = suggestAutoResForTightBitrate || suggestFpsCapForTightBitrate;

  function applyTightBitrateSpeedup() {
    if (suggestAutoResForTightBitrate) {
      autoResolution = true;
      explicitHeight = null;
      maxWidth = null;
      maxHeight = null;
    }
    if (suggestFpsCapForTightBitrate) {
      maxFpsCap = '30';
    }
  }

  // Only join log lines when the drawer is expanded
  $: logText = logsOpen ? logLines.join('\n') : '';

  function playTone(dataUri: string, volume: number) {
    try {
      const audio = new Audio(dataUri);
      audio.volume = volume;
      audio.play().catch(() => {});
    } catch {}
  }

  async function loadInitialMetadata(hasSavedFpsCap: boolean): Promise<void> {
    // 4) Fetch all semi-static metadata in parallel
    const [presetsR, codecsR, sysCapsR, testsR, versionR, ppR, sbR] = await Promise.allSettled([
      apiFetch('/api/settings/presets'),
      getAvailableCodecs(),
      getSystemCapabilities(),
      getEncoderTestResults(),
      getVersion(),
      getPresetProfiles(),
      getSizeButtons(),
      refreshRecentHistory(),
    ]);

    if (presetsR.status === 'fulfilled' && presetsR.value.ok) {
      try {
        const presets = await presetsR.value.json();
        targetMB = presets.target_mb;
        videoCodec = presets.video_codec;
        audioCodec = presets.audio_codec;
        preset = presets.preset;
        audioKbps = presets.audio_kbps;
        baseAudioKbps = presets.audio_kbps;
        container = presets.container;
        tune = presets.tune;
      } catch {}
    }

    if (codecsR.status === 'fulfilled') {
      const codecData = codecsR.value;
      hardwareType = codecData.hardware_type || 'cpu';
      availableCodecs = buildCodecList(codecData);
      if (!availableCodecs.length) {
        availableCodecs = availableCodecOptions(['libx264', 'libx265']);
      }
    } else {
      availableCodecs = availableCodecOptions(['libx264', 'libx265']);
    }
    ensureSelectedCodec();

    if (sysCapsR.status === 'fulfilled') {
      sysCaps = sysCapsR.value;
      const hw = sysCaps?.hardware?.type;
      if (hw) hardwareType = hw;
    } else {
      sysCapsError = sysCapsR.reason?.message || 'Failed to fetch system capabilities';
    }

    if (testsR.status === 'fulfilled') {
      gpuOk = !!testsR.value?.any_hardware_passed;
      encoderTests = testsR.value?.results || [];
    }

    if (versionR.status === 'fulfilled') {
      appVersion = (versionR.value?.version && String(versionR.value.version).trim()) || APP_VERSION;
    } else {
      appVersion = APP_VERSION;
    }

    if (ppR.status === 'fulfilled') {
      const pp = ppR.value;
      const availableValues = new Set(availableCodecs.map((codec) => codec.value));
      presetProfiles = (pp?.profiles || []).filter((profile: any) =>
        availableValues.has(String(profile.video_codec)),
      );
      const requestedDefault = pp?.default || null;
      selectedPreset = presetProfiles.some((profile) => profile.name === requestedDefault)
        ? requestedDefault
        : (presetProfiles[0]?.name ?? null);
      if (selectedPreset) applyPreset(selectedPreset, { preserveUserFps: hasSavedFpsCap });
    }

    if (sbR.status === 'fulfilled' && sbR.value?.buttons?.length) {
      sizeButtons = sbR.value.buttons;
    }
  }

  // Parallelized mount waterfall: restore active job & batch immediately alongside metadata fetches
  onMount(() => {
    // 1) Hydrate UI preferences from localStorage BEFORE allowing writes
    let hasSavedFpsCap = false;
    try {
      const ps = localStorage.getItem('playSoundWhenDone');
      if (ps !== null) playSoundWhenDone = ps === 'true';
      const ad = localStorage.getItem('autoDownload');
      if (ad !== null) autoDownload = ad === 'true';
      else localStorage.setItem('autoDownload', 'true');
      const aab = localStorage.getItem('autoAudioBitrate');
      if (aab !== null) autoAudioBitrate = aab === 'true';
      else localStorage.setItem('autoAudioBitrate', 'true');
      const parsedFps = parseStoredFpsCap(localStorage.getItem('maxOutputFpsCap'));
      if (parsedFps !== null) {
        maxFpsCap = parsedFps;
        hasSavedFpsCap = true;
      }
    } catch {}
    prefsHydrated = true;

    // 2) Immediately start restoring active single job & batch tracker in parallel
    const trackedJob = getActiveJobId();
    if (trackedJob) {
      void restoreTrackedJob(trackedJob);
    }
    try {
      const trackedBatch = localStorage.getItem(ACTIVE_BATCH_KEY);
      if (trackedBatch) {
        activeBatchId = trackedBatch;
        void refreshActiveBatchStatus();
      }
    } catch {}

    // 3) Window-level drag guard & Ctrl+V video paste
    const preventWindowDrop = (e: DragEvent) => {
      e.preventDefault();
    };
    const handlePaste = (e: ClipboardEvent) => {
      const target = e.target as HTMLElement | null;
      const tag = target?.tagName?.toLowerCase();
      if (tag === 'input' || tag === 'textarea' || tag === 'select') return;
      const items = e.clipboardData?.files;
      if (!items || items.length === 0) return;
      const pasted = Array.from(items).filter((f) => f.type.startsWith('video/'));
      if (pasted.length > 1) {
        e.preventDefault();
        stagePendingBatchFiles(pasted);
        void goto('/batch');
      } else if (pasted.length === 1) {
        e.preventDefault();
        selectFile(pasted[0]);
        void doUpload();
      }
    };
    window.addEventListener('dragover', preventWindowDrop);
    window.addEventListener('drop', preventWindowDrop);
    window.addEventListener('paste', handlePaste);

    void loadInitialMetadata(hasSavedFpsCap);

    return () => {
      window.removeEventListener('dragover', preventWindowDrop);
      window.removeEventListener('drop', preventWindowDrop);
      window.removeEventListener('paste', handlePaste);
    };
  });

  async function restoreTrackedJob(candidate: string): Promise<void> {
    try {
      const status = await getJobStatus(candidate);
      const state = String(status?.state || '').toUpperCase();
      const activeStates = new Set(['PENDING', 'RECEIVED', 'STARTED', 'PROGRESS', 'RUNNING', 'QUEUED', 'WAITING']);
      if (activeStates.has(state)) {
        taskId = candidate;
        isCompressing = true;
        applyJobStatus(status);
        logLines = ['Reconnected to the active background job.', ...logLines].slice(0, 500);
        attachStream(candidate, { isReconnect: true });
        return;
      }
    } catch {
      // Stale local state after container/Redis restart
    }
    clearActiveJobId(candidate);
    if (taskId === candidate) taskId = null;
    isCompressing = false;
    isCancelling = false;
    isFinalizing = false;
  }

  async function refreshRecentHistory(): Promise<void> {
    try {
      const res = await apiFetch('/api/history', { cache: 'no-store' });
      if (!res.ok) return;
      const data = await res.json();
      historyEnabled = !!data.enabled;
      history = (data.entries || []).slice(0, 5);
    } catch {}
  }

  function applyPreset(name: string, options?: { preserveUserFps?: boolean }) {
    const p = presetProfiles.find((x) => x.name === name);
    if (!p) return;
    selectedPreset = name;
    targetMB = p.target_mb;
    videoCodec = p.video_codec;
    audioCodec = p.audio_codec;
    preset = p.preset;
    audioKbps = p.audio_kbps;
    baseAudioKbps = p.audio_kbps;
    container = p.container;
    tune = p.tune;
    if (p.max_output_fps != null && Number(p.max_output_fps) > 0) {
      maxFpsCap = maxFpsFromProfile(p.max_output_fps);
    } else if (!options?.preserveUserFps) {
      maxFpsCap = '';
    }
    ensureSelectedCodec();
  }

  function ensureSelectedCodec() {
    if (!availableCodecs.length) return;
    if (availableCodecs.some((codec) => codec.value === videoCodec)) return;
    const previous = videoCodec;
    videoCodec = availableCodecs[0].value;
    codecNotice = `The selected encoder (${previous}) is not available on this worker. Switched to ${availableCodecs[0].label}.`;
  }

  function formatDurationTime(seconds: number): string {
    const sTotal = Math.max(0, Math.floor(seconds));
    const h = Math.floor(sTotal / 3600);
    const m = Math.floor((sTotal % 3600) / 60);
    const s = sTotal % 60;
    if (h > 0) return `${h}:${m.toString().padStart(2, '0')}:${s.toString().padStart(2, '0')}`;
    return `${m}:${s.toString().padStart(2, '0')}`;
  }

  function buildCodecList(codecData: any): CodecOption[] {
    return availableCodecOptions(codecData?.enabled_codecs);
  }

  // Auto-adjust audio bitrate only in target-size mode (never override user's choice in bitrate mode)
  $: (() => {
    try {
      if (!autoAudioBitrate) return;
      if (targetMode !== 'size') return;
      if (audioCodec === 'none') return;
      const dur = effectiveDuration;
      if (!dur || dur <= 0) return;
      const totalKbps = (targetMB * 8192.0) / dur;
      if (!isFinite(totalKbps) || totalKbps <= 0) return;
      const minVideoKbps = 100;
      const allowed: Array<32|48|64|96|128|160|192|256> = [256, 192, 160, 128, 96, 64, 48, 32];
      const base = baseAudioKbps;
      let newAudio: 32|48|64|96|128|160|192|256 = base;
      if ((totalKbps - base) < minVideoKbps) {
        const maxAudio = Math.max(32, Math.floor(totalKbps - minVideoKbps));
        let chosen: 32|48|64|96|128|160|192|256 = 32;
        for (const v of allowed) {
          if (v <= maxAudio && v <= base) { chosen = v; break; }
        }
        newAudio = chosen;
      }
      if (newAudio !== audioKbps) {
        audioKbps = newAudio;
      }
    } catch {}
  })();

  function getCodecColor(group: string): string {
    return codecColor(group);
  }

  function getCodecIcon(group: string): string {
    return codecIcon(group as any);
  }

  function formatSize(bytes: number): string {
    if (bytes < 1024) return `${bytes} B`;
    const kb = bytes / 1024;
    if (kb < 1024) return `${kb.toFixed(1)} KB`;
    const mb = kb / 1024;
    if (mb < 1024) return `${mb.toFixed(2)} MB`;
    return `${(mb / 1024).toFixed(2)} GB`;
  }

  function formatBatchState(state?: string): string {
    if (!state) return 'Unknown';
    if (state === 'completed_with_errors') return 'Completed with errors';
    return state.charAt(0).toUpperCase() + state.slice(1);
  }

  function isBatchTerminal(state?: string): boolean {
    return state === 'completed' || state === 'completed_with_errors' || state === 'failed';
  }

  function stopActiveBatchPolling() {
    activeBatchPoller?.stop();
    activeBatchPoller = null;
  }

  function clearActiveBatchTracker() {
    activeBatchId = null;
    activeBatchStatus = null;
    activeBatchError = null;
    stopActiveBatchPolling();
    try { localStorage.removeItem(ACTIVE_BATCH_KEY); } catch {}
  }

  async function refreshActiveBatchStatus(silent = false) {
    if (!activeBatchId) return;
    try {
      const status = await getBatchStatus(activeBatchId);
      activeBatchStatus = status;
      activeBatchError = null;
      if (isBatchTerminal(status?.state)) {
        stopActiveBatchPolling();
      } else if (!activeBatchPoller) {
        activeBatchPoller = createVisibilityPoller(() => refreshActiveBatchStatus(true), {
          intervalMs: 3000,
          runImmediately: false,
        });
        activeBatchPoller.start();
      }
    } catch (e: any) {
      const msg = e?.message || 'Failed to load active batch status';
      if (!silent) activeBatchError = msg;
      const low = String(msg).toLowerCase();
      if (low.includes('404') || low.includes('batch not found')) {
        clearActiveBatchTracker();
      }
    }
  }

  function formatEta(sec: number): string {
    if (!isFinite(sec) || sec < 0) return '';
    const s = Math.round(sec);
    const h = Math.floor(s / 3600);
    const m = Math.floor((s % 3600) / 60);
    const r = s % 60;
    if (h > 0) return `${h}h ${m}m`;
    if (m > 0) return `${m}m ${r}s`;
    return `${r}s`;
  }

  function updatePipelineFromLog(message: unknown): void {
    if (typeof message !== 'string') return;
    const msg = message.trim();

    const decoder = msg.match(/^Decoder:\s*(?:using|forcing)\s+([\w-]+)(?:\s+\((h264|hevc|av1)\))?/i);
    if (decoder) {
      decodeMethod = decoder[2]
        ? `${decoder[1]} (${decoder[2].toLowerCase()})`
        : decoder[1];
    } else {
      const softwareDecoder = msg.match(/^Decoder:\s*Software\s*\(([^)]+)\)/i);
      if (softwareDecoder) {
        decodeMethod = `${softwareDecoder[1]} (software)`;
      }
      const av1Software = msg.match(/^Decoder:\s*(libdav1d)\b.*\bAV1\b/i);
      if (!softwareDecoder && av1Software) {
        decodeMethod = `${av1Software[1]} (av1)`;
      } else if (!softwareDecoder && !av1Software) {
        const fallbackDecoder = msg.match(/^Decoder:\s*([\w-]+)/i);
        if (fallbackDecoder) decodeMethod = fallbackDecoder[1];
      }
    }

    const structuredEncoder = encoderTelemetry?.actual_encoder
      || encoderTelemetry?.resolved_encoder
      || encoderTelemetry?.requested_encoder;
    if (!structuredEncoder) {
      const usingEncoder = msg.match(/Using\s+encoder:\s*([\w-]+)/i);
      if (usingEncoder) encodeMethod = usingEncoder[1];

      const encoder = msg.match(/Encoder:\s*[^()]+\(([^)]+)\)/i)
        || msg.match(/Encoder:\s*CPU\s*\(([^)]+)\)/i)
        || msg.match(/Encoder:\s*([\w-]+)/i);
      if (encoder) encodeMethod = encoder[1];
    }
  }

  function applyStructuredTelemetry(source: any): void {
    const incoming = source?.telemetry || source?.stats || source;
    if (!incoming || typeof incoming !== 'object') return;
    const fields = [
      'requested_encoder', 'resolved_encoder', 'actual_encoder',
      'hardware_used', 'hardware_type', 'hardware_device', 'render_device',
      'fallback_occurred', 'fallback_stage', 'fallback_reason', 'decoder',
    ];
    if (!fields.some((key) => incoming[key] !== undefined && incoming[key] !== null)) return;
    const merged = { ...(encoderTelemetry || {}) };
    for (const key of fields) {
      if (incoming[key] !== undefined && incoming[key] !== null) merged[key] = incoming[key];
    }
    encoderTelemetry = merged;
    const displayedEncoder = merged.actual_encoder || merged.resolved_encoder || merged.requested_encoder;
    if (displayedEncoder) encodeMethod = String(displayedEncoder);
    const decoder = merged.decoder;
    if (decoder && typeof decoder === 'object' && decoder.name) {
      decodeMethod = `${decoder.name}${decoder.hardware_used ? ' (hardware)' : ' (software)'}`;
    }
  }

  function applyJobStatus(status: any): void {
    if (!status || typeof status !== 'object') return;
    if (typeof status.progress === 'number') {
      progress = Math.max(0, Math.min(100, status.progress));
      if (progress > 0) hasProgress = true;
    }
    if (status.phase === 'finalizing') isFinalizing = true;
    applyStructuredTelemetry(status);
  }

  function setPresetMB(mb: number) { targetMB = mb; }

  function invalidateStagedInput(): void {
    stagedInputValid = false;
    stagedInputToken = null;
  }

  function abortActiveUpload(): void {
    if (uploadAbortController) {
      try { uploadAbortController.abort(); } catch {}
      uploadAbortController = null;
    }
  }

  function closeProgressStream(): void {
    streamGeneration += 1;
    streamDisconnected = false;
    if (unsubscribeJobStream) {
      try { unsubscribeJobStream(); } catch {}
      unsubscribeJobStream = null;
    }
  }

  function clearCompletedJobState(): void {
    const prevTask = taskId;
    taskId = null;
    if (prevTask) {
      clearActiveJobId(prevTask);
      closeJobStream(prevTask);
    }
    stopFinalizePoller();
    closeProgressStream();
    progress = 0;
    hasProgress = false;
    etaSeconds = null;
    etaLabel = null;
    currentSpeedX = null;
    logLines = [];
    doneStats = null;
    showOutputPreview = false;
    encoderTelemetry = null;
    isReady = false;
    showTryDownload = false;
    isFinalizing = false;
    isRetrying = false;
    retryMessage = '';
    decodeMethod = null;
    encodeMethod = null;
    streamDisconnected = false;
    warnText = null;
    errorText = null;
  }

  function selectFile(next: File | null): void {
    abortActiveUpload();
    if (!isCompressing && (doneStats || taskId || isReady || encoderTelemetry || logLines.length > 0)) {
      clearCompletedJobState();
    }
    file = next;
    fileSizeLabel = next ? formatSize(next.size) : null;
    stagedFile = null;
    invalidateStagedInput();
    jobInfo = null;
    errorText = null;
    startTime = '';
    endTime = '';
    isUploadTransferred = false;
    uploadProgress = 0;
    uploadSpeedBps = null;
    uploadEtaSec = null;
    if (!next) warnText = null;
  }

  function isMissingStagedInputError(error: unknown): boolean {
    const message = String((error as any)?.message ?? error ?? '');
    return /input\s+not\s+found/i.test(message);
  }

  function openFilePicker() {
    try { uploadInput?.click(); } catch {}
  }

  async function onDrop(e: DragEvent) {
    e.preventDefault();
    isDragOver = false;
    if (!e.dataTransfer) return;
    const droppedFiles = Array.from(e.dataTransfer.files || []);
    if (droppedFiles.length > 1) {
      stagePendingBatchFiles(droppedFiles);
      await goto('/batch');
      return;
    }
    const f = droppedFiles[0];
    if (f) {
      selectFile(f);
      void doUpload();
    }
  }

  function allowDrop(e: DragEvent) {
    e.preventDefault();
    isDragOver = true;
  }

  function onDragLeave(e: DragEvent) {
    e.preventDefault();
    isDragOver = false;
  }

  async function onFilesPicked(e: Event): Promise<void> {
    const input = e.target as HTMLInputElement;
    const pickedFiles = Array.from(input.files || []);
    if (pickedFiles.length > 1) {
      stagePendingBatchFiles(pickedFiles);
      await goto('/batch');
      return;
    }
    const picked = pickedFiles[0] || null;
    input.value = '';
    selectFile(picked);
    if (picked) void doUpload();
  }

  async function doUpload(force = false): Promise<boolean> {
    const selectedFile = file;
    if (!selectedFile) return false;
    if (!force && (isUploading || isAnalyzing)) return false;

    if (!force && stagedInputValid && stagedFile === selectedFile && stagedInputToken && jobInfo?.job_id && jobInfo?.filename) {
      warnText = (estimated && targetMode === 'size' && estimated.video_kbps < 100)
        ? `Warning: Very low video bitrate (${Math.round(estimated.video_kbps)} kbps)`
        : null;
      return true;
    }

    abortActiveUpload();
    const controller = new AbortController();
    uploadAbortController = controller;

    if (force && jobInfo) {
      logLines = ['Re-uploading the selected file for a new compression…', ...logLines].slice(0, 500);
    }

    isAnalyzing = true;
    isUploading = true;
    isUploadTransferred = false;
    uploadProgress = 0;
    uploadSpeedBps = null;
    uploadEtaSec = null;
    errorText = null;

    try {
      const uploaded = await uploadWithProgress(selectedFile, targetMB, audioKbps, {
        signal: controller.signal,
        onProgress: (p: number, stats?: UploadProgressStats) => {
          if (file !== selectedFile) return;
          uploadProgress = p;
          uploadSpeedBps = stats?.speedBytesPerSec ?? null;
          uploadEtaSec = stats?.etaSeconds ?? null;
        },
        onUploadComplete: () => {
          if (file !== selectedFile) return;
          uploadProgress = 100;
          uploadEtaSec = null;
          isUploadTransferred = true;
          logLines = ['Upload complete; analyzing with ffprobe…', ...logLines].slice(0, 500);
        },
      });
      if (file !== selectedFile) return false;
      jobInfo = uploaded;
      stagedFile = selectedFile;
      stagedInputToken = uploaded?.job_id && uploaded?.filename
        ? `${uploaded.job_id}:${uploaded.filename}`
        : null;
      stagedInputValid = Boolean(stagedInputToken);
      warnText = (estimated && targetMode === 'size' && estimated.video_kbps < 100)
        ? `Warning: Very low video bitrate (${Math.round(estimated.video_kbps)} kbps)`
        : null;
      return stagedInputValid;
    } catch (err: any) {
      if (err?.name === 'AbortError') {
        return false;
      }
      if (file !== selectedFile) return false;
      console.error('Analysis failed:', err);
      errorText = `Analysis failed: ${err.message || err}`;
      invalidateStagedInput();
      return false;
    } finally {
      if (uploadAbortController === controller) {
        uploadAbortController = null;
        isUploading = false;
        isAnalyzing = false;
        isUploadTransferred = false;
      }
    }
  }

  /**
   * Unified SSE stream attachment used by both initial `doCompress()` and
   * `reconnectStream()` so progress, ETA, speed, retries, telemetry, and
   * completion sound behave identically after navigation or reload.
   */
  function attachStream(streamTaskId: string, options?: { isReconnect?: boolean }): void {
    closeProgressStream();
    streamDisconnected = false;
    const currentStreamGeneration = ++streamGeneration;
    isCompressing = true;

    void getJobStatus(streamTaskId).then((status) => {
      if (streamGeneration !== currentStreamGeneration || taskId !== streamTaskId) return;
      applyJobStatus(status);
      const state = String(status?.state || '').toUpperCase();
      if (state === 'SUCCESS') {
        // Let SSE deliver the full `done` stats; only finalize here if stream doesn't respond shortly.
        hasProgress = true;
      }
    }).catch(() => {});

    unsubscribeJobStream = subscribeJobStream(streamTaskId, {
      onOpen: () => {
        if (streamGeneration !== currentStreamGeneration || taskId !== streamTaskId) return;
        streamDisconnected = false;
        logLines = [
          options?.isReconnect ? 'Reconnected to progress stream' : 'Connected to progress stream',
          ...logLines,
        ].slice(0, 500);
      },
      onMessage: (data: any) => {
        if (streamGeneration !== currentStreamGeneration || taskId !== streamTaskId) return;
        if (!data || typeof data !== 'object') return;
        if (data.type === 'connected' || data.type === 'ping') return;

        if (data.type === 'progress') {
          streamDisconnected = false;
          applyStructuredTelemetry(data);
          progress = Math.max(0, Math.min(100, Number(data.progress || 0)));

          if (typeof data.eta_seconds === 'number' && isFinite(data.eta_seconds) && data.eta_seconds > 0) {
            const nextEta = data.eta_seconds;
            etaSeconds = nextEta;
            etaLabel = formatEta(nextEta);
          } else {
            etaSeconds = null;
            etaLabel = null;
          }

          if (typeof data.speed_x === 'number' && isFinite(data.speed_x) && data.speed_x > 0) {
            currentSpeedX = data.speed_x;
          }

          if (progress >= 100 || data.phase === 'done') {
            progress = 100;
            hasProgress = true;
            isFinalizing = true;
            logLines = ['100% — Waiting for final confirmation…', ...logLines].slice(0, 500);
          } else if (progress > 0) {
            hasProgress = true;
          }

          if (data.phase === 'finalizing' || (progress >= 95 && progress < 100)) {
            isFinalizing = true;
          } else if (data.phase === 'encoding') {
            isFinalizing = false;
          }
          return;
        }

        if (data.type === 'telemetry') {
          applyStructuredTelemetry(data);
          return;
        }

        if (data.type === 'log' && data.message) {
          logLines = [data.message, ...logLines].slice(0, 500);
          const speedMatch = String(data.message).match(/speed=([\d.]+)x/);
          if (speedMatch) currentSpeedX = parseFloat(speedMatch[1]);
          updatePipelineFromLog(data.message);
          return;
        }

        if (data.type === 'retry') {
          isRetrying = true;
          const overText = typeof data.overage_percent === 'number' ? data.overage_percent.toFixed(1) : '?';
          retryMessage = `File was ${overText}% over target — re-encoding with adjusted bitrate`;
          logLines = [`RETRY: ${data.message || retryMessage}`, ...logLines].slice(0, 500);
          if (playSoundWhenDone) {
            playTone(RETRY_SOUND_DATA_URI, 0.25);
          }
          progress = 1;
          hasProgress = true;
          isFinalizing = false;
          return;
        }

        if (data.type === 'done') {
          doneStats = data.stats;
          showOutputPreview = false;
          applyStructuredTelemetry(data.stats || {});
          invalidateStagedInput();
          progress = 100;
          isCompressing = false;
          isFinalizing = false;
          isRetrying = false;
          isCancelling = false;
          streamDisconnected = false;
          retryMessage = '';
          isReady = true;
          hasProgress = false;
          stopFinalizePoller();
          logLines = ['Compression complete!', ...logLines].slice(0, 500);
          closeProgressStream();
          clearActiveJobId(streamTaskId);
          trackTimeout(() => { void refreshRecentHistory(); }, 150);

          if (playSoundWhenDone) {
            playTone(SUCCESS_SOUND_DATA_URI, 0.4);
          }
          if (autoDownload) {
            trackTimeout(() => {
              void autoDownloadOnce(streamTaskId, downloadUrl(streamTaskId));
            }, 400);
          }
          return;
        }

        if (data.type === 'error') {
          logLines = [`Error: ${data.message}`, ...logLines].slice(0, 500);
          errorText = String(data.message || 'Compression failed');
          invalidateStagedInput();
          isCompressing = false;
          isFinalizing = false;
          isCancelling = false;
          streamDisconnected = false;
          stopFinalizePoller();
          clearActiveJobId(streamTaskId);
          closeProgressStream();
          return;
        }

        if (data.type === 'canceled') {
          logLines = ['Job canceled', ...logLines].slice(0, 500);
          invalidateStagedInput();
          isCompressing = false;
          isFinalizing = false;
          isCancelling = false;
          streamDisconnected = false;
          stopFinalizePoller();
          clearActiveJobId(streamTaskId);
          closeProgressStream();
        }
      },
      onError: () => {
        if (streamGeneration !== currentStreamGeneration || taskId !== streamTaskId) return;
        streamDisconnected = true;
        logLines = ['Progress stream connection interrupted; reconnecting automatically…', ...logLines].slice(0, 500);
      },
    });
  }

  function reconnectStream() {
    if (!taskId) return;
    errorText = null;
    attachStream(taskId, { isReconnect: true });
  }

  async function doCompress() {
    if (isCompressing) return;
    if (!file) { errorText = 'Please select a file first.'; return; }
    if (trimValidationError) { errorText = trimValidationError; return; }

    closeProgressStream();
    stopFinalizePoller();
    logLines = [];
    doneStats = null;
    showOutputPreview = false;
    encoderTelemetry = null;
    decodeMethod = null;
    encodeMethod = null;
    progress = 0;
    currentSpeedX = null;
    etaSeconds = null;
    etaLabel = null;
    hasProgress = false;
    isReady = false;
    isFinalizing = false;
    isRetrying = false;
    retryMessage = '';
    if (taskId) clearActiveJobId(taskId);
    taskId = null;

    const hasValidStagedInput = stagedInputValid
      && stagedFile === file
      && Boolean(stagedInputToken)
      && Boolean(jobInfo?.job_id && jobInfo?.filename);
    if (!hasValidStagedInput) {
      const uploaded = await doUpload(true);
      if (!uploaded || !jobInfo || !stagedInputValid) return;
    }

    errorText = null;
    try {
      isCompressing = true;
      isReady = false;
      hasProgress = false;
      isFinalizing = false;
      etaSeconds = null;
      etaLabel = null;
      currentSpeedX = null;
      logLines = ['Starting compression…'];

      const rawEstMb =
        targetMode === 'bitrate' && effectiveDuration > 0
          ? ((targetVideoKbps + (audioCodec === 'none' ? 0 : audioKbps)) * effectiveDuration) / 8192.0
          : targetMB;
      const estMb = Math.min(MAX_TARGET_MB, Math.max(1, rawEstMb));

      const payload = {
        job_id: jobInfo.job_id,
        filename: jobInfo.filename,
        target_size_mb: estMb,
        target_video_bitrate_kbps: targetMode === 'bitrate' ? targetVideoKbps : undefined,
        video_codec: videoCodec,
        audio_codec: audioCodec,
        audio_bitrate_kbps: audioKbps,
        preset,
        container,
        tune,
        force_hw_decode: preferHwDecode,
        fast_mp4_finalize: fastMp4Finalize,
        max_width: (autoResolution || explicitHeight) ? undefined : (maxWidth || undefined),
        max_height: (autoResolution && !explicitHeight) ? undefined : (explicitHeight || maxHeight || undefined),
        auto_resolution: autoResolution,
        min_auto_resolution: minAutoHeight,
        target_resolution: explicitHeight || undefined,
        audio_only: audioOnly,
        max_output_fps: maxFpsCap === '' ? undefined : Number(maxFpsCap),
        start_time: startTime.trim() || undefined,
        end_time: endTime.trim() || undefined,
      };

      let startResponse: any;
      let recoveryUsed = false;
      try {
        startResponse = await startCompress(payload);
      } catch (startError: any) {
        if (recoveryUsed || !file || !isMissingStagedInputError(startError)) throw startError;
        recoveryUsed = true;
        invalidateStagedInput();
        logLines = ['Staged source expired; re-uploading and analyzing once…', ...logLines].slice(0, 500);
        const recovered = await doUpload(true);
        if (!recovered || !jobInfo || !stagedInputValid) {
          throw new Error('Automatic re-upload failed; the selected file could not be analyzed.');
        }
        payload.job_id = jobInfo.job_id;
        payload.filename = jobInfo.filename;
        try {
          startResponse = await startCompress(payload);
        } catch (retryError: any) {
          throw new Error(`Compression start failed after automatic re-upload: ${retryError?.message || retryError}`);
        }
      }

      const { task_id } = startResponse;
      taskId = task_id;
      setActiveJobId(task_id);
      logLines = ['Job started. Opening progress stream…', ...logLines].slice(0, 500);
      attachStream(task_id);
    } catch (err: any) {
      console.error('Compress failed:', err);
      errorText = `Compression failed: ${err.message || err}`;
      isCompressing = false;
    }
  }

  async function tryDownloadNow() {
    if (!taskId) return;
    tryDownloading = true;
    try {
      await downloadFile(`${downloadUrl(taskId)}?wait=2`);
      errorText = '';
    } catch (err: any) {
      errorText = err?.message || 'Download failed. Try again when the job is ready.';
    } finally {
      trackTimeout(() => { tryDownloading = false; }, 800);
    }
  }

  function stopFinalizePoller() {
    if (finalizePoller) {
      clearInterval(finalizePoller);
      finalizePoller = null;
    }
    finalizePollInFlight = false;
  }

  // Non-overlapping finalization watchdog when progress reaches 100% before `done` lands
  $: {
    const shouldPoll = !!taskId && progress >= 99.9 && !isReady && !doneStats && isCompressing;
    if (shouldPoll && !finalizePoller) {
      finalizePoller = setInterval(async () => {
        if (!taskId || finalizePollInFlight) return;
        finalizePollInFlight = true;
        try {
          const status = await getJobStatus(taskId);
          const state = String(status?.state || '').toUpperCase();
          if (state === 'SUCCESS' || state === 'FAILURE' || state === 'REVOKED' || state === 'CANCELED') {
            stopFinalizePoller();
            if (state === 'SUCCESS') {
              isReady = true;
              showTryDownload = true;
            } else if (state === 'FAILURE') {
              errorText = status?.detail || 'Compression failed';
              invalidateStagedInput();
              isCompressing = false;
              isFinalizing = false;
              clearActiveJobId(taskId);
              closeProgressStream();
            } else {
              invalidateStagedInput();
              isCompressing = false;
              isFinalizing = false;
              clearActiveJobId(taskId);
              closeProgressStream();
            }
          }
        } catch {} finally {
          finalizePollInFlight = false;
        }
      }, 2000);
    } else if (!shouldPoll && finalizePoller) {
      stopFinalizePoller();
    }
  }

  function reset() {
    abortActiveUpload();
    const prevTask = taskId;
    stagedFile = null;
    invalidateStagedInput();
    jobInfo = null;
    taskId = null;
    if (prevTask) {
      clearActiveJobId(prevTask);
      closeJobStream(prevTask);
    }
    progress = 0;
    logLines = [];
    doneStats = null;
    showOutputPreview = false;
    encoderTelemetry = null;
    warnText = null;
    errorText = null;
    streamDisconnected = false;
    isUploading = false;
    isAnalyzing = false;
    isUploadTransferred = false;
    isCompressing = false;
    isFinalizing = false;
    isRetrying = false;
    retryMessage = '';
    decodeMethod = null;
    encodeMethod = null;
    isReady = false;
    showTryDownload = false;
    stopFinalizePoller();
    closeProgressStream();
  }

  function clearSelectedFile() {
    abortActiveUpload();
    if (!isCompressing && (doneStats || taskId || isReady || encoderTelemetry || logLines.length > 0)) {
      clearCompletedJobState();
    }
    file = null;
    fileSizeLabel = null;
    stagedFile = null;
    invalidateStagedInput();
    jobInfo = null;
    warnText = null;
    errorText = null;
    startTime = '';
    endTime = '';
    try { if (uploadInput) uploadInput.value = ''; } catch {}
  }

  $: if (!isCompressing) {
    etaSeconds = null;
    etaLabel = null;
    currentSpeedX = null;
    hasProgress = false;
    isFinalizing = false;
  }

  async function onCancel() {
    if (!taskId || isCancelling) return;
    isCancelling = true;
    logLines = ['Cancellation requested; waiting for the encoder to stop…', ...logLines].slice(0, 500);
    try {
      await cancelJob(taskId);
      if (!unsubscribeJobStream) reconnectStream();
    } catch (e: any) {
      errorText = e?.message || 'Failed to cancel';
      isCancelling = false;
    }
  }

  onDestroy(() => {
    abortActiveUpload();
    stopActiveBatchPolling();
    stopFinalizePoller();
    clearTrackedTimeouts();
    closeProgressStream();
  });

  // Persist UI preferences ONLY after hydration completes
  $: if (prefsHydrated) {
    try { localStorage.setItem('playSoundWhenDone', String(playSoundWhenDone)); } catch {}
  }
  $: if (prefsHydrated) {
    try { localStorage.setItem('autoDownload', String(autoDownload)); } catch {}
  }
  $: if (prefsHydrated) {
    try { localStorage.setItem('autoAudioBitrate', String(autoAudioBitrate)); } catch {}
  }
  $: if (prefsHydrated) {
    try { localStorage.setItem('maxOutputFpsCap', maxFpsCap); } catch {}
  }
</script>

<svelte:head>
  <title>8mb.local — Video Compressor</title>
</svelte:head>

<div class="max-w-3xl mx-auto space-y-5 pb-16">
  <!-- Active Batch Tracker Banner (only shown when a batch is tracked) -->
  {#if activeBatchId}
    <div class="card border-emerald-700/50 bg-emerald-950/20">
      <div class="flex items-center justify-between gap-2 flex-wrap">
        <div>
          <h3 class="font-semibold text-white">Active Batch</h3>
          <p class="text-xs text-gray-400 font-mono">{activeBatchId}</p>
        </div>
        <div class="flex gap-2 flex-wrap">
          <a href="/batch" class="btn-success text-xs py-1.5 px-3">Open</a>
          {#if activeBatchStatus?.completed_count > 0}
            <button
              class="btn-secondary text-xs py-1.5 px-3"
              on:click={async () => {
                try {
                  if (!activeBatchId) return;
                  await downloadFile(batchZipDownloadUrl(activeBatchId), `8mblocal_batch_${activeBatchId.slice(0, 8)}.zip`);
                } catch (err: any) {
                  errorText = err?.message || 'Batch ZIP download failed. Try again.';
                }
              }}
            >
              ZIP
            </button>
          {/if}
          <button class="btn-secondary text-xs py-1.5 px-3" on:click={() => refreshActiveBatchStatus(false)}>Refresh</button>
          <button class="btn-secondary text-xs py-1.5 px-3" on:click={clearActiveBatchTracker}>Clear</button>
        </div>
      </div>

      {#if activeBatchStatus}
        {@const bpct = Math.max(0, Math.min(100, Number(activeBatchStatus.overall_progress || 0)))}
        <div class="mt-3">
          <div class="flex items-center justify-between text-sm mb-1">
            <span>{formatBatchState(activeBatchStatus.state)}</span>
            <span class="tabular-nums">{bpct.toFixed(1)}%</span>
          </div>
          <div
            class="h-2 bg-gray-800 rounded-full overflow-hidden"
            role="progressbar"
            aria-label="Active batch progress"
            aria-valuenow={Math.round(bpct)}
            aria-valuemin="0"
            aria-valuemax="100"
          >
            <div class="h-2 bg-emerald-500 transition-[width] duration-300 motion-reduce:transition-none" style={`width:${bpct}%`}></div>
          </div>
          <div class="grid grid-cols-2 sm:grid-cols-4 gap-2 text-xs mt-2 text-gray-300">
            <div class="inner-box px-2.5 py-1.5">Queued: {activeBatchStatus.queued_count}</div>
            <div class="inner-box px-2.5 py-1.5">Running: {activeBatchStatus.running_count}</div>
            <div class="inner-box px-2.5 py-1.5">Done: {activeBatchStatus.completed_count}</div>
            <div class="inner-box px-2.5 py-1.5">Failed: {activeBatchStatus.failed_count}</div>
          </div>
        </div>
      {:else if activeBatchError}
        <p class="text-sm text-amber-300 mt-2" role="alert">{activeBatchError}</p>
      {:else}
        <p class="text-sm text-gray-400 mt-2">Loading active batch status…</p>
      {/if}
    </div>
  {/if}

  <!-- PRIMARY ABOVE-THE-FOLD: Dropzone + Preview/Trim -->
  <div class="card space-y-4">
    <div
      class={`group border-2 border-dashed rounded-xl p-6 sm:p-9 text-center transition-all duration-200 motion-reduce:transition-none ${
        isDragOver
          ? 'border-indigo-400 bg-indigo-950/35 shadow-[0_0_28px_-6px_rgba(99,102,241,0.5)] scale-[1.005]'
          : 'border-gray-700/90 bg-gray-950/45 hover:border-indigo-500/60 hover:bg-indigo-950/15 hover:shadow-[0_0_24px_-10px_rgba(99,102,241,0.45)]'
      }`}
      role="region"
      aria-label="Video upload drop zone"
      on:drop={onDrop}
      on:dragover={allowDrop}
      on:dragleave={onDragLeave}
    >
      <div class="mx-auto mb-3 flex h-12 w-12 items-center justify-center rounded-2xl bg-indigo-500/10 border border-indigo-500/25 text-indigo-300 transition-transform duration-200 group-hover:scale-105 motion-reduce:transition-none" aria-hidden="true">
        <svg viewBox="0 0 24 24" class="h-6 w-6" fill="none" stroke="currentColor" stroke-width="1.8" stroke-linecap="round" stroke-linejoin="round">
          <path d="M12 16V4m0 0-4 4m4-4 4 4" />
          <path d="M4 16v2.5A1.5 1.5 0 0 0 5.5 20h13a1.5 1.5 0 0 0 1.5-1.5V16" />
        </svg>
      </div>
      <p class="text-lg font-semibold tracking-tight text-white mb-1">{file ? 'Drop a new video to replace' : 'Drop your video to compress'}</p>
      <p class="text-xs text-gray-400 mb-4">Select multiple videos to switch to Batch automatically, or press <kbd class="px-1.5 py-0.5 rounded bg-gray-800 text-gray-200 border border-gray-700 font-sans">Ctrl+V</kbd> to paste</p>
      <input
        bind:this={uploadInput}
        type="file"
        multiple
        accept="video/*"
        class="hidden"
        on:change={onFilesPicked}
      />
      <button type="button" class="btn-primary text-sm px-4 py-2" on:click={openFilePicker}>
        {file ? 'Choose Different Video' : 'Browse Video File'}
      </button>

      {#if file}
        <div class="mt-4 flex items-center justify-center gap-3 flex-wrap">
          <p class="text-sm text-gray-300 truncate max-w-md" title={file.name}>
            {file.name} {#if fileSizeLabel}<span class="text-gray-400">• {fileSizeLabel}</span>{/if}
          </p>
          <button type="button" class="btn-secondary text-xs py-1 px-2.5" on:click={clearSelectedFile} title="Clear selected file">
            Clear
          </button>
        </div>
      {/if}

      {#if isUploading}
        <div class="mt-4 max-w-md mx-auto">
          <div class="flex items-center justify-between text-xs text-gray-300 mb-1">
            <span>{isUploadTransferred ? 'Analyzing with ffprobe…' : `Uploading… ${uploadProgress}%`}</span>
            {#if !isUploadTransferred && (uploadSpeedBps || uploadEtaSec)}
              <span class="tabular-nums text-gray-400">
                {#if uploadSpeedBps}{(uploadSpeedBps / (1024 * 1024)).toFixed(1)} MB/s{/if}
                {#if uploadSpeedBps && uploadEtaSec} · {/if}
                {#if uploadEtaSec}~{formatEta(uploadEtaSec)} left{/if}
              </span>
            {/if}
          </div>
          <div
            class="h-2 bg-gray-800 rounded-full overflow-hidden"
            role="progressbar"
            aria-label={isUploadTransferred ? 'Analyzing video' : 'Uploading video'}
            aria-valuenow={isUploadTransferred ? 100 : uploadProgress}
            aria-valuemin="0"
            aria-valuemax="100"
          >
            <div
              class={`h-2 rounded-full transition-[width] duration-200 motion-reduce:transition-none ${isUploadTransferred ? 'bg-indigo-400 animate-pulse' : 'bg-gradient-to-r from-indigo-500 to-sky-400'}`}
              style={`width:${isUploadTransferred ? 100 : uploadProgress}%`}
            ></div>
          </div>
          <p class="text-xs text-gray-400 mt-1">
            {isUploadTransferred ? 'Reading stream metadata and calculating optimal bitrates…' : 'Transferring file to the server…'}
          </p>
        </div>
      {/if}
    </div>

    {#if file}
      <VideoPreviewTrim {file} bind:startTime bind:endTime durationHint={jobInfo?.duration_s || 0} />
    {/if}
  </div>

  <!-- Target Size / Bitrate Card (Above the Fold) -->
  <div class="card grid grid-cols-1 sm:grid-cols-2 gap-4 items-center">
    <div class="space-y-3">
      <div class="flex flex-wrap gap-4 text-sm items-center">
        <label class="flex items-center gap-2 cursor-pointer">
          <input type="radio" name="targetMode" value="size" bind:group={targetMode} disabled={audioOnly} />
          Target file size
        </label>
        <label class="flex items-center gap-2 cursor-pointer">
          <input type="radio" name="targetMode" value="bitrate" bind:group={targetMode} disabled={audioOnly} />
          Target video bitrate
        </label>
      </div>
      {#if targetMode === 'size'}
        <div class="flex flex-wrap gap-2">
          {#each sizeButtons as b}
            {@const isActiveSize = Number(targetMB) === Number(b)}
            <button
              class={`inline-flex items-center justify-center rounded-full px-3.5 py-1.5 text-sm font-medium tabular-nums transition-all motion-reduce:transition-none disabled:opacity-50 disabled:cursor-not-allowed ${
                isActiveSize
                  ? 'bg-indigo-600 text-white border border-indigo-400/70 ring-2 ring-indigo-500/40 shadow-sm shadow-indigo-950/60'
                  : 'bg-gray-800/80 text-gray-200 border border-gray-700/80 hover:bg-gray-700/90 hover:border-gray-600 hover:text-white active:scale-95'
              }`}
              type="button"
              aria-pressed={isActiveSize}
              disabled={audioOnly}
              on:click={() => setPresetMB(b)}
            >
              {b} MB
            </button>
          {/each}
        </div>
        <div class="flex items-center gap-2 flex-wrap">
          <label class="text-sm text-gray-300" for="target-mb">Custom size (MB)</label>
          <input
            id="target-mb"
            class="input w-28"
            type="number"
            bind:value={targetMB}
            min="1"
            max={MAX_TARGET_MB}
            step="any"
            disabled={audioOnly}
          />
        </div>
      {:else}
        <div class="flex items-center gap-2 flex-wrap">
          <label class="text-sm text-gray-300" for="target-video-kbps">Video bitrate (kbps)</label>
          <input id="target-video-kbps" class="input w-32" type="number" bind:value={targetVideoKbps} min="50" max="200000" step="50" disabled={audioOnly} />
        </div>
        <p class="text-xs text-gray-400">Audio is still set separately below; total size is not capped in this mode.</p>
      {/if}
    </div>
    <div class="text-sm text-gray-300 sm:text-right space-y-1">
      {#if estimated && effectiveDuration > 0}
        <p class="tabular-nums">
          {#if targetMode === 'bitrate'}
            ≈ <span class="font-semibold text-white">{estimated.final_mb.toFixed(2)} MB</span> estimated
          {:else}
            Video budget: <span class="font-semibold text-white">~{Math.round(estimated.video_kbps)} kbps</span>
          {/if}
        </p>
        <p class="text-xs text-gray-400">
          Duration: {formatDurationTime(effectiveDuration)}{#if jobInfo && effectiveDuration !== jobInfo.duration_s} (trimmed from {formatDurationTime(jobInfo.duration_s)}){/if}
        </p>
      {:else}
        <p class="text-xs text-gray-400">Select a video to preview bitrate &amp; size estimates.</p>
      {/if}
    </div>
  </div>

  <!-- Primary Action Buttons -->
  {#if trimValidationError}
    <div class="card border-amber-500/60 bg-amber-950/30 text-sm text-amber-200" role="alert">
      {trimValidationError}
    </div>
  {/if}

  {#if streamDisconnected && taskId && !doneStats}
    <div class="card border-amber-500/60 bg-amber-950/30 flex items-center justify-between gap-3 flex-wrap" role="alert">
      <div class="text-sm text-amber-200">
        Progress stream interrupted. Your job may still be running on the server.
        <a href="/queue" class="underline text-amber-100 hover:text-white ml-1">View Queue</a>
      </div>
      <button type="button" class="btn-secondary text-xs py-1.5 px-3" on:click={reconnectStream}>Reconnect</button>
    </div>
  {/if}

  {#if errorText}
    <div class="card border-red-500/70 bg-red-950/30 space-y-2" role="alert">
      <p class="text-red-300 text-sm">{errorText}</p>
      {#if taskId && !doneStats}
        <div class="flex gap-2 items-center flex-wrap">
          <button type="button" class="btn-secondary text-xs py-1.5 px-3" on:click={reconnectStream}>Reconnect to progress</button>
          <span class="text-xs text-gray-400">Reopens the live progress stream; the job may still be running on the server.</span>
        </div>
      {/if}
    </div>
  {/if}

  {#if file && jobInfo && !stagedInputValid && !isUploading && !isAnalyzing}
    <p class="text-xs text-gray-400">The previous server copy was released. Compress will re-upload this selected file automatically.</p>
  {/if}

  {#if jobInfo && !doneStats && estimated}
    {@const estOrigMb = originalSizeMb ?? (Number(jobInfo.original_size_mb) > 0 ? Number(jobInfo.original_size_mb) : null)}
    {@const estVideoKbps = Math.round(estimated.video_kbps)}
    <div class="flex flex-wrap items-center gap-x-2.5 gap-y-1.5 rounded-xl border border-gray-800/90 bg-gray-900/75 px-3.5 py-2.5 text-sm shadow-sm shadow-black/20" role="status" aria-live="polite">
      <span class="tabular-nums text-gray-200">
        {#if estOrigMb !== null}
          <span class="text-gray-400">{estOrigMb.toFixed(1)} MB</span>
          <span class="mx-1 text-gray-500">→</span>
        {/if}
        <span class="font-semibold text-white">
          {#if audioOnly}
            Audio Only
          {:else if targetMode === 'bitrate'}
            ~{estimated.final_mb.toFixed(1)} MB
          {:else}
            {Number(targetMB).toFixed(targetMB % 1 === 0 ? 0 : 1)} MB
          {/if}
        </span>
      </span>
      <span class="text-gray-600" aria-hidden="true">•</span>
      {#if audioOnly}
        <span class="tabular-nums text-gray-300">~{audioKbps} kbps audio</span>
      {:else if targetMode === 'bitrate'}
        <span class="badge border-indigo-500/40 bg-indigo-950/70 text-indigo-200 tabular-nums">Bitrate Mode • {estVideoKbps} kbps</span>
      {:else}
        <span class="tabular-nums text-gray-300">~{estVideoKbps} kbps video</span>
        <span class="text-gray-600" aria-hidden="true">•</span>
        <span class={`badge ${videoQualityBadge.cls}`}>{videoQualityBadge.label}</span>
      {/if}
    </div>
    {#if showTightBitrateSpeedup}
      <div class="flex items-center justify-between gap-3 flex-wrap rounded-xl border border-amber-500/35 bg-amber-950/25 px-3.5 py-2.5 text-xs text-amber-100">
        <span>
          Low bitrate for this duration —
          <strong>
            {#if suggestAutoResForTightBitrate && suggestFpsCapForTightBitrate}
              Auto-resolution + 30 fps cap
            {:else if suggestAutoResForTightBitrate}
              Auto-resolution
            {:else}
              30 fps cap
            {/if}
          </strong>
          will encode 2×–4× faster and look cleaner.
        </span>
        <button
          type="button"
          class="shrink-0 rounded-lg border border-amber-400/50 bg-amber-500/15 hover:bg-amber-500/25 px-3 py-1.5 font-semibold text-amber-100 transition-colors"
          on:click={applyTightBitrateSpeedup}
        >
          Apply{#if suggestAutoResForTightBitrate && suggestFpsCapForTightBitrate} Auto-res + 30 fps{:else if suggestAutoResForTightBitrate} Auto-res{:else} 30 fps cap{/if}
        </button>
      </div>
    {/if}
  {/if}

  <div class="flex gap-2 flex-wrap">
    <button
      type="button"
      class="btn-primary px-5 py-2.5"
      on:click={doCompress}
      disabled={!file || isCompressing || isUploading || isAnalyzing}
    >
      {#if isCompressing}
        {#if hasProgress}
          Compressing… {progress.toFixed(0)}%{#if etaLabel} — ~{etaLabel} left{/if}
        {:else}
          Starting…
        {/if}
      {:else}
        Compress
      {/if}
    </button>
    <button type="button" class="btn-secondary" on:click={() => doUpload()} disabled={!file || isUploading || isAnalyzing}>
      {#if jobInfo}Re-analyze{:else}Analyze{/if}
    </button>
    {#if taskId && isCompressing}
      <button type="button" class="btn-danger" on:click={onCancel} disabled={isCancelling}>{isCancelling ? 'Canceling…' : 'Cancel'}</button>
    {/if}
    <button type="button" class="btn-secondary" on:click={reset} disabled={isCompressing || isCancelling || (!file && !taskId)}>Reset</button>
  </div>

  <!-- Download Ready Card with Size Comparison & Expandable Output Preview -->
  {#if taskId && doneStats}
    <div class="card bg-gradient-to-r from-emerald-950/60 to-indigo-950/50 border-2 border-emerald-500/50 space-y-4">
      <div class="flex items-center justify-between gap-4 flex-wrap">
        <div class="flex-1 min-w-[200px]">
          <h3 class="text-lg font-bold text-emerald-400 mb-1">Compression Complete</h3>
          {#if originalSizeMb !== null && finalSizeMb !== null}
            <p class="text-sm text-gray-200 tabular-nums">
              <span class="text-gray-400">{originalSizeMb.toFixed(2)} MB</span>
              <span class="mx-1 text-gray-400">→</span>
              <span class="font-semibold text-white">{finalSizeMb.toFixed(2)} MB</span>
              {#if reductionPercent !== null && reductionPercent > 0}
                <span class="ml-2 text-xs font-semibold px-2 py-0.5 rounded-full bg-emerald-900/60 text-emerald-300 border border-emerald-600/40">
                  -{reductionPercent.toFixed(1)}% smaller
                </span>
              {/if}
            </p>
          {:else if finalSizeMb !== null}
            <p class="text-sm text-gray-200">Final size: <span class="font-semibold text-white">{finalSizeMb.toFixed(2)} MB</span></p>
          {:else}
            <p class="text-sm text-gray-300">Your file is ready to download.</p>
          {/if}
        </div>
        <div class="flex items-center gap-2 flex-wrap">
          <button
            type="button"
            class="btn-secondary text-sm"
            on:click={() => { showOutputPreview = !showOutputPreview; }}
          >
            {showOutputPreview ? 'Hide Preview' : 'Preview Output'}
          </button>
          <button
            type="button"
            class="btn-success font-semibold px-6 py-2.5 shadow-lg"
            on:click={async () => {
              try {
                if (!taskId) return;
                await downloadFile(downloadUrl(taskId));
                errorText = '';
              } catch (err: any) {
                errorText = err?.message || 'Download failed. Try again.';
              }
            }}
          >
            Download
          </button>
        </div>
      </div>

      {#if showOutputPreview}
        <div class="pt-3 border-t border-emerald-500/20">
          <!-- svelte-ignore a11y_media_has_caption -->
          <video
            src={downloadUrl(taskId)}
            controls
            preload="metadata"
            class="w-full max-h-72 rounded-lg bg-black"
          ></video>
        </div>
      {/if}
    </div>
  {/if}

  <!-- Active Job Progress Card -->
  {#if taskId}
    <div class="card space-y-3">
      <div class="flex items-center justify-between gap-2 flex-wrap">
        {#if decodeMethod || encodeMethod}
          <div class="text-sm text-gray-300">
            Pipeline: {decodeMethod || 'auto'} → {encodeMethod || (videoCodec || 'auto')}
          </div>
        {/if}
        {#if encodeMethod}
          {@const displayedEncoder = encoderTelemetry?.actual_encoder || encoderTelemetry?.resolved_encoder || encoderTelemetry?.requested_encoder || encodeMethod}
          {@const requestedOnly = !!encoderTelemetry?.requested_encoder && !encoderTelemetry?.resolved_encoder && !encoderTelemetry?.actual_encoder}
          {@const encoderInfo = classifyEncoder(encodeMethod)}
          {#if requestedOnly}
            <span class="badge bg-gray-800/80 text-gray-300 border-gray-700/80">Encoder requested: {displayedEncoder}</span>
          {:else if encoderInfo.hardware}
            <span class="badge bg-emerald-950/60 text-emerald-300 border-emerald-500/40">Encoder: {encoderInfo.label} ({displayedEncoder})</span>
          {:else}
            <span class="badge bg-gray-800/80 text-gray-200 border-gray-700/80">Encoder: CPU/software ({displayedEncoder})</span>
          {/if}
        {:else}
          <span class="badge bg-gray-800/80 text-gray-300 border-gray-700/80">Encoder: detecting…</span>
        {/if}
      </div>

      {#if encoderTelemetry?.fallback_occurred}
        <div class="text-xs text-amber-300">
          Requested: {encoderTelemetry.requested_encoder || videoCodec} → CPU fallback: {encoderTelemetry.actual_encoder || encodeMethod}
          {#if encoderTelemetry.fallback_reason}<span class="text-gray-400"> ({encoderTelemetry.fallback_reason})</span>{/if}
        </div>
      {/if}

      {#if isRetrying}
        <div class="p-3 bg-amber-950/40 border border-amber-500/70 rounded-lg" role="status">
          <div class="font-semibold text-amber-300 text-sm">Automatic Retry in Progress</div>
          <div class="text-xs text-amber-200 mt-0.5">{retryMessage}</div>
        </div>
      {/if}

      <div
        class="h-3 bg-gray-800 rounded-full overflow-hidden"
        role="progressbar"
        aria-label="Compression progress"
        aria-valuenow={Math.round(progress)}
        aria-valuemin="0"
        aria-valuemax="100"
      >
        <div
          class="h-3 bg-gradient-to-r from-indigo-500 to-sky-400 rounded-full transition-[width] duration-300 ease-out motion-reduce:transition-none"
          style={`width:${Math.max(0, Math.min(100, progress))}%`}
        ></div>
      </div>

      <div class="text-xs text-gray-400 flex items-center justify-between">
        <span class="tabular-nums">
          {progress.toFixed(1)}%
          {#if isCompressing && isFinalizing && !doneStats}
            <span class="text-sky-300">(finalizing…)</span>
          {:else if currentSpeedX && progress < 95}
            <span class="text-emerald-300">• {currentSpeedX.toFixed(2)}x</span>
          {/if}
        </span>
        {#if isCompressing && progress < 99 && etaLabel}
          <span>~{etaLabel} remaining</span>
        {:else if isCompressing && isFinalizing && !doneStats}
          <span class="text-gray-400">Saving metadata…</span>
        {/if}
      </div>

      {#if !isReady && !doneStats && showTryDownload}
        <div class="text-sm bg-amber-950/30 border border-amber-600/40 rounded-lg p-3">
          <p class="text-amber-200">Finalizing… You can try downloading now.</p>
          <button type="button" class="btn-secondary text-xs mt-2" on:click={tryDownloadNow} disabled={tryDownloading}>
            {tryDownloading ? 'Trying…' : 'Try Download'}
          </button>
        </div>
      {/if}

      <details bind:open={logsOpen}>
        <summary class="cursor-pointer text-sm text-gray-300 hover:text-white">FFmpeg log</summary>
        {#if logsOpen}
          <pre class="mt-2 p-3 rounded-xl bg-gray-950/70 border border-gray-800/80 max-h-60 overflow-y-auto text-xs text-gray-300 whitespace-pre-wrap font-mono">{logText || 'No log lines yet.'}</pre>
        {/if}
      </details>
    </div>
  {/if}

  <!-- Primary Controls: Codec, Resolution, Preset -->
  <div class="card grid sm:grid-cols-3 gap-4">
    <div>
      <label class="block mb-1 text-sm text-gray-300" for="video-codec">Video Codec</label>
      <select id="video-codec" class="input w-full" bind:value={videoCodec} on:change={() => { codecNotice = null; }}>
        {#each groupedCodecs as group}
          <optgroup label={group.label}>
            {#each group.options as codec}
              <option value={codec.value}>
                {getCodecIcon(codec.group)} {codec.label}
              </option>
            {/each}
          </optgroup>
        {/each}
      </select>
      <p class="text-xs text-gray-400 mt-1.5 flex items-center gap-1.5">
        <span class="inline-block w-2 h-2 rounded-full" style={`background-color:${getCodecColor(hardwareType)}`}></span>
        {#if hardwareType !== 'cpu'}
          Detected: {formatHardwareType(hardwareType)}
        {:else}
          CPU encoding (no GPU detected)
        {/if}
      </p>
      {#if codecNotice}
        <p class="text-xs text-amber-300 mt-1" role="status">{codecNotice}</p>
      {/if}
      <div class="mt-2">
        <label class="flex items-center gap-2 cursor-pointer text-sm text-gray-200">
          <input type="checkbox" bind:checked={audioOnly} />
          <span>Extract audio only (.m4a)</span>
        </label>
      </div>
    </div>

    <div>
      <label class="block mb-1 text-sm text-gray-300" for="resolution-select">Resolution</label>
      <select
        id="resolution-select"
        class="input w-full"
        value={explicitHeight ? String(explicitHeight) : ''}
        disabled={audioOnly || autoResolution}
        on:change={(e:any) => { explicitHeight = parseExplicitHeight(e.target.value); }}
      >
        <option value="">Original</option>
        <option value="2160">2160p (4K)</option>
        <option value="1440">1440p</option>
        <option value="1080">1080p</option>
        <option value="720">720p</option>
        <option value="480">480p</option>
        <option value="360">360p</option>
        <option value="240">240p</option>
      </select>

      <div class="mt-2 flex items-center gap-2 flex-wrap">
        <label class="flex items-center gap-1.5 text-xs text-gray-300 cursor-pointer">
          <input type="checkbox" bind:checked={autoResolution} disabled={audioOnly} />
          <span>Auto floor:</span>
        </label>
        <select
          aria-label="Minimum auto resolution"
          class="input h-7 py-0 px-2 text-xs w-20"
          bind:value={minAutoHeight}
          disabled={audioOnly || !autoResolution}
        >
          <option value={240}>240p</option>
          <option value={360}>360p</option>
          <option value={480}>480p</option>
          <option value={720}>720p</option>
        </select>
      </div>

      {#if jobInfo?.original_width && jobInfo?.original_height}
        <p class="text-xs text-gray-400 mt-1.5">
          {jobInfo.original_width}×{jobInfo.original_height}{#if jobInfo.original_video_fps != null && jobInfo.original_video_fps > 0} · ~{Number(jobInfo.original_video_fps).toFixed(2).replace(/\.?0+$/, '')} fps{/if} → {explicitHeight ? `${explicitHeight}p` : (autoResolution ? `auto (≥${minAutoHeight}p)` : (maxHeight ? `${maxHeight}p` : 'original'))}{#if maxFpsCap} · max {maxFpsCap} fps{/if}
        </p>
      {/if}
    </div>

    <div>
      <label class="block mb-1 text-sm text-gray-300" for="encoder-preset">Encoder preset</label>
      <select id="encoder-preset" class="input w-full" bind:value={preset}>
        <option value="p1">Fastest (P1)</option>
        <option value="p2">Faster (P2)</option>
        <option value="p3">Fast (P3)</option>
        <option value="p4">Balanced (P4)</option>
        <option value="p5">Better (P5)</option>
        <option value="p6">High Quality (P6)</option>
        <option value="p7">Best Quality (P7)</option>
        <option value="extraquality">Extra Quality (constant quality — CQ)</option>
      </select>
      {#if preset === 'extraquality' && targetMode === 'bitrate'}
        <p class="text-xs text-amber-200 mt-1.5 rounded border border-amber-700/40 bg-amber-950/35 px-2 py-1.5">
          Extra Quality uses constant quality; with fixed bitrate the encoder uses <strong>P6</strong> instead.
        </p>
      {:else if preset === 'extraquality'}
        <p class="text-xs text-sky-100 mt-1.5 rounded border border-sky-800/50 bg-sky-950/30 px-2 py-1.5">
          Constant quality (CRF/CQ): final file size is not guaranteed to match target MB.
        </p>
      {:else}
        <p class="text-xs text-gray-400 mt-1.5">Higher presets spend more time per frame for better quality at the same size.</p>
      {/if}
    </div>
  </div>

  <!-- Analysis / Warnings -->
  {#if jobInfo}
    <div class="card space-y-2">
      <p class="text-sm text-gray-200">
        Original: <span class="tabular-nums">{Math.round((jobInfo.original_video_bitrate_kbps || 0) + (jobInfo.original_audio_bitrate_kbps || 0))} kbps</span>
        → Target: <span class="tabular-nums">{estimated ? Math.round(estimated.total_kbps) : Math.round(jobInfo.estimate_total_kbps)} kbps</span>
        (Video ~<span class="tabular-nums font-medium">{estimated ? Math.round(estimated.video_kbps) : Math.round(jobInfo.estimate_video_kbps)} kbps</span>)
      </p>
      {#if warnText}<p class="text-amber-300 text-sm" role="status">{warnText}</p>{/if}
      {#if resolutionSuggestText}
        <div class="p-3 border border-amber-700/40 bg-amber-950/30 rounded-lg flex items-center justify-between gap-3 flex-wrap">
          <div class="text-sm text-amber-200">{resolutionSuggestText}</div>
          {#if resolutionSuggestHeight}
            <button type="button" class="btn-secondary text-xs py-1.5 px-3" on:click={() => { explicitHeight = resolutionSuggestHeight; }}>
              Apply {resolutionSuggestHeight}p
            </button>
          {/if}
        </div>
      {/if}
    </div>
  {/if}

  <!-- Advanced Options -->
  <div class="card">
    <details>
      <summary class="cursor-pointer font-medium text-gray-200 hover:text-white">Advanced Options</summary>
      <div class="mt-4 grid sm:grid-cols-4 gap-4">
        <div>
          <label class="block mb-1 text-sm text-gray-300" for="audio-codec">Audio Codec</label>
          <select id="audio-codec" class="input w-full" bind:value={audioCodec}>
            <option value="libopus">Opus (Default)</option>
            <option value="aac">AAC</option>
            <option value="none">None (Mute)</option>
          </select>
        </div>
        <div>
          <label class="block mb-1 text-sm text-gray-300" for="container">Container</label>
          <select id="container" class="input w-full" bind:value={container}>
            <option value="mp4">MP4 (Most compatible)</option>
            <option value="mkv">MKV (Best with Opus)</option>
          </select>
        </div>
        <div>
          <label class="block mb-1 text-sm text-gray-300" for="audio-bitrate">Audio Bitrate (kbps)</label>
          <select
            id="audio-bitrate"
            class="input w-full"
            bind:value={audioKbps}
            disabled={audioCodec === 'none' || (autoAudioBitrate && targetMode === 'size')}
            on:change={(e:any) => { const v = parseInt(e.target.value); if (!Number.isNaN(v)) baseAudioKbps = v as any; }}
          >
            <option value={32}>32</option>
            <option value={48}>48</option>
            <option value={64}>64</option>
            <option value={96}>96</option>
            <option value={128}>128</option>
            <option value={160}>160</option>
            <option value={192}>192</option>
            <option value={256}>256</option>
          </select>
          {#if audioCodec === 'none'}
            <p class="text-xs text-gray-400 mt-1">Disabled (audio muted)</p>
          {:else if autoAudioBitrate && targetMode === 'size'}
            <p class="text-xs text-gray-400 mt-1">Auto audio bitrate is ON (downshifts for tight targets)</p>
          {/if}
        </div>
        <div>
          {#if nvencTuneApplies}
            <label class="block mb-1 text-sm text-gray-300" for="nvenc-tune">
              NVENC tuning <span class="text-[11px] text-gray-400">(NVIDIA)</span>
            </label>
            <select id="nvenc-tune" class="input w-full" bind:value={tune}>
              <option value="hq">High quality (files)</option>
              <option value="ll">Low latency</option>
              <option value="ull">Ultra-low latency</option>
              <option value="lossless">Lossless</option>
            </select>
          {:else}
            <div class="block mb-1 text-sm text-gray-300">NVENC tuning <span class="text-[11px] text-gray-400">(NVIDIA)</span></div>
            <p class="text-xs text-gray-400 rounded-lg border border-gray-700 bg-gray-900/50 px-2.5 py-2">
              Not used for this codec.
            </p>
          {/if}
        </div>
        <div class="sm:col-span-2 lg:col-span-4">
          <label class="block mb-1 text-sm text-gray-300" for="max-fps-cap">Max frame rate</label>
          <select id="max-fps-cap" class="input w-full max-w-md" bind:value={maxFpsCap} disabled={audioOnly}>
            <option value="">Same as input (default)</option>
            {#each FPS_CAP_VALUES as v}
              <option value={v}>{v} fps (cap)</option>
            {/each}
          </select>
          <p class="text-xs text-gray-400 mt-1">Reduces source frame rate if faster than cap. Saved in this browser.</p>
        </div>
      </div>

      {#if presetProfiles?.length}
        <div class="mt-4 pt-4 border-t border-gray-800">
          <label class="block mb-1 text-xs font-medium text-gray-300" for="selected-profile">Preset Profile</label>
          <select id="selected-profile" class="input w-full max-w-sm text-sm" bind:value={selectedPreset} on:change={(e:any) => applyPreset(e.target.value)}>
            {#each presetProfiles as p}
              <option value={p.name}>{p.name}</option>
            {/each}
          </select>
        </div>
      {/if}

      <div class="mt-4 pt-4 border-t border-gray-800">
        <h4 class="text-sm font-medium text-gray-200 mb-3">Resolution &amp; Trimming</h4>
        <div class="grid sm:grid-cols-4 gap-4">
          <div>
            <label class="block mb-1 text-sm text-gray-300" for="max-width">Max Width (px)</label>
            <input id="max-width" class="input w-full" type="number" bind:value={maxWidth} placeholder="Original" min="1" disabled={autoResolution || !!explicitHeight} />
          </div>
          <div>
            <label class="block mb-1 text-sm text-gray-300" for="max-height">Max Height (px)</label>
            <input id="max-height" class="input w-full" type="number" bind:value={maxHeight} placeholder="Original" min="1" disabled={autoResolution || !!explicitHeight} />
          </div>
          <div>
            <label class="block mb-1 text-sm text-gray-300" for="start-time">Start Time</label>
            <input id="start-time" class="input w-full" type="text" bind:value={startTime} placeholder="0 or 00:00:00" />
          </div>
          <div>
            <label class="block mb-1 text-sm text-gray-300" for="end-time">End Time</label>
            <input id="end-time" class="input w-full" type="text" bind:value={endTime} placeholder="Full duration" />
          </div>
        </div>
      </div>

      <div class="mt-4 pt-4 border-t border-gray-800">
        <h4 class="text-sm font-medium text-gray-200 mb-3">UI Options</h4>
        <div class="flex flex-wrap gap-4">
          <label class="flex items-center gap-2 cursor-pointer text-sm">
            <input type="checkbox" bind:checked={playSoundWhenDone} class="w-4 h-4" />
            <span>Play sound when done</span>
          </label>
          <label class="flex items-center gap-2 cursor-pointer text-sm">
            <input type="checkbox" bind:checked={autoDownload} class="w-4 h-4" />
            <span>Auto-download when done</span>
          </label>
          <label class="flex items-center gap-2 cursor-pointer text-sm">
            <input type="checkbox" bind:checked={autoAudioBitrate} class="w-4 h-4" />
            <span>Auto audio bitrate</span>
          </label>
          {#if container === 'mp4'}
            <label class="flex items-center gap-2 cursor-pointer text-sm">
              <input type="checkbox" bind:checked={fastMp4Finalize} class="w-4 h-4" />
              <span>Fast finalize (fragmented MP4)</span>
            </label>
          {/if}
          <label class="flex items-center gap-2 cursor-pointer text-sm">
            <input type="checkbox" bind:checked={preferHwDecode} class="w-4 h-4" />
            <span>Prefer hardware decoding</span>
          </label>
        </div>
      </div>

      {#if containerNote}
        <p class="mt-2 text-xs text-amber-300">{containerNote}</p>
      {/if}
    </details>
  </div>

  <!-- Recent History -->
  <div class="card">
    <div class="flex items-center justify-between mb-2">
      <h3 class="font-semibold text-white">Recent History</h3>
      <a href="/history" class="text-sm text-indigo-400 hover:text-indigo-300 underline">View all →</a>
    </div>
    {#if !historyEnabled}
      <p class="text-sm text-gray-400">History tracking is disabled. Enable it in Settings.</p>
    {:else if history.length === 0}
      <p class="text-sm text-gray-400">No history yet.</p>
    {:else}
      <ul class="text-sm space-y-2">
        {#each history as item (item.task_id)}
          <li class="flex items-center justify-between gap-2">
            <span class="truncate text-gray-200">{item.filename}</span>
            <div class="flex items-center gap-3 shrink-0">
              <span class="text-gray-400 tabular-nums">{item.compressed_size_mb.toFixed(2)} MB</span>
              <button
                type="button"
                class="text-indigo-400 hover:text-indigo-300 underline text-xs"
                on:click={async () => {
                  try {
                    await downloadFile(downloadUrl(item.task_id), item.filename);
                  } catch (err: any) {
                    errorText = err?.message || 'Download failed. Try again.';
                  }
                }}
              >
                Download
              </button>
            </div>
          </li>
        {/each}
      </ul>
    {/if}
  </div>

  <!-- System Capabilities (moved below primary workflow so dropzone sits above the fold) -->
  <div class="card">
    <div class="grid sm:grid-cols-2 gap-4">
      <div>
        <h3 class="font-semibold mb-2 text-white">System</h3>
        {#if sysCaps}
          <p class="text-sm text-gray-300">CPU: {sysCaps.cpu?.model || 'Unknown'} ({sysCaps.cpu?.cores_physical}C/{sysCaps.cpu?.cores_logical}T)</p>
          <p class="text-sm text-gray-300">Memory: {sysCaps.memory?.available_gb} GB free / {sysCaps.memory?.total_gb} GB</p>
          <p class="text-sm text-gray-300">
            Hardware:
            <span class="inline-flex items-center gap-1.5 ml-1">
              <span class="inline-block w-2 h-2 rounded-full" style={`background-color:${getCodecColor(hardwareType)}`}></span>
              {formatHardwareType(hardwareType)}
            </span>
          </p>
          <p class="text-sm mt-1">
            {#if hardwareType !== 'cpu'}
              {#if gpuOk}
                <span class="inline-flex items-center gap-2 text-emerald-300">
                  <span class="w-2 h-2 bg-emerald-500 rounded-full"></span>
                  GPU encoding available
                </span>
              {:else}
                <span class="inline-flex items-center gap-2 text-amber-300">
                  <span class="w-2 h-2 bg-amber-500 rounded-full"></span>
                  GPU encoding unavailable — falling back to CPU
                </span>
              {/if}
            {:else}
              <span class="text-gray-400">CPU-only environment</span>
            {/if}
          </p>
        {:else if sysCapsError}
          <p class="text-sm text-amber-300">{sysCapsError}</p>
        {:else}
          <p class="text-sm text-gray-400">Detecting system capabilities…</p>
        {/if}
      </div>
      <div>
        <h3 class="font-semibold mb-2 text-white">GPUs</h3>
        {#if sysCaps?.gpus?.length}
          <ul class="text-sm space-y-1 text-gray-300">
            {#each sysCaps.gpus as g}
              <li>#{g.index} {g.name} — {g.memory_used_gb}/{g.memory_total_gb} GB</li>
            {/each}
          </ul>
          {#if sysCaps.nvidia_driver}
            <p class="text-xs text-gray-400 mt-1">NVIDIA Driver: {sysCaps.nvidia_driver}</p>
          {/if}
        {:else}
          <p class="text-sm text-gray-400">No dedicated GPUs detected</p>
        {/if}

        {#if encoderTests}
          <div class="mt-3 overflow-hidden rounded-xl border border-gray-800/80 bg-gray-950/50">
            <button
              type="button"
              class="flex w-full items-center justify-between gap-3 px-3 py-2 text-left text-sm transition-colors hover:bg-white/[0.03]"
              aria-expanded={encoderTestsOpen}
              aria-controls="encoder-test-results"
              on:click={() => { encoderTestsOpen = !encoderTestsOpen; }}
            >
              <span class="flex min-w-0 items-center gap-2">
                <span class={`h-2 w-2 shrink-0 rounded-full ${gpuOk ? 'bg-emerald-400' : 'bg-amber-400'}`}></span>
                <span class="font-medium">Encoder tests</span>
                <span class="truncate text-xs text-gray-400">
                  {encoderTests.filter((test) => test.passed === true).length}/{encoderTests.length} available
                </span>
              </span>
              <span class="text-xs text-gray-300">{encoderTestsOpen ? 'Hide' : 'Show'}</span>
            </button>
            {#if encoderTestsOpen}
              <div id="encoder-test-results" class="border-t border-gray-800/80 p-2.5">
                <ul class="grid max-h-96 gap-2 overflow-y-auto pr-1 text-xs lg:grid-cols-2">
                  {#each encoderTests as t}
                    <li class="flex flex-col rounded-lg border border-gray-800/80 bg-gray-900/75 p-2.5">
                      <div class="flex items-start justify-between gap-2">
                        <span class="min-w-0 font-medium">{encoderDisplayName(t.codec)}{#if t.actual_encoder !== t.codec} <span class="text-gray-400">({t.actual_encoder})</span>{/if}</span>
                        {#if t.passed === true}
                          <span class="badge bg-emerald-950/60 border-emerald-500/40 text-emerald-300 text-[10px] py-0 px-1.5">PASS</span>
                        {:else if t.passed === null}
                          <span class="badge bg-gray-800/80 border-gray-700/80 text-gray-400 text-[10px] py-0 px-1.5">N/A</span>
                        {:else}
                          <span class="badge bg-red-950/50 border-red-500/40 text-red-300 text-[10px] py-0 px-1.5">FAIL</span>
                        {/if}
                      </div>
                      <div class="mt-1 flex items-center justify-between gap-3 text-gray-400">
                        <span>Encode</span>
                        {#if t.encode_passed === true}
                          <span class="truncate text-emerald-400" title={t.encode_message || 'OK'}>✓ {t.encode_message || 'OK'}</span>
                        {:else if t.encode_passed === null}
                          <span class="truncate text-gray-400">— {t.encode_message || 'Not tested'}</span>
                        {:else}
                          <span class="truncate text-red-400" title={t.encode_message || 'Failed'}>✕ {t.encode_message || 'Failed'}</span>
                        {/if}
                      </div>
                    </li>
                  {/each}
                </ul>
              </div>
            {/if}
          </div>
        {/if}
      </div>
    </div>
  </div>
</div>

<!-- Single bottom-right flex stack so mini status pill & Support button never overlap -->
<div class="fixed bottom-4 right-4 z-40 flex flex-col items-end gap-2 pointer-events-none">
  {#if isUploading || isCompressing}
    <div class="pointer-events-auto bg-gray-900/85 border border-gray-800/90 backdrop-blur-md rounded-xl px-3.5 py-2 shadow-xl shadow-black/30 ring-1 ring-white/[0.04] flex items-center gap-2.5 text-sm">
      <div class="h-4 w-4 rounded-full border-2 border-gray-700 border-t-indigo-400 animate-spin motion-reduce:animate-none"></div>
      <div class="tabular-nums">
        {#if isUploading}
          {isUploadTransferred ? 'Analyzing…' : `Uploading… ${uploadProgress}%`}
        {:else if isCompressing}
          {#if hasProgress}
            Compressing… {progress.toFixed(1)}%{#if progress < 99 && etaLabel} — ~{etaLabel}{:else if progress >= 99} — finalizing…{/if}
          {:else}
            Starting…
          {/if}
        {/if}
      </div>
    </div>
  {/if}

  {#if showSupport}
    <div
      id="support-popover"
      class="pointer-events-auto w-64 bg-gray-900/90 backdrop-blur-md text-gray-100 border border-gray-800/90 rounded-2xl shadow-2xl shadow-black/40 ring-1 ring-white/[0.04] p-3.5"
      role="dialog"
      tabindex="-1"
      aria-label="Support the project"
      on:keydown={onKey}
    >
      <div class="flex items-start justify-between gap-2">
        <p class="text-xs leading-relaxed">
          Thanks for using <span class="font-semibold">8mb.local</span>! If this saved you time and you'd like to chip in, tips are appreciated (never expected).
        </p>
        <button type="button" class="text-gray-400 hover:text-gray-200 text-sm" on:click={closeSupport} title="Close" aria-label="Close">×</button>
      </div>
      <div class="mt-2">
        <a class="underline text-xs text-rose-300 hover:text-rose-200" href="https://paypal.me/jasonselsley" target="_blank" rel="noopener noreferrer">paypal.me/jasonselsley</a>
      </div>
    </div>
  {/if}

  <button
    type="button"
    class="pointer-events-auto bg-gray-900/80 hover:bg-gray-800/90 text-xs px-3 py-1.5 rounded-full shadow-lg shadow-black/30 border border-gray-700/80 backdrop-blur-md flex items-center gap-1.5 text-gray-200 transition-colors"
    on:click={toggleSupport}
    aria-expanded={showSupport}
    aria-controls="support-popover"
    title="Support the project"
  >
    <svg xmlns="http://www.w3.org/2000/svg" viewBox="0 0 24 24" fill="currentColor" class="w-4 h-4 text-rose-400" aria-hidden="true">
      <path d="M11.645 20.91l-.007-.003-.022-.01a15.247 15.247 0 01-.383-.184 25.18 25.18 0 01-4.244-2.62C4.688 16.197 2.25 13.614 2.25 10.5 2.25 8.014 4.237 6 6.75 6c1.56 0 2.927.802 3.75 2.016C11.323 6.802 12.69 6 14.25 6 16.763 6 18.75 8.014 18.75 10.5c0 3.114-2.438 5.697-4.739 7.593a25.175 25.175 0 01-4.244 2.62 15.247 15.247 0 01-.383.184l-.022.01-.007.003-.003.001a.75.75 0 01-.614 0l-.003-.001z" />
    </svg>
    <span>Support</span>
    <span class="sr-only">the project</span>
  </button>
</div>
