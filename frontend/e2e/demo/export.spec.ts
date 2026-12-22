import { readFile } from 'node:fs/promises';
import { expect, test } from '../fixtures';

test.describe('exports', () => {
	test('the Markdown export downloads as a ZIP with a page per host', async ({ page }) => {
		await page.goto('/');
		const download = page.waitForEvent('download');
		await page.getByRole('link', { name: 'Export', exact: true }).click();
		const file = await download;
		expect(file.suggestedFilename()).toMatch(/\.zip$/);
		const zip = await readFile(await file.path());
		expect(zip.subarray(0, 2).toString()).toBe('PK');
		// File names are stored uncompressed in a ZIP, so they can be checked without unpacking.
		expect(zip.includes('README.md')).toBe(true);
		expect(zip.includes('docker-01')).toBe(true);
	});

	test('the emergency handbook is one offline HTML file without secrets', async ({ page }) => {
		await page.goto('/runbooks/');
		const download = page.waitForEvent('download');
		await page.getByRole('link', { name: 'Emergency handbook' }).click();
		const file = await download;
		expect(file.suggestedFilename()).toMatch(/\.html$/);
		const html = (await readFile(await file.path())).toString();
		expect(html).toContain('docker-01');
		expect(html).toContain('********');
		// Works without a network: nothing is loaded from elsewhere.
		expect(html).not.toMatch(/<(script|link|img)[^>]+(src|href)="https?:/);
	});

	test('the inventory downloads as CSV', async ({ page }) => {
		await page.goto('/');
		const download = page.waitForEvent('download');
		await page.getByRole('link', { name: 'Inventory as CSV' }).click();
		const file = await download;
		expect(file.suggestedFilename()).toBe('labdex-inventory.csv');
		const csv = (await readFile(await file.path())).toString();
		expect(csv).toContain('name,kind,source,status,ip_addresses');
		expect(csv).toContain('docker-01');
	});

	test('the Rackula layout downloads', async ({ page }) => {
		await page.goto('/');
		const download = page.waitForEvent('download');
		await page.getByRole('link', { name: 'Rack layout for Rackula' }).click();
		expect((await download).suggestedFilename()).toMatch(/\.Rackula\.zip$/i);
	});
});
