import { expect, test } from '../fixtures';

test.describe('rebuild runbooks', () => {
	test('lists every host with a runbook', async ({ page }) => {
		await page.goto('/runbooks/');
		await expect(page.getByRole('heading', { name: 'Rebuild runbooks', level: 1 })).toBeVisible();
		for (const host of ['adguard', 'docker-01', 'nas-backup']) {
			await expect(page.getByRole('link', { name: new RegExp(`${host}.*services`) })).toBeVisible();
		}
	});

	test('shows what is missing to rebuild each host, most gaps first', async ({ page }) => {
		await page.goto('/runbooks/');
		const cards = page.getByRole('main').getByRole('link', { name: /services/ });
		await expect(cards).toHaveCount(3);
		await expect(cards.first()).toContainText('docker-01');
		await expect(cards.first()).toContainText('Compose or unit files not readable');
		await expect(cards.first()).toContainText('secrets to store elsewhere');
		await expect(page.getByText('0 of 3 hosts have everything')).toBeVisible();
	});

	test('a host without gaps is complete, unless a source is missing', async ({ page }) => {
		let incomplete = false;
		await page.route('**/api/runbooks', async (route) => {
			const response = await route.fetch();
			const gaps = { files: 0, backup: 0, secrets: 0, other: 0 };
			const books = (await response.json()).map((b: { name: string }) =>
				b.name === 'nas-backup' ? { ...b, open_tasks: 0, gaps, incomplete } : b
			);
			await route.fulfill({ response, json: books });
		});
		await page.goto('/runbooks/');
		const card = page.getByRole('link', { name: /nas-backup.*services/ });
		await expect(card).toContainText('Nothing missing');
		await expect(page.getByText('1 of 3 hosts have everything')).toBeVisible();

		incomplete = true;
		await page.reload();
		await expect(card).toContainText('Last scan incomplete');
		await expect(card).not.toContainText('Nothing missing');
	});

	test('says in which order to rebuild several hosts', async ({ page }) => {
		await page.goto('/runbooks/');
		const steps = page.getByRole('list', { name: 'Rebuild order' }).getByRole('listitem');
		await expect(steps).toHaveText([
			/^pve1\s+Proxmox node$/,
			/^adguard\s+DNS server · needs pve1$/,
			/^docker-01\s+Reverse proxy · needs pve1, adguard$/,
			/^nas-backup\s+needs pve1$/
		]);
		await steps.getByRole('link', { name: 'adguard' }).click();
		await expect(page.getByRole('heading', { name: 'Rebuild adguard', level: 1 })).toBeVisible();
	});

	test('shows machine, guest command and services in start order', async ({ page }) => {
		await page.goto('/runbooks/');
		await page.getByRole('link', { name: /docker-01.*services/ }).click();
		await expect(page.getByRole('heading', { name: 'Rebuild docker-01', level: 1 })).toBeVisible();
		await expect(page.getByRole('heading', { name: 'Machine' })).toBeVisible();
		await expect(page.getByRole('heading', { name: 'Recreate the VM in Proxmox' })).toBeVisible();
		await expect(page.getByText(/^qm create /)).toBeVisible();

		const services = page.locator('section', {
			has: page.getByRole('heading', { name: 'Services, in start order' })
		});
		await expect(services.getByRole('listitem')).toHaveCount(3);
		await expect(services.getByText('cd /srv/immich && docker compose -p immich -f /srv/immich/compose.yaml up -d')).toBeVisible();
		// Compose files in a runbook are masked like everywhere else.
		await expect(services.getByText("DB_PASSWORD: '********'")).toBeVisible();
	});

	test('starts with the restore command when the backup server has a backup', async ({ page }) => {
		await page.goto('/runbooks/');
		await page.getByRole('link', { name: /docker-01.*services/ }).click();
		await expect(page.getByRole('heading', { name: 'Restore from backup' })).toBeVisible();
		await expect(page.getByText(/^qmrestore <pbs-storage>:backup\/vm\/101\/\S+Z 101$/)).toBeVisible();
		await expect(page.getByText(/homelab: vm\/101/)).toBeVisible();
		await expect(page.getByLabel(/keep a copy of the encryption key/)).toBeVisible();
	});

	test('names the storage and bridges a guest needs on its node', async ({ page }) => {
		await page.goto('/runbooks/');
		await page.getByRole('link', { name: /docker-01.*services/ }).click();
		await expect(page.getByRole('heading', { name: 'Storage it needs on the node' })).toBeVisible();
		await expect(page.getByRole('cell', { name: 'pve/data' })).toBeVisible();
		await expect(page.getByRole('heading', { name: 'Bridges it needs on the node' })).toBeVisible();
	});

	test('lists what to enter again on a DNS server', async ({ page }) => {
		await page.goto('/runbooks/');
		await page.getByRole('link', { name: /adguard.*services/ }).click();
		await expect(page.getByRole('heading', { name: 'Restore DNS server adguard-dns' })).toBeVisible();
		await expect(page.getByRole('cell', { name: 'AdGuard DNS filter' })).toBeVisible();
		await expect(page.getByText('||telemetry.example.net^')).toBeVisible();
	});

	test('a ticked task stays ticked and lowers the open count', async ({ page }) => {
		await page.goto('/runbook/?id=3');
		const tasks = page.locator('section', { has: page.getByRole('heading', { name: 'Open tasks' }) });
		const first = tasks.getByRole('checkbox').first();
		await expect(first).toBeVisible();
		// A retry after a failed attempt finds the task already ticked: start from unticked.
		if (await first.isChecked()) {
			const reset = page.waitForResponse((r) => r.url().includes('/tasks') && r.request().method() === 'PUT');
			await first.uncheck();
			await reset;
		}
		await expect(first).not.toBeChecked();
		const saved = page.waitForResponse((r) => r.url().includes('/tasks') && r.request().method() === 'PUT');
		await first.check();
		await saved;

		await page.reload();
		await expect(tasks.getByRole('checkbox').first()).toBeChecked();

		await page.goto('/runbooks/');
		await expect(page.getByRole('link', { name: /adguard.*services/ })).toContainText('3 open tasks');
	});

	test('a custom task can be added and deleted again', async ({ page }) => {
		await page.goto('/runbook/?id=4');
		const tasks = page.locator('section', { has: page.getByRole('heading', { name: 'Open tasks' }) });
		await expect(tasks.getByRole('checkbox').first()).toBeVisible();
		// A retry after a failed attempt may find the task from last time: remove it first.
		while ((await tasks.getByRole('button', { name: 'Delete' }).count()) > 0) {
			const removed = page.waitForResponse((r) => r.url().includes('/tasks') && r.request().method() === 'DELETE');
			await tasks.getByRole('button', { name: 'Delete' }).first().click();
			await removed;
			await page.reload();
			await expect(tasks.getByRole('checkbox').first()).toBeVisible();
		}
		await tasks.getByRole('textbox', { name: 'Add task' }).fill('Flash the UPS firmware');
		await tasks.getByRole('button', { name: 'Add task' }).click();
		await expect(tasks.getByLabel('Flash the UPS firmware')).toBeVisible();

		await page.reload();
		await expect(tasks.getByLabel('Flash the UPS firmware')).toBeVisible();

		await tasks.getByRole('button', { name: 'Delete' }).click();
		await expect(tasks.getByLabel('Flash the UPS firmware')).toHaveCount(0);
		await page.reload();
		await expect(page.getByRole('heading', { name: 'Open tasks' })).toBeVisible();
		await expect(tasks.getByLabel('Flash the UPS firmware')).toHaveCount(0);
	});

	test('shows your notes and keeps the emergency information', async ({ page }) => {
		await page.goto('/runbooks/');
		const info = page.getByRole('textbox', { name: 'Emergency information' });
		await expect(info).toBeEnabled();
		await info.fill('The router is in the cellar.');
		await page.getByRole('button', { name: 'Save' }).click();
		await expect(page.getByRole('button', { name: 'Saved' })).toBeVisible();
		await page.reload();
		await expect(info).toHaveValue('The router is in the cellar.');

		await page.getByRole('link', { name: /nas-backup.*services/ }).click();
		await page.getByRole('link', { name: 'nas-backup', exact: true }).click();
		await page.getByRole('textbox', { name: 'Notes' }).fill('Swap the fan first.');
		await page.getByRole('button', { name: 'Save' }).click();
		await expect(page.getByRole('button', { name: 'Saved' })).toBeVisible();
		await page.goto('/runbooks/');
		await page.getByRole('link', { name: /nas-backup.*services/ }).click();
		await expect(page.getByRole('heading', { name: 'Notes' })).toBeVisible();
		await expect(page.getByText('Swap the fan first.')).toBeVisible();
	});

	test('says how to dump and restore a database', async ({ page }) => {
		await page.goto('/runbooks/');
		await page.getByRole('link', { name: /docker-01.*services/ }).click();
		await expect(page.getByRole('heading', { name: 'Databases' })).toBeVisible();
		await expect(page.getByText(/pg_dumpall/)).toBeVisible();
	});
});
