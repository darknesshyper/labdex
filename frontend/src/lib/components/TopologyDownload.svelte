<script lang="ts">
	import { Panel, type Edge, type Node } from '@xyflow/svelte';
	import type { Topology } from '#lib/api.js';
	import { kindLabel } from '#lib/format.js';
	import { t } from '#lib/i18n/index.svelte.js';
	import { downloadTopology, type Format } from '#lib/topology-export.js';

	/** `nodes` and `edges` as the page shows them, `kinds` as in its legend. */
	let {
		topology,
		nodes,
		edges,
		kinds
	}: { topology: Topology; nodes: Node[]; edges: Edge[]; kinds: string[] } = $props();

	const formats: Format[] = ['svg', 'png', 'drawio'];
	let failed = $state(false);

	async function save(format: Format) {
		failed = false;
		const kindOf = new Map(topology.nodes.map((n) => [String(n.id), n.kind]));
		try {
			await downloadTopology(format, {
				title: t('topology.title'),
				boxes: nodes.map((n) => ({
					id: n.id,
					kind: kindOf.get(n.id) ?? '',
					label: String(n.data.label),
					x: Math.round(n.position.x),
					y: Math.round(n.position.y),
					width: n.measured?.width ?? 170,
					height: n.measured?.height ?? 40
				})),
				lines: edges.map((e) => ({
					from: e.source,
					to: e.target,
					label: e.label ?? '',
					dashed: !!e.animated
				})),
				legend: kinds.map((kind) => ({ kind, label: kindLabel(kind) }))
			});
		} catch {
			failed = true;
		}
	}
</script>

<Panel position="top-right" class="text-right text-xs">
	<div
		role="group"
		aria-labelledby="topology-download"
		class="flex flex-wrap items-center justify-end gap-1.5"
	>
		<span id="topology-download" class="rounded bg-surface px-1 text-muted">{t('topology.download')}</span>
		{#each formats as format (format)}
			<button
				class="rounded-md border border-line-strong bg-surface px-2 py-1 font-medium hover:bg-surface-2"
				onclick={() => save(format)}>{t(`topology.format.${format}`)}</button
			>
		{/each}
	</div>
	{#if failed}
		<p class="mt-1 rounded bg-surface px-1 text-red-700 dark:text-red-400" role="alert">
			{t('topology.download_failed')}
		</p>
	{/if}
</Panel>
