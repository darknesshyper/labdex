import { expect, test } from '../fixtures';

test.describe('language and theme', () => {
	test('switching to German translates the page and survives a reload', async ({ page }) => {
		await page.goto('/');
		await page.getByRole('combobox', { name: 'Language' }).selectOption('de');
		await expect(page.getByRole('heading', { name: 'Inventar', level: 1 })).toBeVisible();
		await expect(page.locator('html')).toHaveAttribute('lang', 'de');

		await page.reload();
		await expect(page.getByRole('heading', { name: 'Inventar', level: 1 })).toBeVisible();
	});

	test('a browser set to German starts in German', async ({ browser, baseURL }) => {
		const context = await browser.newContext({ locale: 'de-DE', baseURL });
		const page = await context.newPage();
		await page.goto('/');
		await expect(page.getByRole('heading', { name: 'Inventar', level: 1 })).toBeVisible();
		await context.close();
	});

	test('the theme button cycles system, light and dark and remembers the choice', async ({ page }) => {
		await page.emulateMedia({ colorScheme: 'light' });
		await page.goto('/');
		const html = page.locator('html');
		await expect(html).not.toHaveClass(/dark/);

		await page.getByRole('button', { name: /^Theme: System/ }).click();
		await page.getByRole('button', { name: /^Theme: Light/ }).click();
		await expect(page.getByRole('button', { name: /^Theme: Dark/ })).toBeVisible();
		await expect(html).toHaveClass(/dark/);

		await page.reload();
		await expect(html).toHaveClass(/dark/);
	});

	test('follows a dark system setting when nothing was chosen', async ({ page }) => {
		await page.emulateMedia({ colorScheme: 'dark' });
		await page.goto('/');
		await expect(page.locator('html')).toHaveClass(/dark/);
	});
});
