<script lang="ts">
	import { SvelteFlow, Background, Controls, type Node, type Edge } from '@xyflow/svelte';
	import '@xyflow/svelte/dist/style.css';
	import dagre from '@dagrejs/dagre';
	import { goto } from '$app/navigation';
	import { api } from '#lib/api.js';

	let nodes = $state.raw<Node[]>([]);
	let edges = $state.raw<Edge[]>([]);

	const colors: Record<string, string> = {
		node: '#6366f1',
		vm: '#0ea5e9',
		lxc: '#14b8a6',
		docker_host: '#2563eb',
		linux_host: '#f43f5e',
		container: '#22c55e',
		service: '#a3e635',
		domain: '#f59e0b'
	};

	$effect(() => {
		api.topology().then((all) => {
			// Compose projects are grouping, not infrastructure: they have their own pages.
			const t = {
				nodes: all.nodes.filter((n) => n.kind !== 'compose_project'),
				edges: all.edges.filter((e) => e.type !== 'member_of')
			};
			// API edges point from child to parent ("runs_on"); draw parents on top.
			const g = new dagre.graphlib.Graph();
			g.setGraph({ rankdir: 'BT', nodesep: 24, ranksep: 64 });
			g.setDefaultEdgeLabel(() => ({}));
			for (const n of t.nodes) g.setNode(String(n.id), { width: 170, height: 44 });
			// Only the hierarchy shapes the layout; dependencies are drawn on top of it.
			for (const e of t.edges) if (e.type !== 'depends_on') g.setEdge(String(e.from), String(e.to));
			dagre.layout(g);

			nodes = t.nodes.map((n) => {
				const p = g.node(String(n.id));
				return {
					id: String(n.id),
					position: { x: p.x - 85, y: p.y - 22 },
					data: { label: n.name },
					style: `border: 2px solid ${colors[n.kind] ?? '#71717a'}; width: 170px; background: #18181b; color: #f4f4f5;`
				};
			});
			edges = t.edges.map((e, i) => ({
				id: `e${i}`,
				source: String(e.to),
				target: String(e.from),
				label: e.type === 'routes_to' ? 'Route' : undefined,
				animated: e.type === 'depends_on'
			}));
		});
	});
</script>

<h1 class="mb-4 text-2xl font-semibold">Topologie</h1>
<div class="h-[75vh] overflow-hidden rounded-lg border border-zinc-800">
	<SvelteFlow
		bind:nodes
		bind:edges
		fitView
		onnodeclick={({ node }) => goto(`/entity/?id=${node.id}`)}
	>
		<Background />
		<Controls />
	</SvelteFlow>
</div>
