import { readFile } from 'node:fs/promises';
import type { Page } from '@playwright/test';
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

	test('the machines download as Ansible inventory and as NetBox import', async ({ page }) => {
		await page.goto('/');
		const downloads = page.getByRole('group', { name: 'Downloads' });
		let download = page.waitForEvent('download');
		await downloads.getByRole('link', { name: 'Ansible inventory' }).click();
		let file = await download;
		expect(file.suggestedFilename()).toBe('labdex-ansible.yaml');
		expect((await readFile(await file.path())).toString()).toContain('compose_immich:');

		download = page.waitForEvent('download');
		await downloads.getByRole('link', { name: 'NetBox import' }).click();
		file = await download;
		expect(file.suggestedFilename()).toBe('labdex-netbox.zip');
		expect((await readFile(await file.path())).includes('09-virtual-machines.csv')).toBe(true);
	});
});

test.describe('topology downloads', () => {
	async function save(page: Page, format: string) {
		const download = page.waitForEvent('download');
		await page.getByRole('group', { name: 'Download as' }).getByRole('button', { name: format }).click();
		const file = await download;
		return { name: file.suggestedFilename(), data: await readFile(await file.path()) };
	}

	/** The boxes of an SVG by full name: where they are and the text a reader sees. */
	function readSvg(page: Page, svg: Buffer) {
		return page.evaluate((source) => {
			const doc = new DOMParser().parseFromString(source, 'image/svg+xml');
			const boxes = [...doc.querySelectorAll('g > title')].map((title) => ({
				name: title.textContent,
				x: Number(title.parentElement?.querySelector('rect')?.getAttribute('x')),
				lines: [...(title.parentElement?.querySelectorAll('text') ?? [])].map((t) => t.textContent)
			}));
			return { root: doc.documentElement.nodeName, text: doc.documentElement.textContent, boxes };
		}, svg.toString());
	}

	/** The cells of a draw.io file, labels as draw.io shows them (they are HTML). */
	function readDrawio(page: Page, file: Buffer) {
		return page.evaluate((source) => {
			const doc = new DOMParser().parseFromString(source, 'text/xml');
			return [...doc.querySelectorAll('mxfile > diagram > mxGraphModel > root > mxCell')].map((cell) => {
				const label = new DOMParser().parseFromString(cell.getAttribute('value') ?? '', 'text/html').body;
				return {
					id: cell.id,
					edge: cell.getAttribute('edge') === '1',
					source: cell.getAttribute('source') ?? '',
					target: cell.getAttribute('target') ?? '',
					style: cell.getAttribute('style') ?? '',
					label: label.textContent,
					tags: [...label.querySelectorAll('*')].map((e) => e.localName)
				};
			});
		}, file.toString());
	}

	test('SVG has the whole diagram, with the boxes where they were moved', async ({ page }) => {
		await page.goto('/topology/');
		const node = page.locator('.svelte-flow__node', { hasText: 'nas-backup' });
		await expect(node).toBeVisible();
		const file = await save(page, 'SVG');
		expect(file.name).toBe('labdex-topology.svg');
		const before = await readSvg(page, file.data);
		expect(before.root).toBe('svg');
		expect(before.boxes).toHaveLength(await page.locator('.svelte-flow__node').count());
		for (const text of ['pve1', 'photos.home.example', 'Route', 'Proxmox nodes'])
			expect(before.text).toContain(text);
		// Shows the same outside of Labdex: no HTML, no CSS variables, nothing loaded.
		expect(file.data.toString()).not.toMatch(/foreignObject|var\(|href=/);

		const box = (await node.boundingBox())!;
		await page.mouse.move(box.x + 60, box.y + 15);
		await page.mouse.down();
		await page.mouse.move(box.x - 140, box.y - 60, { steps: 5 });
		await page.mouse.up();
		const after = await readSvg(page, (await save(page, 'SVG')).data);
		const distance = (boxes: typeof after.boxes) =>
			boxes.find((b) => b.name === 'nas-backup')!.x - boxes.find((b) => b.name === 'pve1')!.x;
		expect(distance(after.boxes)).toBeLessThan(distance(before.boxes) - 100);
	});

	test('PNG is the SVG in double size', async ({ page }) => {
		await page.goto('/topology/');
		const svg = (await save(page, 'SVG')).data.toString();
		const png = await save(page, 'PNG');
		expect(png.name).toBe('labdex-topology.png');
		expect(png.data.subarray(1, 4).toString()).toBe('PNG');
		const [, width, height] = svg.match(/width="(\d+)" height="(\d+)"/)!.map(Number);
		expect([png.data.readUInt32BE(16), png.data.readUInt32BE(20)]).toEqual([2 * width, 2 * height]);
	});

	test('draw.io gets connected boxes in its light colors, whatever the theme', async ({ page }) => {
		await page.emulateMedia({ colorScheme: 'dark' });
		await page.goto('/topology/');
		const dark = await save(page, 'draw.io');
		expect(dark.name).toBe('labdex-topology.drawio');
		await expect(page.locator('html')).toHaveClass(/dark/);
		const cells = await readDrawio(page, dark.data);
		const label = new Map(cells.map((c) => [c.id, c.label]));
		expect(label.size, 'unique ids').toBe(cells.length);
		const edges = cells.filter((c) => c.edge).map((c) => `${label.get(c.source)} > ${label.get(c.target)}`);
		expect(edges).toHaveLength(await page.locator('.svelte-flow__edge').count());
		expect(edges).toEqual(
			expect.arrayContaining(['pve1 > nas-backup', 'immich-server > photos.home.example'])
		);

		await page.emulateMedia({ colorScheme: 'light' });
		await expect(page.locator('html')).not.toHaveClass(/dark/);
		expect((await save(page, 'draw.io')).data.equals(dark.data)).toBe(true);
	});

	test('long names and special characters stay intact', async ({ page }) => {
		const names = ['vaultwarden.homelab.home.example', '<b>R&D</b> "lab"', 'container'.repeat(8)];
		await page.route('**/api/topology', (route) =>
			route.fulfill({
				json: {
					scan_id: 1,
					nodes: names.map((name, i) => ({ id: i + 1, kind: 'container', name, source: 'test' })),
					edges: []
				}
			})
		);
		await page.goto('/topology/');
		const { boxes } = await readSvg(page, (await save(page, 'SVG')).data);
		expect(boxes.map((b) => b.name).sort()).toEqual([...names].sort());
		const lines = Object.fromEntries(boxes.map((b) => [b.name, b.lines]));
		expect(lines[names[0]].join('|')).toMatch(/^vaultwarden\.homelab\.(\|home\.|home\.\|)example$/);
		expect(lines[names[2]].at(-1)).toMatch(/…$/);

		const cells = await readDrawio(page, (await save(page, 'draw.io')).data);
		const shown = cells.filter((c) => c.id.startsWith('box-'));
		expect(shown.map((c) => c.label).sort()).toEqual([...names].sort());
		// Only line break opportunities, no tag from a name.
		expect(new Set(shown.flatMap((c) => c.tags))).toEqual(new Set(['wbr']));
	});

	test('says so when the browser cannot create the PNG', async ({ page }) => {
		await page.addInitScript(() => {
			HTMLCanvasElement.prototype.toBlob = (callback) => callback(null);
		});
		await page.goto('/topology/');
		await page.getByRole('button', { name: 'PNG' }).click();
		await expect(page.getByRole('alert')).toContainText('The image could not be created');
	});
});
