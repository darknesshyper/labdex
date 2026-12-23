import { expect, test } from '../fixtures';

test.describe('image updates', () => {
	test('the list names newer versions and leads to the container', async ({ page }) => {
		await page.goto('/updates/');
		const outdated = page.getByRole('region', { name: 'Newer version available' });
		const immich = outdated.getByRole('row').filter({ hasText: 'immich-server' });
		await expect(immich).toContainText('v1.144.1');
		await expect(immich).toContainText('v2.3.1');
		await expect(
			page.getByRole('region', { name: 'Nothing newer found' }).getByRole('row').filter({ hasText: 'immich-postgres' })
		).toBeVisible();

		await outdated.getByRole('link', { name: 'traefik' }).click();
		const card = page.getByRole('region', { name: 'Image update' });
		await expect(card).toContainText('Newer version: v3.6');
		await expect(card).toContainText('The same tag has a different build now.');
	});

	test('says how to turn it on while it is off', async ({ page }) => {
		await page.route('**/api/updates', (route) =>
			route.fulfill({ json: { enabled: false, checking: false, checked_at: null, containers: [] } })
		);
		await page.goto('/updates/');
		await expect(page.getByText('They see the image names and your public IP address')).toBeVisible();
		await page.getByRole('link', { name: 'Go to sources' }).click();
		await expect(page.getByRole('heading', { name: 'Sources', level: 1 })).toBeVisible();
	});

	test('answers that come in later appear without a reload', async ({ page }) => {
		let calls = 0;
		await page.route('**/api/updates', async (route) => {
			if (++calls === 2) return route.abort(); // one lost request does not end the updating
			const response = await route.fetch();
			const answer = await response.json();
			await route.fulfill({ json: calls === 1 ? { ...answer, checking: true, containers: [] } : answer });
		});
		await page.goto('/updates/');
		await expect(page.getByRole('status')).toContainText('Asking the registries');
		await expect(page.getByRole('link', { name: 'traefik' })).toBeVisible({ timeout: 15_000 });
		await expect(page.getByRole('status')).toHaveCount(0);
	});
});
