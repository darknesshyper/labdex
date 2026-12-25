import { expect, removeDevices, test } from '../fixtures';

test.describe('first start without a configuration', () => {
	// Also after a failed attempt: a retry must not find the device from last time.
	test.afterEach(removeDevices);

	test('the inventory explains how to set Labdex up', async ({ page }) => {
		await page.goto('/');
		await expect(page.getByRole('heading', { name: 'Welcome to Labdex' })).toBeVisible();
		await expect(page.getByText(/No configuration found yet\. Labdex looks for it at .*config\.yaml/)).toBeVisible();
		await expect(page.getByRole('link', { name: 'Setup guide in the README' })).toBeVisible();
	});

	test('a device can be added before anything else, and the setup help stays', async ({ page }) => {
		await page.goto('/');
		await page.getByRole('link', { name: 'Add device' }).click();
		await page.getByLabel('Name', { exact: true }).fill('router-1');
		await page.getByRole('button', { name: 'Add and connect' }).click();
		await expect(page.getByRole('heading', { name: 'router-1', level: 1 })).toBeVisible();
		await page.goto('/');
		await expect(page.getByRole('link', { name: /^router-1/ })).toBeVisible();
		await expect(page.getByRole('heading', { name: 'Welcome to Labdex' })).toBeVisible();

		await page.getByRole('link', { name: /^router-1/ }).click();
		await page.getByRole('link', { name: 'Edit device' }).click();
		await page.getByRole('button', { name: 'Delete device' }).click();
		await page.getByRole('button', { name: 'Really delete' }).click();
		await expect(page.getByRole('heading', { name: 'Inventory', level: 1 })).toBeVisible();
		await expect(page.getByRole('heading', { name: 'Welcome to Labdex' })).toBeVisible();
		await expect(page.getByRole('link', { name: /^router-1/ })).toHaveCount(0);
	});

	test('the other pages stay usable while empty', async ({ page }) => {
		await page.goto('/sources/');
		await expect(page.getByText(/^No sources configured\./)).toBeVisible();
		// Without a login or LABDEX_CONFIG_EDIT the config cannot be edited from the browser.
		await expect(page.getByRole('button', { name: 'Add source' })).toHaveCount(0);
		await expect(page.getByText(/^Sources can be added and edited here once a login is set up/)).toBeVisible();
		await page.goto('/runbooks/');
		await expect(page.getByText('No hosts yet. Start a scan under "Changes".')).toBeVisible();
		await page.goto('/changes/');
		await expect(page.getByRole('button', { name: 'Scan now' })).toBeVisible();
	});
});
