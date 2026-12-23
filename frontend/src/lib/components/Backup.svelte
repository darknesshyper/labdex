<script lang="ts">
	import { api, type RestoreResult } from '#lib/api.js';
	import { t } from '#lib/i18n/index.svelte.js';

	let { editable, demo, onrestored }: { editable: boolean; demo: boolean; onrestored: () => void } =
		$props();

	let file = $state<File | null>(null);
	let input = $state<HTMLInputElement>();
	let busy = $state(false);
	let error = $state('');
	let result = $state<RestoreResult | null>(null);

	function choose(event: Event & { currentTarget: HTMLInputElement }) {
		file = event.currentTarget.files?.[0] ?? null;
		error = '';
		result = null;
	}

	function reset() {
		file = null;
		if (input) input.value = '';
	}

	async function restore() {
		if (!file) return;
		busy = true;
		error = '';
		try {
			result = await api.restoreBackup(file);
			reset();
			onrestored();
		} catch (e) {
			error = (e as Error).message;
		} finally {
			busy = false;
		}
	}
</script>

<section class="card mt-8" aria-labelledby="backup-title">
	<h2 id="backup-title" class="font-medium">{t('backup.title')}</h2>
	<p class="mt-1 text-sm text-muted">{t('backup.intro')}</p>
	<a class="btn mt-3 inline-block border border-line-strong hover:bg-surface-2" href="/api/backup" download
		>{t('backup.download')}</a
	>

	{#if editable}
		<label class="mt-4 block text-sm">
			<span class="mb-1 block text-muted">{t('backup.choose')}</span>
			<input
				bind:this={input}
				class="input w-full sm:max-w-md"
				type="file"
				accept=".zip,application/zip"
				disabled={busy}
				onchange={choose}
			/>
		</label>
		{#if file}
			<div class="mt-3 rounded-md border border-line bg-surface-2 p-3 text-sm">
				<p>{t('backup.warning')}</p>
				<div class="mt-2 flex flex-wrap gap-2">
					<button
						class="btn border border-red-400 text-red-700 hover:bg-red-50 disabled:opacity-50 dark:text-red-400 dark:hover:bg-red-950/60"
						disabled={busy}
						onclick={restore}>{busy ? t('backup.restoring') : t('backup.confirm')}</button
					>
					<button class="btn text-muted hover:bg-surface" disabled={busy} onclick={reset}
						>{t('config.cancel')}</button
					>
				</div>
			</div>
		{/if}
		{#if result}
			<p class="mt-3 text-sm break-words text-emerald-700 dark:text-emerald-400" role="status">
				{t('backup.done', { scans: result.scans, notes: result.notes, path: result.previous })}
			</p>
		{/if}
		{#if error}
			<p class="mt-3 text-sm break-words text-red-700 dark:text-red-400" role="alert">{error}</p>
		{/if}
	{:else if !demo}
		<p class="mt-3 text-sm text-muted">{t('backup.no_restore')}</p>
	{/if}
</section>
