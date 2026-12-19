import { expect, test } from '../fixtures';

const pages = [
	{ nav: 'Topology', path: '/topology/', heading: 'Topology' },
	{ nav: 'Network', path: '/network/', heading: 'Network' },
	{ nav: 'Changes', path: '/changes/', heading: 'Changes' },
	{ nav: 'Runbooks', path: '/runbooks/', heading: 'Rebuild runbooks' },
	{ nav: 'Security', path: '/security/', heading: 'Security hints' },
	{ nav: 'Sources', path: '/sources/', heading: 'Sources' },
	{ nav: 'Help', path: '/help/', heading: 'Help' }
];

test.describe('every page', () => {
	test('is reachable from the navigation', async ({ page }) => {
		await page.goto('/');
		for (const p of pages) {
			const link = page.getByRole('banner').getByRole('link', { name: p.nav, exact: true });
			await link.click();
			await expect(page).toHaveURL(new RegExp(`${p.path}$`));
			await expect(page.getByRole('heading', { name: p.heading, level: 1 })).toBeVisible();
			await expect(link).toHaveAttribute('aria-current', 'page');
		}
	});

	test('loads directly by its address, as after a browser reload', async ({ page }) => {
		for (const p of pages) {
			await page.goto(p.path);
			await expect(page.getByRole('heading', { name: p.heading, level: 1 })).toBeVisible();
		}
	});

	test('fits a phone screen without sideways scrolling', async ({ page }) => {
		await page.setViewportSize({ width: 390, height: 844 });
		for (const path of ['/', '/entity/?id=7', '/runbook/?id=2', '/search/?q=immich', ...pages.map((p) => p.path)]) {
			await page.goto(path);
			await expect(page.getByRole('heading', { level: 1 })).toBeVisible();
			await page.waitForLoadState('networkidle');
			const overflow = await page.evaluate(
				() => document.documentElement.scrollWidth - document.documentElement.clientWidth
			);
			expect(overflow, `${path} is wider than the screen`).toBeLessThanOrEqual(0);
		}
	});

	test('topology draws the homelab and a node opens its page', async ({ page }) => {
		await page.goto('/topology/');
		// Not every kind is drawn, so no exact count: the demo homelab has well over ten nodes.
		await expect(page.locator('.svelte-flow__node').nth(10)).toBeVisible();
		await expect(page.locator('.svelte-flow__edge').first()).toBeAttached();
		await page.locator('.svelte-flow__node', { hasText: 'pve1' }).click();
		await expect(page.getByRole('heading', { name: 'pve1', level: 1 })).toBeVisible();
	});

	test('network and security show findings from the demo data', async ({ page }) => {
		await page.goto('/network/');
		await expect(page.getByRole('heading', { name: 'IP addresses' })).toBeVisible();
		await expect(page.getByRole('heading', { name: /^Ports/ }).first()).toBeVisible();

		await page.goto('/security/');
		await expect(
			page.getByRole('listitem').filter({ hasText: 'Port 2283 is published on all interfaces' })
		).toContainText('immich-server');
	});
});
