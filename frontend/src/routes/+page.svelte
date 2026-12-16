<script lang="ts">
	import { api, kindLabel, type Entity } from '#lib/api.js';

	let entities = $state<Entity[]>([]);
	let query = $state('');
	let error = $state('');
	let loaded = $state(false);

	$effect(() => {
		api
			.entities()
			.then((e) => {
				entities = e;
				loaded = true;
			})
			.catch((e) => (error = String(e)));
	});

	const groups = $derived.by(() => {
		const q = query.toLowerCase();
		const map = new Map<string, Entity[]>();
		for (const e of entities.filter((e) => e.name.toLowerCase().includes(q))) {
			map.set(e.kind, [...(map.get(e.kind) ?? []), e]);
		}
		return [...map.entries()];
	});
</script>

<div class="mb-6 flex items-center justify-between gap-4">
	<h1 class="text-2xl font-semibold">Inventory</h1>
	<input
		bind:value={query}
		placeholder="Search…"
		class="w-64 rounded-md border border-zinc-700 bg-zinc-900 px-3 py-1.5 text-sm"
	/>
</div>

{#if error}<p class="text-red-400">{error}</p>{/if}
{#if loaded && entities.length === 0}
	<p class="text-zinc-400">No data yet. Start a scan under "Changes".</p>
{/if}

<div class="grid gap-6 md:grid-cols-2">
	{#each groups as [kind, items] (kind)}
		<section class="rounded-lg border border-zinc-800 p-4">
			<h2 class="mb-3 text-sm font-medium text-zinc-400">
				{kindLabel[kind] ?? kind} · {items.length}
			</h2>
			<ul class="space-y-1">
				{#each items as e (e.id)}
					<li>
						<a href="/entity/?id={e.id}" class="block rounded px-2 py-1 hover:bg-zinc-800">
							{e.name}
							<span class="text-xs text-zinc-500">{e.source}</span>
						</a>
					</li>
				{/each}
			</ul>
		</section>
	{/each}
</div>
