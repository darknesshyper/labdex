<script lang="ts">
	import { api, type NotifyTarget } from '#lib/api.js';
	import { t } from '#lib/i18n/index.svelte.js';

	let targets = $state<NotifyTarget[]>([]);
	let error = $state('');
	let testing = $state(false);
	/** One result per target, in the order of the targets. */
	let results = $state<{ error: string | null }[]>([]);

	$effect(() => {
		api
			.notifications()
			.then((list) => (targets = list))
			.catch((e: Error) => (error = t('notify.load_failed', { error: e.message })));
	});

	async function test() {
		testing = true;
		error = '';
		results = [];
		try {
			results = await api.testNotifications();
		} catch (e) {
			error = (e as Error).message;
		} finally {
			testing = false;
		}
	}
</script>

{#if targets.length || error}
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
						{#if results[i]}
							{#if results[i].error}
								<span class="text-red-700 dark:text-red-400"
									>{t('notify.failed', { error: results[i].error })}</span
								>
							{:else}
								<span class="text-emerald-700 dark:text-emerald-400">{t('notify.sent')}</span>
							{/if}
						{/if}
					</li>
				{/each}
			</ul>
		{/if}
		{#if error}<p class="mt-2 text-sm break-words text-red-700 dark:text-red-400" role="alert">{error}</p>{/if}
	</section>
{/if}
