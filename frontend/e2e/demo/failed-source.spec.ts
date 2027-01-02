import { expect, test } from '../fixtures';

// The demo homelab has no source that fails, so the answers of the real backend are changed on
// the way. What the backend answers is tested in backend/tests/test_runbook_keep.py.
test.describe('a source that could not be read', () => {
	test('is named on the inventory page', async ({ page }) => {
		await page.goto('/');
		await expect(page.getByRole('heading', { name: 'Inventory', level: 1 })).toBeVisible();
		await expect(page.getByText(/could not read/)).toHaveCount(0);

		await page.route('**/api/sources', async (route) => {
			const response = await route.fetch();
			const sources = await response.json();
			await route.fulfill({
				response,
				json: [...sources, { ...sources[0], name: 'proxmox-e2e', state: 'error', error: 'no answer' }]
			});
		});
		await page.reload();
		const warning = page.getByRole('alert');
		await expect(warning).toContainText('could not read: proxmox-e2e');
		// The sources page asks again: that request must not outlive the test in the handler above.
		await page.unrouteAll({ behavior: 'wait' });
		await warning.getByRole('link').click();
		await expect(page.getByRole('heading', { name: 'Sources', level: 1 })).toBeVisible();
	});

	test('leaves the last complete runbook of its host', async ({ page }) => {
		await page.route('**/api/runbooks', async (route) => {
			const response = await route.fetch();
			const books = await response.json();
			await route.fulfill({
				response,
				json: books.map((b: { name: string }) => ({ ...b, kept: b.name === 'docker-01' }))
			});
		});
		await page.route(/\/api\/runbooks\/\d+$/, async (route) => {
			const response = await route.fetch();
			const kept_from = {
				scan_id: 1,
				started_at: '2026-12-01T10:00:00+00:00',
				failed: ['proxmox-e2e'],
				stale: true
			};
			await route.fulfill({ response, json: { ...(await response.json()), kept_from } });
		});
		await page.goto('/runbooks/');
		await expect(page.getByText('runbook kept from an earlier one')).toHaveCount(1);
		await page.getByRole('link', { name: /docker-01.*services/ }).click();
		const warning = page.getByRole('alert');
		await expect(warning).toContainText('could not read this host (proxmox-e2e)');
		await expect(warning).toContainText('check it before you rely on it');
	});
});
