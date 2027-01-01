<script lang="ts">
	import type { PublicHost } from '#lib/api.js';
	import { formatValue } from '#lib/format.js';
	import { t } from '#lib/i18n/index.svelte.js';

	let { host }: { host: PublicHost } = $props();
	const badge = 'shrink-0 rounded border px-1.5 text-xs';
</script>

{#if host.login_required}
	<span
		class="{badge} border-emerald-300 bg-emerald-50 text-emerald-800 dark:border-emerald-800 dark:bg-emerald-950/60 dark:text-emerald-300"
		>{t('public.login')}</span
	>
{/if}
{#if host.status && host.status !== 'healthy'}
	<span class="{badge} border-line-strong bg-surface-2 text-muted"
		>{t('public.tunnel', { status: formatValue('tunnel_status', host.status) })}</span
	>
{/if}
