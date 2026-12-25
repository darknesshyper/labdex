<script lang="ts">
	import './layout.css';
	import { onMount } from 'svelte';
	import { goto } from '$app/navigation';
	import { page } from '$app/state';
	import type { LayoutProps } from './$types';
	import { api, type AuthInfo } from '#lib/api.js';
	import { i18n, languages, setLocale, t } from '#lib/i18n/index.svelte.js';
	import { cycleTheme, initTheme, theme } from '#lib/theme.svelte.js';

	let { children }: LayoutProps = $props();

	const links = [
		{ href: '/', key: 'nav.inventory' },
		{ href: '/topology/', key: 'nav.topology' },
		{ href: '/network/', key: 'nav.network' },
		{ href: '/changes/', key: 'nav.changes' },
		{ href: '/runbooks/', key: 'nav.runbooks' },
		{ href: '/security/', key: 'nav.security' },
		{ href: '/updates/', key: 'nav.updates' },
		{ href: '/sources/', key: 'nav.sources' }
	];

	// Which nav entry a page belongs to. Tolerates a missing trailing slash, and detail pages
	// count for their list: a runbook for Runbooks, an entity page for Inventory.
	const parents: Record<string, string> = { '/runbook/': '/runbooks/', '/entity/': '/', '/device/': '/' };
	function section(pathname: string): string {
		const path = pathname.endsWith('/') ? pathname : `${pathname}/`;
		return parents[path] ?? path;
	}

	onMount(initTheme);

	// Header search: submits to /search/; "/" focuses the search field from anywhere.
	let headerQuery = $state('');
	function headerSearch(e: SubmitEvent) {
		e.preventDefault();
		const value = headerQuery.trim();
		headerQuery = '';
		goto(value ? `/search/?q=${encodeURIComponent(value)}` : '/search/');
	}
	function onKey(e: KeyboardEvent) {
		if (e.key !== '/' || e.ctrlKey || e.metaKey || e.altKey) return;
		const el = e.target as HTMLElement | null;
		if (el && (el.isContentEditable || ['INPUT', 'TEXTAREA', 'SELECT'].includes(el.tagName))) return;
		const field = document.querySelector<HTMLInputElement>('main [data-search-input]') ??
			document.querySelector<HTMLInputElement>('[data-search-input]');
		if (!field) return;
		e.preventDefault();
		field.focus();
	}

	const themeIcon = {
		system: 'M3 4h18v12H3zM8 20h8M12 16v4',
		light:
			'M12 17a5 5 0 1 0 0-10 5 5 0 0 0 0 10zM12 1v2M12 21v2M4.2 4.2l1.4 1.4M18.4 18.4l1.4 1.4M1 12h2M21 12h2M4.2 19.8l1.4-1.4M18.4 5.6l1.4-1.4',
		dark: 'M21 12.8A9 9 0 1 1 11.2 3a7 7 0 0 0 9.8 9.8z'
	};

	let auth = $state<AuthInfo | null>(null);
	const onLogin = $derived(page.url.pathname.startsWith('/login'));
	$effect(() => {
		api
			.me()
			.then((a) => {
				auth = a;
				if (a.mode === 'password' && a.user === null && !location.pathname.startsWith('/login')) {
					location.href = `/login/?next=${encodeURIComponent(location.pathname + location.search)}`;
				}
			})
			.catch(() => {
				// The pages show their own load errors; the header just stays without a user.
			});
	});

	let version = $state<string | null>(null);
	$effect(() => {
		api
			.health()
			.then((h) => (version = h.version))
			.catch(() => {});
	});

	async function logout() {
		await api.logout();
		location.href = '/login/';
	}
</script>

<svelte:window onkeydown={onKey} />

<svelte:head>
	<title>Labdex</title>
</svelte:head>

<div class="min-h-screen bg-bg text-fg">
	<a
		href="#main-content"
		class="sr-only focus:not-sr-only focus:fixed focus:top-2 focus:left-2 focus:z-50 focus:rounded-md focus:bg-bg focus:px-4 focus:py-2 focus:text-fg focus:ring-2"
		>{t('nav.skip_to_content')}</a
	>
	<header class="sticky top-0 z-10 border-b border-line bg-bg/85 backdrop-blur">
		<div class="mx-auto flex max-w-6xl flex-wrap items-center gap-x-6 gap-y-2 px-4 py-3 sm:px-6">
			<a href="/" class="flex items-center gap-2 text-lg font-semibold tracking-tight">
				<img src="/favicon.svg" alt="" width="24" height="24" class="size-6" />
				Labdex
			</a>
			{#if !onLogin}
				<nav class="flex flex-wrap gap-1 text-sm" aria-label={t('nav.main')}>
					{#each links as link (link.href)}
						{@const active = section(page.url.pathname) === link.href}
						<a
							href={link.href}
							aria-current={active ? 'page' : undefined}
							class="rounded-md px-3 py-1.5 transition-colors {active
								? 'bg-accent-soft font-medium text-link'
								: 'text-muted hover:bg-surface-2 hover:text-fg'}">{t(link.key)}</a
						>
					{/each}
				</nav>
			{/if}
			<div class="ml-auto flex min-w-0 flex-wrap items-center gap-2">
				{#if !onLogin}
					<form role="search" aria-label={t('nav.search_landmark')} class="min-w-0" onsubmit={headerSearch}>
						<input
							type="search"
							bind:value={headerQuery}
							aria-label={t('nav.search')}
							placeholder={t('nav.search')}
							title={t('search.hint')}
							class="input w-28 min-w-0 py-1 text-sm sm:w-44"
							data-search-input
						/>
					</form>
					{@const helpActive = section(page.url.pathname) === '/help/'}
					<a
						href="/help/"
						aria-current={helpActive ? 'page' : undefined}
						class="rounded-md px-3 py-1.5 text-sm {helpActive
							? 'bg-accent-soft font-medium text-link'
							: 'text-muted hover:bg-surface-2 hover:text-fg'}">{t('nav.help')}</a
					>
					<a
						href="/api/export.zip"
						download
						title={t('nav.export_hint')}
						class="rounded-md px-3 py-1.5 text-sm text-muted hover:bg-surface-2 hover:text-fg"
						>{t('nav.export')}</a
					>
				{/if}
				<select
					aria-label={t('nav.language')}
					value={i18n.locale}
					onchange={(e) => setLocale(e.currentTarget.value)}
					class="input py-1"
				>
					{#each languages as lang (lang.code)}
						<option value={lang.code}>{lang.name}</option>
					{/each}
				</select>
				<button
					onclick={cycleTheme}
					title={t(`theme.${theme.mode}`)}
					aria-label={t('theme.toggle', { mode: t(`theme.${theme.mode}`) })}
					class="rounded-md border border-line-strong p-1.5 text-muted hover:bg-surface-2 hover:text-fg"
				>
					<svg
						width="16"
						height="16"
						viewBox="0 0 24 24"
						fill="none"
						stroke="currentColor"
						stroke-width="2"
						stroke-linecap="round"
						stroke-linejoin="round"
						aria-hidden="true"><path d={themeIcon[theme.mode]} /></svg
					>
				</button>
				{#if auth?.mode === 'password' && auth.user && !onLogin}
					<button
						onclick={logout}
						class="rounded-md px-3 py-1.5 text-sm text-muted hover:bg-surface-2 hover:text-fg"
						>{t('login.logout')}</button
					>
				{:else if auth?.mode === 'proxy' && auth.user}
					<span class="text-xs text-muted">{auth.user}</span>
				{/if}
			</div>
		</div>
	</header>
	<!-- The scroll margin keeps the top of the page out from under the sticky header after a skip. -->
	<main id="main-content" tabindex="-1" class="scroll-mt-60 outline-none mx-auto max-w-6xl px-4 py-6 sm:px-6">
		{#if auth?.mode === 'proxy' && auth.user === null}
			<p
				class="mb-4 rounded-md border border-amber-300 bg-amber-50 p-3 text-sm text-amber-900 dark:border-amber-700 dark:bg-amber-950 dark:text-amber-200"
				role="alert"
			>
				{t('login.proxy_required')}
			</p>
		{/if}
		{@render children()}
	</main>
	<footer class="mx-auto max-w-6xl px-4 pb-6 text-xs text-subtle sm:px-6">
		<a
			href="https://github.com/darknesshyper/labdex"
			class="hover:text-fg"
			aria-label={t('footer.repo', { version: version ?? '' })}
			>Labdex{version ? ` ${version}` : ''}</a
		>
	</footer>
</div>
