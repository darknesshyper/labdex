import { readFile } from 'node:fs/promises';
import { expect, test } from '../fixtures';

test.describe('backup on the sources page', () => {
	test('a downloaded backup can be restored', async ({ page, request }) => {
		const interval = async () => (await (await request.get('/api/schedule')).json()).interval_hours;
		const setInterval = (interval_hours: number) =>
			request.put('/api/schedule', { data: { interval_hours }, headers: { 'X-Labdex-CSRF': '1' } });
		const before = await interval();

		await page.goto('/sources/');
		const card = page.getByRole('region', { name: 'Backup' });
		const downloading = page.waitForEvent('download');
		await card.getByRole('link', { name: 'Download backup' }).click();
		const download = await downloading;
		expect(download.suggestedFilename()).toMatch(/^labdex-backup-\d{4}-\d\d-\d\d\.zip$/);
		const buffer = await readFile(await download.path());

		// Anything stored in the database shows whether the restore worked.
		expect((await setInterval(48)).ok()).toBe(true);
		await card
			.getByLabel('Restore a backup')
			.setInputFiles({ name: 'backup.zip', mimeType: 'application/zip', buffer });
		expect(await interval()).toBe(48); // nothing happens before it is confirmed
		await card.getByRole('button', { name: 'Replace everything' }).click();
		await expect(card.getByRole('status')).toContainText('Backup restored.');
		expect(await interval()).toBe(before);
	});

	test('a file that is no backup is refused with a reason', async ({ page }) => {
		await page.goto('/sources/');
		const card = page.getByRole('region', { name: 'Backup' });
		await card
			.getByLabel('Restore a backup')
			.setInputFiles({ name: 'notes.zip', mimeType: 'application/zip', buffer: Buffer.from('no zip') });
		await card.getByRole('button', { name: 'Replace everything' }).click();
		await expect(card.getByRole('alert')).toContainText('not a ZIP file');
	});
});
