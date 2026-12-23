import { readFile } from 'node:fs/promises';
import { dirname, join } from 'node:path';
import { fileURLToPath } from 'node:url';
import { expect, test } from '../fixtures';

// The file the "config" server writes (see e2e/serve.mjs).
const CONFIG = join(dirname(fileURLToPath(import.meta.url)), '..', '.data', 'config', 'config.yaml');

test('looking for image updates is off until it is ticked for a Docker source', async ({ page }) => {
	await page.goto('/sources/');
	await expect(page.getByRole('button', { name: 'Add source' })).toBeVisible();
	const card = page.getByRole('listitem').filter({ has: page.getByRole('heading', { name: 'docker-e2e' }) });
	const remove = async () => {
		await card.getByRole('button', { name: 'Delete', exact: true }).click();
		await card.getByRole('button', { name: 'Really delete' }).click();
		await expect(card).toHaveCount(0);
	};
	if ((await card.count()) > 0) await remove(); // left behind by a failed attempt

	await page.getByRole('button', { name: 'Add source' }).click();
	const form = page.locator('form', { has: page.getByLabel(/^Name/) });
	await form.getByLabel(/^Name/).fill('docker-e2e');
	await form.getByLabel(/^Type/).selectOption({ label: 'Docker host' });
	await form.getByLabel(/^URL/).fill('tcp://docker.example.lan:2375');
	const lookup = form.getByLabel('Look for newer images');
	await expect(lookup).not.toBeChecked();
	await lookup.check();
	await form.getByRole('button', { name: 'Save', exact: true }).click();
	await expect(card).toBeVisible();
	expect(await readFile(CONFIG, 'utf8')).toContain('check_updates: true');
	await remove();
});
