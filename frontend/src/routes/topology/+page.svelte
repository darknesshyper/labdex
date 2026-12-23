<script lang="ts">
	import { SvelteFlow, Background, Controls, type Node, type Edge } from '@xyflow/svelte';
	import '@xyflow/svelte/dist/style.css';
	import dagre from '@dagrejs/dagre';
	import { goto } from '$app/navigation';
	import { untrack } from 'svelte';
	import { api } from '#lib/api.js';
	import KindIcon from '#lib/components/KindIcon.svelte';
	import LoadError from '#lib/components/LoadError.svelte';
	import TopologyDownload from '#lib/components/TopologyDownload.svelte';
	import { kindLabel } from '#lib/format.js';
	import { t } from '#lib/i18n/index.svelte.js';
	import { load } from '#lib/load.svelte.js';
	import { KIND_ORDER, kindStyle } from '#lib/kinds.js';

	const topology = load(api.topology);
	let nodes = $state.raw<Node[]>([]);
	let edges = $state.raw<Edge[]>([]);
	let kinds = $state<string[]>([]);

	$effect(() => {
		const all = topology.data;
		if (!all) return;
		// Compose projects are grouping, not infrastructure: they have their own pages.
		// DNS records and DHCP leases would flood the graph; they are listed in the inventory.
		// A backup datastore links to every guest and would draw a line to each of them.
		const hidden = new Set(['compose_project', 'dns_record', 'dhcp_lease', 'backup_store']);
		const shown = new Set(all.nodes.filter((n) => !hidden.has(n.kind)).map((n) => n.id));
		const topo = {
			nodes: all.nodes.filter((n) => shown.has(n.id)),
			edges: all.edges.filter(
				(e) => e.type !== 'member_of' && shown.has(e.from) && shown.has(e.to)
			)
		};
		// API edges point from child to parent ("runs_on"); draw parents on top.
		const g = new dagre.graphlib.Graph();
		g.setGraph({ rankdir: 'BT', nodesep: 24, ranksep: 64 });
		g.setDefaultEdgeLabel(() => ({}));
		for (const n of topo.nodes) g.setNode(String(n.id), { width: 170, height: 44 });
		// Only the hierarchy shapes the layout; dependencies are drawn on top of it.
		for (const e of topo.edges) if (e.type !== 'depends_on') g.setEdge(String(e.from), String(e.to));
		dagre.layout(g);

		kinds = KIND_ORDER.filter((k) => topo.nodes.some((n) => n.kind === k));
		nodes = topo.nodes.map((n) => {
			const p = g.node(String(n.id));
			return {
				id: String(n.id),
				position: { x: p.x - 85, y: p.y - 22 },
				data: { label: n.name },
				ariaRole: 'link',
				// Let assistive technology announce the link role instead of Flow's "node".
				domAttributes: { 'aria-roledescription': undefined },
				style: `border: 1px solid var(--color-line-strong); border-left: 4px solid ${kindStyle(n.kind).color}; border-radius: 8px; width: 170px; background: var(--color-surface); color: var(--color-fg); font-size: 12px;`
			};
		});
		edges = topo.edges.map((e, i) => ({
			id: `e${i}`,
			source: String(e.to),
			target: String(e.from),
			label: e.type === 'routes_to' ? untrack(() => t('topology.route')) : undefined,
			data: { route: e.type === 'routes_to' },
			animated: e.type === 'depends_on'
		}));
	});

	// Translate labels without re-running the layout and moving dragged nodes.
	$effect(() => {
		const label = t('topology.route');
		const names = new Map(
			topology.data?.nodes.map((n) => [String(n.id), `${n.name}, ${kindLabel(n.kind)}`])
		);
		untrack(() => {
			nodes = nodes.map((n) => ({ ...n, ariaLabel: names.get(n.id) }));
			edges = edges.map((e) => (e.data?.route ? { ...e, label } : e));
		});
	});

	function openOnEnter(event: KeyboardEvent) {
		const target = event.target;
		if (event.key !== 'Enter' || event.repeat || event.isComposing) return;
		if (!(target instanceof HTMLElement) || !target.matches('.svelte-flow__node')) return;
		// Svelte Flow normally uses Enter to select. Only override it on the node itself.
		event.preventDefault();
		event.stopPropagation();
		target.click();
	}
</script>

<h1 class="mb-4 text-2xl font-semibold tracking-tight">{t('topology.title')}</h1>
{#if topology.error}
	<LoadError error={topology.error} />
{:else}
	{#if kinds.length}
		<ul class="mb-3 flex flex-wrap gap-x-4 gap-y-1 text-xs text-muted" aria-label={t('topology.legend')}>
			{#each kinds as kind (kind)}
				<li class="flex items-center gap-1.5"><KindIcon {kind} size={12} />{kindLabel(kind)}</li>
			{/each}
		</ul>
	{/if}
	<div class="topology h-[75vh] overflow-hidden rounded-card border border-line bg-surface">
		<SvelteFlow
			bind:nodes
			bind:edges
			fitView
			edgesFocusable={false}
			ariaLabelConfig={{ 'node.a11yDescription.default': t('topology.keyboard') }}
			onkeydowncapture={openOnEnter}
			onnodeclick={({ node }) => goto(`/entity/?id=${node.id}`)}
		>
			<Background />
			<Controls />
			{#if topology.data && nodes.length}
				<TopologyDownload topology={topology.data} {nodes} {edges} {kinds} />
			{/if}
		</SvelteFlow>
	</div>
{/if}

<style>
	.topology :global(.svelte-flow__node:focus-visible) {
		outline: 3px solid var(--color-accent);
		outline-offset: 3px;
	}
</style>
