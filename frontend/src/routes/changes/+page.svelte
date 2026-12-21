<script lang="ts">
	import { page } from '$app/state';
	import { goto } from '$app/navigation';
	import { api, ApiError, type Change, type Scan, type ScheduleInfo, type StorageInfo } from '#lib/api.js';
	import { i18n, t } from '#lib/i18n/index.svelte.js';
	import LoadError from '#lib/components/LoadError.svelte';
	import DiffView from '#lib/components/DiffView.svelte';

	let scans = $state<Scan[]>([]);
	let changes = $state<Change[]>([]);
	let loadError = $state<Error | null>(null);
	let scanning = $state(false);
	let scanError = $state('');
	let schedule = $state<ScheduleInfo | null>(null);
	let interval = $state(0);
	let saved = $state(false);
	let error = $state('');
	let storage = $state<StorageInfo | null>(null);
	$effect(() => {
		api.storage().then((s) => (storage = s)).catch(() => {});
	});
	const mb = (bytes: number | null) => (bytes === null ? '?' : (bytes / 1e6).toFixed(1));

	// ?scan=<id> picks a scan; without it the newest one is shown.
	const requested = $derived(Number(page.url.searchParams.get('scan')) || null);
	const selected = $derived(scans.find((s) => s.id === requested) ?? scans[0] ?? null);

	const loadScans = () => api.scans(requested).then((s) => (scans = s));
	$effect(() => {
		// Drop a late answer, or a late error, for a ?scan= that is no longer in the address.
		let current = true;
		api
			.scans(requested)
			.then((s) => {
				if (!current) return;
				scans = s;
				loadError = null;
			})
			.catch((e: Error) => {
				if (current) loadError = e;
			});
		return () => {
			current = false;
		};
	});
	$effect(() => {
		api
			.schedule()
			.then((s) => {
				schedule = s;
				interval = s.interval_hours;
			})
			.catch((e: Error) => (error = e.message));
	});
	$effect(() => {
		const id = selected?.id;
		if (id === undefined) return;
		// Drop a late answer for a scan that is no longer selected.
		api
			.changes(id)
			.then((c) => {
				if (selected?.id !== id) return;
				changes = c;
				loadError = null;
			})
			.catch((e: Error) => {
				if (selected?.id === id) loadError = e;
			});
	});

	const date = (s: string) => new Date(s).toLocaleString(i18n.locale);

	function pick(event: Event) {
		const id = Number((event.currentTarget as HTMLSelectElement).value);
		goto(id === scans[0]?.id ? '?' : `?scan=${id}`, { reset: false });
	}

	async function scan() {
		scanning = true;
		scanError = '';
		try {
			await api.scan();
			await loadScans();
			await goto('?', { reset: false });
		} catch (e) {
			scanError =
				e instanceof ApiError && e.status === 409 ? t('changes.scan_running') : (e as Error).message;
		} finally {
			scanning = false;
		}
	}

	async function saveSchedule(event: SubmitEvent) {
		event.preventDefault();
		error = '';
		try {
			schedule = await api.saveSchedule(interval);
			saved = true;
			setTimeout(() => (saved = false), 1500);
		} catch (e) {
			error = String(e);
		}
	}

	const color = { added: 'text-emerald-700 dark:text-emerald-400', removed: 'text-red-700 dark:text-red-400', modified: 'text-amber-700 dark:text-amber-400' };
</script>

<div class="mb-6 flex flex-wrap items-center justify-between gap-4">
	<h1 class="text-2xl font-semibold">{t('changes.title')}</h1>
	<button
		onclick={scan}
		disabled={scanning}
		class="btn btn-primary disabled:opacity-50"
		>{scanning ? t('changes.scanning') : t('changes.scan_now')}</button
	>
</div>
{#if scanError}
	<p class="-mt-4 mb-4 text-sm text-red-700 dark:text-red-400" role="alert">{scanError}</p>
{/if}

<div class="grid gap-6 lg:grid-cols-[2fr_1fr]">
	<div class="min-w-0">
		{#if scans.length}
			<label class="mb-4 flex items-center gap-3 text-sm">
				<span class="text-muted">{t('changes.scan_label')}</span>
				<select
					value={selected?.id}
					onchange={pick}
					class="input min-w-0 py-1"
				>
					{#each scans as s, i (s.id)}
						<option value={s.id}
							>{t('changes.scan_option', {
								id: s.id,
								date: date(s.started_at),
								count: s.changes
							})}{i === 0 ? ` (${t('changes.latest')})` : ''}</option
						>
					{/each}
				</select>
			</label>
		{/if}

		{#if selected && selected.errors.length}
			<div class="mb-4 rounded-card border border-red-300 bg-red-50 p-3 text-sm dark:border-red-900 dark:bg-red-950/40">
				<p class="font-medium text-red-800 dark:text-red-300">
					{t(selected.status === 'failed' ? 'changes.scan_failed' : 'changes.scan_partial', {
						id: selected.id
					})}
				</p>
				<ul class="mt-1 font-mono text-xs text-red-800 dark:text-red-200">
					{#each selected.errors as err, i (i)}<li>{err}</li>{/each}
				</ul>
			</div>
		{/if}

		{#if loadError}
			<LoadError error={loadError} />
		{:else}
			<ul class="divide-y divide-line rounded-card border border-line bg-surface">
				{#each changes as c, i (i)}
					<li class="p-3 text-sm">
						<span class="mr-2 font-medium {color[c.kind]}">{t(`change.${c.kind}`)}</span>
						<a href="/entity/?id={c.entity.id}" class="hover:underline">{c.entity.name}</a>
						{#if c.kind === 'modified'}
							<div class="mt-2 ml-6"><DiffView diff={c.diff} /></div>
						{/if}
					</li>
				{:else}
					<li class="p-3 text-sm text-muted">{t('changes.none')}</li>
				{/each}
			</ul>
		{/if}
	</div>

	<section class="card h-fit min-w-0">
		<h2 class="card-title">{t('schedule.title')}</h2>
		<form onsubmit={saveSchedule} class="flex items-end gap-2">
			<label class="flex-1 text-sm">
				<span class="mb-1 block text-muted">{t('schedule.interval')}</span>
				<input
					type="number"
					min="0"
					max="720"
					step="0.5"
					bind:value={interval}
					disabled={!schedule}
					class="input w-full py-1"
				/>
			</label>
			<button
				disabled={!schedule}
				class="btn btn-primary"
				>{saved ? t('schedule.saved') : t('schedule.save')}</button
			>
		</form>
		{#if error}<p class="mt-2 text-sm text-red-700 dark:text-red-400">{error}</p>{/if}
		{#if schedule}
			<p class="mt-3 text-sm text-muted">
				{schedule.next_run
					? t('schedule.next_run', { date: date(schedule.next_run) })
					: t('schedule.off')}
			</p>
		{/if}
		{#if storage && storage.oldest_scan}
			<p class="mt-1 text-sm text-muted">
				{t('schedule.history', {
					count: storage.scans,
					date: date(storage.oldest_scan),
					size: mb(storage.database_bytes)
				})}
				{storage.keep_days > 0
					? t('schedule.retention', { days: storage.keep_days })
					: t('schedule.retention_off')}
			</p>
		{/if}
	</section>
</div>
