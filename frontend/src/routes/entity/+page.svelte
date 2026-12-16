<script lang="ts">
	import { page } from '$app/state';
	import { api, kindLabel, type EntityDetail } from '#lib/api.js';

	const id = $derived(Number(page.url.searchParams.get('id')));
	let detail = $state<EntityDetail | null>(null);
	let note = $state('');
	let saved = $state(false);

	$effect(() => {
		api.entity(id).then((d) => {
			detail = d;
			note = d.note;
		});
	});

	async function save() {
		await api.saveNote(id, note);
		saved = true;
		setTimeout(() => (saved = false), 1500);
	}

	const show = (v: unknown) => (typeof v === 'string' ? v : JSON.stringify(v, null, 1));
</script>

{#if detail}
	<p class="text-sm text-zinc-400">{kindLabel[detail.entity.kind] ?? detail.entity.kind}</p>
	<h1 class="mb-6 text-2xl font-semibold">{detail.entity.name}</h1>

	<div class="grid gap-6 lg:grid-cols-[2fr_1fr]">
		<section class="rounded-lg border border-zinc-800 p-4">
			<h2 class="mb-3 text-sm font-medium text-zinc-400">Wie es läuft</h2>
			<dl class="grid grid-cols-[10rem_1fr] gap-x-4 gap-y-2 text-sm">
				{#each Object.entries(detail.attributes) as [key, value] (key)}
					{#if value !== null && value !== undefined}
						<dt class="text-zinc-400">{key}</dt>
						<dd class="font-mono break-all whitespace-pre-wrap">{show(value)}</dd>
					{/if}
				{/each}
			</dl>
		</section>

		<div class="space-y-6">
			<section class="rounded-lg border border-zinc-800 p-4">
				<h2 class="mb-3 text-sm font-medium text-zinc-400">Eigene Notizen</h2>
				<textarea
					bind:value={note}
					rows="8"
					class="w-full rounded-md border border-zinc-700 bg-zinc-900 p-2 font-mono text-sm"
				></textarea>
				<button onclick={save} class="mt-2 rounded-md bg-indigo-600 px-3 py-1.5 text-sm"
					>{saved ? 'Gespeichert' : 'Speichern'}</button
				>
			</section>
			<section class="rounded-lg border border-zinc-800 p-4">
				<h2 class="mb-3 text-sm font-medium text-zinc-400">Verlauf</h2>
				<ul class="space-y-2 text-sm">
					{#each detail.changes as c, i (i)}
						<li>Scan {c.scan_id}: {c.kind} {Object.keys(c.diff).join(', ')}</li>
					{/each}
				</ul>
			</section>
		</div>
	</div>
{/if}
