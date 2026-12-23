<script lang="ts">
	import { goto } from '$app/navigation';
	import { page } from '$app/state';
	import { t } from '#lib/i18n/index.svelte.js';
	import { selectedTags, uniqueTags } from '#lib/tags.js';

	/** `tags` are the ones that entries on the page have; without any, nothing is shown. */
	let { tags, hint = '' }: { tags: string[]; hint?: string } = $props();

	const selected = $derived(selectedTags());
	// A selected tag that no entry has any more must stay visible to be turned off.
	const shown = $derived(uniqueTags([tags, selected]));

	function toggle(tag: string) {
		const url = new URL(page.url.href);
		const next = selected.includes(tag) ? selected.filter((s) => s !== tag) : [...selected, tag];
		url.searchParams.delete('tag');
		for (const s of next) url.searchParams.append('tag', s);
		goto(url, { replace: true, reset: false });
	}
</script>

{#if shown.length}
	<div class="mb-4">
		<div role="group" aria-label={t('tags.filter')} class="flex flex-wrap items-center gap-1.5 text-xs">
			<span class="text-muted" aria-hidden="true">{t('tags.title')}</span>
			{#each shown as tag (tag)}
				{@const on = selected.includes(tag)}
				<button
					aria-pressed={on}
					onclick={() => toggle(tag)}
					class="max-w-full truncate rounded-full border px-2.5 py-1 font-medium {on
						? 'border-transparent bg-accent text-accent-fg'
						: 'border-line-strong bg-surface hover:bg-surface-2'}">{tag}</button
				>
			{/each}
		</div>
		{#if hint && selected.length}
			<p class="mt-1.5 text-xs text-muted">{hint}</p>
		{/if}
	</div>
{/if}
