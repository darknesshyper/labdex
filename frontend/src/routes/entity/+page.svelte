<script lang="ts">
	import { untrack } from 'svelte';
	import { page } from '$app/state';
	import { api, withFinding, type EntityDetail, type FieldDiff, type Finding } from '#lib/api.js';
	import CodeBlock from '#lib/components/CodeBlock.svelte';
	import KindIcon from '#lib/components/KindIcon.svelte';
	import LoadError from '#lib/components/LoadError.svelte';
	import TagEditor from '#lib/components/TagEditor.svelte';
	import FindingList from '#lib/components/FindingList.svelte';
	import PublicBadges from '#lib/components/PublicBadges.svelte';
	import ImageUpdateText from '#lib/components/ImageUpdateText.svelte';
	import { i18n, t } from '#lib/i18n/index.svelte.js';
	import DeviceConnections from '#lib/components/DeviceConnections.svelte';
	import DiffView from '#lib/components/DiffView.svelte';
	import {
		composeError,
		fieldLabel,
		formatValue,
		isEmpty,
		isSection,
		kindLabel,
		relationLabel,
		sectionLabel,
		sourceLabel
	} from '#lib/format.js';
	import { load } from '#lib/load.svelte.js';

	type Row = Record<string, unknown>;

	const id = $derived(Number(page.url.searchParams.get('id')));
	const entity = load(() => api.entity(id));
	const detail = $derived(entity.data);
	let note = $state('');
	let saved = $state(false);
	let saveFailed = $state(false);
	let saving = $state(false);

	// Another entry, not the same one read again: that keeps the note and a save in progress.
	const shown = $derived(detail?.entity.id);
	let visit = 0;
	$effect(() => {
		void shown;
		note = untrack(() => detail?.note ?? '');
		saved = false;
		saveFailed = false;
		saving = false;
		return () => {
			visit += 1; // answers for this entry come too late from here on
		};
	});

	async function save() {
		const current = visit;
		saved = false;
		saveFailed = false;
		saving = true;
		try {
			await api.saveNote(id, note);
			if (current !== visit) return;
			saved = true;
			setTimeout(() => (saved = false), 1500);
		} catch {
			if (current === visit) saveFailed = true;
		} finally {
			if (current === visit) saving = false;
		}
	}

	const isDevice = $derived(detail?.entity.kind === 'device');

	/** Reads the entry again after its connections changed. */
	async function refresh() {
		const current = visit;
		const fresh = await api.entity(id);
		if (current === visit) entity.data = fresh;
	}

	function updateFinding(f: Finding) {
		// Another entry may be on the page by now.
		if (detail && detail.entity.id === f.entity.id)
			entity.data = { ...detail, findings: withFinding(detail.findings, f) };
	}

	const isObject = (v: unknown): v is Row =>
		typeof v === 'object' && v !== null && !Array.isArray(v);
	const isTable = (v: unknown): v is Row[] =>
		Array.isArray(v) && v.length > 0 && v.every(isObject);

	// The tags of the label are shown with the ones set by hand, see TagEditor.
	// Nested sections (Docker containers) become blocks; flat attributes go into one block.
	const sections = $derived.by(() => {
		if (!detail) return [];
		const attrs = detail.attributes;
		const flat: Row = {};
		const out: [string, Row][] = [];
		for (const [k, v] of Object.entries(attrs)) {
			if (isObject(v) && isSection(k)) out.push([k, v]);
			else flat[k] = v;
		}
		if (Object.keys(flat).length) out.push(["details", flat]);
		return out
			.map(([k, v]) => [k, Object.entries(v).filter(([f, x]) => !isEmpty(x) && f !== 'env_filtered' && !(k === 'docs' && f === 'tags'))] as const)
			.filter(([, fields]) => fields.length > 0);
	});

	const envUnfiltered = $derived(
		(detail?.attributes.config as Row | undefined)?.env_filtered === false
	);
	const label = fieldLabel;
	const changeColor = {
		added: 'text-emerald-700 dark:text-emerald-400',
		removed: 'text-red-700 dark:text-red-400',
		modified: 'text-amber-700 dark:text-amber-400'
	};

	const impactChildren = $derived.by(() => {
		const map = new Map<number, EntityDetail['impact']>();
		for (const d of detail?.impact ?? []) {
			const list = map.get(d.through) ?? [];
			list.push(d);
			map.set(d.through, list);
		}
		return map;
	});
</script>

{#snippet impactTree(parent: number)}
	{@const items = impactChildren.get(parent) ?? []}
	{#if items.length}
		<ul class="space-y-1 text-sm {parent === detail?.entity.id ? '' : 'mt-1 ml-3 border-l border-line pl-3'}">
			{#each items as d (d.id)}
				<li>
					<a href="/entity/?id={d.entity.id}" class="hover:underline">{d.entity.name}</a>
					<span class="text-xs text-subtle">{kindLabel(d.entity.kind)}</span>
					{@render impactTree(d.id)}
				</li>
			{/each}
		</ul>
	{/if}
{/snippet}

{#if entity.error}
	<LoadError
		error={entity.error}
		missing={{
			title: t('entity.not_found'),
			text: t('entity.not_found_text'),
			href: '/',
			back: t('entity.to_inventory')
		}}
	/>
{:else if detail}
	<p class="flex items-center gap-1.5 text-sm text-muted">
		<KindIcon kind={detail.entity.kind} size={14} />
		{kindLabel(detail.entity.kind)}
		<span class="text-subtle">· {sourceLabel(detail.entity)}</span>
	</p>
	<div class="mb-6 flex flex-wrap items-baseline justify-between gap-4">
		<h1 class="text-2xl font-semibold tracking-tight break-all">{detail.entity.name}</h1>
		{#if detail.has_runbook}
			<a href="/runbook/?id={detail.entity.id}" class="text-sm text-link hover:underline"
				>{t('entity.runbook')}</a
			>
		{:else if isDevice}
			<a href="/device/?id={detail.entity.id}" class="text-sm text-link hover:underline"
				>{t('device.edit')}</a
			>
		{/if}
	</div>

	<div class="grid gap-6 lg:grid-cols-[2fr_1fr]">
		<div class="min-w-0 space-y-4">
			{#each sections as [key, fields] (key)}
				<section class="card">
					<h2 class="card-title">
						{sectionLabel(key)}
					</h2>
					<dl class="grid grid-cols-1 sm:grid-cols-[11rem_1fr] gap-x-4 gap-y-2 text-sm">
						{#each fields as [field, value] (field)}
							<dt class="text-muted">{label(field)}</dt>
							<!-- A wide table gets the full width below its label. -->
							<dd class="min-w-0 {isTable(value) && Object.keys(value[0]).length > 4 ? 'sm:col-span-2' : ''}">
								{#if field === 'files' && Array.isArray(value)}
									<div class="space-y-3">
										{#each value as file, i (i)}
											<div>
												<p class="mb-1 font-mono text-xs text-muted">{file.path}</p>
												{#if file.content}
													<CodeBlock code={file.content} />
												{:else}
													<p class="text-xs text-amber-700 dark:text-amber-400">
														{composeError(file.error)}
													</p>
												{/if}
											</div>
										{/each}
									</div>
								{:else if field === 'links' && isDevice && Array.isArray(value)}
									<ul class="space-y-1">
										{#each value as link (link)}
											<li>
												<a class="break-all text-link hover:underline" href={link} target="_blank" rel="noreferrer"
													>{link}<span class="sr-only"> ({t('help.new_tab')})</span></a
												>
											</li>
										{/each}
									</ul>
								{:else if field === 'custom_rules' && typeof value === 'string'}
									<CodeBlock code={value} />
								{:else if isTable(value)}
									<!-- Focusable, so that it can be scrolled with the keyboard. -->
									<!-- svelte-ignore a11y_no_noninteractive_tabindex -->
									<div class="overflow-x-auto" tabindex="0" role="region" aria-label={label(field)}>
									<table class="w-full text-left font-mono text-xs">
										<thead class="text-subtle">
											<tr>
												{#each Object.keys(value[0]) as col (col)}
													<th class="pr-4 pb-1 font-normal">{label(col)}</th>
												{/each}
											</tr>
										</thead>
										<tbody>
											{#each value as row, i (i)}
												<tr>
													{#each Object.entries(row) as [col, cell] (col)}
														<td class="pr-4 break-words">{formatValue(col, cell)}</td>
													{/each}
												</tr>
											{/each}
										</tbody>
									</table>
									</div>
								{:else if isObject(value)}
									<dl class="grid grid-cols-[auto_1fr] gap-x-3 font-mono text-xs">
										{#each Object.entries(value) as [k, v] (k)}
											<dt class="text-muted">{k}</dt>
											<dd class="break-all">{formatValue(k, v)}</dd>
										{/each}
									</dl>
									{#if field === 'env' && envUnfiltered}
										<p class="mt-1 text-xs text-amber-700 dark:text-amber-400">
											{t('entity.env_unfiltered')}
										</p>
									{/if}
								{:else if key === 'docs' && typeof value === 'string' && /^https?:\/\//.test(value)}
									<a class="break-all text-link hover:underline" href={value} target="_blank" rel="noreferrer"
										>{value}</a
									>
								{:else if key === 'docs'}
									<span class="break-words whitespace-pre-line">{value}</span>
								{:else}
									<span class="font-mono break-all">{formatValue(field, value)}</span>
								{/if}
							</dd>
						{/each}
					</dl>
				</section>
			{/each}
			{#if detail.compose_service}
				{@const cs = detail.compose_service}
				<section class="card">
					<div class="mb-3 flex items-baseline justify-between gap-4">
						<h2 class="card-title mb-0">{t('entity.compose_definition')}</h2>
						<a href="/entity/?id={cs.project.id}" class="text-xs text-link hover:underline"
							>{t('entity.full_file', { name: cs.project.name })}</a
						>
					</div>
					{#each cs.blocks as b (b.path)}
						{#if cs.blocks.length > 1}
							<p class="mb-1 font-mono text-xs text-muted">{b.path}</p>
						{/if}
						<div class="mb-3"><CodeBlock code={b.yaml} /></div>
					{:else}
						<p class="text-xs text-amber-700 dark:text-amber-400">{composeError(cs.reason ?? '')}</p>
					{/each}
				</section>
			{/if}
		</div>

		<div class="min-w-0 space-y-6">
			{#if detail.public.length}
				<section class="card" aria-labelledby="public-title">
					<h2 class="card-title" id="public-title">{t('public.title')}</h2>
					<p class="mb-2 text-xs text-muted">{t('public.here')}</p>
					<ul class="space-y-1 text-sm">
						{#each detail.public as host (host.id)}
							<li class="flex flex-wrap items-center gap-x-3 gap-y-1">
								<a href="/entity/?id={host.id}" class="min-w-0 break-all hover:underline"
									>{host.name}</a
								>
								<PublicBadges {host} />
							</li>
						{/each}
					</ul>
				</section>
			{/if}
			{#if detail.findings.length}
				<section
					class="card {detail.findings.some((f) => !f.accepted)
						? 'border-amber-300 dark:border-amber-900/60'
						: ''}"
				>
					<h2 class="card-title">{t('security.title')}</h2>
					<FindingList findings={detail.findings} showEntity={false} onupdate={updateFinding} />
				</section>
			{/if}
			{#if detail.update}
				<section class="card" aria-labelledby="update-title">
					<h2 class="card-title" id="update-title">{t('updates.card')}</h2>
					<div class="space-y-1 text-sm">
						<ImageUpdateText update={detail.update} />
					</div>
					{#if detail.update.checked_at}
						<p class="mt-2 text-xs text-subtle">
							{t('updates.checked_at', {
								date: new Date(detail.update.checked_at).toLocaleString(i18n.locale)
							})}
						</p>
					{/if}
				</section>
			{/if}
			{#if isDevice}
				{#key detail.entity.id}
					{#key detail.entity.id}
						<DeviceConnections id={detail.entity.id} onchange={refresh} />
					{/key}
				{/key}
			{:else if detail.related.length}
				<section class="card">
					<h2 class="card-title">{t('entity.related')}</h2>
					<dl class="grid grid-cols-[auto_1fr] gap-x-4 gap-y-1 text-sm">
						{#each detail.related as r, i (i)}
							<dt class="text-muted">{relationLabel(r.type, r.direction)}</dt>
							<dd>
								<a href="/entity/?id={r.entity.id}" class="hover:underline">{r.entity.name}</a>
								<span class="text-xs text-subtle"
									>{r.status
										? formatValue('monitor_status', r.status)
										: kindLabel(r.entity.kind)}</span
								>
							</dd>
						{/each}
					</dl>
				</section>
			{/if}
			{#if detail.impact.length}
				<section class="card" aria-labelledby="impact-title">
					<h2 class="card-title" id="impact-title">{t('entity.impact')}</h2>
					<p class="mb-2 text-xs text-muted">{t('entity.impact_intro', { count: detail.impact.length })}</p>
					{@render impactTree(detail.entity.id)}
				</section>
			{/if}
			{#key detail}
				<TagEditor id={detail.entity.id} tags={detail.tags} labelTags={detail.label_tags} />
			{/key}
			<section class="card">
				<h2 class="card-title" id="notes-title">{t('entity.notes')}</h2>
				<textarea
					aria-labelledby="notes-title"
					aria-describedby={saveFailed ? 'note-save-error' : undefined}
					bind:value={note}
					rows="8"
					class="input w-full p-2 font-mono"
				></textarea>
				<button onclick={save} disabled={saving} class="btn btn-primary mt-2"
					>{saved ? t('entity.saved') : t('entity.save')}</button
				>
				{#if saveFailed}
					<p id="note-save-error" class="mt-2 text-sm text-red-700 dark:text-red-400" role="alert">
						{t('entity.save_error')}
					</p>
				{/if}
			</section>
			{#if !isDevice}
			<section class="card">
				<h2 class="card-title">{t('entity.history')}</h2>
				<ol class="space-y-3 text-sm">
					{#each detail.changes as c, i (i)}
						<li>
							<p>
								<span class="font-medium {changeColor[c.kind]}">{t(`change.${c.kind}`)}</span>
								<a href="/changes/?scan={c.scan_id}" class="text-muted hover:underline"
									>{t('entity.history_scan', {
										id: c.scan_id,
										date: new Date(c.scan_started_at).toLocaleString(i18n.locale)
									})}</a
								>
							</p>
							{#if c.kind === 'modified'}
								<div class="mt-1"><DiffView diff={c.diff as Record<string, FieldDiff>} /></div>
							{/if}
						</li>
					{/each}
				</ol>
			</section>
			{/if}
		</div>
	</div>
{/if}
