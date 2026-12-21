<script lang="ts">
  import { onMount, onDestroy } from 'svelte';
  import { apiFetch, extractApiError } from '$lib/api';
  import { FPS_CAP_VALUES, type FpsCap } from '$lib/fpsCap';
  import { encoderDisplayName } from '$lib/codecs';

  type AuthSettings = { auth_enabled: boolean; auth_user: string | null };
  type DefaultPresets = {
    target_mb: number;
    video_codec: string;
    audio_codec: string;
    preset: string;
    audio_kbps: number;
    container: string;
    tune: string;
  };
  type CodecVisibilitySettings = {
    h264_nvenc: boolean;
    hevc_nvenc: boolean;
    av1_nvenc: boolean;
    h264_qsv: boolean;
    hevc_qsv: boolean;
    av1_qsv: boolean;
    h264_vaapi: boolean;
    hevc_vaapi: boolean;
    av1_vaapi: boolean;
    h264_amf: boolean;
    hevc_amf: boolean;
    av1_amf: boolean;
    h264_mf: boolean;
    hevc_mf: boolean;
    av1_mf: boolean;
    h264_videotoolbox: boolean;
    hevc_videotoolbox: boolean;
    libx264: boolean;
    libx265: boolean;
    libsvtav1: boolean;
    libaom_av1: boolean;
  };
  type FolderWatchSettings = {
    enabled: boolean;
    input_folder: string;
    profile: string | null;
    output_mode: 'same_folder' | 'specific_folder';
    output_folder: string;
    original_behavior: 'keep' | 'delete' | 'move';
    existing_files: 'new_only' | 'process_existing';
    recursive: boolean;
    stable_seconds: number;
    poll_interval_seconds: number;
  };

  let saving = false;
  let message = '';
  let error = '';
  let toastTimer: ReturnType<typeof setTimeout> | null = null;
  let reloadTimer: ReturnType<typeof setTimeout> | null = null;

  function showSuccess(text: string) {
    error = '';
    message = text;
    if (toastTimer) clearTimeout(toastTimer);
    toastTimer = setTimeout(() => { message = ''; toastTimer = null; }, 5000);
  }

  function showError(text: string) {
    message = '';
    error = text;
    if (toastTimer) clearTimeout(toastTimer);
    toastTimer = setTimeout(() => { error = ''; toastTimer = null; }, 8000);
  }

  function dismissToast() {
    message = '';
    error = '';
    if (toastTimer) { clearTimeout(toastTimer); toastTimer = null; }
  }

  // History toggle
  let historyEnabled = false;
  // Startup banner
  let showCodecSyncBanner = false;
  let startupBootId: string | null = null;

  // Auth — track server-persisted state separately from bound checkbox
  let authEnabled = false;
  let persistedAuthEnabled = false;
  let username = 'admin';
  let newPassword = '';
  let confirmPassword = '';

  // Presets
  let targetMB = 19.7;
  let videoCodec = 'av1_nvenc';
  let audioCodec = 'libopus';
  let preset = 'p3';
  let audioKbps = 128;
  let container = 'mp4';
  let tune = 'hq';
  /** Included in preset profiles created via "Add from current defaults". */
  let profileMaxFpsCap: FpsCap = '';

  // Codec visibility - individual codecs
  let codecSettings: CodecVisibilitySettings = {
    h264_nvenc: true,
    hevc_nvenc: true,
    av1_nvenc: true,
    h264_qsv: true,
    hevc_qsv: true,
    av1_qsv: true,
    h264_vaapi: true,
    hevc_vaapi: true,
    av1_vaapi: true,
    h264_amf: true,
    hevc_amf: true,
    av1_amf: true,
    h264_mf: true,
    hevc_mf: true,
    av1_mf: true,
    h264_videotoolbox: true,
    hevc_videotoolbox: true,
    libx264: true,
    libx265: true,
    libsvtav1: true,
    libaom_av1: false,
  };

  let sizeButtons: number[] = [];
  let newSizeValue: number | null = null;
  let presetProfiles: any[] = [];
  let defaultPresetName: string | null = null;
  let newPresetName: string = '';
  let retentionHours: number = 1;
  let workerConcurrency: number = 4;
  let workerConcurrencyMode: 'auto' | 'manual' = 'auto';
  let folderWatch: FolderWatchSettings = {
    enabled: false,
    input_folder: '',
    profile: null,
    output_mode: 'same_folder',
    output_folder: '',
    original_behavior: 'keep',
    existing_files: 'new_only',
    recursive: false,
    stable_seconds: 5,
    poll_interval_seconds: 5,
  };

  const SETTINGS_SECTIONS = [
    { id: 'support', label: 'Support' },
    { id: 'auth', label: 'Auth' },
    { id: 'codecs', label: 'Codecs' },
    { id: 'tests', label: 'Tests' },
    { id: 'history', label: 'History' },
    { id: 'sizes', label: 'Sizes' },
    { id: 'presets', label: 'Presets' },
    { id: 'storage', label: 'Storage' },
    { id: 'queue', label: 'Queue' },
    { id: 'defaults', label: 'Defaults' },
    { id: 'folder-watch', label: 'Folder Watch' },
  ];

  // Hardware tests state
  let hwTests: Array<any> = [];
  let hwTestsLoading: boolean = false;
  let hwTestsError: string = '';

  onMount(async () => {
    // Parallelize all independent settings requests
    const results = await Promise.allSettled([
      apiFetch('/api/settings/auth'),
      apiFetch('/api/settings/presets'),
      apiFetch('/api/settings/codecs'),
      apiFetch('/api/settings/history'),
      apiFetch('/api/settings/size-buttons'),
      apiFetch('/api/settings/preset-profiles'),
      apiFetch('/api/settings/retention-hours'),
      apiFetch('/api/settings/worker-concurrency'),
      apiFetch('/api/settings/folder-watch'),
      apiFetch('/api/system/encoder-tests'),
      apiFetch('/api/startup/info'),
    ]);

    const [
      authR, presetsR, codecsR, historyR, sbR, ppR, rhR, wcR, fwR, testsR, siR
    ] = results;

    let anyCoreFailed = false;

    if (authR.status === 'fulfilled' && authR.value.ok) {
      const a: AuthSettings = await authR.value.json();
      authEnabled = !!a.auth_enabled;
      persistedAuthEnabled = !!a.auth_enabled;
      username = a.auth_user || 'admin';
    } else {
      anyCoreFailed = true;
    }

    if (presetsR.status === 'fulfilled' && presetsR.value.ok) {
      const p: DefaultPresets = await presetsR.value.json();
      targetMB = p.target_mb;
      videoCodec = p.video_codec;
      audioCodec = p.audio_codec;
      preset = p.preset;
      audioKbps = p.audio_kbps;
      container = p.container;
      tune = p.tune;
    } else {
      anyCoreFailed = true;
    }

    if (codecsR.status === 'fulfilled' && codecsR.value.ok) {
      const c = await codecsR.value.json();
      codecSettings = {
        h264_nvenc: !!c.h264_nvenc,
        hevc_nvenc: !!c.hevc_nvenc,
        av1_nvenc: !!c.av1_nvenc,
        h264_qsv: c.h264_qsv !== undefined ? !!c.h264_qsv : true,
        hevc_qsv: c.hevc_qsv !== undefined ? !!c.hevc_qsv : true,
        av1_qsv: c.av1_qsv !== undefined ? !!c.av1_qsv : true,
        h264_vaapi: c.h264_vaapi !== undefined ? !!c.h264_vaapi : true,
        hevc_vaapi: c.hevc_vaapi !== undefined ? !!c.hevc_vaapi : true,
        av1_vaapi: c.av1_vaapi !== undefined ? !!c.av1_vaapi : true,
        h264_amf: c.h264_amf !== undefined ? !!c.h264_amf : true,
        hevc_amf: c.hevc_amf !== undefined ? !!c.hevc_amf : true,
        av1_amf: c.av1_amf !== undefined ? !!c.av1_amf : true,
        h264_mf: c.h264_mf !== undefined ? !!c.h264_mf : true,
        hevc_mf: c.hevc_mf !== undefined ? !!c.hevc_mf : true,
        av1_mf: c.av1_mf !== undefined ? !!c.av1_mf : true,
        h264_videotoolbox: c.h264_videotoolbox !== undefined ? !!c.h264_videotoolbox : true,
        hevc_videotoolbox: c.hevc_videotoolbox !== undefined ? !!c.hevc_videotoolbox : true,
        libx264: !!c.libx264,
        libx265: !!c.libx265,
        libsvtav1: c.libsvtav1 !== undefined ? !!c.libsvtav1 : true,
        libaom_av1: c.libaom_av1 !== undefined ? !!c.libaom_av1 : false,
      };
    }

    if (historyR.status === 'fulfilled' && historyR.value.ok) {
      const h = await historyR.value.json();
      historyEnabled = !!h.enabled;
    }

    if (sbR.status === 'fulfilled' && sbR.value.ok) {
      const js = await sbR.value.json();
      sizeButtons = js.buttons || [];
    }

    if (ppR.status === 'fulfilled' && ppR.value.ok) {
      const js = await ppR.value.json();
      presetProfiles = js.profiles || [];
      defaultPresetName = js.default || null;
    }

    if (rhR.status === 'fulfilled' && rhR.value.ok) {
      const js = await rhR.value.json();
      retentionHours = js.hours ?? 1;
    }

    if (wcR.status === 'fulfilled' && wcR.value.ok) {
      const js = await wcR.value.json();
      workerConcurrency = js.concurrency ?? 12;
      workerConcurrencyMode = js.mode === 'manual' ? 'manual' : 'auto';
    }

    if (fwR.status === 'fulfilled' && fwR.value.ok) {
      const js = await fwR.value.json();
      folderWatch = { ...folderWatch, ...js };
    }

    if (testsR.status === 'fulfilled' && testsR.value.ok) {
      const js = await testsR.value.json();
      hwTests = js.results || [];
    }

    if (siR.status === 'fulfilled' && siR.value.ok) {
      const js = await siR.value.json();
      startupBootId = (js.boot_id as string | null) || null;
      const synced = !!js.codec_visibility_synced;
      try {
        const lastSeen = window.localStorage.getItem('8mblocal:lastSeenBootId');
        if (synced && startupBootId && startupBootId !== lastSeen) {
          showCodecSyncBanner = true;
        }
      } catch {}
    }

    if (anyCoreFailed) {
      showError('Some settings failed to load from the backend.');
    }
  });

  onDestroy(() => {
    if (toastTimer) clearTimeout(toastTimer);
    if (reloadTimer) clearTimeout(reloadTimer);
  });

  async function rerunHardwareTests() {
    hwTestsError = '';
    hwTestsLoading = true;
    try {
      const res = await apiFetch('/api/system/encoder-tests/rerun', { method: 'POST' });
      if (res.ok) {
        const js = await res.json();
        hwTests = js.results || [];
        showSuccess('Hardware tests re-ran successfully');
      } else {
        hwTestsError = extractApiError(await res.text(), res.status);
      }
    } catch (e: any) {
      hwTestsError = e?.message || 'Failed to re-run hardware tests';
    } finally {
      hwTestsLoading = false;
    }
  }

  async function refreshHardwareTests() {
    try {
      const r = await apiFetch('/api/system/encoder-tests');
      if (r.ok) {
        const js = await r.json();
        hwTests = js.results || [];
        showSuccess('Loaded latest test results');
      } else {
        hwTestsError = extractApiError(await r.text(), r.status);
      }
    } catch (e: any) {
      hwTestsError = e?.message || 'Failed to load test results';
    }
  }

  async function saveAuth() {
    const enablingAuth = authEnabled && !persistedAuthEnabled;
    if (authEnabled && !username.trim()) {
      showError('Username is required when authentication is enabled');
      return;
    }
    if (enablingAuth && !newPassword.trim()) {
      showError('Set a password before enabling authentication');
      return;
    }
    if (authEnabled && newPassword && newPassword !== confirmPassword) {
      showError('Passwords do not match');
      return;
    }
    saving = true;
    try {
      const payload: any = { auth_enabled: authEnabled, auth_user: username.trim() };
      if (authEnabled && newPassword) payload.auth_pass = newPassword;
      const res = await apiFetch('/api/settings/auth', {
        method: 'PUT',
        headers: { 'Content-Type': 'application/json' },
        body: JSON.stringify(payload),
      });
      if (res.ok) {
        const data = await res.json();
        persistedAuthEnabled = authEnabled;
        newPassword = '';
        confirmPassword = '';
        if (enablingAuth) {
          // A page opened while auth was disabled will not reliably trigger
          // the browser's Basic-auth challenge on a later fetch. Reload so
          // the browser can display its native login prompt.
          showSuccess('Authentication enabled. Reloading to sign in…');
          reloadTimer = setTimeout(() => window.location.reload(), 300);
        } else {
          showSuccess(data.message || 'Saved authentication settings');
        }
      } else {
        showError(extractApiError(await res.text(), res.status));
      }
    } catch (e: any) {
      showError(e?.message || 'Failed to save authentication');
    } finally {
      saving = false;
    }
  }

  async function saveDefaults() {
    if (targetMB < 1 || targetMB > 51200) {
      showError('Target size must be between 1 and 51200 MB');
      return;
    }
    saving = true;
    try {
      const res = await apiFetch('/api/settings/presets', {
        method: 'PUT',
        headers: { 'Content-Type': 'application/json' },
        body: JSON.stringify({
          target_mb: targetMB,
          video_codec: videoCodec,
          audio_codec: audioCodec,
          preset,
          audio_kbps: audioKbps,
          container,
          tune,
        }),
      });
      if (res.ok) {
        const data = await res.json();
        showSuccess(data.message || 'Saved default presets');
      } else {
        showError(extractApiError(await res.text(), res.status));
      }
    } catch (e: any) {
      showError(e?.message || 'Failed to save presets');
    } finally {
      saving = false;
    }
  }

  async function saveCodecs() {
    saving = true;
    try {
      const res = await apiFetch('/api/settings/codecs', {
        method: 'PUT',
        headers: { 'Content-Type': 'application/json' },
        body: JSON.stringify(codecSettings),
      });
      if (res.ok) {
        const data = await res.json();
        showSuccess(data.message || 'Saved codec visibility settings');
      } else {
        showError(extractApiError(await res.text(), res.status));
      }
    } catch (e: any) {
      showError(e?.message || 'Failed to save codec settings');
    } finally {
      saving = false;
    }
  }

  async function saveHistorySettings() {
    saving = true;
    try {
      const res = await apiFetch('/api/settings/history', {
        method: 'PUT',
        headers: { 'Content-Type': 'application/json' },
        body: JSON.stringify({ enabled: historyEnabled }),
      });
      if (res.ok) {
        const data = await res.json();
        showSuccess(data.message || 'Saved history settings');
      } else {
        showError(extractApiError(await res.text(), res.status));
      }
    } catch (e: any) {
      showError(e?.message || 'Failed to save history settings');
    } finally {
      saving = false;
    }
  }

  async function saveSizeButtons() {
    saving = true;
    try {
      const res = await apiFetch('/api/settings/size-buttons', {
        method: 'PUT',
        headers: { 'Content-Type': 'application/json' },
        body: JSON.stringify({ buttons: sizeButtons }),
      });
      if (res.ok) showSuccess('Saved size buttons');
      else showError(extractApiError(await res.text(), res.status));
    } catch (e: any) {
      showError(e?.message || 'Failed to save size buttons');
    } finally {
      saving = false;
    }
  }

  function removeSizeButton(idx: number) {
    sizeButtons = sizeButtons.filter((_, i) => i !== idx);
  }

  function addSizeButton() {
    if (newSizeValue && newSizeValue > 0 && newSizeValue <= 51200) {
      sizeButtons = Array.from(new Set([...sizeButtons, Number(newSizeValue)])).sort((a, b) => a - b);
      newSizeValue = null;
    }
  }

  async function addPresetFromCurrent() {
    if (!newPresetName.trim()) {
      showError('Preset name required');
      return;
    }
    saving = true;
    try {
      const maxFpsPayload = profileMaxFpsCap === '' ? null : Number(profileMaxFpsCap);
      const res = await apiFetch('/api/settings/preset-profiles', {
        method: 'POST',
        headers: { 'Content-Type': 'application/json' },
        body: JSON.stringify({
          name: newPresetName.trim(),
          target_mb: targetMB,
          video_codec: videoCodec,
          audio_codec: audioCodec,
          preset,
          audio_kbps: audioKbps,
          container,
          tune,
          max_output_fps: maxFpsPayload,
        }),
      });
      if (res.ok) {
        presetProfiles = [
          ...presetProfiles,
          {
            name: newPresetName.trim(),
            target_mb: targetMB,
            video_codec: videoCodec,
            audio_codec: audioCodec,
            preset,
            audio_kbps: audioKbps,
            container,
            tune,
            max_output_fps: maxFpsPayload,
          },
        ];
        newPresetName = '';
        showSuccess('Added preset');
      } else {
        showError(extractApiError(await res.text(), res.status));
      }
    } catch (e: any) {
      showError(e?.message || 'Failed to add preset');
    } finally {
      saving = false;
    }
  }

  async function deletePreset(name: string) {
    saving = true;
    try {
      const res = await apiFetch(`/api/settings/preset-profiles/${encodeURIComponent(name)}`, {
        method: 'DELETE',
      });
      if (res.ok) {
        presetProfiles = presetProfiles.filter((p) => p.name !== name);
        if (defaultPresetName === name) defaultPresetName = presetProfiles[0]?.name ?? null;
        showSuccess('Deleted preset');
      } else {
        showError(extractApiError(await res.text(), res.status));
      }
    } catch (e: any) {
      showError(e?.message || 'Failed to delete preset');
    } finally {
      saving = false;
    }
  }

  async function saveDefaultPreset() {
    if (!defaultPresetName) {
      showError('Select a default preset');
      return;
    }
    saving = true;
    try {
      const res = await apiFetch('/api/settings/preset-profiles/default', {
        method: 'PUT',
        headers: { 'Content-Type': 'application/json' },
        body: JSON.stringify({ name: defaultPresetName }),
      });
      if (res.ok) showSuccess('Default preset updated');
      else showError(extractApiError(await res.text(), res.status));
    } catch (e: any) {
      showError(e?.message || 'Failed to set default');
    } finally {
      saving = false;
    }
  }

  async function saveRetention() {
    saving = true;
    try {
      const res = await apiFetch('/api/settings/retention-hours', {
        method: 'PUT',
        headers: { 'Content-Type': 'application/json' },
        body: JSON.stringify({ hours: retentionHours }),
      });
      if (res.ok) showSuccess('Saved retention hours');
      else showError(extractApiError(await res.text(), res.status));
    } catch (e: any) {
      showError(e?.message || 'Failed to save retention');
    } finally {
      saving = false;
    }
  }

  async function saveConcurrency() {
    if (workerConcurrencyMode === 'manual' && workerConcurrency < 1) {
      showError('Concurrency must be at least 1');
      return;
    }
    if (workerConcurrencyMode === 'manual' && workerConcurrency > 20) {
      showError('Concurrency should not exceed 20');
      return;
    }
    saving = true;
    try {
      const res = await apiFetch('/api/settings/worker-concurrency', {
        method: 'PUT',
        headers: { 'Content-Type': 'application/json' },
        body: JSON.stringify({ mode: workerConcurrencyMode, concurrency: workerConcurrency }),
      });
      if (res.ok) {
        const d = await res.json();
        showSuccess(d.message || 'Saved worker concurrency. Restart container to apply.');
      } else {
        showError(extractApiError(await res.text(), res.status));
      }
    } catch (e: any) {
      showError(e?.message || 'Failed to save concurrency');
    } finally {
      saving = false;
    }
  }

  async function saveFolderWatch() {
    saving = true;
    try {
      const res = await apiFetch('/api/settings/folder-watch', {
        method: 'PUT',
        headers: { 'Content-Type': 'application/json' },
        body: JSON.stringify(folderWatch),
      });
      if (res.ok) {
        const js = await res.json();
        folderWatch = { ...folderWatch, ...js };
        showSuccess(folderWatch.enabled ? 'Folder Watch enabled' : 'Folder Watch settings saved');
      } else {
        showError(extractApiError(await res.text(), res.status));
      }
    } catch (e: any) {
      showError(e?.message || 'Failed to save Folder Watch settings');
    } finally {
      saving = false;
    }
  }

  function dismissCodecSyncBanner() {
    try {
      if (startupBootId) {
        window.localStorage.setItem('8mblocal:lastSeenBootId', startupBootId);
      }
    } catch {}
    showCodecSyncBanner = false;
  }
</script>

<svelte:head>
  <title>Settings - 8mb.local</title>
</svelte:head>

<style>
  .settings-container {
    @apply max-w-5xl mx-auto flex flex-col gap-5 pb-12;
  }
  .settings-card {
    @apply bg-gray-900/75 border border-gray-800/90 backdrop-blur-sm rounded-2xl p-5 sm:p-6 shadow-xl shadow-black/25 ring-1 ring-white/[0.03] transition-colors;
  }
  .row {
    display: grid;
    grid-template-columns: 1fr 1fr;
    gap: 14px;
  }
  @media (max-width: 639px) {
    .row {
      grid-template-columns: 1fr;
    }
  }
  .label {
    @apply block text-gray-300 mb-1.5 text-sm font-medium;
  }
  .s-input,
  .select {
    @apply w-full bg-gray-950/60 border border-gray-700/90 rounded-lg px-3 py-2 text-sm text-gray-100 placeholder-gray-500 transition-colors focus-visible:outline-none focus-visible:ring-2 focus-visible:ring-indigo-400 focus-visible:border-indigo-400 disabled:opacity-50 disabled:cursor-not-allowed;
  }
  .s-btn {
    @apply inline-flex items-center justify-center gap-1.5 px-4 py-2 rounded-lg text-sm font-medium text-white bg-indigo-600 border border-indigo-500/40 hover:bg-indigo-500 active:bg-indigo-700 shadow-sm shadow-indigo-950/50 cursor-pointer transition-colors disabled:opacity-50 disabled:cursor-not-allowed focus-visible:outline-none focus-visible:ring-2 focus-visible:ring-indigo-400 focus-visible:ring-offset-2 focus-visible:ring-offset-gray-950;
  }
  .s-btn.alt {
    @apply bg-emerald-600 border-emerald-500/40 hover:bg-emerald-500 active:bg-emerald-700 shadow-emerald-950/50;
  }
  .s-btn.neutral {
    @apply text-gray-100 bg-gray-800/80 border-gray-700/80 hover:bg-gray-700/80 hover:border-gray-600/90 active:bg-gray-700 shadow-none;
  }
  .title {
    @apply text-lg font-semibold tracking-tight text-white mb-2;
  }
  .switch {
    @apply inline-flex items-center gap-2.5 cursor-pointer;
  }
  .switch input {
    width: 1rem;
    height: 1rem;
    accent-color: #6366f1;
    cursor: pointer;
  }
  .msg-err {
    @apply px-3.5 py-2.5 rounded-xl mb-3 bg-red-950/40 border border-red-500/50 text-red-200 text-sm;
  }
  .folder-watch-summary {
    @apply flex items-center justify-between gap-4 cursor-pointer list-none;
  }
  .folder-watch-summary::-webkit-details-marker {
    display: none;
  }
  .folder-watch-title {
    @apply text-lg font-semibold tracking-tight text-white;
  }
  .folder-watch-badge {
    @apply inline-flex items-center ml-2 px-2 py-0.5 rounded-full bg-indigo-950/70 border border-indigo-500/40 text-indigo-200 text-[11px] font-semibold tracking-wider uppercase align-middle;
  }
  .folder-watch-status {
    @apply inline-flex items-center ml-1.5 px-2 py-0.5 rounded-full bg-gray-800/80 border border-gray-700/80 text-gray-300 text-[11px] font-semibold align-middle;
  }
  .folder-watch-status.enabled {
    @apply bg-emerald-950/60 border-emerald-500/40 text-emerald-300;
  }
  .folder-watch-summary-text {
    @apply block mt-1.5 text-gray-400 text-sm leading-relaxed;
  }
  .folder-watch-chevron {
    @apply text-indigo-300 shrink-0 transition-transform duration-150;
  }
  .folder-watch-card details[open] .folder-watch-chevron {
    transform: rotate(180deg);
  }
  .folder-watch-content {
    @apply mt-4 pt-4 border-t border-gray-800/90;
  }
  .folder-watch-help {
    @apply mb-4 px-3.5 py-2.5 border-l-2 border-indigo-500 rounded-r-xl rounded-l-sm bg-indigo-950/35 text-gray-200 text-sm leading-relaxed;
  }
  .banner {
    @apply flex justify-between items-center gap-3 bg-indigo-950/40 border border-indigo-500/40 text-indigo-100 px-4 py-3 rounded-xl text-sm shadow-sm shadow-black/20;
  }
  .banner button {
    @apply bg-transparent border border-indigo-500/30 rounded-lg px-2.5 py-1 text-sky-300 hover:text-white hover:bg-indigo-500/20 cursor-pointer text-xs font-medium transition-colors;
  }
  .preset-item {
    @apply flex items-center justify-between gap-3 bg-gray-950/50 border border-gray-800/80 hover:border-gray-700/90 rounded-xl p-3.5 transition-colors;
  }
</style>

<div class="settings-container">
  <div class="flex items-center justify-between gap-4 flex-wrap">
    <div>
      <h1 class="page-title">Settings</h1>
      <p class="text-sm text-gray-400 mt-0.5">Configure authentication, codecs, presets, storage, concurrency, and automation.</p>
    </div>
  </div>

  <!-- Sticky horizontal section-jump pill bar -->
  <nav
    aria-label="Settings sections"
    class="sticky top-14 z-20 -mx-1 px-2.5 py-2 flex items-center gap-1.5 overflow-x-auto rounded-2xl border border-gray-800/90 bg-[#070b14]/85 backdrop-blur-md shadow-lg shadow-black/25"
  >
    {#each SETTINGS_SECTIONS as section}
      <a
        href={`#${section.id}`}
        class="shrink-0 rounded-full border border-gray-700/80 bg-gray-900/80 px-3 py-1 text-xs font-medium text-gray-300 hover:text-white hover:bg-indigo-600/20 hover:border-indigo-500/50 transition-colors whitespace-nowrap"
      >
        {section.label}
      </a>
    {/each}
  </nav>

  <!-- Support is intentionally first and expanded by default. -->
  <div id="support" class="settings-card scroll-mt-28">
    <details open class="group">
      <summary class="flex items-center justify-between gap-4 cursor-pointer list-none">
        <span class="title mb-0">Support the Project</span>
        <svg class="h-5 w-5 text-indigo-300 shrink-0 transition-transform duration-150 group-open:rotate-180" viewBox="0 0 24 24" fill="none" stroke="currentColor" stroke-width="2" stroke-linecap="round" stroke-linejoin="round" aria-hidden="true"><path d="M6 9l6 6 6-6"/></svg>
      </summary>
      <div class="mt-3 pt-3 border-t border-gray-800/80 space-y-3">
        <p class="text-sm text-gray-300 leading-relaxed">If 8mb.local helps you, a small gesture goes a long way. Thank you for supporting continued development!</p>
        <div class="flex flex-wrap gap-2.5">
          <a class="s-btn no-underline" href="https://www.paypal.com/paypalme/jasonselsley" target="_blank" rel="noopener noreferrer">Support via PayPal</a>
          <a class="s-btn neutral no-underline" href="https://github.com/JMS1717/8mb.local" target="_blank" rel="noopener noreferrer">Star on GitHub</a>
        </div>
      </div>
    </details>
  </div>

  {#if showCodecSyncBanner}
    <div class="banner" role="status">
      <div>Hardware availability checked; your saved codec choices were preserved.</div>
      <button type="button" on:click={dismissCodecSyncBanner}>Dismiss</button>
    </div>
  {/if}

  <!-- Authentication -->
  <div id="auth" class="settings-card scroll-mt-28">
    <div class="title">Authentication</div>
    <div class="switch mb-4">
      <input id="auth_enabled" type="checkbox" bind:checked={authEnabled} />
      <label class="text-sm font-medium text-gray-200 cursor-pointer" for="auth_enabled">Require authentication</label>
    </div>

    <div class="row">
      <div>
        <label class="label" for="username">Username</label>
        <input id="username" class="s-input" type="text" bind:value={username} placeholder="admin" />
      </div>
      <div>
        <label class="label" for="newpass">New password {persistedAuthEnabled ? '(optional)' : '(required to enable)'}</label>
        <input id="newpass" class="s-input" type="password" bind:value={newPassword} autocomplete="new-password" />
      </div>
    </div>
    {#if newPassword}
      <div class="mt-3.5">
        <label class="label" for="confirmpass">Confirm new password</label>
        <input id="confirmpass" class="s-input" type="password" bind:value={confirmPassword} autocomplete="new-password" />
      </div>
    {/if}

    <div class="mt-4">
      <button type="button" class="s-btn" on:click={saveAuth} disabled={saving}>{saving ? 'Saving…' : 'Save authentication'}</button>
    </div>
    <p class="text-xs text-gray-400 mt-3">
      {#if persistedAuthEnabled}
        Basic authentication is active. Saving changes reloads the page only when it is first enabled so the browser can ask for credentials.
      {:else}
        Authentication is disabled. Set a username and password, then enable it to protect the UI and API.
      {/if}
    </p>
  </div>

  <!-- Codec Visibility -->
  <div id="codecs" class="settings-card scroll-mt-28">
    <div class="title">Available Codecs</div>
    <p class="text-sm text-gray-400 mb-5 leading-relaxed">
      Select which codecs appear in the compression page dropdown. Hardware options
      use NVIDIA NVENC, Intel QSV, AMD AMF on Windows, Windows Media Foundation, Apple VideoToolbox, or Linux VAAPI; software options use the CPU.
      <a href="/gpu-support" class="text-sky-400 hover:text-sky-300 underline ml-1">View hardware encoding support →</a>
    </p>

    <div class="space-y-4">
      <div class="inner-box p-4">
        <h3 class="text-sm font-semibold text-emerald-400 mb-3">NVIDIA (NVENC)</h3>
        <div class="grid sm:grid-cols-2 lg:grid-cols-3 gap-3 text-sm text-gray-200">
          <div class="switch"><input id="av1_nvenc" type="checkbox" bind:checked={codecSettings.av1_nvenc} /><label class="cursor-pointer" for="av1_nvenc">AV1 (RTX 40/50)</label></div>
          <div class="switch"><input id="hevc_nvenc" type="checkbox" bind:checked={codecSettings.hevc_nvenc} /><label class="cursor-pointer" for="hevc_nvenc">HEVC (H.265)</label></div>
          <div class="switch"><input id="h264_nvenc" type="checkbox" bind:checked={codecSettings.h264_nvenc} /><label class="cursor-pointer" for="h264_nvenc">H.264</label></div>
        </div>
      </div>

      <div class="inner-box p-4">
        <h3 class="text-sm font-semibold text-sky-400 mb-3">Intel Quick Sync / VAAPI</h3>
        <div class="grid sm:grid-cols-2 lg:grid-cols-3 gap-3 text-sm text-gray-200">
          <div class="switch"><input id="av1_qsv" type="checkbox" bind:checked={codecSettings.av1_qsv} /><label class="cursor-pointer" for="av1_qsv">AV1 (Intel QSV)</label></div>
          <div class="switch"><input id="hevc_qsv" type="checkbox" bind:checked={codecSettings.hevc_qsv} /><label class="cursor-pointer" for="hevc_qsv">HEVC (Intel QSV)</label></div>
          <div class="switch"><input id="h264_qsv" type="checkbox" bind:checked={codecSettings.h264_qsv} /><label class="cursor-pointer" for="h264_qsv">H.264 (Intel QSV)</label></div>
          <div class="switch"><input id="av1_vaapi" type="checkbox" bind:checked={codecSettings.av1_vaapi} /><label class="cursor-pointer" for="av1_vaapi">AV1 (VAAPI)</label></div>
          <div class="switch"><input id="hevc_vaapi" type="checkbox" bind:checked={codecSettings.hevc_vaapi} /><label class="cursor-pointer" for="hevc_vaapi">HEVC (VAAPI)</label></div>
          <div class="switch"><input id="h264_vaapi" type="checkbox" bind:checked={codecSettings.h264_vaapi} /><label class="cursor-pointer" for="h264_vaapi">H.264 (VAAPI)</label></div>
        </div>
      </div>

      <div class="inner-box p-4">
        <h3 class="text-sm font-semibold text-red-400 mb-3">AMD AMF (Windows)</h3>
        <div class="grid sm:grid-cols-2 lg:grid-cols-3 gap-3 text-sm text-gray-200">
          <div class="switch"><input id="av1_amf" type="checkbox" bind:checked={codecSettings.av1_amf} /><label class="cursor-pointer" for="av1_amf">AV1 (AMD AMF)</label></div>
          <div class="switch"><input id="hevc_amf" type="checkbox" bind:checked={codecSettings.hevc_amf} /><label class="cursor-pointer" for="hevc_amf">HEVC (AMD AMF)</label></div>
          <div class="switch"><input id="h264_amf" type="checkbox" bind:checked={codecSettings.h264_amf} /><label class="cursor-pointer" for="h264_amf">H.264 (AMD AMF)</label></div>
        </div>
      </div>

      <div class="inner-box p-4">
        <h3 class="text-sm font-semibold text-sky-300 mb-3">Windows Media Foundation</h3>
        <div class="grid sm:grid-cols-2 lg:grid-cols-3 gap-3 text-sm text-gray-200">
          <div class="switch"><input id="av1_mf" type="checkbox" bind:checked={codecSettings.av1_mf} /><label class="cursor-pointer" for="av1_mf">AV1 (hardware MFT)</label></div>
          <div class="switch"><input id="hevc_mf" type="checkbox" bind:checked={codecSettings.hevc_mf} /><label class="cursor-pointer" for="hevc_mf">HEVC (hardware MFT)</label></div>
          <div class="switch"><input id="h264_mf" type="checkbox" bind:checked={codecSettings.h264_mf} /><label class="cursor-pointer" for="h264_mf">H.264 (hardware MFT)</label></div>
        </div>
      </div>

      <div class="inner-box p-4">
        <h3 class="text-sm font-semibold text-gray-200 mb-3">Apple VideoToolbox</h3>
        <div class="grid sm:grid-cols-2 lg:grid-cols-3 gap-3 text-sm text-gray-200">
          <div class="switch"><input id="hevc_videotoolbox" type="checkbox" bind:checked={codecSettings.hevc_videotoolbox} /><label class="cursor-pointer" for="hevc_videotoolbox">HEVC (VideoToolbox)</label></div>
          <div class="switch"><input id="h264_videotoolbox" type="checkbox" bind:checked={codecSettings.h264_videotoolbox} /><label class="cursor-pointer" for="h264_videotoolbox">H.264 (VideoToolbox)</label></div>
        </div>
      </div>

      <div class="inner-box p-4">
        <h3 class="text-sm font-semibold text-gray-400 mb-3">CPU (Software Encoding)</h3>
        <div class="grid sm:grid-cols-2 lg:grid-cols-3 gap-3 text-sm text-gray-200">
          <div class="switch"><input id="libsvtav1" type="checkbox" bind:checked={codecSettings.libsvtav1} /><label class="cursor-pointer" for="libsvtav1">AV1 (SVT-AV1, fast CPU fallback)</label></div>
          <div class="switch"><input id="libx265" type="checkbox" bind:checked={codecSettings.libx265} /><label class="cursor-pointer" for="libx265">HEVC (H.265)</label></div>
          <div class="switch"><input id="libx264" type="checkbox" bind:checked={codecSettings.libx264} /><label class="cursor-pointer" for="libx264">H.264</label></div>
        </div>
      </div>
    </div>

    <div class="mt-4">
      <button type="button" class="s-btn" on:click={saveCodecs} disabled={saving}>{saving ? 'Saving…' : 'Save codec settings'}</button>
    </div>
  </div>

  <!-- Hardware Tests -->
  <div id="tests" class="settings-card scroll-mt-28">
    <div class="title">Hardware Tests</div>
    <p class="text-sm text-gray-400 mb-4">Validate hardware encoders/decoders inside the worker. Useful after driver updates or container restarts.</p>
    {#if hwTestsError}
      <div class="msg-err" role="alert">{hwTestsError}</div>
    {/if}
    <div class="flex gap-2.5 items-center flex-wrap mb-4">
      <button type="button" class="s-btn" on:click={rerunHardwareTests} disabled={hwTestsLoading}>{hwTestsLoading ? 'Running…' : 'Re-run hardware tests'}</button>
      <button type="button" class="s-btn alt" on:click={refreshHardwareTests} disabled={hwTestsLoading}>Refresh results</button>
    </div>
    {#if hwTests && hwTests.length}
      <ul class="grid sm:grid-cols-2 gap-2 text-sm">
        {#each hwTests as t}
          <li class="inner-box flex items-center justify-between gap-2 px-3 py-2">
            <span class="truncate text-gray-200">{encoderDisplayName(t.codec)}{#if t.actual_encoder !== t.codec} <span class="text-gray-400">({t.actual_encoder})</span>{/if}</span>
            {#if t.passed === true}
              <span class="badge shrink-0 border-emerald-500/40 bg-emerald-950/60 text-emerald-300">PASS</span>
            {:else if t.passed === null}
              <span class="badge shrink-0 border-gray-700/80 bg-gray-800/80 text-gray-400">N/A</span>
            {:else}
              <span class="badge shrink-0 border-red-500/40 bg-red-950/50 text-red-300">FAIL</span>
            {/if}
          </li>
        {/each}
      </ul>
    {:else}
      <p class="text-sm text-gray-400">No test results available yet.</p>
    {/if}
  </div>

  <!-- Compression History -->
  <div id="history" class="settings-card scroll-mt-28">
    <div class="title">Compression History</div>
    <p class="text-sm text-gray-400 mb-4">
      Track completed compression jobs with metadata (filenames, sizes, codecs, presets). No video files are stored.
    </p>

    <div class="switch mb-4">
      <input id="history_enabled" type="checkbox" bind:checked={historyEnabled} />
      <label class="text-sm font-medium text-gray-200 cursor-pointer" for="history_enabled">Enable compression history tracking</label>
    </div>

    <div class="flex gap-2.5 items-center flex-wrap">
      <button type="button" class="s-btn" on:click={saveHistorySettings} disabled={saving}>
        {saving ? 'Saving…' : 'Save history settings'}
      </button>
      {#if historyEnabled}
        <a href="/history" class="s-btn alt no-underline">
          View History →
        </a>
      {/if}
    </div>
  </div>

  <!-- File size buttons -->
  <div id="sizes" class="settings-card scroll-mt-28">
    <div class="title">File size buttons</div>
    <p class="text-sm text-gray-400 mb-3">Customize the quick-select file size buttons shown on the main screen.</p>
    <div class="flex flex-wrap gap-2 mb-4">
      {#each sizeButtons as b, i}
        <span class="inline-flex items-center gap-2 rounded-full bg-gray-950/60 border border-gray-700/80 pl-3.5 pr-1.5 py-1 text-sm text-gray-100 tabular-nums">
          <span>{b} MB</span>
          <button
            type="button"
            class="rounded-full bg-gray-800/90 hover:bg-red-900/60 hover:text-red-200 border border-gray-700/80 hover:border-red-500/40 px-2 py-0.5 text-xs text-gray-300 transition-colors cursor-pointer"
            on:click={() => removeSizeButton(i)}
          >
            Remove
          </button>
        </span>
      {/each}
    </div>
    <div class="row">
      <div>
        <label class="label" for="new-size-value">Add size (MB)</label>
        <input id="new-size-value" class="s-input" type="number" min="1" max="51200" step="any" bind:value={newSizeValue} />
      </div>
      <div class="flex items-end">
        <button type="button" class="s-btn" on:click={addSizeButton} disabled={saving}>Add</button>
      </div>
    </div>
    <div class="mt-4">
      <button type="button" class="s-btn alt" on:click={saveSizeButtons} disabled={saving}>{saving ? 'Saving…' : 'Save size buttons'}</button>
    </div>
  </div>

  <!-- Preset profiles -->
  <div id="presets" class="settings-card scroll-mt-28">
    <div class="title">Preset profiles</div>
    <p class="text-sm text-gray-400 mb-4">Create multiple presets you can select on the main screen.</p>
    <div class="mb-4">
      <label class="label" for="default-preset">Default preset</label>
      <div class="row">
        <select id="default-preset" class="select" bind:value={defaultPresetName}>
          {#each presetProfiles as p}
            <option value={p.name}>{p.name}</option>
          {/each}
        </select>
        <div class="flex items-end">
          <button type="button" class="s-btn" on:click={saveDefaultPreset} disabled={saving}>{saving ? 'Saving…' : 'Set default'}</button>
        </div>
      </div>
    </div>
    <div class="pt-4 border-t border-gray-800/80 space-y-3.5">
      <div class="row">
        <div>
          <label class="label" for="profile-max-fps">Max frame rate (stored in new presets)</label>
          <p class="text-xs text-gray-400 mb-2">Defaults to same as input unless you choose a cap.</p>
          <select id="profile-max-fps" class="select" bind:value={profileMaxFpsCap}>
            <option value="">Same as input (default)</option>
            {#each FPS_CAP_VALUES as v}
              <option value={v}>{v} fps cap</option>
            {/each}
          </select>
        </div>
      </div>
      <div class="row">
        <div>
          <label class="label" for="new-preset-name">New preset name</label>
          <input id="new-preset-name" class="s-input" type="text" bind:value={newPresetName} placeholder="e.g., H265 9.7MB (NVENC)" />
        </div>
        <div class="flex items-end">
          <button type="button" class="s-btn" on:click={addPresetFromCurrent} disabled={saving}>{saving ? 'Saving…' : 'Add from current defaults'}</button>
        </div>
      </div>
    </div>
    {#if presetProfiles.length}
      <div class="space-y-2 mt-4">
        {#each presetProfiles as p}
          <div class="preset-item">
            <div class="min-w-0">
              <div class="font-semibold text-white truncate">{p.name}</div>
              <div class="text-xs text-gray-400 mt-0.5 tabular-nums">{p.video_codec} • {p.audio_codec} • {p.preset} • {p.target_mb}MB{#if p.max_output_fps != null && p.max_output_fps > 0} • max {p.max_output_fps} fps{/if}</div>
            </div>
            <button type="button" class="s-btn neutral shrink-0 text-xs px-3 py-1.5" on:click={() => deletePreset(p.name)} disabled={saving}>Delete</button>
          </div>
        {/each}
      </div>
    {/if}
  </div>

  <!-- Retention -->
  <div id="storage" class="settings-card scroll-mt-28">
    <div class="title">File retention</div>
    <p class="text-sm text-gray-400 mb-3">How long files remain on the server before automatic deletion.</p>
    <div class="row">
      <div>
        <label class="label" for="retention-hours">Hours</label>
        <input id="retention-hours" class="s-input" type="number" min="0" bind:value={retentionHours} />
      </div>
      <div class="flex items-end">
        <button type="button" class="s-btn" on:click={saveRetention} disabled={saving}>{saving ? 'Saving…' : 'Save retention'}</button>
      </div>
    </div>
  </div>

  <!-- Worker Concurrency -->
  <div id="queue" class="settings-card scroll-mt-28">
    <div class="title">Worker Concurrency</div>
    <p class="text-sm text-gray-400 mb-4">
      Choose a safe starting limit for simultaneous jobs. Automatic mode uses available CPU, RAM, and detected GPU memory; it does not reserve that memory.
    </p>

    <div class="row">
      <div>
        <label class="label" for="worker-concurrency-mode">Concurrency mode</label>
        <select id="worker-concurrency-mode" class="select" bind:value={workerConcurrencyMode}>
          <option value="auto">Automatic (recommended)</option>
          <option value="manual">Manual limit</option>
        </select>
        {#if workerConcurrencyMode === 'auto'}
          <div class="text-xs text-gray-400 mt-1.5 tabular-nums">Current live estimate: {workerConcurrency} job(s). Automatic mode rechecks free VRAM/RAM as jobs start.</div>
        {/if}
      </div>
      {#if workerConcurrencyMode === 'manual'}
        <div>
          <label class="label" for="worker-concurrency">Manual max concurrent jobs</label>
          <input id="worker-concurrency" class="s-input" type="number" min="1" max="20" bind:value={workerConcurrency} />
        </div>
      {/if}
      <div class="flex items-end">
        <button type="button" class="s-btn" on:click={saveConcurrency} disabled={saving}>{saving ? 'Saving…' : 'Save concurrency'}</button>
      </div>
    </div>

    <details class="mt-4 inner-box p-3.5 group">
      <summary class="cursor-pointer font-semibold text-sm text-sky-400 hover:text-sky-300 select-none flex items-center justify-between gap-2 list-none">
        <span>Guidelines &amp; Recommendations</span>
        <svg class="h-4 w-4 text-sky-400 shrink-0 transition-transform duration-150 group-open:rotate-180" viewBox="0 0 24 24" fill="none" stroke="currentColor" stroke-width="2" stroke-linecap="round" stroke-linejoin="round" aria-hidden="true"><path d="M6 9l6 6 6-6"/></svg>
      </summary>
      <div class="mt-3 pt-3 border-t border-gray-800/80 text-sm text-gray-300 leading-relaxed space-y-3">
        <ul class="ml-5 list-disc space-y-1.5">
          <li><strong class="text-white">Large modern NVIDIA GPU:</strong> automatic mode can reach the tested ceiling when free VRAM and RAM allow it</li>
          <li><strong class="text-white">Mid-range NVIDIA GPU:</strong> automatic mode starts lower from total VRAM and scales down if free VRAM is limited</li>
          <li><strong class="text-white">Entry-level or CPU-only:</strong> automatic mode stays conservative to protect the system</li>
          <li><strong class="text-white">Disk I/O:</strong> higher concurrency increases disk read/write; use SSD for best performance</li>
        </ul>
        <p class="p-3 rounded-lg border border-amber-500/35 bg-amber-950/35 text-amber-200 text-xs leading-relaxed">
          <strong class="text-amber-100">Note:</strong> Automatic resource changes apply to new encode starts. A configured manual limit still requires a restart; current jobs finish normally.
        </p>
      </div>
    </details>
  </div>

  <!-- Defaults -->
  <div id="defaults" class="settings-card scroll-mt-28">
    <div class="title">Default presets</div>
    <p class="text-sm text-gray-400 mb-4">
      These values are loaded when the main page opens. Changes update the current default profile.
    </p>
    <div>
      <label class="label" for="targetmb">Default target size (MB)</label>
      <input id="targetmb" class="s-input" type="number" min="1" max="51200" step="any" bind:value={targetMB} />
    </div>

    <div class="row mt-3.5">
      <div>
        <label class="label" for="vcodec">Video codec</label>
        <select id="vcodec" class="select" bind:value={videoCodec}>
          <optgroup label="NVIDIA NVENC (Hardware)">
            <option value="av1_nvenc">AV1 (NVENC - RTX 40/50)</option>
            <option value="hevc_nvenc">HEVC / H.265 (NVENC)</option>
            <option value="h264_nvenc">H.264 (NVENC)</option>
          </optgroup>
          <optgroup label="Intel Quick Sync / VAAPI (Hardware)">
            <option value="av1_qsv">AV1 (Intel QSV)</option>
            <option value="hevc_qsv">HEVC / H.265 (Intel QSV)</option>
            <option value="h264_qsv">H.264 (Intel QSV)</option>
            <option value="av1_vaapi">AV1 (VAAPI)</option>
            <option value="hevc_vaapi">HEVC / H.265 (VAAPI)</option>
            <option value="h264_vaapi">H.264 (VAAPI)</option>
          </optgroup>
          <optgroup label="AMD AMF (Windows Hardware)">
            <option value="av1_amf">AV1 (AMD AMF)</option>
            <option value="hevc_amf">HEVC / H.265 (AMD AMF)</option>
            <option value="h264_amf">H.264 (AMD AMF)</option>
          </optgroup>
          <optgroup label="Windows Media Foundation (Hardware)">
            <option value="av1_mf">AV1 (Media Foundation)</option>
            <option value="hevc_mf">HEVC / H.265 (Media Foundation)</option>
            <option value="h264_mf">H.264 (Media Foundation)</option>
          </optgroup>
          <optgroup label="Apple VideoToolbox (Hardware)">
            <option value="hevc_videotoolbox">HEVC / H.265 (VideoToolbox)</option>
            <option value="h264_videotoolbox">H.264 (VideoToolbox)</option>
          </optgroup>
          <optgroup label="CPU (Software)">
            <option value="libsvtav1">AV1 (SVT-AV1, fast CPU fallback)</option>
            <option value="libx265">HEVC / H.265 (CPU)</option>
            <option value="libx264">H.264 (CPU)</option>
          </optgroup>
        </select>
      </div>
      <div>
        <label class="label" for="acodec">Audio codec</label>
        <select id="acodec" class="select" bind:value={audioCodec}>
          <option value="libopus">Opus</option>
          <option value="aac">AAC</option>
          <option value="none">No audio</option>
        </select>
      </div>
    </div>

    <div class="row mt-3.5">
      <div>
        <label class="label" for="preset">Encoder preset (speed ↔ quality)</label>
        <select id="preset" class="select" bind:value={preset}>
          <option value="p1">P1 (Fastest)</option>
          <option value="p2">P2</option>
          <option value="p3">P3 (Fast &amp; Balanced — Default)</option>
          <option value="p4">P4 (Balanced)</option>
          <option value="p5">P5</option>
          <option value="p6">P6 (High Quality)</option>
          <option value="p7">P7 (Best quality)</option>
          <option value="extraquality">Extra Quality (constant quality — CQ)</option>
        </select>
        <p class="text-xs text-gray-400 mt-1.5">How much effort the encoder spends per frame. Separate from NVENC tuning (NVIDIA only).</p>
      </div>
      <div>
        <label class="label" for="kbps">Audio bitrate (kbps)</label>
        <select id="kbps" class="select" bind:value={audioKbps}>
          <option value={64}>64</option>
          <option value={96}>96</option>
          <option value={128}>128</option>
          <option value={160}>160</option>
          <option value={192}>192</option>
          <option value={256}>256</option>
        </select>
      </div>
    </div>

    <div class="row mt-3.5">
      <div>
        <label class="label" for="container">Container</label>
        <select id="container" class="select" bind:value={container}>
          <option value="mp4">MP4</option>
          <option value="mkv">MKV</option>
        </select>
      </div>
      <div>
        <label class="label" for="tune">NVENC tuning <span class="text-gray-400 text-xs font-normal">(NVIDIA only)</span></label>
        <select id="tune" class="select" bind:value={tune}>
          <option value="hq">High quality (files)</option>
          <option value="ll">Low latency</option>
          <option value="ull">Ultra-low latency</option>
          <option value="lossless">Lossless</option>
        </select>
        <p class="text-xs text-gray-400 mt-1.5">Quality vs turnaround for NVENC; ignored when the default codec is CPU-only.</p>
      </div>
    </div>

    <div class="mt-4">
      <button type="button" class="s-btn alt" on:click={saveDefaults} disabled={saving}>{saving ? 'Saving…' : 'Save defaults'}</button>
    </div>
  </div>

  <!-- Folder Watch -->
  <div id="folder-watch" class="settings-card folder-watch-card scroll-mt-28">
    <details>
      <summary class="folder-watch-summary">
        <span>
          <span class="folder-watch-title">Folder Watch</span><span class="folder-watch-badge">Advanced</span><span class="folder-watch-status" class:enabled={folderWatch.enabled}>{folderWatch.enabled ? 'Enabled' : 'Disabled'}</span>
          <span class="folder-watch-summary-text">Automatically send finished videos from a local, UNC, or mounted Linux folder through the normal compression queue.</span>
        </span>
        <svg class="folder-watch-chevron h-5 w-5" viewBox="0 0 24 24" fill="none" stroke="currentColor" stroke-width="2" stroke-linecap="round" stroke-linejoin="round" aria-hidden="true"><path d="M6 9l6 6 6-6"/></svg>
      </summary>
      <div class="folder-watch-content">
        <p class="folder-watch-help"><strong class="text-white">How it works:</strong> the watcher checks the folder on the polling interval and waits until a file's size and modified time stop changing for the stable-seconds value. This prevents processing a video while it is still being copied.</p>
        <div class="switch mb-4">
          <input id="folder-watch-enabled" type="checkbox" bind:checked={folderWatch.enabled} />
          <label class="text-sm font-medium text-gray-200 cursor-pointer" for="folder-watch-enabled">Enable Folder Watch</label>
        </div>
        <div class="row">
          <div>
            <label class="label" for="folder-watch-input">Input folder</label>
            <input id="folder-watch-input" class="s-input" type="text" bind:value={folderWatch.input_folder} placeholder="C:\Videos or /media/videos" />
          </div>
          <div>
            <label class="label" for="folder-watch-profile">Compression profile</label>
            <select id="folder-watch-profile" class="select" bind:value={folderWatch.profile}>
              <option value={null}>Current default profile</option>
              {#each presetProfiles as p}<option value={p.name}>{p.name}</option>{/each}
            </select>
          </div>
        </div>
        <div class="row mt-3.5">
          <div>
            <label class="label" for="folder-watch-output-mode">Output location</label>
            <select id="folder-watch-output-mode" class="select" bind:value={folderWatch.output_mode}>
              <option value="same_folder">Same folder as input</option>
              <option value="specific_folder">Specific folder</option>
            </select>
          </div>
          <div>
            <label class="label" for="folder-watch-output">Output folder (when selected)</label>
            <input id="folder-watch-output" class="s-input" type="text" bind:value={folderWatch.output_folder} disabled={folderWatch.output_mode !== 'specific_folder'} />
          </div>
        </div>
        <div class="row mt-3.5">
          <div>
            <label class="label" for="folder-watch-original">After successful validated output</label>
            <select id="folder-watch-original" class="select" bind:value={folderWatch.original_behavior}>
              <option value="keep">Keep original</option><option value="delete">Delete original</option><option value="move">Move original to processed</option>
            </select>
          </div>
          <div>
            <label class="label" for="folder-watch-existing">Existing files</label>
            <select id="folder-watch-existing" class="select" bind:value={folderWatch.existing_files}>
              <option value="new_only">New files only</option><option value="process_existing">Process existing files</option>
            </select>
          </div>
        </div>
        <div class="row mt-3.5">
          <div class="switch"><input id="folder-watch-recursive" type="checkbox" bind:checked={folderWatch.recursive} /><label class="text-sm font-medium text-gray-200 cursor-pointer" for="folder-watch-recursive">Include subfolders</label></div>
          <div>
            <label class="label" for="folder-watch-stable">Wait until file stops changing (seconds)</label>
            <input id="folder-watch-stable" class="s-input" type="number" min="2" max="60" bind:value={folderWatch.stable_seconds} aria-describedby="folder-watch-stable-help" />
            <p id="folder-watch-stable-help" class="text-xs text-gray-400 mt-1.5">The file must keep the same size and modified time for this long before processing starts.</p>
          </div>
        </div>
        <div class="row mt-3.5">
          <div>
            <label class="label" for="folder-watch-poll">Polling interval (seconds)</label>
            <input id="folder-watch-poll" class="s-input" type="number" min="2" max="300" bind:value={folderWatch.poll_interval_seconds} />
            <p class="text-xs text-gray-400 mt-1.5">How often the watcher scans the folder; separate from the stable-file delay.</p>
          </div>
        </div>
        <div class="mt-4">
          <button type="button" class="s-btn alt" on:click={saveFolderWatch} disabled={saving}>{saving ? 'Saving…' : 'Save Folder Watch'}</button>
        </div>
      </div>
    </details>
  </div>
</div>

<!-- Fixed bottom-right toast for save/error feedback so lower-card saves are always visible -->
{#if message || error}
  <div
    class={`fixed bottom-4 right-4 z-50 max-w-sm rounded-xl border px-4 py-3 shadow-2xl shadow-black/40 ring-1 ring-white/[0.04] flex items-start gap-3 text-sm backdrop-blur-md ${
      error
        ? 'bg-red-950/90 border-red-500/60 text-red-100'
        : 'bg-emerald-950/90 border-emerald-500/60 text-emerald-100'
    }`}
    role={error ? 'alert' : 'status'}
    aria-live={error ? 'assertive' : 'polite'}
  >
    <span class="flex-1">{error || message}</span>
    <button
      type="button"
      class="text-gray-300 hover:text-white leading-none px-1"
      aria-label="Dismiss notification"
      on:click={dismissToast}
    >
      ×
    </button>
  </div>
{/if}
