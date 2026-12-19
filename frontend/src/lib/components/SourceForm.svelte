<script lang="ts">
	import {
		api,
		type ConfigSchema,
		type ConfigSource,
		type ConfigView,
		type SourceDraft,
		type SourceTest,
		type SshKey
	} from '#lib/api.js';
	import { has, t } from '#lib/i18n/index.svelte.js';
	import SetupHelp from './SetupHelp.svelte';

	let {
		schema,
		source,
		version,
		onsaved,
		oncancel
	}: {
		schema: ConfigSchema;
		/** null adds a new source. */
		source: ConfigSource | null;
		version: string;
		onsaved: (view: ConfigView) => void;
		oncancel: () => void;
	} = $props();

	const types = $derived(Object.keys(schema));

	// The form starts from the stored source; later prop changes do not reset what was typed.
	const start = (() => source)();
	let name = $state(start?.name ?? '');
	let type = $state(start?.type ?? 'proxmox');
	let enabled = $state(start?.enabled ?? true);
	let values = $state<Record<string, unknown>>({ ...(start?.options ?? {}) });
	let secrets = $state<Record<string, string>>({});
	let removed = $state<Record<string, boolean>>({});
	let mapRows = $state<Record<string, { from: string; to: string }[]>>({});

	const fields = $derived(schema[type] ?? []);
	// Options in config.yaml that the form does not know (hand-written): kept as they are.
	const extras = $derived(
		Object.keys(values).filter((k) => !fields.some((f) => f.key === k))
	);

	$effect(() => {
		// Defaults for a new source, or when the type changes.
		for (const f of fields) {
			if (f.kind === 'map') {
				if (!mapRows[f.key]) {
					const current = (values[f.key] ?? {}) as Record<string, string>;
					const rows = Object.entries(current).map(([from, to]) => ({ from, to }));
					mapRows[f.key] = rows.length ? rows : [{ from: '', to: '' }];
				}
			} else if (f.kind !== 'secret' && values[f.key] === undefined && f.default !== null) {
				values[f.key] = f.default;
			}
		}
	});

	let typeChanged = false;
	function changeType(next: string) {
		if (next === type) return;
		type = next;
		typeChanged = true;
		keyFilled = false;
		keyTyped = false;
		result = null;
		error = '';
		values = {};
		secrets = {};
		removed = {};
		mapRows = {};
	}

	function draft(): SourceDraft {
		const options: Record<string, unknown> = {};
		for (const [k, v] of Object.entries(values)) {
			if (fields.some((f) => f.key === k && (f.kind === 'secret' || f.kind === 'map'))) continue;
			options[k] = v;
		}
		for (const f of fields) {
			if (f.kind === 'map') {
				const pairs: Record<string, string> = {};
				for (const r of mapRows[f.key] ?? []) if (r.from.trim()) pairs[r.from] = r.to;
				options[f.key] = pairs;
			}
		}
		const s: Record<string, string | null> = {};
		for (const f of fields.filter((f) => f.kind === 'secret')) {
			if (removed[f.key]) s[f.key] = null;
			else if (secrets[f.key]) s[f.key] = secrets[f.key];
		}
		return { name: name.trim(), type, enabled, options, secrets: s };
	}

	let saving = $state(false);
	let error = $state('');
	async function save(e: SubmitEvent) {
		e.preventDefault();
		saving = true;
		error = '';
		try {
			onsaved(await api.saveSource(source?.name ?? null, version, draft()));
		} catch (err) {
			error = (err as Error).message;
		} finally {
			saving = false;
		}
	}

	let testing = $state(false);
	let result = $state<SourceTest | { failed: string } | null>(null);
	// The result belongs to the draft that was tested: an edit afterwards hides it, and a test
	// still running for an older draft does not show its answer.
	let tested = '';
	async function test() {
		testing = true;
		result = null;
		const d = draft();
		const sig = JSON.stringify(d);
		tested = sig;
		let r: SourceTest | { failed: string };
		try {
			r = await api.testDraft(source?.name ?? null, d);
		} catch (err) {
			r = { failed: (err as Error).message };
		}
		if (tested === sig && JSON.stringify(draft()) === sig) result = r;
		testing = false;
	}
	$effect(() => {
		const sig = JSON.stringify(draft());
		if (sig !== tested) result = null;
	});

	let key = $state<SshKey | null>(null);
	$effect(() => {
		if (type === 'linux' && !key) api.sshKey().then((k) => (key = k)).catch(() => {});
	});
	// A new Linux source, or one switched to Linux, gets the key Labdex keeps in its data folder,
	// once per type change. A stored Linux source keeps its path, and a typed path is never replaced.
	let keyFilled = false;
	let keyTyped = false;
	$effect(() => {
		const fresh = start?.type !== 'linux' || type !== start.type || typeChanged;
		if (fresh && !keyFilled && !keyTyped && type === 'linux' && key) {
			keyFilled = true;
			values.key_file = key.path;
		}
	});

	const label = (k: string) => (has(`config.field.${k}`) ? t(`config.field.${k}`) : k);
	const help = (k: string) => (has(`config.help.${k}`) ? t(`config.help.${k}`) : '');
	const stored = (k: string) => source?.type === type && source?.secrets[k];
	const id = (k: string) => `src-${k}`;
</script>

<form class="space-y-4" onsubmit={save}>
	<div class="grid gap-4 sm:grid-cols-2">
		<label class="block text-sm">
			<span class="mb-1 block font-medium">{t('config.name')}</span>
			<input class="input w-full" bind:value={name} required pattern="[A-Za-z0-9][A-Za-z0-9_.\-]*" />
			<span class="mt-1 block text-xs text-muted">{t('config.name_hint')}</span>
		</label>
		<label class="block text-sm">
			<span class="mb-1 block font-medium">{t('config.type_label')}</span>
			<select class="input w-full" value={type} onchange={(e) => changeType(e.currentTarget.value)}>
				{#each types as ty (ty)}
					<option value={ty}>{has(`config.type.${ty}`) ? t(`config.type.${ty}`) : ty}</option>
				{/each}
			</select>
		</label>
	</div>

	<SetupHelp {type} sshKey={key} onkey={(k) => (key = k)} />

	<div class="grid gap-4 sm:grid-cols-2">
		{#each fields as f (f.key)}
			{#if f.kind === 'bool'}
				<label class="flex items-start gap-2 text-sm sm:col-span-2">
					<input
						type="checkbox"
						class="mt-1"
						checked={Boolean(values[f.key])}
						onchange={(e) => (values[f.key] = e.currentTarget.checked)}
					/>
					<span>
						<span class="font-medium">{label(f.key)}</span>
						{#if help(f.key)}<span class="block text-xs text-muted">{help(f.key)}</span>{/if}
					</span>
				</label>
			{:else if f.kind === 'map'}
				<fieldset class="text-sm sm:col-span-2">
					<legend class="mb-1 font-medium">{label(f.key)}</legend>
					{#if help(f.key)}<p class="mb-2 text-xs text-muted">{help(f.key)}</p>{/if}
					{#each mapRows[f.key] ?? [] as row, i (i)}
						<div class="mb-2 flex gap-2">
							<input class="input w-full font-mono" placeholder="/srv" bind:value={row.from} aria-label={t('config.map_from')} />
							<span class="self-center text-muted">→</span>
							<input class="input w-full font-mono" placeholder="/hostfs/srv" bind:value={row.to} aria-label={t('config.map_to')} />
						</div>
					{/each}
					<button
						type="button"
						class="btn border border-line-strong py-1 hover:bg-surface-2"
						onclick={() => (mapRows[f.key] = [...(mapRows[f.key] ?? []), { from: '', to: '' }])}
						>{t('config.map_add')}</button
					>
				</fieldset>
			{:else if f.kind === 'secret'}
				{@const st = stored(f.key)}
				<div class="text-sm">
					<label for={id(f.key)} class="mb-1 block font-medium">
						{label(f.key)}{#if f.required}*{/if}
					</label>
					<input
						id={id(f.key)}
						type="password"
						autocomplete="new-password"
						class="input w-full"
						bind:value={secrets[f.key]}
						disabled={removed[f.key]}
						placeholder={st && st.set ? t('config.secret_keep') : ''}
						required={f.required && !(st && st.set)}
					/>
					<span class="mt-1 block text-xs text-muted">
						{#if st && st.env}
							{t('config.secret_env', { ref: st.env })}
						{:else if st && st.set}
							{t('config.secret_set')}
						{:else}
							{t('config.secret_hint')}
						{/if}
					</span>
					{#if st && st.set && !f.required}
						<label class="mt-1 flex items-center gap-2 text-xs">
							<input type="checkbox" bind:checked={removed[f.key]} />
							{t('config.secret_remove')}
						</label>
					{/if}
				</div>
			{:else}
				<label class="block text-sm">
					<span class="mb-1 block font-medium">{label(f.key)}{#if f.required}*{/if}</span>
					<input
						class="input w-full {f.key.includes('file') ? 'font-mono' : ''}"
						type={f.kind === 'int' ? 'number' : 'text'}
						value={values[f.key] ?? ''}
						oninput={(e) => {
							if (f.key === 'key_file') keyTyped = true;
							values[f.key] =
								f.kind === 'int' && e.currentTarget.value !== ''
									? Number(e.currentTarget.value)
									: e.currentTarget.value;
						}}
						placeholder={f.placeholder}
						required={f.required}
					/>
					{#if help(f.key)}<span class="mt-1 block text-xs text-muted">{help(f.key)}</span>{/if}
				</label>
			{/if}
		{/each}
	</div>

	{#if extras.length}
		<p class="text-xs text-muted">{t('config.extras', { keys: extras.join(', ') })}</p>
	{/if}

	<label class="flex items-center gap-2 text-sm">
		<input type="checkbox" bind:checked={enabled} />
		{t('config.enabled')}
	</label>

	{#if error}
		<p class="text-sm text-red-700 dark:text-red-400" role="alert">{error}</p>
	{/if}
	{#if result}
		<div class="rounded-md border border-line bg-surface-2 p-3 text-sm" role="status">
			{#if 'failed' in result}
				<p class="text-red-700 dark:text-red-400">{result.failed}</p>
			{:else if result.ok}
				<p class="text-emerald-700 dark:text-emerald-400">
					{t('sources.test_ok', { count: result.entities ?? 0, seconds: result.seconds })}
				</p>
			{:else}
				<p class="text-red-700 dark:text-red-400">
					{t('sources.test_failed')} <code class="break-all">{result.error}</code>
				</p>
				{#if result.hint}<p class="mt-1 text-muted">{t(`sources.hint.${result.hint}`)}</p>{/if}
			{/if}
		</div>
	{/if}

	<div class="flex flex-wrap gap-2">
		<button class="btn btn-primary" type="submit" disabled={saving}>
			{saving ? t('config.saving') : t('config.save')}
		</button>
		<button
			type="button"
			class="btn border border-line-strong hover:bg-surface-2 disabled:opacity-50"
			onclick={test}
			disabled={testing}>{testing ? t('sources.testing') : t('sources.test')}</button
		>
		<button type="button" class="btn text-muted hover:bg-surface-2" onclick={oncancel}>
			{t('config.cancel')}
		</button>
	</div>
</form>
