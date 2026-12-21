<script lang="ts">
  import { page } from '$app/stores';

  $: status = $page.status || 500;
  $: isNotFound = status === 404;
  $: errorMessage = $page.error?.message || (isNotFound ? 'The page you are looking for does not exist.' : 'An unexpected error occurred.');
</script>

<svelte:head>
  <title>{status} — 8mb.local</title>
</svelte:head>

<div class="max-w-lg mx-auto py-16 px-4">
  <div class="card text-center space-y-5 p-8">
    <div class="mx-auto flex h-16 w-16 items-center justify-center rounded-2xl bg-indigo-500/10 border border-indigo-500/25 text-indigo-300" aria-hidden="true">
      <svg viewBox="0 0 24 24" class="h-8 w-8" fill="none" stroke="currentColor" stroke-width="1.75" stroke-linecap="round" stroke-linejoin="round">
        <circle cx="12" cy="12" r="9" />
        <path d="M12 8v4" />
        <path d="M12 16h.01" />
      </svg>
    </div>

    <div class="space-y-2">
      <span class="badge border-indigo-500/40 bg-indigo-950/60 text-indigo-200 tabular-nums">
        Error {status}
      </span>
      <h1 class="page-title">
        {isNotFound ? 'Page not found' : 'Something went wrong'}
      </h1>
      <p class="text-sm text-gray-400 leading-relaxed">
        {errorMessage}
      </p>
    </div>

    <div class="flex items-center justify-center gap-2.5 flex-wrap pt-2">
      <a href="/" class="btn-primary text-sm px-5">Back to Compress</a>
      <a href="/queue" class="btn-secondary text-sm px-4">View Queue</a>
    </div>
  </div>
</div>
