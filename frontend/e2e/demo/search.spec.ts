import { expect, test } from '../fixtures';

test.describe('search', () => {
	test('the header box finds an entity by a detail and opens it', async ({ page }) => {
		await page.goto('/');
		const box = page.getByRole('banner').getByRole('searchbox');
		await box.fill('2283');
		await box.press('Enter');
		await expect(page).toHaveURL(/\/search\/\?q=2283$/);
		await expect(page.getByRole('heading', { name: 'Search', level: 1 })).toBeVisible();
		await expect(page.getByText(/^\d+ results for “2283”$/)).toBeVisible();

		await page.getByRole('main').getByRole('link', { name: /immich-server/ }).click();
		await expect(page.getByRole('heading', { name: 'immich-server', level: 1 })).toBeVisible();
	});

	test('"/" jumps to the search field', async ({ page }) => {
		await page.goto('/runbooks/');
		await expect(page.getByRole('heading', { name: 'Rebuild runbooks', level: 1 })).toBeVisible();
		await page.keyboard.press('/');
		await expect(page.getByRole('banner').getByRole('searchbox')).toBeFocused();
	});

	test('a note is found by a word in it', async ({ page }) => {
		await page.goto('/entity/?id=1');
		await page.getByRole('textbox', { name: 'Notes' }).fill('Fan replaced with a quiet zanzibar model.');
		await page.getByRole('button', { name: 'Save' }).click();
		await expect(page.getByRole('button', { name: 'Saved' })).toBeVisible();

		await page.goto('/search/?q=zanzibar');
		await expect(page.getByRole('main').getByRole('link', { name: /pve1/ })).toBeVisible();
		await expect(page.getByText('Fan replaced with a quiet zanzibar model.')).toBeVisible();
	});

	test('says so when nothing is found and never matches a masked secret', async ({ page }) => {
		await page.goto('/search/?q=no-such-thing');
		await expect(page.getByText('Nothing found for “no-such-thing”.')).toBeVisible();

		// The names of secret variables are searchable; their values are only the mask.
		await page.goto('/search/?q=DB_PASSWORD');
		await expect(page.getByRole('main').getByRole('link', { name: /immich-server/ })).toBeVisible();
		await expect(page.locator('dt[title="config.env.DB_PASSWORD"] + dd')).toHaveText('********');
	});
});
