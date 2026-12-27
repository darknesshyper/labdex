import { readFile } from 'node:fs/promises';
import { dirname, join } from 'node:path';
import { fileURLToPath } from 'node:url';
import { expect, test } from '../fixtures';

// The file the "config" server writes (see e2e/serve.mjs).
const CONFIG = join(dirname(fileURLToPath(import.meta.url)), '..', '.data', 'config', 'config.yaml');
// A made-up value, only used to check that it is stored.
const TOKEN = 'e2e-made-up-agent-token';

test('a Docker source reads Compose files through the agent of its host', async ({ page }) => {
	await page.goto('/sources/');
	await expect(page.getByRole('button', { name: 'Add source' })).toBeVisible();
	const card = page.getByRole('listitem').filter({ has: page.getByRole('heading', { name: 'agent-e2e' }) });
	const remove = async () => {
		await card.getByRole('button', { name: 'Delete', exact: true }).click();
		await card.getByRole('button', { name: 'Really delete' }).click();
		await expect(card).toHaveCount(0);
	};
	if ((await card.count()) > 0) await remove(); // left behind by a failed attempt

	await page.getByRole('button', { name: 'Add source' }).click();
	const form = page.locator('form', { has: page.getByLabel(/^Name/) });
	await form.getByLabel(/^Name/).fill('agent-e2e');
	await form.getByLabel(/^Type/).selectOption({ label: 'Docker host' });
	await form.getByLabel(/^URL/).fill('tcp://docker.example.lan:2375');
	await form.getByLabel(/^Agent for Compose files/).fill('http://docker.example.lan:8010');

	// The address alone is not enough, and the message says what is missing.
	await form.getByRole('button', { name: 'Save', exact: true }).click();
	await expect(form.getByRole('alert')).toContainText('agent_url needs agent_token');

	await form.getByLabel(/^Agent token/).fill(TOKEN);
	await form.getByRole('button', { name: 'Save', exact: true }).click();
	await expect(card).toBeVisible();
	const yaml = await readFile(CONFIG, 'utf8');
	expect(yaml).toContain('agent_url: http://docker.example.lan:8010');
	expect(yaml).toContain(`agent_token: ${TOKEN}`);
	await remove();
});
