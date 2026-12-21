<script lang="ts">
  import { onMount } from 'svelte';
  import { getEncoderTestResults, getSystemCapabilities } from '$lib/api';
  import { codecColor, encoderDisplayName, formatHardwareType } from '$lib/codecs';

  let sysCaps: any = null;
  let encoderTests: any[] = [];
  let loading = true;
  let capsError = '';

  onMount(async () => {
    const [capsRes, testsRes] = await Promise.allSettled([
      getSystemCapabilities(),
      getEncoderTestResults(),
    ]);
    if (capsRes.status === 'fulfilled') {
      sysCaps = capsRes.value;
    } else {
      capsError = capsRes.reason?.message || 'Unable to fetch live hardware capabilities.';
    }
    if (testsRes.status === 'fulfilled') {
      encoderTests = testsRes.value?.results || [];
    }
    loading = false;
  });

  $: hwType = String(sysCaps?.hardware?.type || 'cpu');
</script>

<svelte:head>
  <title>GPU Encoding Support - 8mb.local</title>
</svelte:head>

<div class="max-w-5xl mx-auto space-y-8">
  <div class="flex items-center justify-between gap-4 flex-wrap">
    <div>
      <h1 class="page-title">GPU Encoding Support</h1>
      <p class="text-sm text-gray-400 mt-1">
        Runtime-probed hardware and software encoders supported by 8mb.local
      </p>
    </div>
    <a href="/settings" class="btn-secondary text-sm">&larr; Back to Settings</a>
  </div>

  <!-- Live Detected Hardware -->
  <section class="card space-y-4">
    <div class="flex items-center justify-between gap-2 flex-wrap">
      <h2 class="section-title">Detected on This System</h2>
      {#if !loading && sysCaps}
        <span class="pill py-1 px-3">
          <span class="w-2 h-2 rounded-full" style={`background-color:${codecColor(hwType)}`}></span>
          {formatHardwareType(hwType)}
        </span>
      {/if}
    </div>

    {#if loading}
      <p class="text-sm text-gray-400">Checking runtime hardware capabilities…</p>
    {:else if capsError}
      <p class="text-sm text-amber-300" role="alert">{capsError}</p>
    {:else if sysCaps}
      <div class="grid sm:grid-cols-2 gap-4 text-sm">
        <div class="inner-box p-3.5 space-y-1">
          <div class="text-xs font-semibold uppercase tracking-wider text-gray-400">CPU &amp; Memory</div>
          <div class="text-gray-100">{sysCaps.cpu?.model || 'Unknown CPU'}</div>
          <div class="text-gray-400 tabular-nums">
            {sysCaps.cpu?.cores_physical ?? '?'}C / {sysCaps.cpu?.cores_logical ?? '?'}T · {sysCaps.memory?.available_gb ?? '?'} GB free / {sysCaps.memory?.total_gb ?? '?'} GB
          </div>
        </div>
        <div class="inner-box p-3.5 space-y-1">
          <div class="text-xs font-semibold uppercase tracking-wider text-gray-400">Detected GPUs</div>
          {#if sysCaps.gpus?.length}
            <ul class="space-y-1 text-gray-100">
              {#each sysCaps.gpus as g}
                <li>#{g.index} {g.name}{#if g.memory_total_gb} <span class="text-gray-400 tabular-nums">({g.memory_used_gb}/{g.memory_total_gb} GB)</span>{/if}</li>
              {/each}
            </ul>
            {#if sysCaps.nvidia_driver}
              <div class="text-xs text-gray-400">NVIDIA Driver: {sysCaps.nvidia_driver}</div>
            {/if}
          {:else}
            <div class="text-gray-400">No dedicated GPUs reported (software or integrated device).</div>
          {/if}
        </div>
      </div>

      {#if encoderTests.length > 0}
        <div>
          <h3 class="text-sm font-medium text-gray-300 mb-2">Startup Encoder Probe Results</h3>
          <div class="grid sm:grid-cols-2 lg:grid-cols-3 gap-2 text-xs">
            {#each encoderTests as t}
              <div class="inner-box flex items-center justify-between gap-2 px-3 py-2">
                <span class="truncate text-gray-200" title={t.actual_encoder || t.codec}>{encoderDisplayName(t.codec)}</span>
                {#if t.passed === true}
                  <span class="badge shrink-0 border-emerald-500/40 bg-emerald-950/60 text-emerald-300">PASS</span>
                {:else if t.passed === null}
                  <span class="badge shrink-0 border-gray-700/80 bg-gray-800/80 text-gray-400">N/A</span>
                {:else}
                  <span class="badge shrink-0 border-red-500/40 bg-red-950/50 text-red-300">FAIL</span>
                {/if}
              </div>
            {/each}
          </div>
        </div>
      {/if}
    {/if}
  </section>

  <!-- Key -->
  <div class="flex flex-wrap justify-center gap-3">
    <span class="badge px-3 py-1.5 text-xs border-emerald-500/40 bg-emerald-950/50 text-emerald-200">AV1 Encode (Best)</span>
    <span class="badge px-3 py-1.5 text-xs border-sky-500/40 bg-sky-950/50 text-sky-200">HEVC (H.265)</span>
    <span class="pill px-3 py-1.5 text-xs">H.264 (AVC)</span>
  </div>

  <!-- Vendor Reference Matrix -->
  <section class="space-y-3">
    <h2 class="section-title border-b border-gray-800/90 pb-2">Supported Hardware &amp; Software Backends</h2>
    <div class="table-shell">
      <table class="w-full text-sm text-left">
        <thead class="table-head">
          <tr>
            <th class="p-4">Vendor / Backend</th>
            <th class="p-4">FFmpeg Encoders</th>
            <th class="p-4">Platform</th>
            <th class="p-4">Codec Support</th>
          </tr>
        </thead>
        <tbody class="divide-y divide-gray-800/80 text-gray-200">
          <tr class="hover:bg-white/[0.02] transition-colors">
            <td class="p-4 font-semibold text-emerald-400">NVIDIA NVENC</td>
            <td class="p-4 font-mono text-xs text-gray-300">av1_nvenc, hevc_nvenc, h264_nvenc</td>
            <td class="p-4 text-gray-400">Linux Docker, Windows</td>
            <td class="p-4">AV1 (RTX 40/50), HEVC (GTX 10+), H.264</td>
          </tr>
          <tr class="hover:bg-white/[0.02] transition-colors">
            <td class="p-4 font-semibold text-sky-400">Intel Quick Sync (QSV)</td>
            <td class="p-4 font-mono text-xs text-gray-300">av1_qsv, hevc_qsv, h264_qsv</td>
            <td class="p-4 text-gray-400">Linux Docker, Windows</td>
            <td class="p-4">AV1 (Arc / Meteor Lake+), HEVC, H.264</td>
          </tr>
          <tr class="hover:bg-white/[0.02] transition-colors">
            <td class="p-4 font-semibold text-red-400">AMD AMF</td>
            <td class="p-4 font-mono text-xs text-gray-300">av1_amf, hevc_amf, h264_amf</td>
            <td class="p-4 text-gray-400">Windows</td>
            <td class="p-4">AV1 (RX 7000+), HEVC, H.264</td>
          </tr>
          <tr class="hover:bg-white/[0.02] transition-colors">
            <td class="p-4 font-semibold text-indigo-300">Linux VAAPI</td>
            <td class="p-4 font-mono text-xs text-gray-300">av1_vaapi, hevc_vaapi, h264_vaapi</td>
            <td class="p-4 text-gray-400">Linux Docker (AMD / Intel)</td>
            <td class="p-4">AV1 (RDNA 3 / Arc+), HEVC, H.264</td>
          </tr>
          <tr class="hover:bg-white/[0.02] transition-colors">
            <td class="p-4 font-semibold text-sky-300">Windows Media Foundation</td>
            <td class="p-4 font-mono text-xs text-gray-300">av1_mf, hevc_mf, h264_mf</td>
            <td class="p-4 text-gray-400">Windows (incl. ARM64)</td>
            <td class="p-4">AV1 (driver dependent), HEVC, H.264</td>
          </tr>
          <tr class="hover:bg-white/[0.02] transition-colors">
            <td class="p-4 font-semibold text-gray-200">Apple VideoToolbox</td>
            <td class="p-4 font-mono text-xs text-gray-300">hevc_videotoolbox, h264_videotoolbox</td>
            <td class="p-4 text-gray-400">macOS (Apple Silicon / Intel)</td>
            <td class="p-4">HEVC, H.264</td>
          </tr>
          <tr class="hover:bg-white/[0.02] transition-colors">
            <td class="p-4 font-semibold text-gray-400">CPU (Software Fallback)</td>
            <td class="p-4 font-mono text-xs text-gray-300">libsvtav1, libx265, libx264</td>
            <td class="p-4 text-gray-400">All Platforms</td>
            <td class="p-4">AV1 (SVT-AV1), HEVC, H.264</td>
          </tr>
        </tbody>
      </table>
    </div>
  </section>

  <!-- NVIDIA Reference Table -->
  <section class="space-y-3">
    <h2 class="section-title text-emerald-400 border-b border-emerald-500/30 pb-2">NVIDIA (NVENC) Generations</h2>
    <div class="table-shell">
      <table class="w-full text-sm text-left">
        <thead class="table-head">
          <tr>
            <th class="p-4">GPU Series</th>
            <th class="p-4">Example GPUs</th>
            <th class="p-4">Encoder Hardware</th>
            <th class="p-4">Codec Support (Encode)</th>
          </tr>
        </thead>
        <tbody class="divide-y divide-gray-800/80 text-gray-200">
          <tr class="hover:bg-white/[0.02] transition-colors">
            <td class="p-4 font-semibold text-white">RTX 50 Series (Blackwell)</td>
            <td class="p-4">RTX 5090, RTX 5080, RTX 5070 Ti, RTX 5070</td>
            <td class="p-4">9th Gen NVENC</td>
            <td class="p-4 space-x-2"><span class="font-semibold text-emerald-400">AV1</span><span class="font-semibold text-sky-400">HEVC</span><span class="text-gray-300">H.264</span></td>
          </tr>
          <tr class="hover:bg-white/[0.02] transition-colors">
            <td class="p-4 font-semibold text-white">RTX 40 Series (Ada)</td>
            <td class="p-4">RTX 4090, 4080, 4070 Ti, 4060, 4050 (Laptop)</td>
            <td class="p-4">8th Gen NVENC</td>
            <td class="p-4 space-x-2"><span class="font-semibold text-emerald-400">AV1</span><span class="font-semibold text-sky-400">HEVC</span><span class="text-gray-300">H.264</span></td>
          </tr>
          <tr class="hover:bg-white/[0.02] transition-colors">
            <td class="p-4 font-semibold text-white">RTX 30 Series (Ampere)</td>
            <td class="p-4">RTX 3090 Ti, 3080, 3070, 3060, 3050</td>
            <td class="p-4">7th Gen NVENC</td>
            <td class="p-4 space-x-2"><span class="text-amber-300">(No AV1)</span><span class="font-semibold text-sky-400">HEVC</span><span class="text-gray-300">H.264</span></td>
          </tr>
          <tr class="hover:bg-white/[0.02] transition-colors">
            <td class="p-4 font-semibold text-white">RTX 20 / GTX 16 Series (Turing)</td>
            <td class="p-4">RTX 2080 Ti, 2070 Super, GTX 1660 Ti, 1650 Super</td>
            <td class="p-4">6th Gen NVENC</td>
            <td class="p-4 space-x-2"><span class="font-semibold text-sky-400">HEVC</span><span class="text-gray-300">H.264</span></td>
          </tr>
          <tr class="hover:bg-white/[0.02] transition-colors">
            <td class="p-4 font-semibold text-white">GTX 10 Series (Pascal)</td>
            <td class="p-4">GTX 1080 Ti, 1070, 1060, 1050</td>
            <td class="p-4">5th Gen NVENC</td>
            <td class="p-4 space-x-2"><span class="font-semibold text-sky-400">HEVC (8-bit)</span><span class="text-gray-300">H.264</span></td>
          </tr>
        </tbody>
      </table>
    </div>
  </section>

  <div class="card text-sm text-gray-400">
    <strong class="text-gray-200">Note:</strong> The codec dropdown only shows hardware encoders that pass a runtime probe on your system. Systems without a working GPU device or driver use SVT-AV1 CPU for AV1, with x264/x265 retained for H.264/HEVC compatibility.
  </div>
</div>
