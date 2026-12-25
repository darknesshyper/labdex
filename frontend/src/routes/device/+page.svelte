<script lang="ts">
	import { goto } from '$app/navigation';
	import { page } from '$app/state';
	import { api, type Device, type DeviceDraft } from '#lib/api.js';
	import LoadError from '#lib/components/LoadError.svelte';
	import { t } from '#lib/i18n/index.svelte.js';
	import { load } from '#lib/load.svelte.js';

	const TYPES: DeviceDraft['device_type'][] = [
		'router',
		'switch',
		'access_point',
		'ups',
		'nas',
		'smart_plug',
		'other'
	];

	// Without an id in the address this page adds a device, else it edits that one.
	const param = $derived(page.url.searchParams.get('id'));
	const id = $derived(param === null ? null : Number(param));
	const device = load<Device | null>(() =>
		id === null ? Promise.resolve(null) : api.device(id)
	);

	let name = $state('');
	let type = $state<DeviceDraft['device_type']>('router');
	let ips = $state('');
	let links = $state('');
	let busy = $state(false);
	let error = $state('');
	let confirmDelete = $state(false);

	$effect(() => {
		const d = device.data;
		name = d?.name ?? '';
		type = (d?.device_type as DeviceDraft['device_type']) ?? 'router';
		ips = d?.ips.join('\n') ?? '';
		links = d?.links.join('\n') ?? '';
		error = '';
		confirmDelete = false;
	});

	// Whoever left this form, or opened another device in it, is not sent anywhere any more.
	let visit = 0;
	$effect(() => {
		void id;
		return () => {
			visit += 1;
		};
	});

	const lines = (text: string) =>
		text
			.split('\n')
			.map((l) => l.trim())
			.filter(Boolean);

	async function run(action: () => Promise<string>) {
		const current = visit;
		busy = true;
		error = '';
		try {
			const next = await action();
			if (current === visit) await goto(next);
		} catch (e) {
			if (current === visit) error = (e as Error).message;
		} finally {
			busy = false;
		}
	}

	function save(event: SubmitEvent) {
		event.preventDefault();
		return run(async () => {
			const draft = { name, device_type: type, ips: lines(ips), links: lines(links) };
			return `/entity/?id=${(await api.saveDevice(id, draft)).id}`;
		});
	}

	const remove = (device: number) =>
		run(async () => {
			await api.deleteDevice(device);
			return '/';
		});
</script>

{#if device.error}
	<LoadError
		error={device.error}
		missing={{
			title: t('device.not_found'),
			text: t('device.not_found_text'),
			href: '/',
			back: t('entity.to_inventory')
		}}
	/>
{:else if id === null || device.data}
	<h1 class="mb-2 text-2xl font-semibold tracking-tight">
		{id === null ? t('device.title_new') : t('device.edit')}
	</h1>
	<p class="mb-6 max-w-2xl text-sm text-muted">{t('device.intro')}</p>

	<form class="card max-w-2xl space-y-4" onsubmit={save}>
		<div class="grid gap-4 sm:grid-cols-2">
			<label class="block text-sm">
				<span class="mb-1 block font-medium">{t('device.name')}</span>
				<input class="input w-full" bind:value={name} required maxlength="200" />
			</label>
			<label class="block text-sm">
				<span class="mb-1 block font-medium">{t('device.type_label')}</span>
				<select class="input w-full" bind:value={type}>
					{#each TYPES as ty (ty)}
						<option value={ty}>{t(`device.type.${ty}`)}</option>
					{/each}
				</select>
			</label>
		</div>
		<div class="text-sm">
			<label class="mb-1 block font-medium" for="device-ips">{t('device.ips')}</label>
			<textarea
				id="device-ips"
				aria-describedby="device-ips-hint"
				class="input block w-full font-mono"
				rows="2"
				bind:value={ips}
			></textarea>
			<span id="device-ips-hint" class="mt-1 block text-xs text-muted">{t('device.ips_hint')}</span>
		</div>
		<div class="text-sm">
			<label class="mb-1 block font-medium" for="device-links">{t('device.links')}</label>
			<textarea
				id="device-links"
				aria-describedby="device-links-hint"
				class="input block w-full font-mono"
				rows="2"
				bind:value={links}
			></textarea>
			<span id="device-links-hint" class="mt-1 block text-xs text-muted">{t('device.links_hint')}</span>
		</div>
		{#if error}
			<p class="text-sm break-words text-red-700 dark:text-red-400" role="alert">{error}</p>
		{/if}
		<div class="flex flex-wrap gap-2">
			<button class="btn btn-primary" disabled={busy || !name.trim()}
				>{id === null ? t('device.create') : t('device.save')}</button
			>
			<a class="btn text-muted hover:bg-surface-2" href={id === null ? '/' : `/entity/?id=${id}`}
				>{t('device.cancel')}</a
			>
		</div>
	</form>

	{#if id !== null}
		<div class="mt-6 flex max-w-2xl flex-wrap items-center gap-3 text-sm">
			{#if confirmDelete}
				<button
					class="btn border border-red-400 text-red-700 hover:bg-red-50 disabled:opacity-50 dark:text-red-400 dark:hover:bg-red-950/60"
					disabled={busy}
					onclick={() => remove(id)}>{t('device.delete_confirm')}</button
				>
				<button class="btn text-muted hover:bg-surface-2" onclick={() => (confirmDelete = false)}
					>{t('device.cancel')}</button
				>
				<span class="text-muted">{t('device.delete_text')}</span>
			{:else}
				<button class="btn text-red-700 hover:bg-surface-2 dark:text-red-400" onclick={() => (confirmDelete = true)}
					>{t('device.delete')}</button
				>
			{/if}
		</div>
	{/if}
{/if}
