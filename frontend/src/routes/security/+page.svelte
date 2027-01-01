<script lang="ts">
	import { api, withFinding } from '#lib/api.js';
	import FindingList from '#lib/components/FindingList.svelte';
	import PublicHosts from '#lib/components/PublicHosts.svelte';
	import { t } from '#lib/i18n/index.svelte.js';
	import { load } from '#lib/load.svelte.js';

	const hints = load(api.security);
	const open = load(api.publicHosts);
	const findings = $derived(hints.data);
</script>

<h1 class="mb-2 text-2xl font-semibold tracking-tight">{t('security.title')}</h1>
<p class="mb-6 text-sm text-muted">{t('security.intro')}</p>

{#if open.error}
	<p class="mb-6 text-sm text-red-700 dark:text-red-400" role="alert">
		{t('public.load_failed', { error: open.error.message })}
	</p>
{:else if open.data?.length}
	<PublicHosts hosts={open.data} />
{/if}

{#if hints.error}
	<p class="text-sm text-red-700 dark:text-red-400" role="alert">
		{t('security.load_failed', { error: hints.error.message })}
	</p>
{:else if findings}
	<section class="card">
		{#if findings.length}
			<FindingList {findings} onupdate={(f) => (hints.data = withFinding(findings, f))} />
		{:else}
			<p class="text-sm text-muted">{t('security.none')}</p>
		{/if}
	</section>
{/if}
