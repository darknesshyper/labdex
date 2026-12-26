<script lang="ts">
	import { api } from '#lib/api.js';
	import TagFilter from '#lib/components/TagFilter.svelte';
	import { kindLabel } from '#lib/format.js';
	import { t } from '#lib/i18n/index.svelte.js';
	import { load } from '#lib/load.svelte.js';
	import { matchesTags, selectedTags, uniqueTags } from '#lib/tags.js';

	const overview = load(api.network);
	const net = $derived(overview.data);

	const selected = $derived(selectedTags());
	const tagsOf = (e: { id: number }) => net?.tags[e.id];
	const matches = (e: { id: number }) => matchesTags(tagsOf(e), selected);
	const tags = $derived(
		uniqueTags([
			...(net?.addresses ?? []).flatMap((a) => [...a.used_by, ...a.named_by].map(tagsOf)),
			...(net?.ports ?? []).flatMap((m) => [m.machine, ...m.ports.map((p) => p.by)].map(tagsOf))
		])
	);
	// A tagged machine keeps all of its ports, any other only those of tagged entries.
	const machines = $derived(
		(net?.ports ?? [])
			.map((m) => (matches(m.machine) ? m : { ...m, ports: m.ports.filter((p) => matches(p.by)) }))
			.filter((m) => !selected.length || m.ports.length)
	);
	// A tagged container has no address of its own here, so the one of its machine stays.
	const addresses = $derived.by(() => {
		const kept = new Set(machines.map((m) => m.machine.id));
		return (net?.addresses ?? []).filter(
			(a) =>
				!selected.length ||
				a.used_by.some((e) => kept.has(e.id)) ||
				[...a.used_by, ...a.named_by].some(matches)
		);
	});

	const names = (list: { name: string; process?: string | null }[]) =>
		list.map((e) => (e.process ? `${e.name} (${e.process})` : e.name)).join(', ');
	const bad = 'text-red-700 dark:text-red-400';
</script>

<h1 class="mb-2 text-2xl font-semibold tracking-tight">{t('network.title')}</h1>
<p class="mb-6 text-sm text-muted">{t('network.intro')}</p>

{#if net?.incomplete}
	<p
		role="status"
		class="mb-4 rounded-md border border-amber-300 bg-amber-50 p-3 text-sm text-amber-900 dark:border-amber-700 dark:bg-amber-950 dark:text-amber-200"
	>
		{t('network.incomplete', { errors: net.errors.join('; ') })}
	</p>
{/if}

{#if overview.error}
	<p class="text-sm {bad}" role="alert">{t('network.load_failed', { error: overview.error.message })}</p>
{:else if net && !net.addresses.length && !net.ports.length}
	<section class="card"><p class="text-sm text-muted">{t('network.empty')}</p></section>
{:else if net}
	<TagFilter {tags} hint={t('tags.network_hint')} />
	<div class="space-y-4">
		<section class="card" aria-labelledby="conflicts-title">
			<h2 id="conflicts-title" class="card-title">{t('network.conflicts')}</h2>
			{#if net.conflicts.length}
				<ul class="space-y-1 text-sm {bad}" role="alert">
					{#each net.conflicts as c, i (i)}
						<li>
							{#if c.type === 'ip'}
								{t('network.ip_conflict', { ip: c.ip, names: names(c.entities) })}
							{:else}
								{t('network.port_conflict', {
									port: c.port,
									proto: c.proto,
									machine: c.machine.name,
									names: names(c.entities)
								})}
							{/if}
						</li>
					{/each}
				</ul>
			{:else}
				<p class="text-sm text-muted">{t('network.no_conflicts')}</p>
			{/if}
		</section>

		<section class="card" aria-labelledby="ips-title">
			<h2 id="ips-title" class="card-title">{t('network.addresses')}</h2>
			{#if !addresses.length}<p class="text-sm text-muted">{t('tags.no_match')}</p>{:else}
			<div class="overflow-x-auto">
			<table class="w-full text-left text-sm">
				<thead class="text-xs text-subtle">
					<tr>
						<th class="pr-4 pb-1 font-normal">{t('network.col_ip')}</th>
						<th class="pr-4 pb-1 font-normal">{t('network.col_used_by')}</th>
						<th class="pb-1 font-normal">{t('network.col_named_by')}</th>
					</tr>
				</thead>
				<tbody>
					{#each addresses as a (a.ip)}
						<tr class="border-t border-line align-top">
							<td class="py-1 pr-4 font-mono {a.conflict ? bad : ''}">
								{a.ip}
								{#if a.conflict}<span class="ml-1 text-xs">({t('network.conflict')})</span>{/if}
							</td>
							<td class="py-1 pr-4">
								{#each a.used_by as e, i (e.id)}
									{#if i}{', '}{/if}<a
										href="/entity/?id={e.id}"
										class="hover:underline"
										aria-label="{e.name} ({kindLabel(e.kind)})">{e.name}</a
									>
									<span class="text-xs text-subtle" aria-hidden="true">{kindLabel(e.kind)}</span>
								{/each}
							</td>
							<td class="py-1">
								{#each a.named_by as e, i (e.id)}
									{#if i}{', '}{/if}<a href="/entity/?id={e.id}" class="hover:underline">{e.name}</a>
									<span class="text-xs text-subtle">{t(`network.via.${e.via}`)}</span>
								{/each}
							</td>
						</tr>
					{/each}
				</tbody>
			</table>
			</div>
			{/if}
		</section>

		{#each machines as m (m.machine.id)}
			<section class="card" aria-labelledby="ports-{m.machine.id}">
				<h2 id="ports-{m.machine.id}" class="card-title">
					{t('network.ports')} · <a href="/entity/?id={m.machine.id}" class="hover:underline">{m.machine.name}</a>
				</h2>
				<div class="overflow-x-auto">
				<table class="w-full text-left text-sm">
					<thead class="text-xs text-subtle">
						<tr>
							<th class="pr-4 pb-1 font-normal">{t('network.col_port')}</th>
							<th class="pr-4 pb-1 font-normal">{t('network.col_address')}</th>
							<th class="pb-1 font-normal">{t('network.col_by')}</th>
						</tr>
					</thead>
					<tbody>
						{#each m.ports as p, i (i)}
							<tr class="border-t border-line {p.conflict ? bad : ''}">
								<td class="py-1 pr-4 font-mono">
									{p.port}/{p.proto}
									{#if p.conflict}<span class="ml-1 text-xs">({t('network.conflict')})</span>{/if}
								</td>
								<td class="py-1 pr-4 font-mono">{p.address || '*'}</td>
								<td class="py-1">
									<a href="/entity/?id={p.by.id}" class="hover:underline">{p.by.name}</a>
									{#if p.by.process}<span class="text-xs text-subtle">{p.by.process}</span>{/if}
								</td>
							</tr>
						{/each}
					</tbody>
				</table>
				</div>
			</section>
		{/each}
	</div>
{/if}
