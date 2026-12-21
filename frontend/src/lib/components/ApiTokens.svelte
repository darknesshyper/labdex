<script lang="ts">
	import { api, type ApiToken, type NewApiToken } from '#lib/api.js';
	import { i18n, t } from '#lib/i18n/index.svelte.js';

	let mode = $state<string | null>(null);
	let tokens = $state<ApiToken[]>([]);
	let env = $state(false);
	let error = $state('');

	let name = $state('');
	let busy = $state(false);
	let created = $state<NewApiToken | null>(null);
	let confirmRevoke = $state<number | null>(null);

	async function load() {
		const list = await api.tokens();
		tokens = list.tokens;
		env = list.env;
	}

	$effect(() => {
		api
			.me()
			.then((me) => {
				mode = me.mode;
				// Without a login everyone can read anyway, so there are no tokens.
				if (me.mode !== 'none' && me.user) return load();
			})
			.catch((e: Error) => (error = e.message));
	});

	async function run(action: () => Promise<void>) {
		busy = true;
		error = '';
		try {
			await action();
		} catch (e) {
			error = (e as Error).message;
		} finally {
			busy = false;
		}
	}

	function create(event: SubmitEvent) {
		event.preventDefault();
		return run(async () => {
			created = await api.createToken(name);
			copied = '';
			name = '';
			await load();
		});
	}

	function revoke(id: number) {
		return run(async () => {
			await api.revokeToken(id);
			if (created?.id === id) created = null;
			confirmRevoke = null;
			await load();
		});
	}

	let copied = $state<'' | 'ok' | 'failed'>('');
	let tokenField = $state<HTMLInputElement>();
	async function copy() {
		if (!created) return;
		try {
			await navigator.clipboard.writeText(created.token);
			copied = 'ok';
		} catch {
			copied = 'failed'; // no clipboard on plain http: select the token to copy it by hand
			tokenField?.select();
		}
	}

	const date = (s: string) => new Date(s).toLocaleString(i18n.locale);
</script>

{#if mode !== null && mode !== 'none'}
	<section class="card mt-8" aria-labelledby="tokens-title">
		<h2 id="tokens-title" class="font-medium">{t('tokens.title')}</h2>
		<p class="mt-1 text-sm text-muted">{t('tokens.intro')}</p>
		<pre
			class="mt-2 overflow-x-auto rounded border border-line bg-surface-2 p-2 text-xs">curl -H "Authorization: Bearer $TOKEN" {location.origin}/api/entities</pre>

		{#if created}
			<div class="mt-3 rounded-md border border-line bg-surface-2 p-3 text-sm" role="status">
				<p>{t('tokens.created', { name: created.name })}</p>
				<div class="mt-2 flex flex-wrap gap-2">
					<input
						bind:this={tokenField}
						class="input min-w-0 flex-1 basis-64 font-mono text-xs"
						aria-label={t('tokens.token')}
						readonly
						value={created.token}
						onfocus={(e) => e.currentTarget.select()}
					/>
					<button class="btn border border-line-strong hover:bg-surface" onclick={copy}
						>{copied === 'ok'
							? t('config.copied')
							: copied === 'failed'
								? t('config.copy_failed')
								: t('config.copy')}</button
					>
					<button class="btn text-muted hover:bg-surface" onclick={() => (created = null)}
						>{t('tokens.hide')}</button
					>
				</div>
			</div>
		{/if}

		{#if tokens.length || env}
			<ul class="mt-3 divide-y divide-line text-sm">
				{#each tokens as token (token.id)}
					<li class="flex flex-wrap items-center gap-x-3 gap-y-1 py-2">
						<span class="min-w-0 font-medium break-words">{token.name}</span>
						<span class="text-muted">
							{t('tokens.created_at', { date: date(token.created_at) })} ·
							{token.last_used_at
								? t('tokens.last_used', { date: date(token.last_used_at) })
								: t('tokens.never_used')}
						</span>
						<span class="ml-auto flex gap-2">
							{#if confirmRevoke === token.id}
								<button
									class="btn border border-red-400 text-red-700 hover:bg-red-50 disabled:opacity-50 dark:text-red-400 dark:hover:bg-red-950/60"
									disabled={busy}
									onclick={() => revoke(token.id)}>{t('tokens.revoke_confirm')}</button
								>
								<button class="btn text-muted hover:bg-surface-2" onclick={() => (confirmRevoke = null)}
									>{t('config.cancel')}</button
								>
							{:else}
								<button
									class="btn text-muted hover:bg-surface-2"
									aria-label={t('tokens.revoke_name', { name: token.name })}
									onclick={() => (confirmRevoke = token.id)}>{t('tokens.revoke')}</button
								>
							{/if}
						</span>
					</li>
				{/each}
				{#if env}<li class="py-2 text-muted">{t('tokens.env')}</li>{/if}
			</ul>
		{/if}

		<form class="mt-3 flex flex-wrap items-end gap-2" onsubmit={create}>
			<label class="min-w-0 flex-1 basis-48 text-sm sm:max-w-xs">
				<span class="mb-1 block text-muted">{t('tokens.name')}</span>
				<input
					class="input w-full"
					bind:value={name}
					placeholder={t('tokens.name_example')}
					maxlength="100"
					required
				/>
			</label>
			<button class="btn btn-primary" disabled={busy || !name.trim()}>{t('tokens.create')}</button>
		</form>
		{#if error}
			<p class="mt-2 text-sm break-words text-red-700 dark:text-red-400" role="alert">{error}</p>
		{/if}
	</section>
{/if}
