<script lang="ts">
	import { api, type NetworkInfo } from '#lib/api.js';
	import { kindLabel } from '#lib/format.js';
	import { t } from '#lib/i18n/index.svelte.js';

	let net = $state<NetworkInfo | null>(null);
	let error = $state('');

	$effect(() => {
		api
			.network()
			.then((n) => (net = n))
			.catch((e: Error) => (error = e.message));
	});

	const names = (list: { name: string; process?: string | null }[]) =>
		list.map((e) => (e.process ? `${e.name} (${e.process})` : e.name)).join(', ');
	const bad = 'text-red-700 dark:text-red-400';
</script>

<h1 class="mb-2 text-2xl font-semibold tracking-tight">{t('network.title')}</h1>
<p class="mb-6 text-sm text-muted">{t('network.intro')}</p>

{#if error}
	<p class="text-sm {bad}" role="alert">{t('network.load_failed', { error })}</p>
{:else if net && !net.addresses.length && !net.ports.length}
	<section class="card"><p class="text-sm text-muted">{t('network.empty')}</p></section>
{:else if net}
	<div class="space-y-4">
		{#if net.incomplete}
			<p
				role="status"
				class="rounded-md border border-amber-300 bg-amber-50 p-3 text-sm text-amber-900 dark:border-amber-700 dark:bg-amber-950 dark:text-amber-200"
			>
				{t('network.incomplete', { errors: net.errors.join('; ') })}
			</p>
		{/if}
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
					{#each net.addresses as a (a.ip)}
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
		</section>

		{#each net.ports as m (m.machine.id)}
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
