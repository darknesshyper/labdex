<script lang="ts">
	import { has, t } from '#lib/i18n/index.svelte.js';

	const REPO = 'https://github.com/darknesshyper/labdex';
	const sections = ['start', 'pages', 'sources', 'secrets', 'tips'];

	// Items are numbered keys in the message files; English decides how many there are.
	function items(id: string): number[] {
		const out: number[] = [];
		while (has(`help.sections.${id}.items.${out.length}`)) out.push(out.length);
		return out;
	}
</script>

<h1 class="mb-2 text-2xl font-semibold tracking-tight">{t('help.title')}</h1>
<p class="mb-6 text-sm text-muted">{t('help.intro')}</p>

<div class="grid items-start gap-6 md:grid-cols-[12rem_1fr]">
	<nav class="card text-sm lg:sticky lg:top-20" aria-labelledby="help-toc">
		<h2 id="help-toc" class="card-title mb-2">{t('help.toc')}</h2>
		<ul class="space-y-1">
			{#each sections as id (id)}
				<li><a class="text-link hover:underline" href="#{id}">{t(`help.sections.${id}.title`)}</a></li>
			{/each}
		</ul>
	</nav>

	<div class="space-y-4">
		{#each sections as id (id)}
			<section id={id} class="card scroll-mt-40 lg:scroll-mt-20" aria-labelledby="{id}-title">
				<h2 id="{id}-title" class="mb-3 text-lg font-semibold">{t(`help.sections.${id}.title`)}</h2>
				<ul class="list-disc space-y-1.5 pl-5 text-sm">
					{#each items(id) as i (i)}
						<li>{t(`help.sections.${id}.items.${i}`)}</li>
					{/each}
				</ul>
			</section>
		{/each}

		<section class="card text-sm">
			<p class="mb-2 text-muted">{t('help.more')}</p>
			<ul class="flex flex-wrap gap-x-6 gap-y-1">
				<li><a class="text-link hover:underline" href="{REPO}#readme" target="_blank" rel="noreferrer">{t('help.readme')}<span class="sr-only"> ({t('help.new_tab')})</span></a></li>
				<li><a class="text-link hover:underline" href="{REPO}/issues/new/choose" target="_blank" rel="noreferrer">{t('help.issues')}<span class="sr-only"> ({t('help.new_tab')})</span></a></li>
			</ul>
		</section>
	</div>
</div>
