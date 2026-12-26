<script lang="ts">
	import { page } from '$app/state';
	import { api, type Runbook, type RunbookTask } from '#lib/api.js';
	import CodeBlock from '#lib/components/CodeBlock.svelte';
	import LoadError from '#lib/components/LoadError.svelte';
	import { composeError, fieldLabel, formatValue, kindLabel, sectionLabel } from '#lib/format.js';
	import { has, i18n, t } from '#lib/i18n/index.svelte.js';
	import { load } from '#lib/load.svelte.js';

	const id = $derived(Number(page.url.searchParams.get('id')));
	const runbook = load(() => api.runbook(id));
	const book = $derived(runbook.data);
	let error = $state('');
	let newTask = $state('');

	const machine = $derived(
		book ? Object.entries(book.machine).filter(([k]) => k !== 'kind' && k !== 'name') : []
	);

	// Generated tasks are translated; tasks you added keep your own words.
	const taskText = (task: RunbookTask) =>
		!task.custom && has(`runbook.task.${task.kind}`)
			? t(`runbook.task.${task.kind}`, task.params)
			: task.text;

	// One change at a time: each answer is the whole runbook, so an older answer arriving
	// late must not overwrite a newer one.
	let queue: Promise<unknown> = Promise.resolve();
	// The change and its answer belong to the runbook on screen now, also if another one is
	// opened before they are done.
	function mutate(change: (host: number) => Promise<Runbook>) {
		const host = id;
		const next = queue.then(() => change(host)).then(
			(b) => {
				if (host === id) runbook.data = b;
			},
			(e) => {
				error = String(e);
			}
		);
		queue = next;
		return next;
	}

	const toggle = (task: RunbookTask) =>
		mutate((host) => api.saveTask(host, { key: task.key, done: !task.done }));

	async function add(event: SubmitEvent) {
		event.preventDefault();
		const text = newTask.trim();
		if (!text) return;
		newTask = '';
		await mutate((host) => api.saveTask(host, { text, done: false }));
	}

	const remove = (task: RunbookTask) => mutate((host) => api.deleteTask(host, task.key));

	const card = 'card';
	const heading = 'card-title';
	const sub = 'mt-4 mb-2 text-xs text-muted';
	const th = 'pr-4 pb-1 font-normal';
	const code =
		'overflow-x-auto rounded-md border border-line bg-surface-2 p-3 font-mono text-xs leading-relaxed';
</script>

{#if error}<p class="text-red-700 dark:text-red-400">{error}</p>{/if}
{#if runbook.error}
	<LoadError
		error={runbook.error}
		missing={{
			title: t('runbook.not_found'),
			text: t('runbook.not_found_text'),
			href: '/runbooks/',
			back: t('runbook.to_list')
		}}
	/>
{:else if book}
	<p class="text-sm text-muted">
		<a href="/runbooks/" class="hover:underline">{t('runbook.title')}</a> ·
		<a href="/entity/?id={book.host.id}" class="hover:underline"
			>{book.host.name}</a
		>
	</p>
	<h1 class="mb-6 text-2xl font-semibold tracking-tight">{t('runbook.heading', { name: book.host.name })}</h1>
	{#if book.kept_from}
		<p class="mb-6 rounded-md border border-amber-300 bg-amber-50 p-3 text-sm text-amber-900 dark:border-amber-700 dark:bg-amber-950 dark:text-amber-200" role="alert">
			{t('runbook.kept', {
				sources: book.kept_from.failed.join(', '),
				date: formatValue('started_at', book.kept_from.started_at)
			})}
			{#if book.kept_from.stale}{t('runbook.kept_stale')}{/if}
		</p>
	{/if}
	{#if book.incomplete}
		<p class="mb-6 rounded-md border border-amber-300 bg-amber-50 p-3 text-sm text-amber-900 dark:border-amber-700 dark:bg-amber-950 dark:text-amber-200" role="alert">
			{t('runbook.incomplete')}
			{#if book.scan_errors.length}<span class="block font-mono text-xs">{book.scan_errors.join('; ')}</span>{/if}
		</p>
	{/if}

	<div class="grid gap-6 lg:grid-cols-[2fr_1fr]">
		<!-- min-w-0: long code lines scroll inside their box instead of widening the page -->
		<div class="min-w-0 space-y-4">
			<section class={card}>
				<h2 class={heading}>{t('runbook.machine')}</h2>
				<dl class="grid grid-cols-[11rem_1fr] gap-x-4 gap-y-2 text-sm">
					{#each machine as [k, v] (k)}
						<dt class="text-muted">{fieldLabel(k)}</dt>
						<dd class="font-mono break-all">{formatValue(k, v)}</dd>
					{/each}
				</dl>
				{#if book.machine.docker_version}
					<p class="mt-3 text-sm">
						{t('runbook.docker', { version: String(book.machine.docker_version) })}
					</p>
				{/if}
				{#if book.packages.length}
					<h3 class="mt-4 mb-2 text-xs text-muted">{t('runbook.packages')}</h3>
					<pre class="{code} whitespace-pre-wrap">apt install {book.packages.join(' ')}</pre>
				{/if}
			</section>

			{#if book.notes?.length}
				<section class={card}>
					<h2 class={heading}>{t('runbook.notes')}</h2>
					<ul class="space-y-3 text-sm">
						{#each book.notes as n (n.id)}
							<li>
								<a href="/entity/?id={n.id}" class="font-medium hover:underline">{n.name}</a>
								<span class="text-xs text-subtle">{kindLabel(n.kind)}</span>
								<p class="break-words whitespace-pre-wrap">{n.markdown}</p>
							</li>
						{/each}
					</ul>
				</section>
			{/if}

			{#if book.guest}
				{@const g = book.guest}
				<section class={card}>
					<h2 class={heading}>
						{book.host.kind === 'vm' ? t('runbook.guest_vm') : t('runbook.guest_lxc')}
					</h2>
					{#if g.notes}
						<blockquote class="mb-3 border-l-2 border-line-strong pl-3 text-sm whitespace-pre-line text-muted">
							{g.notes}
						</blockquote>
					{/if}
					{#if g.pbs?.restore}
						{@const r = g.pbs.restore}
						<h3 class={sub}>{t('runbook.restore')}</h3>
						<p class="mb-2 text-sm">
							{t(r.namespace ? 'runbook.restore_intro_ns' : 'runbook.restore_intro', {
								date: formatValue('backup_on', r.backup_on),
								datastore: r.datastore,
								namespace: r.namespace
							})}
							{#if r.encrypted}{t('runbook.restore_encrypted')}{/if}
						</p>
						<pre class="{code} mb-4">{r.command}</pre>
					{/if}
					<p class="mb-2 text-sm">{t('runbook.guest_intro')}</p>
					<pre class={code}>{g.command}</pre>

					{#each [{ label: 'runbook.guest_needs_storage', rows: g.needs?.storages ?? [] }, { label: 'runbook.guest_needs_bridges', rows: g.needs?.bridges ?? [] }] as { label, rows } (label)}
						{#if rows.length}
							<h3 class={sub}>{t(label)}</h3>
							<!-- Focusable, so that it can be scrolled with the keyboard. -->
							<!-- svelte-ignore a11y_no_noninteractive_tabindex -->
							<div class="overflow-x-auto" tabindex="0" role="region" aria-label={t(label)}>
								<table class="w-full text-left font-mono text-xs">
									<thead class="text-subtle">
										<tr>
											{#each Object.keys(rows[0]) as col (col)}
												<th class={th}>{fieldLabel(col)}</th>
											{/each}
										</tr>
									</thead>
									<tbody>
										{#each rows as row (row.name)}
											<tr>
												{#each Object.entries(row) as [col, cell] (col)}
													<td class="pr-4 break-words">{formatValue(col, cell)}</td>
												{/each}
											</tr>
										{/each}
									</tbody>
								</table>
							</div>
						{/if}
					{/each}

					{#if g.needs?.unreadable?.length}
						<p class="mt-3 text-sm text-amber-700 dark:text-amber-400">
							{t('runbook.needs_unreadable', {
								parts: g.needs.unreadable.map((p) => fieldLabel(p)).join(', ')
							})}
						</p>
					{/if}

					{#if Object.keys(g.settings).length}
						<h3 class={sub}>{t('runbook.guest_settings')}</h3>
						<dl class="grid grid-cols-1 gap-x-4 gap-y-1 font-mono text-xs sm:grid-cols-[11rem_1fr]">
							{#each Object.entries(g.settings) as [k, v] (k)}
								<dt class="text-muted">{k}</dt>
								<dd class="break-all">{v}</dd>
							{/each}
						</dl>
					{/if}

					{#if g.disks.length}
						<h3 class={sub}>{t('runbook.guest_disks')}</h3>
						<div class="overflow-x-auto">
							<table class="w-full text-left font-mono text-xs">
								<thead class="text-subtle">
									<tr>
										<th class={th}>{t('runbook.col_key')}</th>
										<th class={th}>{t('runbook.col_storage')}</th>
										<th class={th}>{t('runbook.col_size')}</th>
										<th class={th}>{t('runbook.col_mount')}</th>
										<th class={th}>{t('runbook.col_config')}</th>
									</tr>
								</thead>
								<tbody>
									{#each g.disks as d (d.key)}
										<tr>
											<td class="pr-4">{d.key}</td>
											<td class="pr-4 break-all"
												>{d.bind ? `${d.value.split(',')[0]} (${t('runbook.guest_bind')})` : d.storage}</td
											>
											<td class="pr-4">{d.size_gb ? `${d.size_gb} GB` : '–'}</td>
											<td class="pr-4">{d.mount ?? '–'}</td>
											<td class="text-muted break-all">{d.value}</td>
										</tr>
									{/each}
								</tbody>
							</table>
						</div>
					{/if}

					{#each [['runbook.guest_network', g.network], ['runbook.guest_passthrough', g.passthrough], ['runbook.guest_cloud_init', g.cloud_init]] as [label, rows] (label)}
						{#if Object.keys(rows).length}
							<h3 class={sub}>{t(label as string)}</h3>
							<dl class="grid grid-cols-[6rem_1fr] gap-x-4 gap-y-1 font-mono text-xs">
								{#each Object.entries(rows) as [k, v] (k)}
									<dt class="text-muted">{k}</dt>
									<dd class="break-all">{v}</dd>
								{/each}
							</dl>
						{/if}
					{/each}

					<h3 class={sub}>{t('runbook.guest_backups')}</h3>
					{#if g.backup_jobs === null}
						<p class="text-muted text-sm">{t('runbook.guest_backups_unknown')}</p>
					{:else if g.backup_jobs.length}
						<ul class="space-y-1 text-sm">
							{#each g.backup_jobs as j (j.id)}
								<li>
									<span class="font-mono">{j.id}</span> · {j.schedule ?? '–'} → {j.storage ?? '–'}
									{#if j.mode}<span class="text-muted">({j.mode})</span>{/if}
									{#if !j.enabled}<span class="text-amber-700 dark:text-amber-400"> · {t('runbook.guest_disabled')}</span>{/if}
									{#if !j.certain}<span class="text-muted"> · {t('runbook.guest_pool', { pool: j.pool ?? '' })}</span>{/if}
								</li>
							{/each}
						</ul>
					{:else}
						<p class="text-sm text-amber-700 dark:text-amber-400">{t('runbook.guest_no_backups')}</p>
					{/if}

					{#if g.pbs}
						<h3 class={sub}>{t('runbook.pbs')}</h3>
						{#if g.pbs.backups.length}
							<ul class="space-y-1 text-sm">
								{#each g.pbs.backups as b (`${b.source}/${b.datastore}/${b.name}`)}
									<li>
										<span class="font-mono">{b.datastore}: {b.name}</span>
										· {formatValue('last_backup_on', b.last_backup_on)}
										<span class={b.verify_state === 'failed' ? 'text-red-700 dark:text-red-400' : 'text-muted'}>
											({formatValue('verify_state', b.verify_state)})</span
										>
										<span class="text-muted">
											· {t('runbook.pbs_count', { count: b.backup_count ?? 0 })}
											{#if b.retention}· {t('runbook.pbs_keeps', { rule: b.retention })}{/if}
											{#if b.encrypted}· {t('runbook.pbs_encrypted')}{/if}
										</span>
									</li>
								{/each}
							</ul>
						{:else if !g.pbs.incomplete}
							<p class="text-sm text-amber-700 dark:text-amber-400">{t('runbook.pbs_none')}</p>
						{/if}
						{#if g.pbs.incomplete}
							<p class="text-sm text-muted">{t('runbook.pbs_incomplete')}</p>
						{/if}
					{/if}

					{#if g.snapshots.length}
						<h3 class={sub}>{t('runbook.guest_snapshots')}</h3>
						<ul class="space-y-1 text-sm">
							{#each g.snapshots as snap (snap.name)}
								<li>
									<span class="font-mono">{snap.name}</span>
									{#if snap.time}<span class="text-muted"> · {new Date(snap.time * 1000).toLocaleString(i18n.locale)}</span>{/if}
									{#if snap.description}<span class="text-muted"> · {snap.description}</span>{/if}
								</li>
							{/each}
						</ul>
					{/if}
				</section>
			{/if}

			{#if book.devices?.length}
				<section class={card} aria-labelledby="devices-title">
					<h2 class={heading} id="devices-title">{t('runbook.devices')}</h2>
					<p class="mb-3 text-sm">{t('runbook.devices_intro')}</p>
					<ul class="space-y-2 text-sm">
						{#each book.devices as d, i (i)}
							<li>
								<span class="font-medium">{d.name}</span>
								<span class="text-muted">
									· {formatValue('device_type', d.device_type)}
									· {t('runbook.devices_needed_by', { name: d.needed_by })}
								</span>
								{#if d.ips.length}<span class="block font-mono text-xs break-all">{d.ips.join(', ')}</span>{/if}
								{#each d.links as link (link)}
									<a class="block py-1 text-xs break-all text-link hover:underline" href={link} target="_blank" rel="noreferrer"
										>{link}<span class="sr-only"> ({t('help.new_tab')})</span></a
									>
								{/each}
							</li>
						{/each}
					</ul>
				</section>
			{/if}

			{#if book.backup.length}
				<section class={card}>
					<h2 class={heading}>{t('runbook.backup')}</h2>
					<p class="mb-3 text-sm">{t('runbook.backup_intro')}</p>
					<table class="w-full text-left font-mono text-xs">
						<thead class="text-subtle">
							<tr>
								<th class="pr-4 pb-1 font-normal">{t('runbook.col_source')}</th>
								<th class="pr-4 pb-1 font-normal">{t('runbook.col_container')}</th>
								<th class="pr-4 pb-1 font-normal">{t('runbook.col_target')}</th>
							</tr>
						</thead>
						<tbody>
							{#each book.backup as b, i (i)}
								<tr>
									<td class="pr-4 break-all"
										>{b.source}
										<span class="text-subtle"
											>{b.type === 'volume' ? fieldLabel('volumes') : fieldLabel('binds')}</span
										></td
									>
									<td class="pr-4">{b.container}</td>
									<td class="pr-4 break-all"
										>{b.target}{b.read_only ? ` (${t('runbook.read_only')})` : ''}</td
									>
								</tr>
							{/each}
						</tbody>
					</table>
				</section>
			{/if}

			{#if book.steps.length}
				<section class={card}>
					<h2 class={heading}>{t('runbook.services')}</h2>
					<ol class="space-y-5">
						{#each book.steps as step, i (step.id)}
							<li>
								<h3 class="font-medium">
									{i + 1}.
									<a href="/entity/?id={step.id}" class="hover:underline">{step.name}</a>
								</h3>
								{#if step.type === 'compose'}
									<p class="mb-2 text-sm text-muted">
										{t('runbook.compose_with', { containers: step.containers.join(', ') })}
									</p>
								{/if}
								{#each step.files as f (f.path)}
									<p class="mt-2 mb-1 font-mono text-xs text-muted">{f.path}</p>
									{#if f.content}
										<pre class={code}>{f.content}</pre>
									{:else}
										<p class="text-xs text-amber-700 dark:text-amber-400">{composeError(f.error ?? '')}</p>
									{/if}
								{/each}
								<pre class="{code} mt-2">{step.command}</pre>
							</li>
						{/each}
					</ol>
				</section>
			{/if}

			{#if book.databases?.length}
				<section class={card}>
					<h2 class={heading}>{t('runbook.databases')}</h2>
					<p class="mb-3 text-sm">{t('runbook.databases_intro')}</p>
					{#each book.databases as db (db.container)}
						<h3 class="font-medium">{db.container} <span class="text-xs text-subtle">{db.engine}</span></h3>
						<p class={sub}>{t('runbook.dump')}</p>
						<CodeBlock code={db.dump} />
						<p class={sub}>{t('runbook.load_dump')}</p>
						<CodeBlock code={db.restore} />
					{/each}
				</section>
			{/if}

			{#if book.impact?.length}
				<section class={card}>
					<h2 class={heading}>{t('runbook.impact')}</h2>
					<p class="mb-2 text-sm text-muted">{t('runbook.impact_intro')}</p>
					<ul class="space-y-1 text-sm">
						{#each book.impact as d (d.id)}
							<li class={d.depth > 1 ? 'text-muted' : ''} style="margin-left: {(Math.min(d.depth, 4) - 1) * 0.75}rem">
								<a href="/entity/?id={d.id}" class="hover:underline">{d.name}</a>
								<span class="text-xs text-subtle">{kindLabel(d.kind)}</span>
							</li>
						{/each}
					</ul>
				</section>
			{/if}

			{#each book.dns_servers ?? [] as server (server.id)}
				<section class={card}>
					<h2 class={heading}>{t('runbook.dns_title', { name: server.name })}</h2>
					<p class="text-sm">{t('runbook.dns_intro', { product: server.product ?? server.name })}</p>
					{#each server.tables as table (table.key)}
						<h3 class={sub}>{fieldLabel(table.key)}</h3>
						<!-- Focusable, so that it can be scrolled with the keyboard. -->
						<!-- svelte-ignore a11y_no_noninteractive_tabindex -->
						<div class="overflow-x-auto" tabindex="0" role="region" aria-label={fieldLabel(table.key)}>
							<table class="w-full text-left font-mono text-xs">
								<thead class="text-subtle">
									<tr>
										{#each Object.keys(table.rows[0]) as col (col)}
											<th class={th}>{fieldLabel(col)}</th>
										{/each}
									</tr>
								</thead>
								<tbody>
									{#each table.rows as row, i (i)}
										<tr>
											{#each Object.entries(row) as [col, cell] (col)}
												<td class="pr-4 break-words">{formatValue(col, cell)}</td>
											{/each}
										</tr>
									{/each}
								</tbody>
							</table>
						</div>
					{/each}
					{#if server.custom_rules}
						<h3 class={sub}>{t('field.custom_rules')}</h3>
						<CodeBlock code={server.custom_rules} />
					{/if}
					{#if server.unreadable?.length}
						<p class="mt-3 text-sm text-amber-700 dark:text-amber-400">
							{t('runbook.dns_unreadable', { parts: server.unreadable.map(sectionLabel).join(', ') })}
						</p>
					{/if}
				</section>
			{/each}

			{#if book.routes.length}
				<section class={card}>
					<h2 class={heading}>{t('runbook.routes')}</h2>
					<ul class="space-y-1 font-mono text-xs">
						{#each book.routes as r (`${r.domain}|${r.target}`)}
							<li>{r.domain} → {r.target} <span class="text-muted">{r.upstreams.join(', ')}</span></li>
						{/each}
					</ul>
				</section>
			{/if}
		</div>

		<div class="min-w-0">
			<section class={card}>
				<h2 class={heading}>{t('runbook.tasks')}</h2>
				<ul class="space-y-2 text-sm">
					{#each book.tasks as task (task.key)}
						<li class="flex items-start gap-2">
							<label class="flex flex-1 items-start gap-2">
								<input
									type="checkbox"
									checked={task.done}
									onchange={() => toggle(task)}
									class="mt-1"
								/>
								<span class:text-subtle={task.done} class:line-through={task.done}
									>{taskText(task)}</span
								>
							</label>
							{#if task.custom}
								<button
									onclick={() => remove(task)}
									class="text-xs text-subtle hover:text-red-700 dark:hover:text-red-400">{t('runbook.delete')}</button
								>
							{/if}
						</li>
					{/each}
				</ul>
				<form onsubmit={add} class="mt-4 flex gap-2">
					<input
						bind:value={newTask}
						aria-label={t('runbook.add_task')}
						placeholder={t('runbook.task_placeholder')}
						class="input min-w-0 flex-1 py-1"
					/>
					<button class="btn btn-primary py-1">{t('runbook.add_task')}</button>
				</form>
			</section>
		</div>
	</div>
{/if}
