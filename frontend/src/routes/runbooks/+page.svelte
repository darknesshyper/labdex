<script lang="ts">
	import { api, type RebuildStep, type RunbookSummary } from '#lib/api.js';
	import LoadError from '#lib/components/LoadError.svelte';
	import { kindLabel } from '#lib/format.js';
	import { t } from '#lib/i18n/index.svelte.js';
	import { load } from '#lib/load.svelte.js';

	const list = load(api.runbooks);
	const books = $derived(list.data ?? []);
	// Ticked off and read completely: a missing source can hide gaps.
	const isComplete = (b: RunbookSummary) => b.open_tasks === 0 && !b.incomplete && !b.kept;

	const order = load(api.rebuildOrder);
	const steps = $derived(order.data ?? []);
	const reasons = (s: RebuildStep) =>
		[
			...s.roles.map((r) => t(`runbook.role.${r}`)),
			...(s.needs.length
				? [t('runbook.order_needs', { names: s.needs.map((n) => n.name).join(', ') })]
				: [])
		].join(' · ');

	const emergency = load(api.emergency);
	let text = $state('');
	let saving = $state(false);
	let saved = $state(false);
	let saveFailed = $state(false);

	$effect(() => {
		text = emergency.data?.markdown ?? '';
	});

	async function save() {
		saving = true;
		saved = false;
		saveFailed = false;
		try {
			await api.saveEmergency(text);
			saved = true;
			setTimeout(() => (saved = false), 1500);
		} catch {
			saveFailed = true;
		} finally {
			saving = false;
		}
	}
</script>

<h1 class="mb-2 text-2xl font-semibold tracking-tight">{t('runbook.title')}</h1>
<p class="mb-4 max-w-3xl text-sm text-muted">{t('runbook.intro')}</p>

{#if books.length}
	<div class="mb-6 flex flex-wrap items-center gap-3">
		<a href="/api/export/handbook.html" download class="btn btn-primary">{t('runbook.handbook')}</a>
		<p class="max-w-xl text-sm text-muted">{t('runbook.handbook_hint')}</p>
	</div>
{/if}

<section class="card mb-6 max-w-3xl">
	<h2 class="card-title" id="emergency-title">{t('runbook.emergency')}</h2>
	<p class="mb-2 text-sm text-muted" id="emergency-hint">{t('runbook.emergency_hint')}</p>
	{#if emergency.error}
		<LoadError error={emergency.error} />
	{:else}
		<textarea
			aria-labelledby="emergency-title"
			aria-describedby={saveFailed ? 'emergency-hint emergency-error' : 'emergency-hint'}
			bind:value={text}
			disabled={!emergency.data}
			rows="5"
			maxlength="100000"
			class="input w-full p-2 font-mono"
		></textarea>
		<button onclick={save} disabled={saving || !emergency.data} class="btn btn-primary mt-2"
			>{saved ? t('entity.saved') : t('entity.save')}</button
		>
		{#if saveFailed}
			<p id="emergency-error" class="mt-2 text-sm text-red-700 dark:text-red-400" role="alert">
				{t('runbook.emergency_error')}
			</p>
		{/if}
	{/if}
</section>

{#if order.error}<LoadError error={order.error} />{/if}
{#if steps.length > 1}
	<section class="card mb-6 max-w-3xl">
		<h2 class="card-title" id="order-title">{t('runbook.order')}</h2>
		<p class="mb-2 text-sm text-muted">{t('runbook.order_intro')}</p>
		<ol class="list-decimal space-y-1 pl-6" aria-labelledby="order-title">
			{#each steps as s (s.id)}
				<li>
					<a
						href={s.runbook ? `/runbook/?id=${s.id}` : `/entity/?id=${s.id}`}
						class="font-medium hover:underline">{s.name}</a
					>
					{#if reasons(s)}<span class="text-sm text-muted">{reasons(s)}</span>{/if}
				</li>
			{/each}
		</ol>
	</section>
{/if}

{#if list.error}<LoadError error={list.error} />{/if}
{#if list.data?.length === 0}
	<p class="text-muted">{t('runbook.empty')}</p>
{/if}

{#if books.length}
	<p class="mb-3 max-w-3xl text-sm text-muted">
		{t('runbook.overview', { complete: books.filter(isComplete).length, count: books.length })}
	</p>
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
					{#if isComplete(b)}
						<span class="text-emerald-700 dark:text-emerald-400">{t('runbook.complete')}</span>
					{:else}
						<span class={b.open_tasks > 0 ? 'text-amber-700 dark:text-amber-400' : ''}
							>{t('runbook.open_tasks', { count: b.open_tasks })}</span
						>
					{/if}
				</p>
				{#if b.gaps.files || b.gaps.backup || b.gaps.secrets}
					<ul class="mt-1 list-disc pl-5 text-sm text-muted">
						{#if b.gaps.files}<li>{t('runbook.gap_files', { count: b.gaps.files })}</li>{/if}
						{#if b.gaps.backup}<li>{t('runbook.gap_backup')}</li>{/if}
						{#if b.gaps.secrets}<li>{t('runbook.gap_secrets', { count: b.gaps.secrets })}</li>{/if}
					</ul>
				{/if}
				{#if b.incomplete}
					<p class="mt-1 text-sm text-amber-700 dark:text-amber-400">{t('runbook.incomplete_short')}</p>
				{/if}
				{#if b.kept}
					<p class="mt-1 text-sm text-amber-700 dark:text-amber-400">{t('runbook.kept_short')}</p>
				{/if}
			</a>
		</li>
	{/each}
</ul>
