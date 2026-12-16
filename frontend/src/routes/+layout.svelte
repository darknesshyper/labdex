<script lang="ts">
	import './layout.css';
	import favicon from '#lib/assets/favicon.svg';
	import { page } from '$app/state';
	import type { LayoutProps } from './$types';

	let { children }: LayoutProps = $props();

	const links = [
		{ href: '/', label: 'Inventar' },
		{ href: '/topology/', label: 'Topologie' },
		{ href: '/changes/', label: 'Änderungen' }
	];
</script>

<svelte:head>
	<link rel="icon" href={favicon} />
	<title>Labdex</title>
</svelte:head>

<div class="min-h-screen bg-zinc-950 text-zinc-100">
	<header class="flex items-center gap-8 border-b border-zinc-800 px-6 py-3">
		<a href="/" class="text-lg font-semibold tracking-tight">Labdex</a>
		<nav class="flex gap-1 text-sm">
			{#each links as link (link.href)}
				<a
					href={link.href}
					class="rounded-md px-3 py-1.5 hover:bg-zinc-800"
					class:bg-zinc-800={page.url.pathname === link.href}>{link.label}</a
				>
			{/each}
		</nav>
	</header>
	<main class="mx-auto max-w-6xl p-6">
		{@render children()}
	</main>
</div>
