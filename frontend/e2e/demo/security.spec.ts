import { expect, test } from '../fixtures';

test('accept a security hint with a reason, and undo it', async ({ page }) => {
	await page.goto('/security/');
	const hint = page.getByRole('listitem').filter({ hasText: 'Port 2283 is published on all interfaces' });
	const accepted = page.getByText('1 accepted', { exact: true });
	await expect(hint).toContainText('immich-server');
	await expect(accepted).toHaveCount(0);

	await hint.getByRole('button', { name: /^Accept the hint for immich-server/ }).click();
	await expect(page.getByLabel('Reason (optional)')).toBeFocused();
	await page.getByLabel('Reason (optional)').fill('The phone app needs it');
	await page.getByRole('button', { name: 'Accept', exact: true }).click();
	await expect(hint).toBeHidden(); // in the closed list now
	await expect(page.locator(':focus')).toHaveAccessibleName(/^Accept the hint for/); // the next one
	await accepted.click();
	await expect(hint).toContainText('Reason: The phone app needs it');

	// Kept, and the same on the page of the entry.
	await page.reload();
	await expect(hint).toBeHidden();
	await page.getByText('1 accepted', { exact: true }).click();
	await hint.getByRole('link', { name: 'immich-server' }).click();
	await expect(page.getByRole('heading', { name: 'immich-server', level: 1 })).toBeVisible();
	await page.getByText('1 accepted', { exact: true }).click();
	await hint.getByRole('button', { name: /^No longer accept the hint/ }).click();
	await expect(hint.getByRole('button', { name: /^Accept the hint/ })).toBeFocused();
	await expect(page.getByText('1 accepted', { exact: true })).toHaveCount(0);
	await expect(hint).toBeVisible();
});

test('a hint that cannot be accepted stays and says why', async ({ page }) => {
	await page.route('**/accepted-hints', (route) => route.abort());
	await page.goto('/security/');
	const hint = page.getByRole('listitem').filter({ hasText: 'Port 2283 is published on all interfaces' });
	await hint.getByRole('button', { name: /^Accept the hint/ }).click();
	await page.keyboard.press('Enter');
	await expect(page.getByRole('alert')).toContainText('Could not save');
	await expect(page.getByLabel('Reason (optional)')).toHaveAccessibleDescription(/Could not save/);
	await page.getByRole('button', { name: 'Cancel' }).click();
	await expect(page.getByRole('alert')).toHaveCount(0);
	await expect(hint.getByRole('button', { name: /^Accept the hint/ })).toBeFocused();
	await expect(hint).toBeVisible();
});

test('a service behind a tunnel is shown as public, with its hostname', async ({ page }) => {
	await page.goto('/security/');
	const open = page.getByRole('region', { name: 'Reachable from the internet' });
	const photos = open.getByRole('listitem').filter({ hasText: 'photos.home.example' });
	await expect(
		open.getByRole('listitem').filter({ hasText: 'nas.home.example' }).getByText('Login required')
	).toBeVisible();
	await expect(photos).toBeVisible();
	await expect(photos.getByText('Login required')).toHaveCount(0);

	// Through the reverse proxy and its domain to the container.
	await photos.getByRole('link', { name: 'immich-server' }).click();
	await expect(page.getByRole('heading', { name: 'immich-server', level: 1 })).toBeVisible();
	const card = page.getByRole('region', { name: 'Reachable from the internet' });
	await card.getByRole('link', { name: 'photos.home.example' }).click();
	await expect(page.getByText('Public addresses')).toBeVisible();
	await expect(page.getByText('Cloudflare Tunnel', { exact: true })).toBeVisible();

	// The database behind it has no address of its own.
	await page.goto('/search/?q=immich-postgres');
	await page.getByRole('link', { name: /immich-postgres/ }).first().click();
	await expect(page.getByRole('heading', { name: 'immich-postgres', level: 1 })).toBeVisible();
	await expect(page.getByText('Reachable from the internet')).toHaveCount(0);
});

test('undoing one hint keeps the reason that is being written for another', async ({ page }) => {
	await page.goto('/security/');
	const port = page.getByRole('listitem').filter({ hasText: 'Port 2283 is published on all interfaces' });
	await port.getByRole('button', { name: /^Accept the hint/ }).click();
	await page.getByRole('button', { name: 'Accept', exact: true }).click();
	await expect(port).toBeHidden();

	const backup = page.getByRole('listitem').filter({ hasText: 'No backup of this guest' });
	await backup.getByRole('button', { name: /^Accept the hint/ }).click();
	await page.getByLabel('Reason (optional)').fill('Rebuilt by a script');
	await page.getByText('1 accepted', { exact: true }).click();
	await port.getByRole('button', { name: /^No longer accept the hint/ }).click();
	await expect(page.getByText('1 accepted', { exact: true })).toHaveCount(0);
	await expect(page.getByLabel('Reason (optional)')).toHaveValue('Rebuilt by a script');
});
