import { expect, test } from '../fixtures';

// Must match LABDEX_PASSWORD of the "auth" server in e2e/serve.mjs. A made-up value.
const PASSWORD = 'e2e-demo-password';

test.describe('password login', () => {
	test('the API refuses requests without a session', async ({ request }) => {
		for (const path of ['/api/entities', '/api/export.zip', '/api/runbooks']) {
			expect((await request.get(path)).status(), path).toBe(401);
		}
		expect((await request.get('/api/health')).status()).toBe(200);
	});

	test('a visitor is sent to the login page and back to where they wanted to go', async ({ page }) => {
		await page.goto('/runbooks/');
		await expect(page).toHaveURL(/\/login\/\?next=%2Frunbooks%2F$/);
		await expect(page.getByRole('heading', { name: 'Sign in to Labdex' })).toBeVisible();
		// No navigation and no data before signing in.
		await expect(page.getByRole('navigation')).toHaveCount(0);

		await page.getByLabel('Password').fill(PASSWORD);
		await page.getByRole('button', { name: 'Sign in' }).click();
		await expect(page).toHaveURL(/\/runbooks\/$/);
		await expect(page.getByRole('link', { name: /docker-01.*services/ })).toBeVisible();
	});

	test('a wrong password shows an error and stays on the login page', async ({ page }) => {
		await page.goto('/login/');
		await page.getByLabel('Password').fill('not-the-password');
		await page.getByRole('button', { name: 'Sign in' }).click();
		await expect(page.getByRole('alert')).toHaveText('Wrong password');
		await expect(page.getByLabel('Password')).toHaveValue('');
		await expect(page.getByLabel('Password')).toBeFocused();
		await expect(page).toHaveURL(/\/login\/$/);
	});

	test('"next" cannot send the visitor to another site', async ({ page }) => {
		await page.goto('/login/?next=https://example.com/');
		await page.getByLabel('Password').fill(PASSWORD);
		await page.getByRole('button', { name: 'Sign in' }).click();
		await expect(page.getByRole('heading', { name: 'Inventory', level: 1 })).toBeVisible();
		expect(new URL(page.url()).pathname).toBe('/');
	});

	test('signing out ends the session', async ({ page }) => {
		await page.goto('/login/');
		await page.getByLabel('Password').fill(PASSWORD);
		await page.getByRole('button', { name: 'Sign in' }).click();
		await expect(page.getByRole('heading', { name: 'Inventory', level: 1 })).toBeVisible();

		await page.getByRole('button', { name: 'Sign out' }).click();
		await expect(page).toHaveURL(/\/login\/$/);
		expect((await page.request.get('/api/entities')).status()).toBe(401);
		await page.goto('/');
		await expect(page).toHaveURL(/\/login\//);
	});
});
