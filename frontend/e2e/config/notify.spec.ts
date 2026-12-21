import { readFile, writeFile } from 'node:fs/promises';
import { createServer, type Server } from 'node:http';
import type { AddressInfo } from 'node:net';
import { dirname, join } from 'node:path';
import { fileURLToPath } from 'node:url';
import { expect, test } from '../fixtures';

const CONFIG = join(dirname(fileURLToPath(import.meta.url)), '..', '.data', 'config', 'config.yaml');

test.describe('notifications on the sources page', () => {
	let before = '';
	let server: Server;
	const received: string[] = [];

	test.beforeAll(async () => {
		before = await readFile(CONFIG, 'utf8').catch(() => 'sources: []\n');
		server = createServer((req, res) => {
			let body = '';
			req.on('data', (chunk) => (body += chunk));
			req.on('end', () => {
				received.push(body);
				res.statusCode = req.url === '/ok' ? 200 : 403;
				res.end();
			});
		});
		await new Promise<void>((done) => server.listen(0, '127.0.0.1', done));
		const url = `http://127.0.0.1:${(server.address() as AddressInfo).port}`;
		await writeFile(
			CONFIG,
			`${before}\nnotify:\n  targets:\n    - {type: webhook, name: my hook, url: "${url}/ok"}\n    - {type: ntfy, url: "${url}/refused", events: [security]}\n`
		);
	});
	test.afterAll(async () => {
		await writeFile(CONFIG, before);
		server.close();
	});

	test('a test message reaches every target and shows how it went', async ({ page }) => {
		await page.goto('/sources/');
		const card = page.getByRole('region', { name: 'Notifications' });
		await card.getByRole('button', { name: 'Send test message' }).click();
		await expect(card.getByRole('listitem').filter({ hasText: 'my hook' })).toContainText('Sent');
		await expect(card.getByRole('listitem').filter({ hasText: 'ntfy' })).toContainText('Failed: HTTP 403');
		expect(JSON.parse(received[0]).title).toBe('Labdex: test message');
		// Results belong to the targets that were tested, also after an edit of the file.
		const now = await readFile(CONFIG, 'utf8');
		await writeFile(CONFIG, now.split('\n').filter((line) => !line.includes('my hook')).join('\n'));
		await card.getByRole('button', { name: 'Send test message' }).click();
		await expect(card.getByRole('listitem')).toHaveCount(1);
		await expect(card.getByRole('listitem')).toContainText(/ntfy.*Failed: HTTP 403/s);
		// The address of a target can be a secret and is not shown.
		expect(await page.content()).not.toContain('/refused');
	});
});
