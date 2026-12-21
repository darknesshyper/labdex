<script lang="ts">
	import { api, type NotifyTarget } from '#lib/api.js';
	import { t } from '#lib/i18n/index.svelte.js';

	/** `result` once it was tested: null where it worked, otherwise what went wrong. */
	let targets = $state<(NotifyTarget & { result?: string | null })[]>([]);
	let loadError = $state('');
	let error = $state('');
	let testing = $state(false);

	$effect(() => {
		api
			.notifications()
			.then((list) => (targets = list))
			.catch((e: Error) => (loadError = e.message));
	});

	async function test() {
		testing = true;
		error = '';
		targets = targets.map((target) => ({ ...target, result: undefined }));
		try {
			// The answer also names the targets: config.yaml may have changed since the page loaded.
			targets = (await api.testNotifications()).map(({ error, ...target }) => ({ ...target, result: error }));
			loadError = '';
		} catch (e) {
			error = (e as Error).message;
		} finally {
			testing = false;
		}
	}
</script>

{#if targets.length || error || loadError}
	<section class="card mt-8" aria-labelledby="notify-title">
		<div class="flex flex-wrap items-center gap-3">
			<h2 id="notify-title" class="font-medium">{t('notify.title')}</h2>
			{#if targets.length}
				<button
					class="btn ml-auto border border-line-strong hover:bg-surface-2 disabled:opacity-50"
					onclick={test}
					disabled={testing}>{testing ? t('notify.testing') : t('notify.test')}</button
				>
			{/if}
		</div>
		{#if targets.length}
			<p class="mt-1 text-sm text-muted">{t('notify.intro')}</p>
			<ul class="mt-3 space-y-1 text-sm" aria-live="polite">
				{#each targets as target, i (i)}
					<li>
						{target.name}
						<span class="text-muted">
							{#if target.name !== target.type}{target.type} ·{/if}
							{target.events.map((e) => t(`notify.event.${e}`)).join(', ')}
						</span>
						{#if target.result !== undefined}
							{#if target.result}
								<span class="text-red-700 dark:text-red-400"
									>{t('notify.failed', { error: target.result })}</span
								>
							{:else}
								<span class="text-emerald-700 dark:text-emerald-400">{t('notify.sent')}</span>
							{/if}
						{/if}
					</li>
				{/each}
			</ul>
		{/if}
		{#if loadError}
			<p class="mt-2 text-sm break-words text-red-700 dark:text-red-400" role="alert">
				{t('notify.load_failed', { error: loadError })}
			</p>
		{/if}
		{#if error}<p class="mt-2 text-sm break-words text-red-700 dark:text-red-400" role="alert">{error}</p>{/if}
	</section>
{/if}
