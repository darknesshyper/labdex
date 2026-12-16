<script lang="ts">
	import { api, type Change } from '#lib/api.js';

	let changes = $state<Change[]>([]);
	let scanning = $state(false);

	const load = () => api.changes().then((c) => (changes = c));
	$effect(() => {
		load();
	});

	async function scan() {
		scanning = true;
		try {
			await api.scan();
			await load();
		} finally {
			scanning = false;
		}
	}

	const color = { added: 'text-emerald-400', removed: 'text-red-400', modified: 'text-amber-400' };
	const label = { added: 'neu', removed: 'entfernt', modified: 'geändert' };
</script>

<div class="mb-6 flex items-center justify-between">
	<h1 class="text-2xl font-semibold">Änderungen seit dem letzten Scan</h1>
	<button
		onclick={scan}
		disabled={scanning}
		class="rounded-md bg-indigo-600 px-3 py-1.5 text-sm disabled:opacity-50"
		>{scanning ? 'Scannt…' : 'Jetzt scannen'}</button
	>
</div>

<ul class="divide-y divide-zinc-800 rounded-lg border border-zinc-800">
	{#each changes as c, i (i)}
		<li class="p-3 text-sm">
			<span class="mr-2 font-medium {color[c.kind]}">{label[c.kind]}</span>
			<a href="/entity/?id={c.entity.id}" class="hover:underline">{c.entity.name}</a>
			{#each Object.entries(c.diff) as [field, d] (field)}
				<div class="mt-1 ml-6 font-mono text-xs text-zinc-400">
					{field}: {JSON.stringify(d.old)} → {JSON.stringify(d.new)}
				</div>
			{/each}
		</li>
	{:else}
		<li class="p-3 text-sm text-zinc-400">Keine Änderungen.</li>
	{/each}
</ul>
