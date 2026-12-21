<script lang="ts">
	import { onMount } from 'svelte';
	import { apiFetch, downloadUrl as apiDownloadUrl, extractApiError } from '$lib/api';
	import { downloadFile } from '$lib/activeJob';

	interface HistoryEntry {
		timestamp: string;
		filename: string;
		original_size_mb: number;
		compressed_size_mb: number;
		reduction_percent: number;
		video_codec: string;
		audio_codec: string;
		target_mb: number;
		preset: string;
		duration_seconds: number;
		task_id: string;
		container?: string;
		tune?: string;
		audio_bitrate_kbps?: number;
		max_width?: number;
		max_height?: number;
		start_time?: string;
		end_time?: string;
		encoder?: string;
	}

	let entries: HistoryEntry[] = [];
	let historyEnabled = false;
	let loading = true;
	let error = '';

	async function fetchHistory() {
		loading = true;
		error = '';
		try {
			const response = await apiFetch('/api/history', { cache: 'no-store' });
			if (!response.ok) throw new Error(extractApiError(await response.text(), response.status));
			const data = await response.json();
			entries = data.entries || [];
			historyEnabled = !!data.enabled;
		} catch (e) {
			error = e instanceof Error ? e.message : 'Unknown error';
		} finally {
			loading = false;
		}
	}

	async function clearAllHistory() {
		if (!confirm('Are you sure you want to clear all compression history?')) return;

		try {
			const response = await apiFetch('/api/history', { method: 'DELETE' });
			if (!response.ok) throw new Error(extractApiError(await response.text(), response.status));
			entries = [];
		} catch (e) {
			error = e instanceof Error ? e.message : 'Failed to clear history';
		}
	}

	async function deleteEntry(taskId: string) {
		try {
			const response = await apiFetch(`/api/history/${encodeURIComponent(taskId)}`, { method: 'DELETE' });
			if (!response.ok) throw new Error(extractApiError(await response.text(), response.status));
			entries = entries.filter((e) => e.task_id !== taskId);
		} catch (e) {
			error = e instanceof Error ? e.message : 'Failed to delete entry';
		}
	}

	function formatDate(isoString: string): string {
		const date = new Date(isoString);
		return date.toLocaleString();
	}

	function formatDuration(seconds: number): string {
		if (seconds < 60) return `${seconds.toFixed(1)}s`;
		const minutes = Math.floor(seconds / 60);
		const secs = Math.floor(seconds % 60);
		return `${minutes}m ${secs}s`;
	}

	function labelOrDash(v?: string | number) {
		if (v === undefined || v === null || v === '') return '—';
		return String(v);
	}

	onMount(fetchHistory);
</script>

<svelte:head>
	<title>Compression History - 8mb.local</title>
</svelte:head>

<div class="max-w-5xl mx-auto space-y-6">
	<div class="flex items-center justify-between gap-4 flex-wrap">
		<div>
			<h1 class="page-title">Compression History</h1>
			<p class="text-sm text-gray-400 mt-0.5">Review past encodes, size savings, and quick download links.</p>
		</div>
	</div>

	{#if loading}
		<div class="card text-center text-gray-400">Loading history…</div>
	{:else if error}
		<div class="card border-red-500/60 bg-red-950/25 text-red-300 flex items-center justify-between gap-3 flex-wrap" role="alert">
			<span>{error}</span>
			<button class="btn-secondary text-sm" on:click={fetchHistory}>Retry</button>
		</div>
	{:else if !historyEnabled}
		<div class="card border-indigo-500/40 bg-indigo-950/25 text-center text-indigo-200 space-y-1">
			<p>History tracking is currently disabled.</p>
			<p class="text-sm">
				Enable it in <a href="/settings" class="text-sky-400 underline hover:text-sky-300">Settings</a> to track your compression jobs.
			</p>
		</div>
	{:else if entries.length === 0}
		<div class="card py-12 px-6 text-center flex flex-col items-center gap-3">
			<div class="flex h-14 w-14 items-center justify-center rounded-2xl bg-indigo-500/10 border border-indigo-500/25 text-indigo-300" aria-hidden="true">
				<svg viewBox="0 0 24 24" class="h-7 w-7" fill="none" stroke="currentColor" stroke-width="1.75" stroke-linecap="round" stroke-linejoin="round">
					<path d="M3 12a9 9 0 1 0 9-9 9.75 9.75 0 0 0-6.74 2.74L3 8" />
					<path d="M3 3v5h5" />
					<path d="M12 7v5l4 2" />
				</svg>
			</div>
			<div>
				<h3 class="text-base font-semibold text-white">No compression history yet</h3>
				<p class="text-sm text-gray-400 mt-1 max-w-sm">Completed jobs will appear here with size savings, codecs, and quick download links.</p>
			</div>
			<div class="pt-1">
				<a href="/" class="btn-primary text-sm px-4">Compress a video</a>
			</div>
		</div>
	{:else}
		<div class="flex items-center justify-between gap-2 flex-wrap">
			<p class="text-sm text-gray-400">{entries.length} {entries.length === 1 ? 'entry' : 'entries'}</p>
			<button class="btn-danger text-sm" on:click={clearAllHistory}>Clear All</button>
		</div>

		<div class="space-y-4">
			{#each entries as entry (entry.task_id)}
				<div class="card hover:border-gray-700/90 flex flex-col md:flex-row md:items-start justify-between gap-4">
					<div class="flex-1 flex flex-col sm:flex-row gap-6 flex-wrap min-w-0">
						<div class="flex-1 min-w-[200px]">
							<h3 class="text-base font-semibold text-white break-words">{entry.filename}</h3>
							<p class="text-xs text-gray-400 mt-1">{formatDate(entry.timestamp)}</p>
						</div>

						<div class="flex flex-col gap-1.5 text-sm min-w-[170px]">
							<div class="flex justify-between gap-4">
								<span class="text-gray-400">Original:</span>
								<span class="text-gray-200 tabular-nums">{entry.original_size_mb.toFixed(2)} MB</span>
							</div>
							<div class="flex justify-between gap-4">
								<span class="text-gray-400">Compressed:</span>
								<span class="text-gray-200 tabular-nums">{entry.compressed_size_mb.toFixed(2)} MB</span>
							</div>
							<div class="flex justify-between gap-4 items-center">
								<span class="text-gray-400">Reduction:</span>
								<span class="badge bg-emerald-950/70 text-emerald-300 border-emerald-500/40 tabular-nums">{entry.reduction_percent.toFixed(1)}% smaller</span>
							</div>
						</div>

						<div class="flex flex-col gap-1.5 text-sm min-w-[160px]">
							<div class="flex justify-between gap-3 items-center">
								<span class="text-gray-400">Video:</span>
								<span class="pill">{entry.video_codec}</span>
							</div>
							<div class="flex justify-between gap-3 items-center">
								<span class="text-gray-400">Audio:</span>
								<span class="pill">{entry.audio_codec}</span>
							</div>
							<div class="flex justify-between gap-3 items-center">
								<span class="text-gray-400">Preset:</span>
								<span class="pill">{entry.preset}</span>
							</div>
							{#if entry.container}
								<div class="flex justify-between gap-3 items-center">
									<span class="text-gray-400">Container:</span>
									<span class="pill">{entry.container}</span>
								</div>
							{/if}
							{#if entry.encoder}
								<div class="flex justify-between gap-3 items-center">
									<span class="text-gray-400">Encoder:</span>
									<span class="pill">{entry.encoder}</span>
								</div>
							{/if}
							<div class="flex justify-between gap-3 items-center">
								<span class="text-gray-400">Time:</span>
								<span class="pill tabular-nums">{formatDuration(entry.duration_seconds)}</span>
							</div>
							{#if entry.max_width || entry.max_height || entry.start_time || entry.end_time}
								<div class="flex justify-between gap-3 items-center">
									<span class="text-gray-400">Trim:</span>
									<span class="pill tabular-nums">{labelOrDash(entry.start_time)} → {labelOrDash(entry.end_time)}</span>
								</div>
							{/if}
						</div>
					</div>

					<div class="flex gap-2 shrink-0">
						<button
							class="btn-secondary text-sm"
							on:click={async () => {
								try {
									await downloadFile(apiDownloadUrl(entry.task_id), entry.filename);
								} catch (err: any) {
									error = err?.message || 'Download failed. Try again.';
								}
							}}
						>
							Download
						</button>
						<button class="btn-danger text-sm" on:click={() => deleteEntry(entry.task_id)}>
							Delete
						</button>
					</div>
				</div>
			{/each}
		</div>
	{/if}
</div>
