import { env } from '$env/dynamic/public';
import type { BatchUploadPayload } from './types';

export type { BatchUploadPayload };

// Re-export SSE helpers so existing imports from '$lib/api' keep working.
export { openProgressStream } from './sse';

// Prefer same-origin when PUBLIC_BACKEND_URL is empty or unset (for baked SPA inside the container)
const RAW = (env.PUBLIC_BACKEND_URL as string | undefined) || '';
const BACKEND = RAW && RAW.trim() !== '' ? RAW.replace(/\/$/, '') : '';

/** Build a backend API URL respecting PUBLIC_BACKEND_URL. */
export function apiUrl(path: string): string {
  if (!path) return BACKEND;
  if (/^https?:\/\//i.test(path)) return path;
  const normalized = path.startsWith('/') ? path : `/${path}`;
  return `${BACKEND}${normalized}`;
}

/** Fetch wrapper that automatically prefixes API paths with PUBLIC_BACKEND_URL. */
export function apiFetch(path: string, init?: RequestInit): Promise<Response> {
  return fetch(apiUrl(path), init);
}

/** Parse FastAPI string detail, 422 validation arrays, or non-JSON proxy HTML into readable text. */
export function extractApiError(rawBody: string | unknown, status?: number): string {
  const fallback = status ? `Request failed (HTTP ${status})` : 'Request failed';
  if (rawBody === null || rawBody === undefined) return fallback;

  const formatParsed = (parsed: any): string | null => {
    if (!parsed || typeof parsed !== 'object') return null;
    if (typeof parsed.detail === 'string' && parsed.detail.trim()) return parsed.detail.trim();
    if (Array.isArray(parsed.detail) && parsed.detail.length > 0) {
      const parts = parsed.detail.map((item: any) => {
        if (typeof item === 'string') return item;
        const loc = Array.isArray(item?.loc)
          ? item.loc.filter((seg: unknown) => seg !== 'body' && seg !== 'query').join('.')
          : '';
        const msg = item?.msg || JSON.stringify(item);
        return loc ? `${loc}: ${msg}` : String(msg);
      });
      return parts.join('; ');
    }
    if (typeof parsed.message === 'string' && parsed.message.trim()) return parsed.message.trim();
    if (typeof parsed.error === 'string' && parsed.error.trim()) return parsed.error.trim();
    return null;
  };

  if (typeof rawBody === 'object') {
    return formatParsed(rawBody) || fallback;
  }

  const text = String(rawBody).trim();
  if (!text) return fallback;

  // Try JSON parse
  if (text.startsWith('{') || text.startsWith('[')) {
    try {
      const parsed = JSON.parse(text);
      const formatted = formatParsed(parsed);
      if (formatted) return formatted;
    } catch {
      // Fall through to plain-text handling.
    }
  }

  // Strip HTML proxy error pages (e.g. nginx 502 / 413)
  if (/^<!doctype\s+html/i.test(text) || /^<html[\s>]/i.test(text)) {
    const titleMatch = text.match(/<title[^>]*>([^<]+)<\/title>/i);
    if (titleMatch && titleMatch[1].trim()) {
      return status ? `HTTP ${status}: ${titleMatch[1].trim()}` : titleMatch[1].trim();
    }
    if (status === 413) return 'HTTP 413: Upload exceeds server/proxy size limit.';
    if (status === 502 || status === 503 || status === 504) return `HTTP ${status}: Backend service unavailable.`;
    return fallback;
  }

  return text.length > 400 ? `${text.slice(0, 400)}…` : text;
}

async function throwResponseError(res: Response): Promise<never> {
  const raw = await res.text().catch(() => '');
  throw new Error(extractApiError(raw, res.status));
}

export async function upload(file: File, targetSizeMB: number, audioKbps = 128, auth?: {user: string, pass: string}) {
  const fd = new FormData();
  fd.append('file', file);
  fd.append('target_size_mb', String(targetSizeMB));
  fd.append('audio_bitrate_kbps', String(audioKbps));
  const headers: Record<string,string> = {};
  if (auth) headers['Authorization'] = 'Basic ' + btoa(`${auth.user}:${auth.pass}`);
  const res = await apiFetch('/api/upload', { method: 'POST', body: fd, headers });
  if (!res.ok) await throwResponseError(res);
  return res.json();
}

export interface UploadProgressStats {
  percent: number;
  loadedBytes: number;
  totalBytes: number;
  speedBytesPerSec: number | null;
  etaSeconds: number | null;
}

function createAbortError(message: string): Error {
  const err = new Error(message);
  err.name = 'AbortError';
  return err;
}

// XHR-based upload to report client-side progress
export function uploadWithProgress(
  file: File,
  targetSizeMB: number,
  audioKbps = 128,
  opts?: {
    auth?: { user: string; pass: string };
    signal?: AbortSignal;
    onProgress?: (percent: number, stats?: UploadProgressStats) => void;
    onUploadComplete?: () => void;
    timeoutMs?: number;
  }
): Promise<any> {
  return new Promise((resolve, reject) => {
    if (opts?.signal?.aborted) {
      reject(createAbortError('Upload canceled'));
      return;
    }

    const fd = new FormData();
    fd.append('file', file);
    fd.append('target_size_mb', String(targetSizeMB));
    fd.append('audio_bitrate_kbps', String(audioKbps));

    const xhr = new XMLHttpRequest();
    let settled = false;
    const startTs = Date.now();

    const onAbortSignal = () => {
      try { xhr.abort(); } catch {}
    };
    const cleanup = () => {
      if (opts?.signal) opts.signal.removeEventListener('abort', onAbortSignal);
    };
    const settle = (fn: (value?: any) => void, value?: any) => {
      if (settled) return;
      settled = true;
      cleanup();
      fn(value);
    };

    if (opts?.signal) {
      opts.signal.addEventListener('abort', onAbortSignal, { once: true });
    }

    xhr.open('POST', apiUrl('/api/upload'));
    // Large local uploads can legitimately take minutes. This timeout is for
    // a stalled upload/analysis response, not a short request deadline.
    xhr.timeout = Math.max(60_000, opts?.timeoutMs ?? 30 * 60 * 1000);
    if (opts?.auth) {
      xhr.setRequestHeader('Authorization', 'Basic ' + btoa(`${opts.auth.user}:${opts.auth.pass}`));
    }
    xhr.upload.onprogress = (e) => {
      if (e.lengthComputable && opts?.onProgress) {
        const pct = Math.max(0, Math.min(100, Math.round((e.loaded / e.total) * 100)));
        const elapsedS = (Date.now() - startTs) / 1000;
        const speedBytesPerSec = elapsedS > 0.2 && e.loaded > 0 ? e.loaded / elapsedS : null;
        const etaSeconds = speedBytesPerSec && speedBytesPerSec > 0 && e.total > e.loaded
          ? (e.total - e.loaded) / speedBytesPerSec
          : null;
        opts.onProgress(pct, {
          percent: pct,
          loadedBytes: e.loaded,
          totalBytes: e.total,
          speedBytesPerSec,
          etaSeconds,
        });
      }
    };
    xhr.upload.onload = () => opts?.onUploadComplete?.();
    xhr.onload = () => {
      try {
        if (xhr.status >= 200 && xhr.status < 300) {
          settle(resolve, JSON.parse(xhr.responseText || '{}'));
        } else {
          settle(reject, new Error(extractApiError(xhr.responseText, xhr.status)));
        }
      } catch (err: any) {
        settle(reject, err);
      }
    };
    xhr.onerror = () => settle(reject, new Error('Network error while uploading or analyzing'));
    xhr.onabort = () => settle(reject, createAbortError('Upload canceled'));
    xhr.ontimeout = () => settle(reject, new Error('Upload or server analysis timed out. The server may still be processing the file; check the queue before retrying.'));
    xhr.send(fd);
  });
}


export function uploadBatchWithProgress(
  files: File[],
  payload: BatchUploadPayload,
  opts?: {
    auth?: { user: string; pass: string };
    signal?: AbortSignal;
    onProgress?: (percent: number, loadedBytes: number, totalBytes: number, stats?: UploadProgressStats) => void;
    onUploadComplete?: () => void;
    timeoutMs?: number;
  }
): Promise<any> {
  return new Promise((resolve, reject) => {
    if (!files || files.length === 0) {
      reject(new Error('No files provided for batch upload'));
      return;
    }
    if (opts?.signal?.aborted) {
      reject(createAbortError('Batch upload canceled'));
      return;
    }

    const fd = new FormData();
    for (const file of files) {
      fd.append('files', file, file.name);
    }

    const appendMaybe = (key: string, value: unknown) => {
      if (value === undefined || value === null || value === '') return;
      fd.append(key, String(value));
    };

    appendMaybe('target_size_mb', payload.target_size_mb);
    appendMaybe('video_codec', payload.video_codec);
    appendMaybe('audio_codec', payload.audio_codec);
    appendMaybe('audio_bitrate_kbps', payload.audio_bitrate_kbps);
    appendMaybe('preset', payload.preset);
    appendMaybe('container', payload.container);
    appendMaybe('tune', payload.tune);
    appendMaybe('max_width', payload.max_width);
    appendMaybe('max_height', payload.max_height);
    appendMaybe('start_time', payload.start_time);
    appendMaybe('end_time', payload.end_time);
    appendMaybe('force_hw_decode', payload.force_hw_decode);
    appendMaybe('fast_mp4_finalize', payload.fast_mp4_finalize);
    appendMaybe('auto_resolution', payload.auto_resolution);
    appendMaybe('min_auto_resolution', payload.min_auto_resolution);
    appendMaybe('target_resolution', payload.target_resolution);
    appendMaybe('audio_only', payload.audio_only);
    appendMaybe('target_video_bitrate_kbps', payload.target_video_bitrate_kbps);
    appendMaybe('max_output_fps', payload.max_output_fps);

    const xhr = new XMLHttpRequest();
    let settled = false;
    const startTs = Date.now();

    const onAbortSignal = () => {
      try { xhr.abort(); } catch {}
    };
    const cleanup = () => {
      if (opts?.signal) opts.signal.removeEventListener('abort', onAbortSignal);
    };
    const settle = (fn: (value?: any) => void, value?: any) => {
      if (settled) return;
      settled = true;
      cleanup();
      fn(value);
    };

    if (opts?.signal) {
      opts.signal.addEventListener('abort', onAbortSignal, { once: true });
    }

    xhr.open('POST', apiUrl('/api/batches/upload'));
    xhr.timeout = Math.max(60_000, opts?.timeoutMs ?? 60 * 60 * 1000);
    if (opts?.auth) {
      xhr.setRequestHeader('Authorization', 'Basic ' + btoa(`${opts.auth.user}:${opts.auth.pass}`));
    }
    xhr.upload.onprogress = (e) => {
      if (e.lengthComputable && opts?.onProgress) {
        const pct = Math.max(0, Math.min(100, Math.round((e.loaded / e.total) * 100)));
        const elapsedS = (Date.now() - startTs) / 1000;
        const speedBytesPerSec = elapsedS > 0.2 && e.loaded > 0 ? e.loaded / elapsedS : null;
        const etaSeconds = speedBytesPerSec && speedBytesPerSec > 0 && e.total > e.loaded
          ? (e.total - e.loaded) / speedBytesPerSec
          : null;
        opts.onProgress(pct, e.loaded, e.total, {
          percent: pct,
          loadedBytes: e.loaded,
          totalBytes: e.total,
          speedBytesPerSec,
          etaSeconds,
        });
      }
    };
    xhr.upload.onload = () => opts?.onUploadComplete?.();
    xhr.onload = () => {
      try {
        if (xhr.status >= 200 && xhr.status < 300) {
          settle(resolve, JSON.parse(xhr.responseText || '{}'));
        } else {
          settle(reject, new Error(extractApiError(xhr.responseText, xhr.status)));
        }
      } catch (err: any) {
        settle(reject, err);
      }
    };
    xhr.onerror = () => settle(reject, new Error('Network error while uploading or analyzing'));
    xhr.onabort = () => settle(reject, createAbortError('Batch upload canceled'));
    xhr.ontimeout = () => settle(reject, new Error('Batch upload or server analysis timed out. Check the batch queue before retrying.'));
    xhr.send(fd);
  });
}

export async function startCompress(payload: any, auth?: {user: string, pass: string}) {
  const headers: Record<string,string> = { 'Content-Type': 'application/json' };
  if (auth) headers['Authorization'] = 'Basic ' + btoa(`${auth.user}:${auth.pass}`);
  const res = await apiFetch('/api/compress', { method: 'POST', body: JSON.stringify(payload), headers });
  if (!res.ok) await throwResponseError(res);
  return res.json();
}

export type AutoResolutionOption = {
  mode: 'auto' | 'explicit' | 'original' | 'audio-only';
  targetHeight?: number;
  minAutoHeight?: number;
};

export function downloadUrl(taskId: string) {
  return apiUrl(`/api/jobs/${encodeURIComponent(taskId)}/download`);
}

export async function getJobStatus(taskId: string) {
  const res = await apiFetch(`/api/jobs/${encodeURIComponent(taskId)}/status`, { cache: 'no-store' });
  if (!res.ok) await throwResponseError(res);
  return res.json();
}

export function batchZipDownloadUrl(batchId: string) {
  return apiUrl(`/api/batches/${encodeURIComponent(batchId)}/download.zip`);
}

export async function getBatchStatus(batchId: string, auth?: {user: string, pass: string}) {
  const headers: Record<string, string> = {};
  if (auth) headers['Authorization'] = 'Basic ' + btoa(`${auth.user}:${auth.pass}`);
  const res = await apiFetch(`/api/batches/${encodeURIComponent(batchId)}/status`, { headers, cache: 'no-store' });
  if (!res.ok) await throwResponseError(res);
  return res.json();
}

export async function cancelJob(taskId: string) {
  const res = await apiFetch(`/api/jobs/${encodeURIComponent(taskId)}/cancel`, { method: 'POST' });
  if (!res.ok) await throwResponseError(res);
  return res.json();
}

export async function getAvailableCodecs() {
  const res = await apiFetch('/api/codecs/available');
  if (!res.ok) await throwResponseError(res);
  return res.json();
}

export async function getSystemCapabilities() {
  const res = await apiFetch('/api/system/capabilities');
  if (!res.ok) await throwResponseError(res);
  return res.json();
}

export async function getEncoderTestResults() {
  const res = await apiFetch('/api/system/encoder-tests');
  if (!res.ok) await throwResponseError(res);
  return res.json();
}

export async function getVersion() {
  const res = await apiFetch('/api/version');
  if (!res.ok) await throwResponseError(res);
  return res.json();
}

// Settings APIs
export async function getPresetProfiles() {
  const res = await apiFetch('/api/settings/preset-profiles');
  if (!res.ok) await throwResponseError(res);
  return res.json();
}

export async function setDefaultPreset(name: string) {
  const res = await apiFetch('/api/settings/preset-profiles/default', {
    method: 'PUT',
    headers: { 'Content-Type': 'application/json' },
    body: JSON.stringify({ name }),
  });
  if (!res.ok) await throwResponseError(res);
  return res.json();
}

export async function addPresetProfile(profile: any) {
  const res = await apiFetch('/api/settings/preset-profiles', {
    method: 'POST',
    headers: { 'Content-Type': 'application/json' },
    body: JSON.stringify(profile),
  });
  if (!res.ok) await throwResponseError(res);
  return res.json();
}

export async function updatePresetProfile(name: string, profile: any) {
  const res = await apiFetch(`/api/settings/preset-profiles/${encodeURIComponent(name)}`, {
    method: 'PUT',
    headers: { 'Content-Type': 'application/json' },
    body: JSON.stringify(profile),
  });
  if (!res.ok) await throwResponseError(res);
  return res.json();
}

export async function deletePresetProfile(name: string) {
  const res = await apiFetch(`/api/settings/preset-profiles/${encodeURIComponent(name)}`, {
    method: 'DELETE',
  });
  if (!res.ok) await throwResponseError(res);
  return res.json();
}

export async function getSizeButtons() {
  const res = await apiFetch('/api/settings/size-buttons');
  if (!res.ok) await throwResponseError(res);
  return res.json();
}

export async function updateSizeButtons(buttons: number[]) {
  const res = await apiFetch('/api/settings/size-buttons', {
    method: 'PUT',
    headers: { 'Content-Type': 'application/json' },
    body: JSON.stringify({ buttons }),
  });
  if (!res.ok) await throwResponseError(res);
  return res.json();
}

export async function getRetentionHours() {
  const res = await apiFetch('/api/settings/retention-hours');
  if (!res.ok) await throwResponseError(res);
  return res.json();
}

export async function updateRetentionHours(hours: number) {
  const res = await apiFetch('/api/settings/retention-hours', {
    method: 'PUT',
    headers: { 'Content-Type': 'application/json' },
    body: JSON.stringify({ hours }),
  });
  if (!res.ok) await throwResponseError(res);
  return res.json();
}
