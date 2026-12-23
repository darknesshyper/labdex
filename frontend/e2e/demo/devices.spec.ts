import { expect, test } from '../fixtures';

// The tests of this server share its database: the test removes the device it adds.
test.describe('devices entered by hand', () => {
	test('a UPS shows the node on it, also in the runbook, and can be deleted', async ({ page }) => {
		await page.goto('/');
		await page.getByRole('link', { name: 'Add device' }).click();
		await expect(page.getByRole('heading', { name: 'Add a device', level: 1 })).toBeVisible();
		await page.getByLabel('Name', { exact: true }).fill('ups-rack');
		await page.getByLabel('Type').selectOption('UPS');
		await page.getByLabel('IP addresses').fill('ups.lan');
		await page.getByRole('button', { name: 'Add and connect' }).click();
		await expect(page.getByRole('alert')).toContainText("'ups.lan' is not an IP address");
		await page.getByLabel('IP addresses').fill('10.0.10.90');
		await page.getByLabel('Links').fill('https://ups.home.example');
		await page.getByRole('button', { name: 'Add and connect' }).click();

		await expect(page.getByRole('heading', { name: 'ups-rack', level: 1 })).toBeVisible();
		await expect(page.getByRole('link', { name: 'https://ups.home.example' })).toBeVisible();

		// An unsaved note is still there after connecting.
		const note = page.getByRole('textbox', { name: 'Notes' });
		await note.fill('Battery replaced in 2026.');
		await page.getByRole('combobox', { name: 'Relation' }).selectOption('Supplies');
		await page.getByRole('combobox', { name: 'Entry' }).selectOption('pve1');
		await page.getByRole('button', { name: 'Connect', exact: true }).click();
		const impact = page.getByRole('region', { name: 'If this goes down' });
		await expect(impact.getByRole('link', { name: 'pve1', exact: true })).toBeVisible();
		await expect(impact.getByRole('link', { name: 'immich-server', exact: true })).toBeVisible();
		await expect(note).toHaveValue('Battery replaced in 2026.');
		await page.getByRole('button', { name: 'Save', exact: true }).click();
		await expect(page.getByRole('button', { name: 'Saved' })).toBeVisible();

		await page.reload();
		await expect(impact.getByRole('link', { name: 'pve1', exact: true })).toBeVisible();
		await expect(note).toHaveValue('Battery replaced in 2026.');

		await page.goto('/runbooks/');
		await page.getByRole('link', { name: /docker-01/ }).first().click();
		await expect(page.getByRole('region', { name: 'Devices it depends on' })).toContainText(
			'ups-rack · UPS · needed by pve1'
		);
		await page.goto('/network/');
		await expect(page.getByRole('row').filter({ hasText: '10.0.10.90' })).toContainText('ups-rack');
		await page.goto('/topology/');
		await page.getByRole('link', { name: 'ups-rack, Devices' }).press('Enter');

		await page.getByRole('button', { name: 'Remove connection to pve1' }).click();
		await expect(impact).toHaveCount(0);
		await page.getByRole('link', { name: 'Edit device' }).click();
		await expect(page.getByLabel('Name', { exact: true })).toHaveValue('ups-rack');
		await page.getByRole('button', { name: 'Delete device' }).click();
		await page.getByRole('button', { name: 'Really delete' }).click();
		await expect(page.getByRole('heading', { name: 'Inventory', level: 1 })).toBeVisible();
		await expect(page.getByRole('link', { name: /^immich-server/ })).toBeVisible();
		await expect(page.getByRole('link', { name: /^ups-rack/ })).toHaveCount(0);
	});

	test('an unknown device says so', async ({ page }) => {
		await page.goto('/device/?id=999999');
		await expect(page.getByRole('heading', { name: 'Device not found' })).toBeVisible();
	});
});
