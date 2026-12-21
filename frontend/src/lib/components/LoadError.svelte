<script lang="ts">
	import { t } from '#lib/i18n/index.svelte.js';
	import { isNotFound } from '#lib/load.svelte.js';

	/** `missing` is shown on the page of a single entry when that entry does not exist. */
	let {
		error,
		missing
	}: { error: Error; missing?: { title: string; text: string; href: string; back: string } } = $props();
</script>

{#if missing && isNotFound(error)}
	<h1 class="mb-2 text-2xl font-semibold tracking-tight">{missing.title}</h1>
	<p class="mb-4 text-sm text-muted" role="alert">{missing.text}</p>
	<a href={missing.href} class="text-sm text-link hover:underline">{missing.back}</a>
{:else}
	<p class="text-sm text-red-700 dark:text-red-400" role="alert">
		{t('load.failed', { error: error.message })}
	</p>
{/if}
