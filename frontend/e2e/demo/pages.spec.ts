import { expect, test } from '../fixtures';

for (const colorScheme of ['light', 'dark'] as const) {
	test(`keyboard users can skip the header in ${colorScheme} mode`, async ({ page }) => {
		await page.emulateMedia({ colorScheme });
		await page.goto('/');
		const skip = page.getByRole('link', { name: 'Skip to content' });
		await expect(skip).toBeAttached();
		await page.keyboard.press('Tab');
		await expect(skip).toBeFocused();
		await expect(skip).toBeInViewport();
		await expect(skip).toHaveCSS('clip', 'auto');
		await page.keyboard.press('Enter');
		await expect(page.getByRole('main')).toBeFocused();
		// The sticky header must not cover the top of the page after the jump.
		const header = (await page.getByRole('banner').boundingBox())!;
		const heading = (await page.getByRole('heading', { level: 1 }).boundingBox())!;
		expect(heading.y).toBeGreaterThanOrEqual(header.y + header.height);
	});
}

const pages = [
	{ nav: 'Topology', path: '/topology/', heading: 'Topology' },
	{ nav: 'Network', path: '/network/', heading: 'Network' },
	{ nav: 'Changes', path: '/changes/', heading: 'Changes' },
	{ nav: 'Runbooks', path: '/runbooks/', heading: 'Rebuild runbooks' },
	{ nav: 'Security', path: '/security/', heading: 'Security hints' },
	{ nav: 'Updates', path: '/updates/', heading: 'Image updates' },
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

	test('Enter opens the focused topology entry', async ({ page }) => {
		await page.goto('/topology/');
		const node = page.getByRole('link', { name: 'pve1, Proxmox nodes' });
		await expect(node).toBeVisible();
		// The tag filter is the last thing before the diagram.
		await page.getByRole('group', { name: 'Filter by tag' }).getByRole('button').last().focus();
		await page.keyboard.press('Tab');
		await expect(node).toBeFocused();
		await expect(node).not.toHaveAttribute('aria-roledescription');
		await expect(node).toHaveAccessibleDescription(/Enter to open/);
		await expect(node).toHaveCSS('outline-style', 'solid');
		await page.keyboard.press('Enter');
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
		await expect(
			page.getByRole('listitem').filter({ hasText: 'No backup of this guest on the backup server' })
		).toContainText('adguard');
		// Its container has no monitor either; the other two domains have one.
		const unwatched = page.getByRole('listitem').filter({ hasText: 'No monitor in Uptime Kuma' });
		await expect(unwatched).toHaveCount(1);
		await expect(unwatched).toContainText('nas.home.example');
	});

	test('a domain names the monitor that watches it and its status', async ({ page }) => {
		await page.goto('/search/?q=photos.home.example');
		await page.getByRole('link', { name: /photos\.home\.example/ }).first().click();
		await expect(page.getByRole('heading', { name: 'photos.home.example', level: 1 })).toBeVisible();
		await expect(page.getByText('Monitored by')).toBeVisible();
		await expect(page.getByText('up', { exact: true })).toBeVisible();
		await page.getByRole('link', { name: 'Photos', exact: true }).click();
		await expect(page.getByRole('heading', { name: 'Photos', level: 1 })).toBeVisible();
		await expect(page.getByText('https://photos.home.example', { exact: true })).toBeVisible();
	});

	test('an unknown entry or runbook says so instead of staying empty', async ({ page }) => {
		for (const id of ['999999', 'abc']) {
			await page.goto(`/entity/?id=${id}`);
			await expect(page.getByRole('heading', { name: 'Entry not found', level: 1 })).toBeVisible();
			await page.goto(`/runbook/?id=${id}`);
			await expect(page.getByRole('heading', { name: 'Runbook not found', level: 1 })).toBeVisible();
		}
		await page.getByRole('link', { name: 'All runbooks' }).click();
		await expect(page.getByRole('heading', { name: 'Rebuild runbooks', level: 1 })).toBeVisible();
	});

	test('a failed request shows an error on every page that loads data', async ({ page }) => {
		// Aborted, not answered with a 500: the fixture fails a test on server errors.
		const failing = [
			['/entity/?id=7', '**/api/entities/7'],
			['/runbook/?id=2', '**/api/runbooks/2'],
			['/runbooks/', '**/api/runbooks'],
			['/topology/', '**/api/topology'],
			['/network/', '**/api/network'],
			['/security/', '**/api/security'],
			['/updates/', '**/api/updates'],
			['/changes/', '**/api/scans**']
		];
		for (const [path, url] of failing) {
			await page.route(url, (route) => route.abort());
			await page.goto(path);
			await expect(page.getByRole('alert'), path).toContainText('Could not load');
			await page.unroute(url);
		}
	});
});
