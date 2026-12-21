<script lang="ts">
	import { t } from '#lib/i18n/index.svelte.js';

	// Long files are cut to the first lines until the reader asks for the rest.
	let { code, limit = 25 }: { code: string; limit?: number } = $props();
	let open = $state(false);
	// A trailing newline does not start another line.
	const lines = $derived(code.replace(/\n$/, '').split('\n'));
	const long = $derived(lines.length > limit + 5);
	const shown = $derived(long && !open ? lines.slice(0, limit).join('\n') : code);
</script>

<div class="overflow-hidden rounded-md border border-line bg-surface-2">
	<!-- Focusable, so that it can be scrolled with the keyboard. -->
	<!-- svelte-ignore a11y_no_noninteractive_tabindex -->
	<pre class="overflow-x-auto p-3 font-mono text-xs leading-relaxed focus-visible:-outline-offset-2" tabindex="0">{shown}</pre>
	{#if long}
		<button
			onclick={() => (open = !open)}
			aria-expanded={open}
			class="w-full border-t border-line px-3 py-1.5 text-left text-xs text-link hover:bg-surface"
			>{open ? t('entity.show_less') : t('entity.show_more', { count: lines.length })}</button
		>
	{/if}
</div>
