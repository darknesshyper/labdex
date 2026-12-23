import { existsSync } from 'node:fs';
import { readFile } from 'node:fs/promises';
import { dirname, join } from 'node:path';
import { fileURLToPath } from 'node:url';
import { expect, test } from '../fixtures';

// The file the "config" server writes (see e2e/serve.mjs).
const CONFIG = join(dirname(fileURLToPath(import.meta.url)), '..', '.data', 'config', 'config.yaml');
// A made-up value, only used to check that it is never shown again.
const SECRET = 'e2e-made-up-app-password';

// One flow in steps: each step builds on the source the step before left behind.
test.describe.configure({ mode: 'serial' });

test.describe('editing config.yaml on the sources page', () => {
	test('the first start leads to the sources page', async ({ page }) => {
		test.skip(existsSync(CONFIG), 'a retry finds the config from last time');
		await page.goto('/');
		await expect(page.getByRole('heading', { name: 'Welcome to Labdex' })).toBeVisible();
		await page.getByRole('link', { name: 'Go to Sources' }).click();
		await expect(page.getByRole('button', { name: 'Add source' })).toBeVisible();
	});

	test('a new source is written to config.yaml', async ({ page }) => {
		await page.goto('/sources/');
		await expect(page.getByRole('button', { name: 'Add source' })).toBeVisible();
		// A retry of this flow after a failed attempt finds the source from last time.
		const old = page.getByRole('listitem').filter({ has: page.getByRole('heading', { name: 'dns-e2e' }) });
		if ((await old.count()) > 0) {
			await old.getByRole('button', { name: 'Delete', exact: true }).click();
			await old.getByRole('button', { name: 'Really delete' }).click();
			await expect(old).toHaveCount(0);
		}
		await page.getByRole('button', { name: 'Add source' }).click();
		const form = page.locator('form', { has: page.getByLabel(/^Name/) });
		await form.getByLabel(/^Name/).fill('dns-e2e');
		await form.getByLabel(/^Type/).selectOption({ label: 'Pi-hole' });
		await form.getByLabel(/^URL/).fill('http://pihole.example.lan');
		await form.getByLabel(/^Password/).fill(SECRET);
		await form.getByRole('button', { name: 'Save', exact: true }).click();

		await expect(page.getByRole('heading', { name: 'dns-e2e' })).toBeVisible();
		const yaml = await readFile(CONFIG, 'utf8');
		expect(yaml).toContain('name: dns-e2e');
		expect(yaml).toContain('type: pihole');
		expect(yaml).toContain('http://pihole.example.lan');
	});

	test('a stored secret is never sent back to the browser', async ({ page }) => {
		const bodies: string[] = [];
		page.on('response', async (r) => {
			if (r.url().includes('/api/')) bodies.push(await r.text().catch(() => ''));
		});
		await page.goto('/sources/');
		const card = page.getByRole('listitem').filter({ has: page.getByRole('heading', { name: 'dns-e2e' }) });
		await card.getByRole('button', { name: 'Edit' }).click();

		const password = card.getByLabel(/^Password/);
		await expect(password).toHaveValue('');
		await expect(password).toHaveAttribute('placeholder', 'Stored, leave empty to keep it');
		await expect(card.getByLabel(/^URL/)).toHaveValue('http://pihole.example.lan');
		await page.waitForLoadState('networkidle');
		expect(bodies.join('\n')).not.toContain(SECRET);
		expect(await page.content()).not.toContain(SECRET);
	});

	test('a stored secret is not sent to a new address without typing it again', async ({ page }) => {
		await page.goto('/sources/');
		const card = page.getByRole('listitem').filter({ has: page.getByRole('heading', { name: 'dns-e2e' }) });
		await card.getByRole('button', { name: 'Edit' }).click();
		await card.getByLabel(/^URL/).fill('http://other.example.lan');
		await card.getByRole('button', { name: 'Save', exact: true }).click();

		await expect(card.getByRole('alert')).toContainText('enter it again or remove it');
		expect(await readFile(CONFIG, 'utf8')).not.toContain('other.example.lan');
	});

	test('an edit that leaves the address alone keeps the stored secret', async ({ page }) => {
		await page.goto('/sources/');
		const card = page.getByRole('listitem').filter({ has: page.getByRole('heading', { name: 'dns-e2e' }) });
		await card.getByRole('button', { name: 'Edit' }).click();
		await card.getByLabel('Read this source in scans').uncheck();
		await card.getByRole('button', { name: 'Save', exact: true }).click();

		await expect(card.getByText('Disabled', { exact: true })).toBeVisible();
		const yaml = await readFile(CONFIG, 'utf8');
		expect(yaml).toContain('enabled: false');
		expect(yaml).toContain(SECRET);
	});

	test('deleting asks first and removes the source from the file', async ({ page }) => {
		await page.goto('/sources/');
		const card = page.getByRole('listitem').filter({ has: page.getByRole('heading', { name: 'dns-e2e' }) });
		await card.getByRole('button', { name: 'Delete', exact: true }).click();
		await expect(page.getByRole('heading', { name: 'dns-e2e' })).toBeVisible();
		await card.getByRole('button', { name: 'Really delete' }).click();

		await expect(page.getByRole('heading', { name: 'dns-e2e' })).toHaveCount(0);
		expect(await readFile(CONFIG, 'utf8')).not.toContain('dns-e2e');
	});
});
