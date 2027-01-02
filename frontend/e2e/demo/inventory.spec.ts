import { expect, test } from '../fixtures';

test.describe('inventory and entity pages', () => {
	test('lists the demo homelab grouped by kind', async ({ page }) => {
		await page.goto('/');
		await expect(page.getByRole('heading', { name: 'Inventory', level: 1 })).toBeVisible();
		await expect(page.getByText('32 items')).toBeVisible();
		for (const name of ['pve1', 'immich-server', 'photos.home.example', 'AdGuardHome']) {
			await expect(page.getByRole('link', { name: new RegExp(`^${name}\\b`) }).first()).toBeVisible();
		}
	});

	test('search narrows the list and says when nothing matches', async ({ page }) => {
		await page.goto('/');
		const search = page.getByRole('searchbox', { name: 'Search…' });
		await search.fill('immich');
		await expect(page.getByRole('link', { name: /^immich-server/ })).toBeVisible();
		await expect(page.getByRole('link', { name: /^pve1/ })).toHaveCount(0);

		await search.fill('no-such-thing');
		await expect(page.getByText('Nothing matches "no-such-thing".')).toBeVisible();
	});

	test('opens a container with its details and related entities', async ({ page }) => {
		await page.goto('/');
		await page.getByRole('link', { name: /^immich-server/ }).click();
		await expect(page).toHaveURL(/\/entity\/\?id=\d+/);
		await expect(page.getByRole('heading', { name: 'immich-server', level: 1 })).toBeVisible();
		await expect(page.getByText('ghcr.io/immich-app/immich-server:v1.122.3', { exact: true })).toBeVisible();
		await expect(page.getByRole('heading', { name: 'Related' })).toBeVisible();
		// Inventory stays the active nav entry on a detail page.
		await expect(page.getByRole('link', { name: 'Inventory', exact: true })).toHaveAttribute(
			'aria-current',
			'page'
		);
	});

	test('a domain shows who issued its certificate and when it expires', async ({ page }) => {
		await page.goto('/');
		await page.getByRole('link', { name: /^nas\.home\.example/ }).first().click();
		await expect(page.getByText('Example Home CA')).toBeVisible();
		await expect(page.getByText('Expires', { exact: true })).toBeVisible();
	});

	test('a Proxmox node shows its storage and network', async ({ page }) => {
		await page.goto('/');
		await page.getByRole('link', { name: /^pve1/ }).first().click();
		await expect(page.getByRole('heading', { name: 'Storage', exact: true })).toBeVisible();
		await expect(page.getByRole('cell', { name: 'local-lvm' })).toBeVisible();
		await expect(page.getByRole('cell', { name: 'ONLINE' })).toBeVisible();
		await expect(page.getByRole('cell', { name: 'vmbr0.20' })).toBeVisible();
	});

	test('a domain says when its upstream matches nothing', async ({ page }) => {
		await page.goto('/');
		await page.getByRole('link', { name: 'nas.home.example' }).first().click();
		const upstream = page.getByRole('row').filter({ hasText: '10.0.10.60' });
		await expect(upstream.first()).toContainText('not found');
	});

	test('never shows a secret: environment values stay masked', async ({ page }) => {
		await page.goto('/');
		await page.getByRole('link', { name: /^immich-server/ }).click();
		const row = page.locator('dt', { hasText: /^DB_PASSWORD$/ });
		await expect(row).toBeVisible();
		await expect(row.locator('+ dd')).toHaveText('********');
	});

	test('a note is saved and still there after a reload', async ({ page }) => {
		await page.goto('/');
		await page.getByRole('link', { name: /^vaultwarden/ }).first().click();
		const note = page.getByRole('textbox', { name: 'Notes' });
		await note.fill('Restore the data folder before the first start.');
		await page.getByRole('button', { name: 'Save' }).click();
		await expect(page.getByRole('button', { name: 'Saved' })).toBeVisible();

		await page.reload();
		await expect(page.getByRole('textbox', { name: 'Notes' })).toHaveValue(
			'Restore the data folder before the first start.'
		);
	});

	test('a failed note save keeps the draft and a successful retry clears the alert', async ({ page }) => {
		await page.goto('/');
		await page.getByRole('link', { name: /^immich-server/ }).click();
		const note = page.getByRole('textbox', { name: 'Notes' });
		const draft = 'Check the photo library after the move.';
		await note.fill(draft);

		const endpoint = '**/api/entities/*/note';
		const save = page.getByRole('button', { name: 'Save', exact: true });
		const alert = page.getByRole('alert');
		await page.route(endpoint, (route) => route.abort(), { times: 1 });
		await save.click();
		await expect(alert).toContainText('Could not save the note');
		await expect(note).toHaveValue(draft);

		// Hold the retry open to check that a second failure gets a fresh alert.
		let failRetry!: () => void;
		const retry = new Promise<void>((resolve) => (failRetry = resolve));
		await page.route(endpoint, (route) => retry.then(() => route.abort()), { times: 1 });
		await save.click();
		try {
			await expect(save).toBeDisabled();
			await expect(alert).toHaveCount(0);
			await expect(note).toBeEditable();
		} finally {
			failRetry();
		}
		await expect(alert).toContainText('Could not save the note');
		await expect(note).toHaveAccessibleDescription(/Could not save the note/);
		await expect(note).toHaveValue(draft);

		await save.click();
		await expect(page.getByRole('button', { name: 'Saved' })).toBeVisible();
		await expect(alert).toHaveCount(0);
		await expect(note).toHaveAccessibleDescription('');
		await page.reload();
		await expect(note).toHaveValue(draft);
	});

	test('wide VM tables scroll inside the page at phone width', async ({ page }) => {
		await page.setViewportSize({ width: 375, height: 812 });
		await page.goto('/');
		const vms = page.locator('section', { has: page.getByRole('heading', { name: /^VMs?\b/ }) });
		await vms.getByRole('link', { name: /^docker-01/ }).click();
		await expect(page.getByRole('cell', { name: 'nightly' })).toBeVisible();
		const overflow = await page.evaluate(
			() => document.documentElement.scrollWidth - document.documentElement.clientWidth
		);
		expect(overflow).toBeLessThanOrEqual(0);

		const jobs = page.getByRole('region', { name: /backup[_ ]jobs/i });
		await expect(jobs).toHaveAttribute('tabindex', '0');
		await jobs.press('ArrowRight');
		await expect.poll(() => jobs.evaluate((el) => el.scrollLeft)).toBeGreaterThan(0);
	});

	test('a host links to its rebuild runbook', async ({ page }) => {
		await page.goto('/');
		// docker-01 exists as VM, Docker host and DHCP lease; the VM is the one with a runbook.
		const vms = page.locator('section', { has: page.getByRole('heading', { name: /^VMs?\b/ }) });
		await vms.getByRole('link', { name: /^docker-01/ }).click();
		await page.getByRole('link', { name: 'Rebuild runbook' }).click();
		await expect(page.getByRole('heading', { name: 'Rebuild docker-01', level: 1 })).toBeVisible();
	});
});
