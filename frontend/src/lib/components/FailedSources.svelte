<script lang="ts">
	// What a failed source reads is missing on the page. Say so, or it looks as if it was gone.
	import { api } from '#lib/api.js';
	import { t } from '#lib/i18n/index.svelte.js';
	import { load } from '#lib/load.svelte.js';

	// Without an answer the page works as before; the sources page shows what is wrong.
	const sources = load(() => api.sources().catch(() => []));
	const failed = $derived((sources.data ?? []).filter((s) => s.state === 'error'));
</script>

{#if failed.length}
	<p class="mb-6 rounded-md border border-amber-300 bg-amber-50 p-3 text-sm text-amber-900 dark:border-amber-700 dark:bg-amber-950 dark:text-amber-200" role="alert">
		{t('sources.not_read', { sources: failed.map((s) => s.name).join(', ') })}
		<a href="/sources/" class="font-medium underline">{t('sources.not_read_link')}</a>
	</p>
{/if}
