<script lang="ts">
	import { api, type ConfigView } from '#lib/api.js';
	import { t } from '#lib/i18n/index.svelte.js';

	let { config, onsaved }: { config: ConfigView; onsaved: (v: ConfigView) => void } = $props();

	// Start from what is stored; typing is not reset when the page reloads the config.
	const start = (() => config)();
	let dir = $state(start.export?.dir ?? '');
	let commit = $state(Boolean(start.export?.git?.commit));
	let push = $state(Boolean(start.export?.git?.push));
	let message = $state(start.export?.git?.message ?? 'Update homelab documentation');
	let height = $state<number | null>(start.rack?.height ?? null);

	let busy = $state('');
	let error = $state<Record<string, string>>({});
	let done = $state('');

	async function save(section: 'export' | 'rack', e: SubmitEvent) {
		e.preventDefault();
		busy = section;
		error = {};
		done = '';
		const value =
			section === 'export'
				? dir.trim()
					? { dir: dir.trim(), git: { commit, push: commit && push, message } }
					: null
				: height == null
					? null
					: { height };
		try {
			onsaved(await api.saveConfigSection(section, config.version, value));
			done = section;
		} catch (err) {
			error = { [section]: (err as Error).message };
		} finally {
			busy = '';
		}
	}
</script>

<div class="mt-8 grid items-start gap-6 lg:grid-cols-2">
	<form
		class="card space-y-3"
		onsubmit={(e) => save('export', e)}
		oninput={() => done === 'export' && (done = '')}
	>
		<h2 class="font-medium">{t('config.export_title')}</h2>
		<p class="text-sm text-muted">{t('config.export_intro')}</p>
		<label class="block text-sm">
			<span class="mb-1 block font-medium">{t('config.export_dir')}</span>
			<input class="input w-full font-mono" bind:value={dir} placeholder="/data/docs" />
			<span class="mt-1 block text-xs text-muted">{t('config.export_dir_hint')}</span>
		</label>
		<label class="flex items-center gap-2 text-sm">
			<input type="checkbox" bind:checked={commit} disabled={!dir.trim()} />
			{t('config.export_commit')}
		</label>
		<label class="flex items-center gap-2 text-sm">
			<input type="checkbox" bind:checked={push} disabled={!dir.trim() || !commit} />
			{t('config.export_push')}
		</label>
		<label class="block text-sm">
			<span class="mb-1 block font-medium">{t('config.export_message')}</span>
			<input class="input w-full" bind:value={message} disabled={!dir.trim() || !commit} />
		</label>
		{#if error.export}<p class="text-sm text-red-700 dark:text-red-400" role="alert">{error.export}</p>{/if}
		{#if done === 'export'}<p class="text-sm text-emerald-700 dark:text-emerald-400" role="status">{t('config.saved')}</p>{/if}
		<button class="btn btn-primary" disabled={busy === 'export'}>{t('config.save')}</button>
	</form>

	<form
		class="card space-y-3"
		onsubmit={(e) => save('rack', e)}
		oninput={() => done === 'rack' && (done = '')}
	>
		<h2 class="font-medium">{t('config.rack_title')}</h2>
		<label class="block text-sm">
			<span class="mb-1 block font-medium">{t('config.rack_height')}</span>
			<input class="input w-32" type="number" min="1" max="100" bind:value={height} placeholder="42" />
			<span class="mt-1 block text-xs text-muted">{t('config.rack_hint')}</span>
		</label>
		{#if error.rack}<p class="text-sm text-red-700 dark:text-red-400" role="alert">{error.rack}</p>{/if}
		{#if done === 'rack'}<p class="text-sm text-emerald-700 dark:text-emerald-400" role="status">{t('config.saved')}</p>{/if}
		<button class="btn btn-primary" disabled={busy === 'rack'}>{t('config.save')}</button>
	</form>
</div>
