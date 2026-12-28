<script lang="ts">
	import { goto } from '$app/navigation';
	import { page } from '$app/state';
	import { api, type SearchHit } from '#lib/api.js';
	import KindIcon from '#lib/components/KindIcon.svelte';
	import { kindLabel } from '#lib/format.js';
	import { highlight, searchTerms } from '#lib/highlight.js';
	import { t } from '#lib/i18n/index.svelte.js';

	const q = $derived(page.url.searchParams.get('q')?.trim() ?? '');
	const terms = $derived(searchTerms(q));
	let input = $state('');
	let hits = $state<SearchHit[] | null>(null);
	let error = $state('');

	$effect(() => {
		input = q;
		hits = null;
		error = '';
		if (!q) return;
		const asked = q;
		api
			.search(asked)
			.then((h) => {
				if (asked === q) hits = h;
			})
			.catch((e: Error) => {
				if (asked === q) error = e.message;
			});
	});

	function submit(e: SubmitEvent) {
		e.preventDefault();
		const value = input.trim();
		goto(value ? `/search/?q=${encodeURIComponent(value)}` : '/search/');
	}

	function fieldLabel(field: string): string {
		return field === 'note' ? t('search.field_note') : field;
	}
</script>

<h1 class="mb-2 text-2xl font-semibold tracking-tight">{t('search.title')}</h1>
<p class="mb-4 text-sm text-muted">{t('search.hint')}</p>

<form class="mb-6 flex gap-2" role="search" aria-label={t('search.title')} onsubmit={submit}>
	<input
		type="search"
		bind:value={input}
		aria-label={t('search.label')}
		placeholder={t('search.placeholder')}
		class="input w-full max-w-xl"
		data-search-input
	/>
	<button class="btn btn-primary" type="submit">{t('search.title')}</button>
</form>

{#if !q}
	<p class="text-sm text-muted">{t('search.empty')}</p>
{:else if error}
	<p class="text-sm text-red-700 dark:text-red-400" role="alert">{t('search.load_failed', { error })}</p>
{:else if hits}
	<p class="mb-3 text-sm text-muted" aria-live="polite">
		{hits.length ? t('search.results', { count: hits.length, q }) : t('search.none', { q })}
	</p>
	<ul class="space-y-2">
		{#each hits as hit (hit.entity.id)}
			<li class="card min-w-0 py-3">
				<a href="/entity/?id={hit.entity.id}" class="flex items-center gap-2 font-medium text-link">
					<KindIcon kind={hit.entity.kind} size={14} />
					<span class="break-all">{@render marked(hit.entity.name)}</span>
					<span class="text-xs font-normal text-muted">{kindLabel(hit.entity.kind)}</span>
				</a>
				{#if hit.matches.length}
					<dl class="mt-2 space-y-1 text-sm">
						{#each hit.matches as m, i (i)}
							<div class="flex min-w-0 flex-col gap-x-3 sm:flex-row">
								<dt class="shrink-0 font-mono text-xs break-all text-muted sm:w-56 sm:truncate sm:break-normal" title={m.field}>
									{fieldLabel(m.field)}
								</dt>
								<dd class="min-w-0 font-mono text-xs break-words">{@render marked(m.text)}</dd>
							</div>
						{/each}
					</dl>
					{#if hit.more}
						<p class="mt-1 text-xs text-muted">{t('search.more', { count: hit.more })}</p>
					{/if}
				{/if}
			</li>
		{/each}
	</ul>
{/if}

{#snippet marked(text: string)}
	{#each highlight(text, terms) as part, i (i)}{#if part.match}<mark class="rounded-sm bg-accent-soft px-0.5 text-fg">{part.text}</mark>{:else}{part.text}{/if}{/each}
{/snippet}
