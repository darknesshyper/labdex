import { expect, test } from '../fixtures';

// Must match LABDEX_PASSWORD of the "auth" server in e2e/serve.mjs. A made-up value.
const PASSWORD = 'e2e-demo-password';

test('an API token reads without a session until it is revoked', async ({ page, playwright, baseURL }) => {
	await page.goto('/login/?next=/sources/');
	await page.getByLabel('Password').fill(PASSWORD);
	await page.getByRole('button', { name: 'Sign in' }).click();

	const card = page.getByRole('region', { name: 'API tokens' });
	await card.getByLabel('Name of the new token').fill('Home Assistant');
	await card.getByRole('button', { name: 'Create token' }).click();
	const token = await card.getByLabel('Token', { exact: true }).inputValue();
	expect(token).toMatch(/^labdex_/);
	const entry = card.getByRole('listitem').filter({ hasText: 'Home Assistant' });
	await expect(entry).toContainText('never used');

	// A script: no cookies, only the token.
	const script = await playwright.request.newContext({
		baseURL,
		extraHTTPHeaders: { Authorization: `Bearer ${token}`, 'X-Labdex-CSRF': '1' }
	});
	expect((await script.get('/api/entities')).status()).toBe(200);
	expect((await script.post('/api/scans')).status()).toBe(403);
	expect((await script.get('/api/config')).status()).toBe(403);

	// After a reload the token is gone from the page, its last use is there.
	await page.reload();
	await expect(entry).toContainText('last used');
	expect(await page.content()).not.toContain(token);

	await entry.getByRole('button', { name: 'Revoke Home Assistant' }).click();
	await entry.getByRole('button', { name: 'Really revoke?' }).click();
	await expect(entry).toHaveCount(0);
	expect((await script.get('/api/entities')).status()).toBe(401);
	await script.dispose();
});
