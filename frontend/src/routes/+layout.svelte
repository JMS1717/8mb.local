<script lang="ts">
	import '../app.css';
	import { onMount } from 'svelte';
	import { page } from '$app/stores';
	import { base } from '$app/paths';
	import { downloadUrl } from '$lib/api';
	import {
		ACTIVE_JOB_KEY,
		ACTIVE_JOB_CHANGED_EVENT,
		autoDownloadOnce,
		clearActiveJobId,
		getActiveJobId,
	} from '$lib/activeJob';
	import { activeJobStreamState, subscribeJobStream } from '$lib/jobStream';
	import { APP_VERSION } from '$lib/generated-version';

	const NAV_ITEMS = [
		{ href: '/', label: 'Compress' },
		{ href: '/batch', label: 'Batch' },
		{ href: '/queue', label: 'Queue' },
		{ href: '/history', label: 'History' },
		{ href: '/settings', label: 'Settings' },
	];

	let unsubscribeStream: (() => void) | null = null;
	let monitoredTaskId: string | null = null;
	let defaultTitle = '8mb.local';

	function stopMonitoring(): void {
		if (unsubscribeStream) {
			try { unsubscribeStream(); } catch {}
			unsubscribeStream = null;
		}
		monitoredTaskId = null;
	}

	function monitorJob(taskId: string | null): void {
		if (!taskId) {
			stopMonitoring();
			return;
		}
		if (taskId === monitoredTaskId) return;
		stopMonitoring();
		monitoredTaskId = taskId;
		unsubscribeStream = subscribeJobStream(taskId, {
			onMessage: (data) => {
				if (monitoredTaskId !== taskId) return;
				if (data?.type === 'done') {
					void autoDownloadOnce(taskId, downloadUrl(taskId));
					clearActiveJobId(taskId);
					stopMonitoring();
				} else if (data?.type === 'error' || data?.type === 'canceled') {
					clearActiveJobId(taskId);
					stopMonitoring();
				}
			},
		});
	}

	function isNavActive(currentPath: string, href: string): boolean {
		if (href === '/') return currentPath === '/';
		return currentPath === href || currentPath.startsWith(`${href}/`);
	}

	// Live tab title indicator when a job is active
	$: if (typeof document !== 'undefined') {
		const snap = $activeJobStreamState;
		if (snap.isActive && snap.taskId) {
			const pct = Math.round(Math.max(0, Math.min(100, snap.progress || 0)));
			document.title = pct > 0 ? `[${pct}%] 8mb.local` : '[…] 8mb.local';
		} else {
			if (document.title.startsWith('[')) {
				document.title = defaultTitle;
			}
		}
	}

	onMount(() => {
		defaultTitle = document.title && !document.title.startsWith('[') ? document.title : '8mb.local';
		monitorJob(getActiveJobId());

		const handleActiveJobChange = (event: Event) => {
			const taskId = (event as CustomEvent<{ taskId: string | null }>).detail?.taskId ?? null;
			if (taskId) monitorJob(taskId);
			else stopMonitoring();
		};

		// Cross-tab sync: follow activeJobId changes initiated in another tab
		const handleStorage = (event: StorageEvent) => {
			if (event.key !== ACTIVE_JOB_KEY) return;
			const nextTaskId = event.newValue || null;
			monitorJob(nextTaskId);
			window.dispatchEvent(new CustomEvent(ACTIVE_JOB_CHANGED_EVENT, { detail: { taskId: nextTaskId } }));
		};

		window.addEventListener(ACTIVE_JOB_CHANGED_EVENT, handleActiveJobChange);
		window.addEventListener('storage', handleStorage);
		return () => {
			window.removeEventListener(ACTIVE_JOB_CHANGED_EVENT, handleActiveJobChange);
			window.removeEventListener('storage', handleStorage);
			stopMonitoring();
		};
	});
</script>

<div class="min-h-screen flex flex-col text-gray-100">
	<header class="sticky top-0 z-30 border-b border-gray-800/80 bg-[#070b14]/85 backdrop-blur-md shadow-sm shadow-black/30">
		<div class="max-w-6xl mx-auto px-4 h-14 flex items-center justify-between gap-3">
			<div class="flex items-center gap-3 min-w-0 shrink-0">
				<a href="/" class="flex items-center gap-2 font-bold text-white shrink-0 rounded-md px-1 py-0.5 hover:text-indigo-200 transition-colors">
					<img
						src="{base}/favicon.svg"
						alt=""
						aria-hidden="true"
						class="h-7 w-7 rounded-lg shadow-sm shadow-indigo-950/60 shrink-0"
					/>
					<span class="text-lg tracking-tight">8mb.local</span>
					{#if APP_VERSION}
						<span class="hidden sm:inline-block text-[11px] font-medium px-1.5 py-0.5 rounded-md bg-gray-900/80 border border-gray-700/80 text-gray-400">v{APP_VERSION}</span>
					{/if}
				</a>

				{#if $activeJobStreamState.isActive && $activeJobStreamState.taskId}
					{@const activePct = Math.round(Math.max(0, Math.min(100, $activeJobStreamState.progress || 0)))}
					<a
						href="/"
						title="Active compression job — click to view"
						class="inline-flex items-center gap-2 rounded-full border border-indigo-500/40 bg-indigo-950/60 hover:bg-indigo-900/60 hover:border-indigo-400/60 px-2.5 py-1 text-xs font-medium text-indigo-200 transition-colors shrink-0"
					>
						<span class="relative flex h-2 w-2 shrink-0" aria-hidden="true">
							<span class="animate-ping absolute inline-flex h-full w-full rounded-full bg-indigo-400 opacity-75"></span>
							<span class="relative inline-flex rounded-full h-2 w-2 bg-indigo-400"></span>
						</span>
						<span class="hidden md:inline-block w-12 h-1.5 rounded-full bg-gray-800 overflow-hidden" aria-hidden="true">
							<span class="block h-full rounded-full bg-gradient-to-r from-indigo-500 to-sky-400 transition-[width] duration-300 motion-reduce:transition-none" style={`width:${activePct}%`}></span>
						</span>
						<span class="tabular-nums">{activePct > 0 ? `${activePct}%` : 'Working…'}</span>
					</a>
				{/if}
			</div>

			<nav aria-label="Main navigation" class="flex items-center gap-1 overflow-x-auto">
				{#each NAV_ITEMS as item}
					{@const active = isNavActive($page.url.pathname, item.href)}
					<a
						href={item.href}
						aria-current={active ? 'page' : undefined}
						class={`px-2.5 sm:px-3 py-1.5 rounded-lg text-sm font-medium whitespace-nowrap transition-colors ${
							active
								? 'bg-indigo-600/20 text-indigo-200 border border-indigo-500/40 shadow-sm shadow-indigo-950/40'
								: 'text-gray-300 hover:text-white hover:bg-gray-800/80 border border-transparent'
						}`}
					>
						{item.label}
					</a>
				{/each}
			</nav>
		</div>
	</header>

	<main class="flex-1 w-full max-w-6xl mx-auto px-4 py-6">
		<slot />
	</main>
</div>
