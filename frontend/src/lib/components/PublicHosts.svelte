<script lang="ts">
	import type { PublicHost } from '#lib/api.js';
	import KindIcon from '#lib/components/KindIcon.svelte';
	import PublicBadges from '#lib/components/PublicBadges.svelte';
	import { kindLabel } from '#lib/format.js';
	import { t } from '#lib/i18n/index.svelte.js';

	let { hosts }: { hosts: PublicHost[] } = $props();
</script>

<section class="card mb-6" aria-labelledby="public-title">
	<h2 class="card-title" id="public-title">{t('public.title')}</h2>
	<p class="mb-4 text-sm text-muted">{t('public.intro')}</p>
	<ul class="divide-y divide-line text-sm">
		{#each hosts as host (host.id)}
			<li class="py-3 first:pt-0 last:pb-0">
				<div class="flex flex-wrap items-center gap-x-3 gap-y-1">
					<a href="/entity/?id={host.id}" class="min-w-0 font-medium break-all hover:underline"
						>{host.name}</a
					>
					<PublicBadges {host} />
				</div>
				{#if host.rules_unknown}
					<p class="mt-1 text-amber-700 dark:text-amber-400">{t('public.rules_unknown')}</p>
				{:else if host.reaches.length}
					<div class="mt-1 flex flex-wrap items-center gap-x-4 gap-y-1 text-muted">
						<span>{t('public.leads_to')}</span>
						{#each host.reaches as e (e.id)}
							<a
								href="/entity/?id={e.id}"
								class="flex min-w-0 items-center gap-1.5 text-fg hover:underline"
								title={kindLabel(e.kind)}
							>
								<KindIcon kind={e.kind} size={14} />
								<span class="break-all">{e.name}</span>
								<span class="sr-only">({kindLabel(e.kind)})</span>
							</a>
						{/each}
					</div>
				{/if}
				{#if host.unmatched.length}
					<p class="mt-1 break-words text-muted">
						{t('public.unmatched', { addresses: host.unmatched.join(', ') })}
					</p>
				{/if}
			</li>
		{/each}
	</ul>
</section>
