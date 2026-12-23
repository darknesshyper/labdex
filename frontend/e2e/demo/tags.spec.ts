import type { Page } from '@playwright/test';
import { expect, test } from '../fixtures';

const filter = (page: Page, tag: string) =>
	page.getByRole('group', { name: 'Filter by tag' }).getByRole('button', { name: tag, exact: true });
const entry = (page: Page, name: string) => page.getByRole('link', { name: new RegExp(`^${name}\\b`) });

test.describe('tags', () => {
	test('a tag from the container label filters the inventory', async ({ page }) => {
		await page.goto('/');
		await filter(page, 'media').click();
		await expect(page).toHaveURL('/?tag=media');
		await expect(filter(page, 'media')).toHaveAttribute('aria-pressed', 'true');
		await expect(entry(page, 'immich-server')).toBeVisible();
		await expect(entry(page, 'immich-postgres')).toBeVisible();
		await expect(entry(page, 'vaultwarden')).toHaveCount(0);

		// A second tag narrows it down: entries need both.
		await filter(page, 'family').click();
		await expect(entry(page, 'immich-server')).toBeVisible();
		await expect(entry(page, 'immich-postgres')).toHaveCount(0);

		await page.reload(); // the selection is in the address
		await expect(entry(page, 'immich-postgres')).toHaveCount(0);
		await filter(page, 'media').click();
		await filter(page, 'family').click();
		await expect(entry(page, 'pve1').first()).toBeVisible();
	});

	test('a tag set by hand is kept, filters the inventory and can be removed', async ({ page }) => {
		await page.goto('/');
		await entry(page, 'pve1').first().click();
		await page.getByRole('combobox', { name: 'New tag' }).fill('Basement');
		await page.getByRole('button', { name: 'Add', exact: true }).click();
		await expect(page.getByRole('link', { name: 'basement', exact: true })).toBeVisible();

		await page.reload();
		await page.getByRole('link', { name: 'basement', exact: true }).click();
		await expect(filter(page, 'basement')).toHaveAttribute('aria-pressed', 'true');
		await expect(entry(page, 'pve1')).toHaveCount(1);
		await expect(entry(page, 'immich-server')).toHaveCount(0);

		await entry(page, 'pve1').click();
		await page.getByRole('button', { name: 'Remove tag basement' }).click();
		await expect(page.getByRole('link', { name: 'basement', exact: true })).toHaveCount(0);
	});

	test('a label tag is shown but cannot be removed in the UI', async ({ page }) => {
		await page.goto('/');
		await entry(page, 'immich-postgres').click();
		await expect(page.getByRole('link', { name: 'media', exact: true })).toBeVisible();
		await expect(page.getByRole('button', { name: 'Remove tag media' })).toHaveCount(0);
	});

	test('the topology keeps what tagged entries run on', async ({ page }) => {
		await page.goto('/topology/');
		const box = (name: string) => page.locator('.svelte-flow__node').getByText(name, { exact: true });
		await expect(box('traefik')).toBeVisible();
		await filter(page, 'media').click();
		await expect(box('traefik')).toHaveCount(0);
		await expect(box('pve1')).toBeVisible();
		// The view zooms in on what is left. The diagram can reach below the window.
		await page.locator('.svelte-flow').evaluate((el) => el.scrollIntoView({ block: 'end' }));
		await expect(box('pve1')).toBeInViewport({ ratio: 0.9 });
		await expect(box('immich-server')).toBeInViewport({ ratio: 0.9 });
		// The boxes drawn for the filter are announced like the ones before.
		await expect(page.getByRole('link', { name: 'immich-server, Containers' })).toBeVisible();
	});

	test('the topology says when no entry has all of the selected tags', async ({ page }) => {
		await page.goto('/topology/?tag=media&tag=no-such-tag');
		await expect(page.getByText('Nothing has all of the selected tags.')).toBeVisible();
	});

	test('the network page shows only the ports of tagged entries', async ({ page }) => {
		await page.goto('/network/');
		await expect(page.getByRole('link', { name: 'traefik' }).first()).toBeVisible();
		await filter(page, 'media').click();
		await expect(page.getByRole('cell', { name: '2283/tcp' })).toBeVisible();
		await expect(page.getByRole('cell', { name: /^443\/tcp/ })).toHaveCount(0);
		await expect(page.getByRole('cell', { name: '10.0.10.21', exact: true })).toBeVisible();
		await expect(page.getByRole('cell', { name: '10.0.10.2', exact: true })).toHaveCount(0);
	});
});
