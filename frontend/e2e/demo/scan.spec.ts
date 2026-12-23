import { expect, test } from '../fixtures';

test.describe('sources, scans and changes', () => {
	test('the sources page shows the last scan and tests a connection', async ({ page }) => {
		await page.goto('/sources/');
		const source = page.getByRole('listitem').filter({ has: page.getByRole('heading', { name: 'demo' }) });
		await expect(source.getByText('OK', { exact: true })).toBeVisible();
		await expect(source.getByText(/Last read: .*, 26 items/)).toBeVisible();

		await source.getByRole('button', { name: 'Test connection' }).click();
		await expect(source.getByRole('status')).toContainText(/Connected\. 26 items in [\d.]+ s\./);
	});

	test('the first scan lists everything as added', async ({ page }) => {
		await page.goto('/changes/');
		await expect(page.getByRole('heading', { name: 'Changes', level: 1 })).toBeVisible();
		await expect(page.getByRole('combobox', { name: 'Scan' })).toContainText(/Scan 1 · .* · 26 changes/);
		await expect(page.getByRole('link', { name: 'pve1' })).toBeVisible();
	});

	test('"Scan now" adds a scan without changes and keeps the old one selectable', async ({ page }) => {
		await page.goto('/changes/');
		const picker = page.getByRole('combobox', { name: 'Scan' });
		// The picker appears once the scans are loaded; count only then.
		await expect(picker).toBeVisible();
		const before = await picker.locator('option').count();

		await page.getByRole('button', { name: 'Scan now' }).click();
		await expect(picker.locator('option')).toHaveCount(before + 1);
		await expect(picker.locator('option').first()).toContainText('0 changes (latest)');
		await expect(page.getByText('No changes.')).toBeVisible();

		await picker.selectOption({ label: await picker.locator('option').last().innerText() });
		await expect(page).toHaveURL(/\?scan=1$/);
		await expect(page.getByRole('link', { name: 'pve1' })).toBeVisible();
	});

	test('any two scans can be compared', async ({ page }) => {
		await page.goto('/changes/');
		const base = page.getByRole('combobox', { name: 'Compared with' });
		const picker = page.getByRole('combobox', { name: 'Scan', exact: true });
		await expect(picker).toBeVisible();
		const before = await picker.locator('option').count();
		await page.getByRole('button', { name: 'Scan now' }).click();
		await expect(picker.locator('option')).toHaveCount(before + 1);
		// Back to its label only when the scan is done and the address is reset.
		await expect(page.getByRole('button', { name: 'Scan now' })).toBeEnabled();
		await expect(base).toHaveValue('0');

		await base.selectOption('1');
		await expect(page).toHaveURL(/\?from=1$/);
		await expect(page.getByText(/^0 differences between scan 1 and scan \d+/)).toBeVisible();

		await page.reload();
		await expect(base).toHaveValue('1');
		await base.selectOption('The scan before');
		await expect(page).not.toHaveURL(/from=/);

		await page.route('**/api/changes?from=*', (route) => route.abort());
		await base.selectOption('1');
		await expect(page.getByRole('alert')).toBeVisible();
		await expect(page.getByText(/differences between/)).toBeHidden();
	});

	test('changed, new and removed files show their lines', async ({ page }) => {
		// The demo homelab never changes between scans, so the answer is made up here.
		const entity = { id: 1, kind: 'compose_project', name: 'media' };
		const diff = {
			'files[/srv/media/compose.yaml].content': {
				old: 'a: 1\nb: 2\n',
				new: 'a: 1\nb: 3\n',
				lines: ['@@ -1,2 +1,2 @@', ' a: 1', '-b: 2', '+b: 3']
			},
			'files[/srv/media/new.yaml]': { old: null, new: { path: '/srv/media/new.yaml', content: 'x: 1\ny: 2\n' } },
			'files[/srv/media/old.yaml]': { old: { path: '/srv/media/old.yaml', content: 'z: 1\n' }, new: null }
		};
		await page.route('**/api/changes?*', (r) => r.fulfill({ json: [{ kind: 'modified', diff, entity }] }));
		await page.goto('/changes/');
		for (const line of ['-b: 2', '+b: 3', '+x: 1', '+y: 2', '-z: 1']) {
			await expect(page.getByText(line, { exact: true })).toBeVisible();
		}
	});
});
