<script lang="ts">
	import { api, type ContainerUpdate } from '#lib/api.js';
	import ImageUpdateText from '#lib/components/ImageUpdateText.svelte';
	import { i18n, t } from '#lib/i18n/index.svelte.js';
	import { load } from '#lib/load.svelte.js';

	const overview = load(api.updates);
	const info = $derived(overview.data);

	const hasNewer = (c: ContainerUpdate) => !!(c.newer || c.newer_major || c.rebuilt);
	const groups = $derived(
		[
			{ key: 'outdated', items: info?.containers.filter(hasNewer) ?? [] },
			{ key: 'unknown', items: info?.containers.filter((c) => !hasNewer(c) && c.reason) ?? [] },
			{ key: 'current', items: info?.containers.filter((c) => !hasNewer(c) && !c.reason) ?? [] }
		].filter((g) => g.items.length)
	);

	// The registries are asked in the background after a scan: show answers as they come in.
	$effect(() => {
		if (!info?.checking) return;
		const timer = setInterval(() => {
			api
				.updates()
				.then((d) => (overview.data = d))
				.catch(() => {}); // what is shown stays; the next round tries again
		}, 3000);
		return () => clearInterval(timer);
	});
</script>

<h1 class="mb-2 text-2xl font-semibold tracking-tight">{t('updates.title')}</h1>
<p class="mb-6 text-sm text-muted">{t('updates.intro')}</p>

{#if overview.error}
	<p class="text-sm text-red-700 dark:text-red-400" role="alert">
		{t('updates.load_failed', { error: overview.error.message })}
	</p>
{:else if info && !info.enabled}
	<section class="card space-y-2 text-sm text-muted">
		<p>{t('updates.off')}</p>
		<p>{t('updates.off_privacy')}</p>
		<p><a href="/sources/" class="text-link hover:underline">{t('updates.to_sources')}</a></p>
	</section>
{:else if info}
	{#if info.checking}
		<p class="mb-4 text-sm text-muted" role="status">{t('updates.checking')}</p>
	{:else if info.checked_at}
		<p class="mb-4 text-sm text-muted">
			{t('updates.checked_at', { date: new Date(info.checked_at).toLocaleString(i18n.locale) })}
		</p>
	{/if}
	<div class="space-y-4">
		{#each groups as group (group.key)}
			<section class="card" aria-labelledby="{group.key}-title">
				<h2 id="{group.key}-title" class="card-title">{t(`updates.group.${group.key}`)}</h2>
				<!-- Focusable, so that it can be scrolled with the keyboard. -->
				<!-- svelte-ignore a11y_no_noninteractive_tabindex -->
				<div
					class="overflow-x-auto"
					tabindex="0"
					role="group"
					aria-labelledby="{group.key}-title"
				>
					<table class="w-full text-left text-sm">
						<thead class="text-xs text-subtle">
							<tr>
								<th class="pr-4 pb-1 font-normal">{t('updates.col_container')}</th>
								<th class="pr-4 pb-1 font-normal">{t('updates.col_image')}</th>
								<th class="pb-1 font-normal">{t('updates.col_result')}</th>
							</tr>
						</thead>
						<tbody>
							{#each group.items as c (c.entity.id)}
								<tr class="border-t border-line align-top">
									<td class="py-1.5 pr-4">
										<a href="/entity/?id={c.entity.id}" class="hover:underline">{c.entity.name}</a>
										{#if c.host}
											<p class="text-xs text-subtle">{c.host.name}</p>
										{/if}
									</td>
									<td class="sm:min-w-40 py-1.5 pr-4 font-mono break-all">{c.image}</td>
									<td class="sm:min-w-36 py-1.5"><ImageUpdateText update={c} /></td>
								</tr>
							{/each}
						</tbody>
					</table>
				</div>
			</section>
		{:else}
			<section class="card"><p class="text-sm text-muted">{t('updates.empty')}</p></section>
		{/each}
	</div>
{/if}
