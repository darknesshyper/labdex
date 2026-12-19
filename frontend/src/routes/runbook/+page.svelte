<script lang="ts">
	import { page } from '$app/state';
	import { api, type Runbook, type RunbookTask } from '#lib/api.js';
	import { composeError, fieldLabel, formatValue, kindLabel } from '#lib/format.js';
	import { has, t } from '#lib/i18n/index.svelte.js';

	const id = $derived(Number(page.url.searchParams.get('id')));
	let book = $state<Runbook | null>(null);
	let error = $state('');
	let newTask = $state('');

	$effect(() => {
		api
			.runbook(id)
			.then((b) => (book = b))
			.catch((e) => (error = String(e)));
	});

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
	function mutate(change: () => Promise<Runbook>) {
		const next = queue.then(change).then(
			(b) => {
				book = b;
			},
			(e) => {
				error = String(e);
			}
		);
		queue = next;
		return next;
	}

	const toggle = (task: RunbookTask) =>
		mutate(() => api.saveTask(id, { key: task.key, done: !task.done }));

	async function add(event: SubmitEvent) {
		event.preventDefault();
		const text = newTask.trim();
		if (!text) return;
		newTask = '';
		await mutate(() => api.saveTask(id, { text, done: false }));
	}

	const remove = (task: RunbookTask) => mutate(() => api.deleteTask(id, task.key));

	const card = 'card';
	const heading = 'card-title';
	const code =
		'overflow-x-auto rounded-md border border-line bg-surface-2 p-3 font-mono text-xs leading-relaxed';
</script>

{#if error}<p class="text-red-700 dark:text-red-400">{error}</p>{/if}
{#if book}
	<p class="text-sm text-muted">
		<a href="/runbooks/" class="hover:underline">{t('runbook.title')}</a> ·
		<a href="/entity/?id={book.host.id}" class="hover:underline"
			>{book.host.name}</a
		>
	</p>
	<h1 class="mb-6 text-2xl font-semibold tracking-tight">{t('runbook.heading', { name: book.host.name })}</h1>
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
								{#if step.containers}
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
