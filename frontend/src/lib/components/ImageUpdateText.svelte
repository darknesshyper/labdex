<script lang="ts">
	import type { ImageUpdate } from '#lib/api.js';
	import { t } from '#lib/i18n/index.svelte.js';

	let { update }: { update: ImageUpdate } = $props();
	const nothingNew = $derived(!update.newer && !update.newer_major && !update.rebuilt);
</script>

{#if update.newer}
	<p>{t('updates.newer')} <span class="inline-block max-w-full font-mono break-all">{update.newer}</span></p>
{/if}
{#if update.newer_major}
	<p>{t('updates.newer_major')} <span class="inline-block max-w-full font-mono break-all">{update.newer_major}</span></p>
{/if}
{#if update.rebuilt}
	<p>{t('updates.rebuilt')}</p>
{/if}
{#if update.reason}
	<p class="text-muted">{t(`updates.reason.${update.reason}`)}</p>
	{#if update.checked_at}
		<p class="text-xs text-subtle">{t('updates.last_answer')}</p>
	{/if}
{:else if nothingNew}
	<p class="text-muted">{t('updates.up_to_date')}</p>
{/if}
