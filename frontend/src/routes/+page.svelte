<script lang="ts">
	import { api, type Entity, type SetupInfo } from '#lib/api.js';
	import FailedSources from '#lib/components/FailedSources.svelte';
	import KindIcon from '#lib/components/KindIcon.svelte';
	import TagFilter from '#lib/components/TagFilter.svelte';
	import { kindLabel, sourceLabel } from '#lib/format.js';
	import { t } from '#lib/i18n/index.svelte.js';
	import { KIND_ORDER } from '#lib/kinds.js';
	import { matchesTags, selectedTags, uniqueTags } from '#lib/tags.js';

	let entities = $state<Entity[]>([]);
	let query = $state('');
	let error = $state('');
	let loaded = $state(false);
	let setup = $state<SetupInfo | null>(null);
	const README = 'https://github.com/darknesshyper/labdex#connect-your-homelab';

	$effect(() => {
		api
			.entities()
			.then(async (e) => {
				// Devices entered by hand do not mean that Labdex is set up.
				if (e.every((x) => x.kind === 'device')) setup = await api.setup().catch(() => null);
				entities = e;
				loaded = true;
			})
			.catch((e) => (error = String(e)));
	});

	const rank = (kind: string) => {
		const i = KIND_ORDER.indexOf(kind);
		return i === -1 ? KIND_ORDER.length : i;
	};

	const groups = $derived.by(() => {
		const q = query.trim().toLowerCase();
		const selected = selectedTags();
		const map = new Map<string, Entity[]>();
		for (const e of entities) {
			if (!matchesTags(e.tags, selected)) continue;
			if (q && !e.name.toLowerCase().includes(q) && !sourceLabel(e).toLowerCase().includes(q)) continue;
			map.set(e.kind, [...(map.get(e.kind) ?? []), e]);
		}
		return [...map.entries()]
			.sort(([a], [b]) => rank(a) - rank(b))
			.map(([kind, items]) => [kind, items.sort((a, b) => a.name.localeCompare(b.name))] as const);
	});

	// File of the API and its text
	const DOWNLOADS = [
		['rackula.zip', 'rackula'],
		['ansible.yaml', 'ansible'],
		['netbox.zip', 'netbox'],
		['inventory.csv', 'csv']
	];
</script>

<div class="mb-6 flex flex-wrap items-center justify-between gap-4">
	<div>
		<h1 class="text-2xl font-semibold tracking-tight">{t('inventory.title')}</h1>
		{#if loaded && entities.length}
			<p class="text-sm text-muted">{t('inventory.count', { count: entities.length })}</p>
		{/if}
	</div>
	{#if loaded}
		<a href="/device/" class="btn border border-line-strong hover:bg-surface-2">{t('device.add')}</a>
	{/if}
	<div class="-mx-3 flex flex-wrap sm:mx-0 sm:ml-auto" role="group" aria-label={t('inventory.downloads')}>
		{#each DOWNLOADS as [file, text] (file)}
			<a
				href="/api/export/{file}"
				download
				title={t(`inventory.${text}_hint`)}
				class="rounded-md px-3 py-1.5 text-sm text-muted hover:bg-surface-2 hover:text-fg"
				>{t(`inventory.${text}`)}</a
			>
		{/each}
	</div>
	<input
		type="search"
		bind:value={query}
		placeholder={t('inventory.search')}
		aria-label={t('inventory.search')}
		class="input w-full sm:w-64"
	/>
</div>

<FailedSources />
<TagFilter tags={uniqueTags(entities.map((e) => e.tags))} />

{#if error}
	<p
		class="card border-red-300 text-sm text-red-700 dark:border-red-900 dark:text-red-300"
		role="alert"
	>
		{error}
	</p>
{:else if !loaded}
	<div class="grid gap-4 md:grid-cols-2" aria-busy="true">
		{#each [0, 1, 2, 3] as i (i)}
			<div class="card h-32 animate-pulse bg-surface-2"></div>
		{/each}
		<span class="sr-only">{t('inventory.loading')}</span>
	</div>
{:else}
	{#if setup && setup.state !== 'ok' && setup.state !== 'demo'}
		<section class="card mx-auto mb-4 max-w-2xl space-y-4 py-8" aria-labelledby="setup-title">
			<div class="flex items-center gap-3">
				<img src="/favicon.svg" alt="" width="40" height="40" class="size-10" />
				<h2 id="setup-title" class="card-title text-lg">{t('setup.title')}</h2>
			</div>
			{#if setup.editable && setup.state !== 'invalid'}
				<p>{t('setup.add_sources')}</p>
				<a class="btn btn-primary mr-3" href="/sources/">{t('setup.open_sources')}</a>
			{:else if setup.state === 'missing'}
				<p>{t('setup.missing', { path: setup.config_file })}</p>
				<ol class="list-decimal space-y-1 pl-6">
					<li>{t('setup.step_copy')}</li>
					<li>{t('setup.step_sources')}</li>
					<li>{t('setup.step_restart')}</li>
				</ol>
				<div>
					<p class="text-sm text-muted">{t('setup.demo_hint')}</p>
					<pre class="mt-1 break-all whitespace-pre-wrap rounded bg-surface-2 p-2 text-xs"><code
							>docker run --rm -p 8000:8000 -e LABDEX_DEMO=1 ghcr.io/darknesshyper/labdex:latest</code
						></pre>
				</div>
			{:else if setup.state === 'invalid'}
				<p>{t('setup.invalid', { path: setup.config_file })}</p>
				<pre class="rounded border border-line bg-surface-2 p-2 text-xs break-words whitespace-pre-wrap" role="alert">{setup.error}</pre>
				<p class="text-sm text-muted">{t('setup.invalid_fix')}</p>
			{:else}
				<p>{t('setup.empty', { path: setup.config_file })}</p>
			{/if}
			<a class="text-sm underline" href={README} target="_blank" rel="noreferrer">{t('setup.docs')}</a>
		</section>
	{:else if entities.length === 0}
		<div class="card py-12 text-center">
			<img src="/favicon.svg" alt="" width="40" height="40" class="mx-auto mb-3 size-10 opacity-80" />
			<p class="text-muted">
				{setup?.state === 'ok' ? t('setup.ready', { count: setup.sources }) : t('inventory.empty')}
			</p>
		</div>
	{/if}
{/if}
{#if entities.length && groups.length === 0}
	<p class="text-sm text-muted">
		{query.trim() ? t('inventory.no_match', { query }) : t('tags.no_match')}
	</p>
{:else if entities.length}
	<!-- Columns instead of a grid: cards of different heights stack without row gaps. -->
	<div class="gap-4 md:columns-2">
		{#each groups as [kind, items] (kind)}
			<section class="card mb-4 break-inside-avoid">
				<h2 class="card-title flex items-center gap-2">
					<KindIcon {kind} size={14} />
					{kindLabel(kind)}
					<span class="ml-auto rounded-full bg-surface-2 px-2 py-0.5 text-[11px] text-muted"
						>{items.length}</span
					>
				</h2>
				<ul class="-mx-2 space-y-0.5">
					{#each items as e (e.id)}
						<li>
							<a
								href="/entity/?id={e.id}"
								class="flex items-center gap-2 rounded-md px-2 py-1.5 text-sm hover:bg-surface-2"
							>
								<span class="truncate">{e.name}</span>
								{#if e.tags.length}
									<span class="hidden min-w-0 truncate text-xs text-muted sm:inline">{e.tags.join(' · ')}</span>
								{/if}
								<span class="ml-auto shrink-0 text-xs text-subtle">{sourceLabel(e)}</span>
							</a>
						</li>
					{/each}
				</ul>
			</section>
		{/each}
	</div>
{/if}
