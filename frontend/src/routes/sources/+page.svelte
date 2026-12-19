<script lang="ts">
	import {
		api,
		type ConfigSchema,
		type ConfigView,
		type SourceStatus,
		type SourceTest
	} from '#lib/api.js';
	import ConfigSections from '#lib/components/ConfigSections.svelte';
	import SourceForm from '#lib/components/SourceForm.svelte';
	import { i18n, t } from '#lib/i18n/index.svelte.js';

	let sources = $state<SourceStatus[] | null>(null);
	let error = $state('');
	let testing = $state<Record<string, boolean>>({});
	let results = $state<Record<string, SourceTest | { failed: string }>>({});

	let scanning = $state(false);
	let scanDone = $state<{ id: number; status: string } | null>(null);
	let scanError = $state('');

	function load() {
		return api
			.sources()
			.then((s) => (sources = s))
			.catch((e: Error) => (error = e.message));
	}

	$effect(() => {
		load();
	});

	// Editing config.yaml (issue #119). Only offered when the backend allows it.
	let config = $state<ConfigView | null>(null);
	let schema = $state<ConfigSchema | null>(null);
	let configError = $state('');
	let editing = $state<string | null>(null); // a source name, or '_new'
	let confirmDelete = $state<string | null>(null);
	let deleteError = $state('');

	function loadConfig() {
		return Promise.all([api.config(), api.configSchema()])
			.then(([c, sc]) => {
				config = c;
				schema = sc;
				configError = '';
			})
			.catch((e: Error) => (configError = e.message));
	}
	$effect(() => {
		loadConfig();
	});

	async function saved(view: ConfigView) {
		config = { ...config, ...view };
		editing = null;
		error = '';
		await load();
	}

	async function remove(name: string) {
		if (!config) return;
		deleteError = '';
		try {
			await saved(await api.deleteSource(name, config.version));
			confirmDelete = null;
		} catch (e) {
			deleteError = (e as Error).message;
		}
	}

	const configSource = (name: string) => config?.sources.find((c) => c.name === name) ?? null;

	async function scan() {
		scanning = true;
		scanDone = null;
		scanError = '';
		try {
			const result = await api.scan();
			await load();
			results = {};
			scanDone = result;
		} catch (e) {
			scanError = (e as Error).message;
		} finally {
			scanning = false;
		}
	}

	const date = (s: string) => new Date(s).toLocaleString(i18n.locale);

	const badge: Record<SourceStatus['state'], string> = {
		ok: 'border-emerald-300 bg-emerald-50 text-emerald-800 dark:border-emerald-800 dark:bg-emerald-950/60 dark:text-emerald-300',
		error:
			'border-red-300 bg-red-50 text-red-800 dark:border-red-800 dark:bg-red-950/60 dark:text-red-300',
		unknown: 'border-line-strong bg-surface-2 text-muted',
		disabled: 'border-line-strong bg-surface-2 text-muted'
	};

	async function test(name: string) {
		testing[name] = true;
		try {
			results[name] = await api.testSource(name);
		} catch (e) {
			results[name] = { failed: (e as Error).message };
		} finally {
			testing[name] = false;
		}
	}
</script>

<div class="mb-2 flex flex-wrap items-center gap-3">
	<h1 class="text-2xl font-semibold tracking-tight">{t('sources.title')}</h1>
	{#if config?.editable && schema && editing !== '_new'}
		<button class="btn btn-primary ml-auto" onclick={() => (editing = '_new')}>
			{t('config.add')}
		</button>
	{/if}
</div>
<p class="mb-6 text-sm text-muted">{t('sources.intro')}</p>

{#if config && !config.editable && !config.demo}
	<p class="mb-4 rounded-md border border-line bg-surface-2 p-3 text-sm text-muted">
		{t('config.read_only')}
	</p>
{/if}
{#if configError}
	<p class="mb-4 text-sm text-red-700 dark:text-red-400" role="alert">{configError}</p>
{/if}

{#if editing === '_new' && schema && config}
	<section class="card mb-6">
		<h2 class="mb-4 font-medium">{t('config.add')}</h2>
		<SourceForm
			{schema}
			source={null}
			version={config.version}
			onsaved={saved}
			oncancel={() => (editing = null)}
		/>
	</section>
{/if}

{#if error}
	<p class="text-sm text-red-700 dark:text-red-400" role="alert">{t('sources.load_failed', { error })}</p>
{:else if sources && !sources.length}
	<section class="card">
		<p class="text-sm text-muted">
			{config?.editable ? t('config.none_editable') : t('sources.none')}
		</p>
	</section>
{:else if sources}
	{#if scanError}
		<p class="mb-4 text-sm text-red-700 dark:text-red-400" role="alert">{scanError}</p>
	{/if}
	{#if scanDone}
		{@const ok = scanDone.status === 'ok'}
		<p
			class="mb-4 text-sm {ok
				? 'text-emerald-700 dark:text-emerald-400'
				: 'text-red-700 dark:text-red-400'}"
			role="status"
		>
			{ok
				? t('sources.scan_done', { id: scanDone.id })
				: t(scanDone.status === 'failed' ? 'changes.scan_failed' : 'changes.scan_partial', {
						id: scanDone.id
					})}
		</p>
	{/if}
	<ul class="space-y-4">
		{#each sources as s (s.name)}
			{@const r = results[s.name]}
			<li class="card">
				<div class="flex flex-wrap items-center gap-3">
					<h2 class="font-medium">{s.name}</h2>
					<span class="text-sm text-muted">{s.type}</span>
					<span class="rounded border px-1.5 text-xs {badge[s.state]}">{t(`sources.state.${s.state}`)}</span>
					<div class="ml-auto flex flex-wrap gap-2">
						<button
							class="btn border border-line-strong hover:bg-surface-2 disabled:opacity-50"
							onclick={() => test(s.name)}
							disabled={testing[s.name] || !s.enabled}
							>{testing[s.name] ? t('sources.testing') : t('sources.test')}</button
						>
						{#if config?.editable && configSource(s.name)}
							<button
								class="btn border border-line-strong hover:bg-surface-2"
								onclick={() => (editing = editing === s.name ? null : s.name)}
								aria-expanded={editing === s.name}>{t('config.edit')}</button
							>
							{#if confirmDelete === s.name}
								<button
									class="btn border border-red-400 text-red-700 hover:bg-red-50 dark:text-red-400 dark:hover:bg-red-950/60"
									onclick={() => remove(s.name)}>{t('config.delete_confirm')}</button
								>
								<button class="btn text-muted hover:bg-surface-2" onclick={() => (confirmDelete = null)}
									>{t('config.cancel')}</button
								>
							{:else}
								<button
									class="btn text-muted hover:bg-surface-2"
									onclick={() => {
										confirmDelete = s.name;
										deleteError = '';
									}}>{t('config.delete')}</button
								>
							{/if}
						{/if}
					</div>
				</div>
				{#if confirmDelete === s.name && deleteError}
					<p class="mt-2 text-sm text-red-700 dark:text-red-400" role="alert">{deleteError}</p>
				{/if}
				{#if editing === s.name && schema && config}
					<div class="mt-4 border-t border-line pt-4">
						<SourceForm
							{schema}
							source={configSource(s.name)}
							version={config.version}
							onsaved={saved}
							oncancel={() => (editing = null)}
						/>
					</div>
				{/if}
				<p class="mt-2 text-sm text-muted">
					{s.last_success
						? t('sources.last_success', { date: date(s.last_success), count: s.entities })
						: t('sources.never')}
				</p>
				{#if s.error}
					<div class="mt-2 text-sm">
						<p class="text-red-700 dark:text-red-400">
							{#if s.error_scan}{t('sources.error_from', { id: s.error_scan })}{/if}
							<code class="break-all">{s.error}</code>
						</p>
						{#if s.hint}<p class="mt-1 text-muted">{t(`sources.hint.${s.hint}`)}</p>{/if}
					</div>
				{/if}
				{#if r}
					<div class="mt-3 rounded-md border border-line bg-surface-2 p-3 text-sm" role="status">
						{#if 'failed' in r}
							<p class="text-red-700 dark:text-red-400">{r.failed}</p>
						{:else if r.ok}
							<p class="text-emerald-700 dark:text-emerald-400">
								{t('sources.test_ok', { count: r.entities ?? 0, seconds: r.seconds })}
							</p>
							{#if r.kinds}
								<p class="mt-1 text-muted">
									{Object.entries(r.kinds)
										.map(([k, n]) => `${t(`kind.${k}`)}: ${n}`)
										.join(' · ')}
								</p>
							{/if}
							{#if s.state !== 'ok'}
								<div class="mt-2 flex flex-wrap items-center gap-3">
									<p class="text-muted">{t('sources.rescan')}</p>
									<button
										class="btn border border-line-strong hover:bg-surface-2 disabled:opacity-50"
										onclick={scan}
										disabled={scanning}
										>{scanning ? t('sources.scanning') : t('sources.scan_now')}</button
									>
								</div>
							{/if}
						{:else}
							<p class="text-red-700 dark:text-red-400">
								{t('sources.test_failed')} <code class="break-all">{r.error}</code>
							</p>
							{#if r.hint}<p class="mt-1 text-muted">{t(`sources.hint.${r.hint}`)}</p>{/if}
						{/if}
					</div>
				{/if}
			</li>
		{/each}
	</ul>
{/if}

{#if config?.editable}
	<ConfigSections {config} onsaved={(v) => (config = { ...config, ...v })} />
{/if}
