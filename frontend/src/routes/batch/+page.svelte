<script lang="ts">
  import { onDestroy, onMount } from 'svelte';
  import {
    apiFetch,
    uploadBatchWithProgress,
    getBatchStatus,
    downloadUrl,
    batchZipDownloadUrl,
    getAvailableCodecs,
    getSizeButtons,
    getPresetProfiles,
    openProgressStream,
    cancelJob,
    type UploadProgressStats,
  } from '$lib/api';
  import { downloadFile } from '$lib/activeJob';
  import { FPS_CAP_VALUES, maxFpsFromProfile, parseStoredFpsCap, type FpsCap } from '$lib/fpsCap';
  import { availableCodecOptions, CODEC_GROUPS, codecIcon, type CodecOption } from '$lib/codecs';
  import { takePendingBatchFiles } from '$lib/pendingBatch';
  import { createVisibilityPoller, type PollerHandle } from '$lib/poller';

  type BatchItem = {
    index: number;
    job_id: string;
    task_id: string;
    original_filename: string;
    stored_filename: string;
    output_filename: string;
    state: 'queued' | 'running' | 'completed' | 'failed' | 'canceled';
    progress: number;
    error?: string | null;
    output_path?: string | null;
    download_url: string;
  };

  type BatchStatus = {
    batch_id: string;
    state: 'queued' | 'running' | 'completed' | 'completed_with_errors' | 'failed';
    item_count: number;
    queued_count: number;
    running_count: number;
    completed_count: number;
    failed_count: number;
    overall_progress: number;
    items: BatchItem[];
    zip_download_url?: string | null;
  };

  type PresetProfile = {
    name: string;
    target_mb: number;
    video_codec: string;
    audio_codec: 'libopus' | 'aac' | 'none';
    preset: 'p1'|'p2'|'p3'|'p4'|'p5'|'p6'|'p7'|'extraquality';
    audio_kbps: number;
    container: 'mp4' | 'mkv';
    tune: 'hq' | 'll' | 'ull' | 'lossless';
    max_output_fps?: number | null;
  };

  const VIDEO_EXTENSIONS_LIST = [
    '.mp4', '.mkv', '.mov', '.avi', '.webm', '.m4v', '.wmv', '.flv',
    '.mpeg', '.mpg', '.ts', '.m2ts', '.3gp', '.3g2', '.mts', '.mxf', '.ogv', '.vob',
    '.f4v', '.asf', '.rm', '.rmvb'
  ];
  const VIDEO_EXTENSIONS = new Set(VIDEO_EXTENSIONS_LIST);
  const VIDEO_ACCEPT = `video/*,${VIDEO_EXTENSIONS_LIST.join(',')}`;
  const ACTIVE_BATCH_KEY = 'activeBatchId';

  let filesInput: HTMLInputElement | null = null;
  let selectedFiles: File[] = [];
  $: selectedCount = selectedFiles.length;
  $: selectedSizeBytes = selectedFiles.reduce((sum, f) => sum + f.size, 0);
  let selectionNotice = '';
  let isDragActive = false;

  let targetMB = 19.7;
  let targetMode: 'size' | 'bitrate' = 'size';
  let targetVideoKbps = 2500;
  let preset: 'p1'|'p2'|'p3'|'p4'|'p5'|'p6'|'p7'|'extraquality' = 'p3';
  let videoCodec = 'av1_nvenc';
  let audioCodec: 'libopus'|'aac'|'none' = 'libopus';
  let audioKbps = 128;
  let container: 'mp4'|'mkv' = 'mp4';
  let tune: 'hq'|'ll'|'ull'|'lossless' = 'hq';
  let preferHwDecode = true;
  let fastMp4Finalize = false;
  let autoResolution = false;
  let minAutoHeight: 240|360|480|720 = 240;
  let explicitHeight: 2160|1440|1080|720|480|360|240|null = null;
  let maxWidth: number | null = null;
  let maxHeight: number | null = null;
  let startTime = '';
  let endTime = '';
  let audioOnly = false;
  let maxFpsCap: FpsCap = '';
  let prefsHydrated = false;

  let availableCodecs: CodecOption[] = [];
  $: groupedCodecs = CODEC_GROUPS
    .map((group) => ({
      ...group,
      options: availableCodecs.filter((c) => c.group === group.key),
    }))
    .filter((group) => group.options.length > 0);
  $: nvencTuneApplies = videoCodec.endsWith('_nvenc');

  let presetProfiles: PresetProfile[] = [];
  let selectedPreset: string | null = null;
  let sizeButtons: number[] = [4, 5, 8, 9.7, 19.7, 25, 50, 100];

  let isUploading = false;
  let isAnalyzingBatch = false;
  let uploadProgress = 0;
  let uploadLoadedBytes = 0;
  let uploadTotalBytes = 0;
  let uploadSpeedBps: number | null = null;
  let uploadEtaSec: number | null = null;
  let uploadCurrentFileIndex = 0;
  let uploadCurrentFileProgress = 0;
  let uploadAbortController: AbortController | null = null;
  let isDownloadingZip = false;
  let isCancellingBatch = false;
  let cancellingItems: Set<string> = new Set();
  let errorText = '';

  let batchId: string | null = null;
  let batchStatus: BatchStatus | null = null;
  let poller: PollerHandle | null = null;

  let liveTaskId: string | null = null;
  let liveTaskFile: string | null = null;
  let liveTaskProgress = 0;
  let liveTaskPhase: string | null = null;
  let liveTaskSpeedX: number | null = null;
  let liveTaskEtaLabel: string | null = null;
  let liveTaskDecodeMethod: string | null = null;
  let liveTaskEncodeMethod: string | null = null;
  let liveTaskLogs: string[] = [];
  let liveTaskStream: EventSource | null = null;

  function isVideoFile(file: File): boolean {
    if ((file.type || '').toLowerCase().startsWith('video/')) return true;
    const dot = file.name.lastIndexOf('.');
    const ext = dot >= 0 ? file.name.slice(dot).toLowerCase() : '';
    return VIDEO_EXTENSIONS.has(ext);
  }

  function fileKey(f: File): string {
    return `${f.name}:${f.size}:${f.lastModified}`;
  }

  function formatSize(bytes: number): string {
    if (!Number.isFinite(bytes) || bytes <= 0) return '0 B';
    const units = ['B', 'KB', 'MB', 'GB', 'TB'];
    let value = bytes;
    let i = 0;
    while (value >= 1024 && i < units.length - 1) {
      value /= 1024;
      i += 1;
    }
    return `${value.toFixed(i === 0 ? 0 : 1)} ${units[i]}`;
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

  function parseExplicitHeight(value: string): 2160|1440|1080|720|480|360|240|null {
    const parsed = Number(value);
    if (parsed === 2160 || parsed === 1440 || parsed === 1080 || parsed === 720 || parsed === 480 || parsed === 360 || parsed === 240) {
      return parsed;
    }
    return null;
  }

  function stateLabel(state: string): string {
    if (state === 'queued') return 'Queued';
    if (state === 'running') return 'Running';
    if (state === 'completed') return 'Completed';
    if (state === 'completed_with_errors') return 'Completed with errors';
    if (state === 'canceled') return 'Canceled';
    if (state === 'failed') return 'Failed';
    return state;
  }

  function stateBadgeClass(state: string): string {
    switch (state) {
      case 'queued': return 'bg-amber-950/60 text-amber-300 border-amber-500/40';
      case 'running': return 'bg-indigo-950/70 text-sky-300 border-indigo-500/45';
      case 'completed': return 'bg-emerald-950/60 text-emerald-300 border-emerald-500/40';
      case 'completed_with_errors': return 'bg-amber-950/60 text-amber-300 border-amber-500/40';
      case 'failed': return 'bg-red-950/60 text-red-300 border-red-500/40';
      default: return 'bg-gray-800/80 text-gray-300 border-gray-600/40';
    }
  }

  function getCodecIcon(group: string): string {
    return codecIcon(group as any);
  }

  function buildCodecList(codecData: any): CodecOption[] {
    return availableCodecOptions(codecData?.enabled_codecs);
  }

  function ensureSelectedCodec() {
    if (!availableCodecs.length) return;
    if (availableCodecs.some((codec) => codec.value === videoCodec)) return;
    videoCodec = availableCodecs[0].value;
  }

  function setPresetMB(mb: number) {
    targetMB = Number(mb);
  }

  function applyPreset(name: string, options?: { preserveUserFps?: boolean }) {
    const p = presetProfiles.find((x) => x.name === name);
    if (!p) return;
    selectedPreset = name;
    targetMB = Number(p.target_mb);
    videoCodec = p.video_codec;
    audioCodec = p.audio_codec;
    preset = p.preset;
    audioKbps = Number(p.audio_kbps);
    container = p.container;
    tune = p.tune;
    if (p.max_output_fps != null && Number(p.max_output_fps) > 0) {
      maxFpsCap = maxFpsFromProfile(p.max_output_fps);
    } else if (!options?.preserveUserFps) {
      maxFpsCap = '';
    }
    ensureSelectedCodec();
  }

  function pushLiveLog(message: string) {
    const text = String(message || '').trim();
    if (!text) return;
    liveTaskLogs = [text, ...liveTaskLogs].slice(0, 200);
  }

  function closeLiveTaskStream() {
    if (liveTaskStream) {
      try { liveTaskStream.close(); } catch {}
      liveTaskStream = null;
    }
  }

  function attachLiveTaskStream(taskId: string, filename: string) {
    if (!taskId) return;
    if (liveTaskId === taskId && liveTaskStream) return;

    closeLiveTaskStream();

    liveTaskId = taskId;
    liveTaskFile = filename;
    liveTaskPhase = 'running';
    liveTaskProgress = 0;
    liveTaskSpeedX = null;
    liveTaskEtaLabel = null;
    liveTaskDecodeMethod = null;
    liveTaskEncodeMethod = null;
    liveTaskLogs = [];

    const es = openProgressStream(taskId);
    liveTaskStream = es;

    es.onmessage = (ev) => {
      try {
        const data = JSON.parse(ev.data);
        if (data.type === 'connected' || data.type === 'ping') return;

        if (data.type === 'progress') {
          if (typeof data.progress === 'number') {
            liveTaskProgress = Math.max(0, Math.min(100, Number(data.progress)));
          }
          if (data.phase) liveTaskPhase = String(data.phase);
          if (typeof data.speed_x === 'number' && isFinite(data.speed_x) && data.speed_x > 0) {
            liveTaskSpeedX = Number(data.speed_x);
          }
          if (typeof data.eta_seconds === 'number' && isFinite(data.eta_seconds) && data.eta_seconds > 0) {
            liveTaskEtaLabel = formatEta(Number(data.eta_seconds));
          } else {
            liveTaskEtaLabel = null;
          }
        }

        if (data.type === 'log' && data.message) {
          const msg = String(data.message);
          pushLiveLog(msg);

          const speedMatch = msg.match(/speed=([\d.]+)x/);
          if (speedMatch) liveTaskSpeedX = Number(speedMatch[1]);

          const decodeMatch = msg.match(/Decoder:\s*(?:using|forcing)\s*([\w_]+)/i) || msg.match(/Decoder:\s*([\w_]+)/i);
          if (decodeMatch) liveTaskDecodeMethod = decodeMatch[1];

          const encodeMatch = msg.match(/Using\s+encoder:\s*([\w_-]+)/i) || msg.match(/Encoder:\s*CPU\s*\(([^)]+)\)/i) || msg.match(/Encoder:\s*([\w_-]+)/i);
          if (encodeMatch) liveTaskEncodeMethod = encodeMatch[1];
        }

        if (data.type === 'retry' && data.message) {
          pushLiveLog(`RETRY: ${String(data.message)}`);
        }

        if (data.type === 'done') {
          liveTaskProgress = 100;
          liveTaskPhase = 'done';
          pushLiveLog('Compression complete');
          closeLiveTaskStream();
        }

        if (data.type === 'error') {
          liveTaskPhase = 'failed';
          pushLiveLog(`ERROR: ${String(data.message || 'Unknown error')}`);
          closeLiveTaskStream();
        }

        if (data.type === 'canceled') {
          liveTaskPhase = 'canceled';
          pushLiveLog('Task canceled');
          closeLiveTaskStream();
        }
      } catch {
        // Ignore malformed SSE frames.
      }
    };

    es.onerror = () => {
      pushLiveLog('Progress stream reconnecting...');
    };
  }

  function applySelection(rawFiles: File[], append = false) {
    const videos: File[] = [];
    let rejected = 0;

    for (const f of rawFiles) {
      if (isVideoFile(f)) videos.push(f);
      else rejected += 1;
    }

    if (append && selectedFiles.length > 0) {
      const seen = new Set(selectedFiles.map(fileKey));
      const added: File[] = [];
      for (const f of videos) {
        const key = fileKey(f);
        if (!seen.has(key)) {
          seen.add(key);
          added.push(f);
        }
      }
      selectedFiles = [...selectedFiles, ...added];
      errorText = '';
      if (added.length > 0) {
        selectionNotice = `Added ${added.length} video file(s) (${selectedFiles.length} total)${rejected ? `, skipped ${rejected} non-video file(s)` : ''}.`;
      } else if (rejected > 0) {
        selectionNotice = `Skipped ${rejected} non-video file(s).`;
      }
      return;
    }

    selectedFiles = videos;
    uploadProgress = 0;
    uploadLoadedBytes = 0;
    uploadTotalBytes = 0;
    uploadSpeedBps = null;
    uploadEtaSec = null;
    uploadCurrentFileIndex = 0;
    uploadCurrentFileProgress = 0;

    if (videos.length === 0) {
      selectionNotice = '';
      errorText = rawFiles.length > 0
        ? 'No supported video files were detected. MP4 and common video formats are supported.'
        : 'No files selected.';
      return;
    }

    errorText = '';
    selectionNotice = `Selected ${videos.length} video file(s)${rejected ? `, skipped ${rejected} non-video file(s)` : ''}.`;
  }

  function removeFileAt(index: number) {
    selectedFiles = selectedFiles.filter((_, i) => i !== index);
    if (selectedFiles.length === 0) {
      selectionNotice = '';
      try { if (filesInput) filesInput.value = ''; } catch {}
    } else {
      selectionNotice = `${selectedFiles.length} video file(s) ready.`;
    }
  }

  function updateUploadFileProgress(loadedBytes: number) {
    uploadLoadedBytes = Math.max(0, loadedBytes);
    if (!selectedFiles.length) {
      uploadCurrentFileIndex = 0;
      uploadCurrentFileProgress = 0;
      return;
    }

    let acc = 0;
    for (let i = 0; i < selectedFiles.length; i += 1) {
      const fileSize = Math.max(1, selectedFiles[i].size || 1);
      const next = acc + fileSize;
      if (loadedBytes <= next || i === selectedFiles.length - 1) {
        uploadCurrentFileIndex = i + 1;
        const loadedWithin = Math.max(0, Math.min(fileSize, loadedBytes - acc));
        uploadCurrentFileProgress = Math.max(0, Math.min(100, (loadedWithin / fileSize) * 100));
        return;
      }
      acc = next;
    }
  }

  function onFilesPicked(e: Event) {
    const input = e.target as HTMLInputElement;
    const rawFiles = Array.from(input.files || []);
    if (rawFiles.length > 0) {
      applySelection(rawFiles, selectedFiles.length > 0);
    }
    try { input.value = ''; } catch {}
  }

  function onDropFiles(e: DragEvent) {
    e.preventDefault();
    isDragActive = false;
    const rawFiles = Array.from(e.dataTransfer?.files || []);
    if (rawFiles.length > 0) {
      applySelection(rawFiles, selectedFiles.length > 0);
    }
  }

  function onDragOverFiles(e: DragEvent) {
    e.preventDefault();
    isDragActive = true;
  }

  function onDragLeaveFiles(e: DragEvent) {
    e.preventDefault();
    isDragActive = false;
  }

  function openFilesPicker() {
    try { filesInput?.click(); } catch {}
  }

  function abortActiveUpload() {
    if (uploadAbortController) {
      try { uploadAbortController.abort(); } catch {}
      uploadAbortController = null;
    }
  }

  function clearSelectedFiles() {
    abortActiveUpload();
    selectedFiles = [];
    selectionNotice = '';
    uploadProgress = 0;
    uploadLoadedBytes = 0;
    uploadTotalBytes = 0;
    uploadSpeedBps = null;
    uploadEtaSec = null;
    uploadCurrentFileIndex = 0;
    uploadCurrentFileProgress = 0;
    errorText = '';
    try { if (filesInput) filesInput.value = ''; } catch {}
  }

  function stopPolling() {
    poller?.stop();
    poller = null;
  }

  function isBatchTerminal(state?: string): boolean {
    return state === 'completed' || state === 'completed_with_errors' || state === 'failed';
  }

  function dismissBatch() {
    stopPolling();
    closeLiveTaskStream();
    batchId = null;
    batchStatus = null;
    liveTaskId = null;
    liveTaskFile = null;
    liveTaskLogs = [];
    try { localStorage.removeItem(ACTIVE_BATCH_KEY); } catch {}
  }

  function syncLiveTaskFromBatch(status: BatchStatus) {
    const runningItem = status.items.find((item) => item.state === 'running');
    if (!runningItem) {
      if (isBatchTerminal(status.state)) {
        closeLiveTaskStream();
      }
      return;
    }

    if (liveTaskId !== runningItem.task_id || !liveTaskStream) {
      attachLiveTaskStream(runningItem.task_id, runningItem.original_filename);
    }

    liveTaskFile = runningItem.original_filename;
    liveTaskPhase = runningItem.state;
    liveTaskProgress = Math.max(0, Math.min(100, Number(runningItem.progress || 0)));
  }

  function startPolling() {
    if (poller) return;
    poller = createVisibilityPoller(refreshBatchStatus, {
      intervalMs: 2000,
      runImmediately: false,
    });
    poller.start();
  }

  async function refreshBatchStatus() {
    if (!batchId) return;
    try {
      const status = await getBatchStatus(batchId);
      batchStatus = status;
      syncLiveTaskFromBatch(status);

      if (isBatchTerminal(status?.state)) {
        stopPolling();
        closeLiveTaskStream();
        return;
      }
      startPolling();
    } catch (e: any) {
      const msg = String(e?.message || '');
      if (msg.toLowerCase().includes('batch not found') || msg.toLowerCase().includes('404')) {
        dismissBatch();
      }
    }
  }

  async function cancelBatchItem(taskId: string) {
    if (cancellingItems.has(taskId)) return;
    cancellingItems.add(taskId);
    cancellingItems = new Set(cancellingItems);
    try {
      await cancelJob(taskId);
      await refreshBatchStatus();
    } catch (e: any) {
      errorText = `Failed to cancel item: ${e?.message || e}`;
    } finally {
      cancellingItems.delete(taskId);
      cancellingItems = new Set(cancellingItems);
    }
  }

  async function cancelEntireBatch() {
    if (!batchStatus || isCancellingBatch) return;
    const targets = batchStatus.items.filter((i) => i.state === 'queued' || i.state === 'running');
    if (targets.length === 0) return;
    if (!confirm(`Cancel ${targets.length} remaining item(s) in this batch?`)) return;
    isCancellingBatch = true;
    errorText = '';
    try {
      await Promise.allSettled(targets.map((item) => cancelJob(item.task_id)));
      await refreshBatchStatus();
    } catch (e: any) {
      errorText = `Failed to cancel batch: ${e?.message || e}`;
    } finally {
      isCancellingBatch = false;
    }
  }

  async function startBatchCompression() {
    if (isUploading || selectedFiles.length === 0) return;

    abortActiveUpload();
    const controller = new AbortController();
    uploadAbortController = controller;

    errorText = '';
    selectionNotice = '';
    isUploading = true;
    isAnalyzingBatch = false;
    uploadProgress = 0;
    uploadLoadedBytes = 0;
    uploadTotalBytes = 0;
    uploadSpeedBps = null;
    uploadEtaSec = null;
    uploadCurrentFileIndex = 0;
    uploadCurrentFileProgress = 0;

    closeLiveTaskStream();
    liveTaskId = null;
    liveTaskFile = null;
    liveTaskProgress = 0;
    liveTaskPhase = null;
    liveTaskSpeedX = null;
    liveTaskEtaLabel = null;
    liveTaskDecodeMethod = null;
    liveTaskEncodeMethod = null;
    liveTaskLogs = [];

    try {
      const resolvedMaxWidth = audioOnly ? undefined : ((autoResolution || explicitHeight) ? undefined : (maxWidth || undefined));
      const resolvedMaxHeight = audioOnly ? undefined : ((autoResolution && !explicitHeight) ? undefined : (explicitHeight || maxHeight || undefined));
      const payload = {
        target_size_mb: targetMB,
        target_video_bitrate_kbps: targetMode === 'bitrate' ? targetVideoKbps : undefined,
        video_codec: videoCodec,
        audio_codec: audioCodec,
        audio_bitrate_kbps: audioKbps,
        preset,
        container,
        tune,
        max_width: resolvedMaxWidth,
        max_height: resolvedMaxHeight,
        start_time: startTime.trim() || undefined,
        end_time: endTime.trim() || undefined,
        force_hw_decode: preferHwDecode,
        fast_mp4_finalize: fastMp4Finalize,
        auto_resolution: autoResolution,
        min_auto_resolution: minAutoHeight,
        target_resolution: explicitHeight || undefined,
        audio_only: audioOnly,
        max_output_fps: maxFpsCap === '' ? undefined : Number(maxFpsCap),
      };

      const result = await uploadBatchWithProgress(selectedFiles, payload, {
        signal: controller.signal,
        onProgress: (pct: number, loadedBytes: number, totalBytes: number, stats?: UploadProgressStats) => {
          uploadProgress = pct;
          uploadTotalBytes = Math.max(0, totalBytes || 0);
          uploadSpeedBps = stats?.speedBytesPerSec ?? null;
          uploadEtaSec = stats?.etaSeconds ?? null;
          updateUploadFileProgress(loadedBytes || 0);
        },
        onUploadComplete: () => {
          uploadProgress = 100;
          uploadEtaSec = null;
          isAnalyzingBatch = true;
        },
      });

      batchId = result.batch_id;
      try { localStorage.setItem(ACTIVE_BATCH_KEY, result.batch_id); } catch {}
      await refreshBatchStatus();
      startPolling();
    } catch (e: any) {
      if (e?.name === 'AbortError') {
        selectionNotice = 'Batch upload canceled.';
      } else {
        errorText = e?.message || 'Batch upload failed';
      }
    } finally {
      if (uploadAbortController === controller) uploadAbortController = null;
      isUploading = false;
      isAnalyzingBatch = false;
    }
  }

  async function downloadBatchZip() {
    if (!batchId || isDownloadingZip) return;
    isDownloadingZip = true;
    try {
      await downloadFile(batchZipDownloadUrl(batchId), `8mblocal_batch_${batchId.slice(0, 8)}.zip`);
      errorText = '';
    } catch (err: any) {
      errorText = err?.message || 'Batch ZIP download failed. Try again.';
    } finally {
      isDownloadingZip = false;
    }
  }

  onMount(async () => {
    // Hydrate saved FPS cap FIRST before any preset applies or writes happen
    let hasSavedFps = false;
    try {
      const parsedFps = parseStoredFpsCap(localStorage.getItem('maxOutputFpsCap'));
      if (parsedFps !== null) {
        maxFpsCap = parsedFps;
        hasSavedFps = true;
      }
    } catch {}
    prefsHydrated = true;

    const stagedFiles = takePendingBatchFiles();
    if (stagedFiles.length > 0) {
      applySelection(stagedFiles);
      selectionNotice = `Switched to Batch automatically for ${stagedFiles.length} selected files.`;
    }

    // Start restoring tracked batch immediately in parallel
    try {
      const tracked = localStorage.getItem(ACTIVE_BATCH_KEY);
      if (tracked) {
        batchId = tracked;
        void refreshBatchStatus();
      }
    } catch {}

    const [presetsR, codecsR, sbR, ppR] = await Promise.allSettled([
      apiFetch('/api/settings/presets'),
      getAvailableCodecs(),
      getSizeButtons(),
      getPresetProfiles(),
    ]);

    if (presetsR.status === 'fulfilled' && presetsR.value.ok) {
      try {
        const presets = await presetsR.value.json();
        targetMB = Number(presets.target_mb || targetMB);
        videoCodec = String(presets.video_codec || videoCodec);
        audioCodec = String(presets.audio_codec || audioCodec) as 'libopus' | 'aac' | 'none';
        audioKbps = Number(presets.audio_kbps || audioKbps);
        preset = String(presets.preset || preset) as 'p1'|'p2'|'p3'|'p4'|'p5'|'p6'|'p7'|'extraquality';
        container = String(presets.container || container) as 'mp4' | 'mkv';
        tune = String(presets.tune || tune) as 'hq' | 'll' | 'ull' | 'lossless';
      } catch {}
    }

    if (codecsR.status === 'fulfilled') {
      const codecList = buildCodecList(codecsR.value);
      availableCodecs = codecList.length > 0 ? codecList : availableCodecOptions(['libx264', 'libx265']);
    } else {
      availableCodecs = availableCodecOptions(['libx264', 'libx265']);
    }
    ensureSelectedCodec();

    if (sbR.status === 'fulfilled' && sbR.value?.buttons?.length) {
      sizeButtons = sbR.value.buttons;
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
      if (selectedPreset) {
        applyPreset(selectedPreset, { preserveUserFps: hasSavedFps });
      }
    }
  });

  onDestroy(() => {
    abortActiveUpload();
    stopPolling();
    closeLiveTaskStream();
  });

  $: if (prefsHydrated) {
    try {
      localStorage.setItem('maxOutputFpsCap', maxFpsCap);
    } catch {}
  }

  $: hasActiveBatchItems = !!batchStatus && batchStatus.items.some((i) => i.state === 'queued' || i.state === 'running');
</script>

<svelte:head>
  <title>Batch Upload - 8mb.local</title>
</svelte:head>

<div class="max-w-5xl mx-auto space-y-6">
  <div class="flex items-center justify-between gap-4 flex-wrap">
    <div>
      <h1 class="page-title">Batch Upload</h1>
      <p class="text-sm text-gray-400 mt-0.5">Select multiple videos, choose a preset, and process them in parallel when capacity allows.</p>
    </div>
  </div>

  <div class="card space-y-4">
    <div class="flex items-center justify-between gap-2 flex-wrap">
      <h2 class="section-title">1) Select Files</h2>
      {#if selectedCount > 0}
        <button class="btn-secondary text-xs py-1 px-2.5" type="button" on:click={clearSelectedFiles}>
          {isUploading ? 'Cancel & Clear' : 'Clear All'}
        </button>
      {/if}
    </div>

    <div
      class={`group border-2 border-dashed rounded-xl p-8 text-center transition-all duration-200 motion-reduce:transition-none ${
        isDragActive
          ? 'border-indigo-400 bg-indigo-950/35 shadow-[0_0_28px_-6px_rgba(99,102,241,0.5)]'
          : 'border-gray-700/90 bg-gray-950/45 hover:border-indigo-500/60 hover:bg-indigo-950/15'
      }`}
      role="region"
      aria-label="Batch video upload drop zone"
      on:drop={onDropFiles}
      on:dragover={onDragOverFiles}
      on:dragleave={onDragLeaveFiles}
    >
      <div class="mx-auto mb-3 flex h-12 w-12 items-center justify-center rounded-2xl bg-indigo-500/10 border border-indigo-500/25 text-indigo-300 transition-transform duration-200 group-hover:scale-105 motion-reduce:transition-none" aria-hidden="true">
        <svg viewBox="0 0 24 24" class="h-6 w-6" fill="none" stroke="currentColor" stroke-width="1.8" stroke-linecap="round" stroke-linejoin="round">
          <path d="M12 16V4m0 0-4 4m4-4 4 4" />
          <path d="M4 16v2.5A1.5 1.5 0 0 0 5.5 20h13a1.5 1.5 0 0 0 1.5-1.5V16" />
        </svg>
      </div>
      <p class="mb-1 text-gray-100 font-semibold">Drag &amp; drop videos here</p>
      <p class="text-xs text-gray-400 mb-4">Drop more files anytime to append to the list</p>
      <input
        id="batch-files-input"
        bind:this={filesInput}
        class="hidden"
        type="file"
        multiple
        accept={VIDEO_ACCEPT}
        on:change={onFilesPicked}
      />
      <button class="btn-primary text-sm" type="button" on:click={openFilesPicker}>
        {selectedCount > 0 ? 'Add More Videos' : 'Choose Files'}
      </button>
    </div>

    {#if selectedCount > 0}
      <div class="space-y-2">
        <div class="flex items-center justify-between text-xs text-gray-400">
          <span>{selectedCount} file(s) queued for upload</span>
          <span class="tabular-nums">Total: {formatSize(selectedSizeBytes)}</span>
        </div>
        <ul class="max-h-56 overflow-y-auto divide-y divide-gray-800/80 rounded-xl border border-gray-800/80 bg-gray-950/50">
          {#each selectedFiles as f, i (fileKey(f))}
            <li class="flex items-center justify-between gap-3 px-3 py-2 text-sm">
              <div class="min-w-0 flex-1">
                <p class="truncate text-gray-200" title={f.name}>{f.name}</p>
                <p class="text-xs text-gray-400 tabular-nums">{formatSize(f.size)}</p>
              </div>
              <button
                type="button"
                class="btn-secondary text-xs py-1 px-2 shrink-0"
                aria-label={`Remove ${f.name}`}
                disabled={isUploading}
                on:click={() => removeFileAt(i)}
              >
                Remove
              </button>
            </li>
          {/each}
        </ul>
      </div>
    {/if}

    {#if selectionNotice}
      <p class="text-xs text-emerald-300" role="status">{selectionNotice}</p>
    {/if}
    {#if errorText}
      <p class="text-sm text-red-300 bg-red-950/40 border border-red-600/40 rounded-lg px-3 py-2" role="alert">{errorText}</p>
    {/if}
  </div>

  <div class="card space-y-4">
    <h2 class="section-title">2) Compression Settings</h2>

    <div class="flex flex-wrap gap-4 text-sm items-center">
      <label class="flex items-center gap-2 cursor-pointer">
        <input type="radio" name="batchTargetMode" value="size" bind:group={targetMode} disabled={audioOnly} />
        Target file size
      </label>
      <label class="flex items-center gap-2 cursor-pointer">
        <input type="radio" name="batchTargetMode" value="bitrate" bind:group={targetMode} disabled={audioOnly} />
        Target video bitrate
      </label>
    </div>

    {#if targetMode === 'size'}
      <div class="flex flex-wrap gap-2">
        {#each sizeButtons as b}
          {@const isActiveSize = Number(targetMB) === Number(b)}
          <button
            class={`inline-flex items-center justify-center rounded-full px-3.5 py-1.5 text-sm font-medium tabular-nums transition-all motion-reduce:transition-none ${
              isActiveSize
                ? 'bg-indigo-600 text-white border border-indigo-400/70 ring-2 ring-indigo-500/40 shadow-sm shadow-indigo-950/60'
                : 'bg-gray-800/80 text-gray-200 border border-gray-700/80 hover:bg-gray-700/90 hover:border-gray-600 hover:text-white active:scale-95'
            }`}
            type="button"
            aria-pressed={isActiveSize}
            on:click={() => setPresetMB(Number(b))}
          >
            {b} MB
          </button>
        {/each}
      </div>
    {/if}

    {#if presetProfiles.length > 0}
      <label class="block text-sm">
        <span class="block mb-1 text-gray-300">Preset profile</span>
        <select class="input w-full" bind:value={selectedPreset} on:change={(e:any) => applyPreset(e.target.value)}>
          {#each presetProfiles as p}
            <option value={p.name}>{p.name}</option>
          {/each}
        </select>
      </label>
    {/if}

    <div class="grid md:grid-cols-2 gap-3">
      <div class="space-y-2">
        {#if targetMode === 'size'}
          <label class="block text-sm">
            <span class="block mb-1 text-gray-300">Target size (MB)</span>
            <input class="input w-full" type="number" min="1" max="51200" step="any" bind:value={targetMB} disabled={audioOnly} />
          </label>
        {:else}
          <label class="block text-sm">
            <span class="block mb-1 text-gray-300">Video bitrate (kbps)</span>
            <input class="input w-full" type="number" min="50" max="200000" step="50" bind:value={targetVideoKbps} disabled={audioOnly} />
          </label>
          <label class="block text-sm">
            <span class="block mb-1 text-gray-300">Queue label (MB)</span>
            <input class="input w-full" type="number" min="1" max="51200" step="any" bind:value={targetMB} disabled={audioOnly} />
            <span class="block mt-1 text-xs text-gray-400">Shown in the job queue only; encoding uses the bitrate above.</span>
          </label>
        {/if}
      </div>
      <label class="block text-sm">
        <span class="block mb-1 text-gray-300">Encoder preset (speed ↔ quality)</span>
        <select class="input w-full" bind:value={preset} title="Encoder effort at your target size or bitrate; independent of NVENC tuning.">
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
          <span class="block mt-1 text-xs text-amber-200 rounded border border-amber-700/40 bg-amber-950/35 px-2 py-1.5">
            Extra Quality needs CQ mode; with <strong>fixed video bitrate</strong> the job uses <strong>P6</strong> instead.
          </span>
        {:else if preset === 'extraquality'}
          <span class="block mt-1 text-xs text-sky-100 rounded border border-sky-800/50 bg-sky-950/30 px-2 py-1.5">
            <strong>Extra Quality</strong> = constant quality (CRF/CQ): output size is not guaranteed vs your target MB.
          </span>
        {:else}
          <span class="block mt-1 text-xs text-gray-400">P1 = fastest; P7 = slower toward your target. Independent of NVENC tuning.</span>
        {/if}
      </label>
    </div>

    <div class="grid md:grid-cols-2 gap-3">
      <label class="block text-sm">
        <span class="block mb-1 text-gray-300">Video codec</span>
        <select id="batch-video-codec" class="input w-full" bind:value={videoCodec}>
          {#if groupedCodecs.length === 0}
            <option value={videoCodec}>{videoCodec}</option>
          {:else}
            {#each groupedCodecs as group}
              <optgroup label={group.label}>
                {#each group.options as codec}
                  <option value={codec.value}>{getCodecIcon(codec.group)} {codec.label}</option>
                {/each}
              </optgroup>
            {/each}
          {/if}
        </select>
      </label>
      <div class="block text-sm">
        <span class="block mb-1 text-gray-300">NVENC tuning <span class="text-xs text-gray-400">(NVIDIA only)</span></span>
        {#if nvencTuneApplies}
          <select class="input w-full" bind:value={tune} title="NVENC: quality vs latency; separate from P-preset.">
            <option value="hq">High quality (files)</option>
            <option value="ll">Low latency</option>
            <option value="ull">Ultra-low latency</option>
            <option value="lossless">Lossless</option>
          </select>
          <span class="block mt-1 text-xs text-gray-400">For typical batches, use High quality.</span>
        {:else}
          <p class="text-xs text-gray-400 rounded-lg border border-gray-800/80 bg-gray-950/40 px-3 py-2">Not used for this codec — encoder preset above applies.</p>
        {/if}
      </div>
    </div>

    <label class="flex items-center gap-2 text-sm cursor-pointer">
      <input type="checkbox" bind:checked={audioOnly} />
      <span>Extract audio only (.m4a)</span>
    </label>

    {#if container === 'mp4' && audioCodec === 'libopus' && !audioOnly}
      <p class="text-xs text-amber-300">MP4 does not support Opus; audio will be encoded as AAC automatically.</p>
    {/if}

    <details>
      <summary class="cursor-pointer text-sm text-gray-300 hover:text-white">Advanced options</summary>
      <div class="mt-4 space-y-3">
        <div class="grid md:grid-cols-3 gap-3">
          <label class="block text-sm">
            <span class="block mb-1 text-gray-300">Audio codec</span>
            <select class="input w-full" bind:value={audioCodec} disabled={audioOnly}>
              <option value="libopus">Opus</option>
              <option value="aac">AAC</option>
              <option value="none">None</option>
            </select>
          </label>
          <label class="block text-sm">
            <span class="block mb-1 text-gray-300">Audio kbps</span>
            <input class="input w-full" type="number" min="32" step="1" bind:value={audioKbps} disabled={audioOnly || audioCodec === 'none'} />
          </label>
          <label class="block text-sm">
            <span class="block mb-1 text-gray-300">Container</span>
            <select class="input w-full" bind:value={container} disabled={audioOnly}>
              <option value="mp4">MP4</option>
              <option value="mkv">MKV</option>
            </select>
          </label>
        </div>

        <div class="grid md:grid-cols-2 gap-3">
          <label class="flex items-center gap-2 text-sm cursor-pointer">
            <input type="checkbox" bind:checked={preferHwDecode} />
            <span>Prefer hardware decoding</span>
          </label>
          <label class="flex items-center gap-2 text-sm cursor-pointer">
            <input type="checkbox" bind:checked={fastMp4Finalize} />
            <span>Fast MP4 finalize</span>
          </label>
        </div>

        <div class="grid md:grid-cols-3 gap-3 items-end">
          <label class="flex items-center gap-2 text-sm cursor-pointer">
            <input type="checkbox" bind:checked={autoResolution} disabled={audioOnly} />
            <span>Auto resolution</span>
          </label>

          <label class="block text-sm">
            <span class="block mb-1 text-gray-300">Minimum auto resolution</span>
            <select class="input w-full" bind:value={minAutoHeight} disabled={audioOnly || !autoResolution}>
              <option value={240}>240p</option>
              <option value={360}>360p</option>
              <option value={480}>480p</option>
              <option value={720}>720p</option>
            </select>
          </label>

          <label class="block text-sm">
            <span class="block mb-1 text-gray-300">Explicit resolution</span>
            <select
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
          </label>
        </div>

        <div class="grid md:grid-cols-4 gap-3">
          <label class="block text-sm">
            <span class="block mb-1 text-gray-300">Max Width (px)</span>
            <input class="input w-full" type="number" bind:value={maxWidth} placeholder="Original" min="1" disabled={audioOnly || autoResolution || !!explicitHeight} />
          </label>
          <label class="block text-sm">
            <span class="block mb-1 text-gray-300">Max Height (px)</span>
            <input class="input w-full" type="number" bind:value={maxHeight} placeholder="Original" min="1" disabled={audioOnly || autoResolution || !!explicitHeight} />
          </label>
          <label class="block text-sm">
            <span class="block mb-1 text-gray-300">Max frame rate</span>
            <select class="input w-full" bind:value={maxFpsCap} disabled={audioOnly}>
              <option value="">Same as input (default)</option>
              {#each FPS_CAP_VALUES as v}
                <option value={v}>{v} fps (cap)</option>
              {/each}
            </select>
          </label>
          <label class="block text-sm">
            <span class="block mb-1 text-gray-300">Start Time</span>
            <input class="input w-full" type="text" bind:value={startTime} placeholder="0 or 00:00:00" disabled={audioOnly} />
          </label>
          <label class="block text-sm">
            <span class="block mb-1 text-gray-300">End Time</span>
            <input class="input w-full" type="text" bind:value={endTime} placeholder="Full duration" disabled={audioOnly} />
          </label>
        </div>
      </div>
    </details>

    <div class="flex items-center gap-3 flex-wrap pt-2">
      <button
        class="btn-primary"
        disabled={selectedCount === 0 || isUploading}
        on:click={startBatchCompression}
      >
        {#if isUploading}
          {isAnalyzingBatch ? 'Analyzing with ffprobe…' : `Uploading… ${uploadProgress}%`}
        {:else}
          Start Batch Compression ({selectedCount})
        {/if}
      </button>
      {#if isUploading}
        <button class="btn-danger text-sm" type="button" on:click={abortActiveUpload}>Cancel Upload</button>
        <div class="text-sm text-gray-300 tabular-nums">
          {#if isAnalyzingBatch}
            Upload complete; analyzing on server…
          {:else}
            {uploadProgress}%
            {#if uploadSpeedBps} · {(uploadSpeedBps / (1024 * 1024)).toFixed(1)} MB/s{/if}
            {#if uploadEtaSec} · ~{formatEta(uploadEtaSec)} left{/if}
            {#if uploadCurrentFileIndex > 0}
              <span class="text-xs text-gray-400 ml-1">
                (File {uploadCurrentFileIndex}/{selectedCount} · {uploadCurrentFileProgress.toFixed(0)}%)
              </span>
            {/if}
          {/if}
        </div>
      {/if}
    </div>

    {#if isUploading}
      <div
        class="w-full h-2 bg-gray-800/90 rounded-full overflow-hidden"
        role="progressbar"
        aria-label="Batch upload progress"
        aria-valuenow={uploadProgress}
        aria-valuemin="0"
        aria-valuemax="100"
      >
        <div class="h-2 bg-gradient-to-r from-indigo-500 to-sky-400 transition-[width] duration-200 motion-reduce:transition-none" style={`width:${uploadProgress}%`}></div>
      </div>
      {#if uploadTotalBytes > 0}
        <p class="text-xs text-gray-400 tabular-nums">
          Uploaded {formatSize(uploadLoadedBytes)} / {formatSize(uploadTotalBytes)}
        </p>
      {/if}
    {/if}
  </div>

  {#if liveTaskId || liveTaskLogs.length > 0}
    <div class="card space-y-4">
      <div class="flex items-center justify-between gap-2 flex-wrap">
        <div>
          <h2 class="section-title">3) Live Job Progress</h2>
          {#if liveTaskFile}
            <p class="text-sm text-gray-400">{liveTaskFile}</p>
          {/if}
        </div>
        {#if liveTaskId}
          <p class="text-xs text-gray-400 font-mono">Task: {liveTaskId}</p>
        {/if}
      </div>

      <div class="flex items-center justify-between text-sm">
        <span>{stateLabel(liveTaskPhase || 'running')}</span>
        <span class="tabular-nums">{liveTaskProgress.toFixed(1)}%</span>
      </div>
      <div
        class="w-full h-2 bg-gray-800/90 rounded-full overflow-hidden"
        role="progressbar"
        aria-label="Active batch item progress"
        aria-valuenow={Math.round(liveTaskProgress)}
        aria-valuemin="0"
        aria-valuemax="100"
      >
        <div class="h-2 bg-gradient-to-r from-indigo-500 to-sky-400 transition-[width] duration-300 motion-reduce:transition-none" style={`width:${Math.max(0, Math.min(100, liveTaskProgress))}%`}></div>
      </div>

      <div class="grid grid-cols-2 md:grid-cols-4 gap-2 text-xs">
        <div class="inner-box px-3 py-2">Phase: {liveTaskPhase || 'encoding'}</div>
        <div class="inner-box px-3 py-2 tabular-nums">Speed: {liveTaskSpeedX ? `${liveTaskSpeedX.toFixed(2)}x` : 'n/a'}</div>
        <div class="inner-box px-3 py-2 tabular-nums">ETA: {liveTaskEtaLabel || 'n/a'}</div>
        <div class="inner-box px-3 py-2 truncate">Pipeline: {liveTaskDecodeMethod || '?'} → {liveTaskEncodeMethod || '?'}</div>
      </div>

      <div class="inner-box p-3 max-h-56 overflow-auto bg-gray-950/70">
        {#if liveTaskLogs.length === 0}
          <p class="text-xs text-gray-400">Waiting for detailed logs…</p>
        {:else}
          <ul class="space-y-1 text-xs font-mono text-gray-300">
            {#each liveTaskLogs as line, idx (`${idx}:${line}`)}
              <li>{line}</li>
            {/each}
          </ul>
        {/if}
      </div>
    </div>
  {/if}

  {#if batchStatus}
    <div class="card space-y-4">
      <div class="flex items-center justify-between gap-2 flex-wrap">
        <div>
          <h2 class="section-title">4) Batch Progress</h2>
          <p class="text-xs text-gray-400 font-mono">Batch ID: {batchStatus.batch_id}</p>
        </div>
        <div class="text-right">
          <div class="text-sm">State: <span class={`badge ml-1 ${stateBadgeClass(batchStatus.state)}`}>{stateLabel(batchStatus.state)}</span></div>
          <div class="text-xs text-gray-400 tabular-nums mt-1">Overall: {batchStatus.overall_progress.toFixed(1)}%</div>
        </div>
      </div>

      <div
        class="w-full h-2.5 bg-gray-800/90 rounded-full overflow-hidden"
        role="progressbar"
        aria-label="Overall batch progress"
        aria-valuenow={Math.round(batchStatus.overall_progress)}
        aria-valuemin="0"
        aria-valuemax="100"
      >
        <div class="h-2.5 bg-emerald-500 transition-[width] duration-300 motion-reduce:transition-none" style={`width:${Math.max(0, Math.min(100, batchStatus.overall_progress))}%`}></div>
      </div>

      <div class="grid grid-cols-2 md:grid-cols-4 gap-3 text-sm">
        <div class="inner-box p-3 tabular-nums"><span class="text-gray-400">Queued:</span> <span class="font-semibold text-amber-300">{batchStatus.queued_count}</span></div>
        <div class="inner-box p-3 tabular-nums"><span class="text-gray-400">Running:</span> <span class="font-semibold text-sky-300">{batchStatus.running_count}</span></div>
        <div class="inner-box p-3 tabular-nums"><span class="text-gray-400">Completed:</span> <span class="font-semibold text-emerald-300">{batchStatus.completed_count}</span></div>
        <div class="inner-box p-3 tabular-nums"><span class="text-gray-400">Failed:</span> <span class="font-semibold text-red-300">{batchStatus.failed_count}</span></div>
      </div>

      <div class="flex gap-2 flex-wrap">
        <button
          class="btn-primary text-sm"
          disabled={batchStatus.completed_count === 0 || isDownloadingZip}
          on:click={downloadBatchZip}
        >
          {isDownloadingZip ? 'Preparing ZIP…' : 'Download ZIP'}
        </button>
        <button class="btn-secondary text-sm" on:click={refreshBatchStatus}>Refresh</button>
        {#if hasActiveBatchItems}
          <button class="btn-danger text-sm" disabled={isCancellingBatch} on:click={cancelEntireBatch}>
            {isCancellingBatch ? 'Canceling Batch…' : 'Cancel Batch'}
          </button>
        {/if}
        {#if isBatchTerminal(batchStatus.state)}
          <button class="btn-secondary text-sm" on:click={dismissBatch}>Dismiss Completed Batch</button>
        {/if}
      </div>

      <div class="overflow-x-auto rounded-xl border border-gray-800/80 bg-gray-950/40">
        <table class="w-full text-sm">
          <thead class="table-head">
            <tr>
              <th class="text-left p-3">#</th>
              <th class="text-left p-3">File</th>
              <th class="text-left p-3">State</th>
              <th class="text-left p-3">Progress</th>
              <th class="text-left p-3">Action</th>
            </tr>
          </thead>
          <tbody class="divide-y divide-gray-800/80">
            {#each batchStatus.items as item (item.task_id)}
              <tr class="hover:bg-white/[0.02] transition-colors">
                <td class="p-3 tabular-nums text-gray-400">{item.index + 1}</td>
                <td class="p-3 max-w-lg truncate text-gray-100" title={item.original_filename}>{item.original_filename}</td>
                <td class="p-3">
                  <span class={`badge ${stateBadgeClass(item.state)}`}>{stateLabel(item.state)}</span>
                  {#if item.error}
                    <div class="text-xs text-red-400 mt-1" title={item.error}>{item.error}</div>
                  {/if}
                </td>
                <td class="p-3 min-w-40">
                  <div class="text-xs text-gray-300 mb-1 tabular-nums">{item.progress.toFixed(1)}%</div>
                  <div
                    class="h-2 bg-gray-800/90 rounded-full overflow-hidden"
                    role="progressbar"
                    aria-label={`Progress for ${item.original_filename}`}
                    aria-valuenow={Math.round(Math.max(0, Math.min(100, item.progress)))}
                    aria-valuemin="0"
                    aria-valuemax="100"
                  >
                    <div class="h-2 bg-gradient-to-r from-indigo-500 to-sky-400 transition-[width] duration-300 motion-reduce:transition-none" style={`width:${Math.max(0, Math.min(100, item.progress))}%`}></div>
                  </div>
                </td>
                <td class="p-3">
                  {#if item.state === 'completed'}
                    <button
                      class="text-indigo-400 hover:text-indigo-300 underline text-sm"
                      on:click={async () => {
                        try {
                          await downloadFile(downloadUrl(item.task_id), item.output_filename);
                        } catch (err: any) {
                          errorText = err?.message || 'Download failed. Try again.';
                        }
                      }}
                    >
                      Download
                    </button>
                  {:else if item.state === 'queued' || item.state === 'running'}
                    <button
                      class="text-red-400 hover:text-red-300 underline text-sm disabled:opacity-50"
                      disabled={cancellingItems.has(item.task_id)}
                      on:click={() => cancelBatchItem(item.task_id)}
                    >
                      {cancellingItems.has(item.task_id) ? 'Canceling…' : 'Cancel'}
                    </button>
                  {:else}
                    <span class="text-gray-400">—</span>
                  {/if}
                </td>
              </tr>
            {/each}
          </tbody>
        </table>
      </div>
    </div>
  {/if}
</div>
