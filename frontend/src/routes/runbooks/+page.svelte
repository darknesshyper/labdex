<script lang="ts">
	import { api, type RunbookSummary } from '#lib/api.js';
	import { kindLabel } from '#lib/format.js';
	import { t } from '#lib/i18n/index.svelte.js';

	let books = $state<RunbookSummary[]>([]);
	let loaded = $state(false);
	let error = $state('');

	$effect(() => {
		api
			.runbooks()
			.then((b) => {
				books = b;
				loaded = true;
			})
			.catch((e) => (error = String(e)));
	});
</script>

<h1 class="mb-2 text-2xl font-semibold tracking-tight">{t('runbook.title')}</h1>
<p class="mb-4 max-w-3xl text-sm text-muted">{t('runbook.intro')}</p>

{#if books.length}
	<div class="mb-6 flex flex-wrap items-center gap-3">
		<a href="/api/export/handbook.html" download class="btn btn-primary">{t('runbook.handbook')}</a>
		<p class="max-w-xl text-sm text-muted">{t('runbook.handbook_hint')}</p>
	</div>
{/if}

{#if error}<p class="text-red-700 dark:text-red-400">{error}</p>{/if}
{#if loaded && books.length === 0}
	<p class="text-muted">{t('runbook.empty')}</p>
{/if}

<ul class="grid gap-3 md:grid-cols-2 lg:grid-cols-3">
	{#each books as b (b.id)}
		<li>
			<a
				href="/runbook/?id={b.id}"
				class="card block hover:border-line-strong"
			>
				<p class="text-xs text-subtle">{kindLabel(b.kind)}</p>
				<p class="text-lg font-medium">{b.name}</p>
				<p class="mt-1 text-sm text-muted">
					{t('runbook.steps', { count: b.steps })} ·
					<span class="{b.open_tasks > 0 ? 'text-amber-700 dark:text-amber-400' : ''}"
						>{t('runbook.open_tasks', { count: b.open_tasks })}</span
					>
				</p>
			</a>
		</li>
	{/each}
</ul>
