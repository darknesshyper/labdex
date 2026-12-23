<script lang="ts">
	import { untrack } from 'svelte';
	import { api } from '#lib/api.js';
	import { t } from '#lib/i18n/index.svelte.js';
	import { uniqueTags } from '#lib/tags.js';

	/** `tags` were set by hand and can be changed here, `labelTags` come from the container. */
	let { id, tags, labelTags }: { id: number; tags: string[]; labelTags: string[] } = $props();

	let own = $state(untrack(() => tags));
	let input = $state('');
	let saving = $state(false);
	let error = $state('');
	let known = $state<string[]>([]);

	async function save(next: string[]) {
		saving = true;
		error = '';
		try {
			own = await api.saveTags(id, next);
			return true;
		} catch (e) {
			error = e instanceof Error ? e.message : String(e);
			return false;
		} finally {
			saving = false;
		}
	}

	async function add(event: SubmitEvent) {
		event.preventDefault();
		if (saving || !input.trim()) return;
		if (await save([...own, input])) input = '';
	}

	// Suggesting the tags in use keeps one group from getting two names.
	async function suggest() {
		if (known.length) return;
		known = await api.entities().then((all) => uniqueTags(all.map((e) => e.tags)), () => []);
	}

	const chip = 'inline-flex max-w-full items-center rounded-full border border-line-strong text-xs';
</script>

<section class="card" aria-labelledby="tags-title">
	<h2 class="card-title" id="tags-title">{t('tags.title')}</h2>
	{#if own.length || labelTags.length}
		<ul class="mb-3 flex flex-wrap gap-1.5">
			{#each own as tag (tag)}
				<li class={chip}>
					<a href="/?tag={encodeURIComponent(tag)}" class="truncate py-1 pl-2.5 hover:underline">{tag}</a>
					<button
						class="min-h-6 min-w-6 px-2 text-muted hover:text-fg"
						aria-label={t('tags.remove', { tag })}
						disabled={saving}
						onclick={() => save(own.filter((o) => o !== tag))}>×</button
					>
				</li>
			{/each}
			{#each labelTags.filter((l) => !own.includes(l)) as tag (tag)}
				<li class="{chip} border-dashed" title={t('tags.from_label')}>
					<a href="/?tag={encodeURIComponent(tag)}" class="truncate px-2.5 py-1 hover:underline">{tag}</a>
				</li>
			{/each}
		</ul>
	{/if}
	<form class="flex gap-2" onsubmit={add}>
		<input
			bind:value={input}
			onfocus={suggest}
			maxlength="50"
			list="known-tags"
			aria-label={t('tags.new')}
			placeholder={t('tags.placeholder')}
			class="input w-full min-w-0"
		/>
		<datalist id="known-tags">
			{#each known as tag (tag)}<option value={tag}></option>{/each}
		</datalist>
		<button class="btn btn-primary" disabled={saving || !input.trim()}>{t('tags.add')}</button>
	</form>
	{#if labelTags.length}
		<p class="mt-2 text-xs text-muted">{t('tags.label_hint')}</p>
	{/if}
	{#if error}
		<p class="mt-2 text-sm text-red-700 dark:text-red-400" role="alert">{t('tags.save_failed', { error })}</p>
	{/if}
</section>
