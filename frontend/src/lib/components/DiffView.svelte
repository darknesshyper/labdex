<script lang="ts">
	import type { FieldDiff } from '#lib/api.js';
	import { t } from '#lib/i18n/index.svelte.js';

	let { diff }: { diff: Record<string, FieldDiff> } = $props();

	const show = (v: unknown) =>
		v === null || v === undefined || v === ''
			? '–'
			: typeof v === 'string'
				? v
				: JSON.stringify(v);
	/** Text of a file: its content as a string, or a whole file entry ({path, content, ...}). */
	const fileText = (v: unknown): string | null => {
		if (typeof v === 'string') return v.includes('\n') ? v : null;
		const content = (v as { content?: unknown } | null)?.content;
		return typeof content === 'string' ? content : null;
	};
	/** Lines of a changed file. A file that is new or gone shows all its lines as + or - (an empty one has none). */
	const fileLines = (d: FieldDiff): string[] | null => {
		if (d.lines) return d.lines;
		const [text, sign] =
			d.old == null ? [fileText(d.new), '+'] : d.new == null ? [fileText(d.old), '-'] : [null, ''];
		return !text ? null : text.replace(/\n$/, '').split('\n').map((l) => sign + l);
	};
	const lineClass = (line: string) =>
		line.startsWith('+')
			? 'text-emerald-700 dark:text-emerald-400'
			: line.startsWith('-')
				? 'text-red-700 dark:text-red-400'
				: line.startsWith('@@')
					? 'text-subtle'
					: 'text-muted';
</script>

<dl class="space-y-1 font-mono text-xs">
	{#each Object.entries(diff) as [field, d] (field)}
		{@const lines = fileLines(d)}
		<div>
			<dt class="text-muted">{field}</dt>
			<dd class="ml-4 break-all">
				{#if lines}
					<!-- Focusable, so that it can be scrolled with the keyboard. -->
					<!-- svelte-ignore a11y_no_noninteractive_tabindex -->
					<pre tabindex="0" role="region" aria-label={field} class="max-h-96 overflow-auto rounded border border-line bg-surface-2 p-2">{#each lines as line, i (i)}<span
								class={lineClass(line)}>{line}</span
							>{'\n'}{/each}</pre>
				{:else if d.added || d.removed}
					{#each d.removed ?? [] as v, i (i)}
						<div class="text-red-700 dark:text-red-400">− {show(v)}</div>
					{/each}
					{#each d.added ?? [] as v, i (i)}
						<div class="text-emerald-700 dark:text-emerald-400">+ {show(v)}</div>
					{/each}
					{#if !d.added?.length && !d.removed?.length}
						<div class="text-muted">{t('diff.reordered')}</div>
					{/if}
				{:else}
					<span class="text-red-700 line-through decoration-red-400/50 dark:text-red-400">{show(d.old)}</span>
					<span class="text-subtle">→</span>
					<span class="text-emerald-700 dark:text-emerald-400">{show(d.new)}</span>
				{/if}
			</dd>
		</div>
	{/each}
</dl>
