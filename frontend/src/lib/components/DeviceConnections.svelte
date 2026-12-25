<script lang="ts">
	import { onDestroy } from 'svelte';
	import { api, type Device, type DeviceRelationDraft, type Entity } from '#lib/api.js';
	import { kindLabel, relationLabel } from '#lib/format.js';
	import { t } from '#lib/i18n/index.svelte.js';
	import { KIND_ORDER } from '#lib/kinds.js';

	/** What a device entered by hand supplies or needs (issue #98). */
	let { id, onchange }: { id: number; onchange: () => Promise<void> } = $props();

	// The most common ones first: a UPS or switch supplies something.
	const RELATIONS: Pick<DeviceRelationDraft, 'type' | 'direction'>[] = [
		{ type: 'connected_to', direction: 'in' },
		{ type: 'connected_to', direction: 'out' },
		{ type: 'depends_on', direction: 'in' },
		{ type: 'depends_on', direction: 'out' },
		{ type: 'runs_on', direction: 'in' },
		{ type: 'runs_on', direction: 'out' }
	];
	// Names of machines, not machines: nothing is plugged into them.
	const HIDDEN = ['dns_record', 'dhcp_lease'];

	let device = $state.raw<Device | null>(null);
	let entities = $state.raw<Entity[]>([]);
	let relation = $state(0);
	let entry = $state<number | null>(null);
	let busy = $state(false);
	let error = $state('');

	$effect(() => {
		Promise.all([api.device(id), api.entities()])
			.then(([d, e]) => {
				device = d;
				entities = e;
			})
			.catch((e: Error) => (error = e.message));
	});

	const groups = $derived(
		KIND_ORDER.filter((kind) => !HIDDEN.includes(kind))
			.map((kind) => ({
				kind,
				items: entities
					.filter((e) => e.kind === kind && e.id !== id)
					.sort((a, b) => a.name.localeCompare(b.name))
			}))
			.filter((g) => g.items.length)
	);

	// The page may show another entry by the time an answer arrives.
	let gone = false;
	onDestroy(() => (gone = true));

	async function run(action: () => Promise<Device>) {
		busy = true;
		error = '';
		try {
			device = await action();
			if (gone) return;
			entry = null;
			// Busy until the page shows this change, so that two never overtake each other.
			await onchange().catch(() => (error = t('device.refresh_failed')));
		} catch (e) {
			error = (e as Error).message;
		} finally {
			busy = false;
		}
	}

	function connect(event: SubmitEvent) {
		event.preventDefault();
		const target = entry;
		if (target === null) return;
		return run(() => api.addDeviceRelation(id, { ...RELATIONS[relation], entity_id: target }));
	}
</script>

<section class="card" aria-labelledby="connections-title">
	<h2 class="card-title" id="connections-title">{t('device.connections')}</h2>
	{#if device?.relations.length}
		<ul class="mb-4 space-y-1 text-sm">
			{#each device.relations as r (r.id)}
				<li class="flex items-baseline gap-2">
					<span class="min-w-0">
						<span class="text-muted">{relationLabel(r.type, r.direction)}</span>
						<a href="/entity/?id={r.entity.id}" class="break-all hover:underline">{r.entity.name}</a>
						<span class="text-xs text-subtle">{kindLabel(r.entity.kind)}</span>
					</span>
					<button
						class="ml-auto shrink-0 rounded px-1.5 text-subtle hover:text-red-700 dark:hover:text-red-400"
						aria-label={t('device.remove', { name: r.entity.name })}
						title={t('device.remove', { name: r.entity.name })}
						disabled={busy}
						onclick={() => run(() => api.deleteDeviceRelation(id, r.id))}>×</button
					>
				</li>
			{/each}
		</ul>
	{:else if device}
		<p class="mb-3 text-sm text-muted">{t('device.connections_none')}</p>
	{/if}
	<form class="space-y-2" onsubmit={connect}>
		<select class="input w-full" aria-label={t('device.relation')} bind:value={relation}>
			{#each RELATIONS as r, i (i)}
				<option value={i}>{relationLabel(r.type, r.direction)}</option>
			{/each}
		</select>
		<select class="input w-full" aria-label={t('device.entry')} bind:value={entry} required>
			<option value={null}>{t('device.choose')}</option>
			{#each groups as g (g.kind)}
				<optgroup label={kindLabel(g.kind)}>
					{#each g.items as e (e.id)}
						<option value={e.id}>{e.name}</option>
					{/each}
				</optgroup>
			{/each}
		</select>
		<button class="btn btn-primary" disabled={busy || entry === null}>{t('device.connect')}</button>
	</form>
	<p class="mt-2 text-xs text-muted">{t('device.connections_hint')}</p>
	{#if error}
		<p class="mt-2 text-sm break-words text-red-700 dark:text-red-400" role="alert">{error}</p>
	{/if}
</section>
