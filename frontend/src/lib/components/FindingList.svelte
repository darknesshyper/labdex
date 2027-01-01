<script lang="ts">
	import { api, type Finding } from '#lib/api.js';
	import { t } from '#lib/i18n/index.svelte.js';

	/** `onupdate` gets a hint after it was accepted or taken back, to show its new state. */
	let {
		findings,
		showEntity = true,
		onupdate
	}: { findings: Finding[]; showEntity?: boolean; onupdate: (finding: Finding) => void } = $props();

	const open = $derived(findings.filter((f) => !f.accepted));
	const accepted = $derived(findings.filter((f) => f.accepted));

	let editing = $state(''); // the hint whose reason is being written
	let reason = $state('');
	let saving = $state(false);
	let error = $state('');

	const idOf = (f: Finding) => `${f.entity.id}|${f.key}`;
	const textOf = (f: Finding) => t(`security.kind.${f.kind}`, f.params);
	const focus = (node: HTMLElement) => node.focus();

	function edit(f: Finding) {
		editing = idOf(f);
		reason = '';
		error = '';
	}

	function cancel() {
		editing = '';
		error = '';
	}

	async function change(request: Promise<Finding>) {
		saving = true;
		error = '';
		try {
			const changed = await request;
			onupdate(changed);
			// Undoing another hint leaves a reason that is being written alone.
			if (editing === idOf(changed)) editing = '';
		} catch (e) {
			error = e instanceof Error ? e.message : String(e);
		} finally {
			saving = false;
		}
	}

	function accept(event: SubmitEvent, f: Finding) {
		event.preventDefault();
		if (!saving) void change(api.acceptHint(f.entity.id, f.key, reason));
	}

	const badge = {
		high: 'border-red-300 bg-red-50 text-red-800 dark:border-red-800 dark:bg-red-950/60 dark:text-red-300',
		medium: 'border-amber-300 bg-amber-50 text-amber-800 dark:border-amber-800 dark:bg-amber-950/60 dark:text-amber-300',
		low: 'border-line-strong bg-surface-2 text-muted'
	};
	const action = 'min-h-6 shrink-0 text-xs text-muted underline hover:text-fg';
</script>

{#snippet row(f: Finding)}
	<span class="mt-0.5 shrink-0 rounded border px-1.5 text-xs {badge[f.severity]}"
		>{t(`security.severity.${f.severity}`)}</span
	>
	<span class="min-w-0 flex-1 break-words">
		{#if showEntity}
			<a href="/entity/?id={f.entity.id}" class="font-medium hover:underline">{f.entity.name}</a>:
		{/if}
		{textOf(f)}
		{#if f.accepted?.reason}
			<span class="block text-muted">{t('security.reason_is', { reason: f.accepted.reason })}</span>
		{/if}
	</span>
{/snippet}

{#if open.length}
	<ul class="space-y-2 text-sm">
		{#each open as f (idOf(f))}
			<li>
				<div class="flex items-start gap-3">
					{@render row(f)}
					{#if editing !== idOf(f)}
						<button
							class={action}
							disabled={saving}
							aria-label={t('security.accept_label', { name: f.entity.name, hint: textOf(f) })}
							onclick={() => edit(f)}>{t('security.accept')}</button
						>
					{/if}
				</div>
				{#if editing === idOf(f)}
					<form class="mt-2 flex flex-wrap items-center gap-2" onsubmit={(e) => accept(e, f)}>
						<input
							class="input min-w-40 flex-1 px-2 py-1"
							aria-label={t('security.reason')}
							placeholder={t('security.reason')}
							maxlength="1000"
							bind:value={reason}
							{@attach focus}
						/>
						<button class="btn btn-primary" disabled={saving}>{t('security.accept')}</button>
						<button type="button" class="btn" disabled={saving} onclick={cancel}
							>{t('security.cancel')}</button
						>
					</form>
				{/if}
			</li>
		{/each}
	</ul>
{:else}
	<p class="text-sm text-muted">{t('security.none_open')}</p>
{/if}

{#if error}
	<p class="mt-2 text-sm text-red-700 dark:text-red-400" role="alert">
		{t('security.accept_failed', { error })}
	</p>
{/if}

{#if accepted.length}
	<details class="mt-4 border-t border-line pt-3 text-sm">
		<summary class="cursor-pointer text-muted"
			>{t('security.accepted', { count: accepted.length })}</summary
		>
		<ul class="mt-2 space-y-2">
			{#each accepted as f (idOf(f))}
				<li class="flex items-start gap-3">
					{@render row(f)}
					<button
						class={action}
						disabled={saving}
						aria-label={t('security.undo_label', { name: f.entity.name, hint: textOf(f) })}
						onclick={() => change(api.undoAcceptHint(f.entity.id, f.key))}
						>{t('security.undo')}</button
					>
				</li>
			{/each}
		</ul>
	</details>
{/if}
