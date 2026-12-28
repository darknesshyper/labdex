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

	test('marks the searched words in the name and the snippet, in any case', async ({ page }) => {
		await page.goto('/search/?q=IMMICH%20Postgres');
		const card = page
			.getByRole('main')
			.getByRole('listitem')
			.filter({ has: page.getByRole('link', { name: /immich-postgres/ }) });
		await expect(card.getByRole('link', { name: /immich-postgres/ }).locator('mark')).toHaveText([
			'immich',
			'postgres'
		]);
		const snippet = card.locator('dt[title="storage.volumes[0].target"] + dd');
		await expect(snippet).toHaveText('/var/lib/postgresql/data');
		await expect(snippet.locator('mark')).toHaveText(['postgres']);

		await expect(
			page.getByRole('main').getByRole('link', { name: /immich-server/ }).first().locator('mark')
		).toHaveText(['immich']);
	});

	test('special characters in the search are matched literally', async ({ page }) => {
		await page.goto(`/search/?q=${encodeURIComponent('immich.*(')}`);
		await expect(page.getByText('Nothing found for “immich.*(”.')).toBeVisible();
		await expect(page.getByRole('main').locator('mark')).toHaveCount(0);

		await page.goto('/search/?q=10.0.10.21');
		const marks = page.getByRole('main').locator('mark');
		await expect(marks.first()).toBeVisible();
		await expect(
			page.getByRole('main').getByRole('link', { name: /docker-01/ }).first()
		).toBeVisible();
		for (const text of await marks.allTextContents()) expect(text).toBe('10.0.10.21');

		// A lone `*` is just a star: it marks the stars of masked values and the page keeps working.
		await page.goto('/search/?q=*');
		await expect(page.getByRole('heading', { name: 'Search', level: 1 })).toBeVisible();
		await expect(marks.first()).toBeVisible();
		const masked = page
			.getByRole('main')
			.getByRole('listitem')
			.filter({ has: page.getByRole('link', { name: /immich-server/ }) })
			.locator('mark', { hasText: '********' });
		await expect(masked).toHaveText('********');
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
