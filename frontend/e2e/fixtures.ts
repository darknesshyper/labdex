import { test as base, expect, type APIRequestContext } from '@playwright/test';

/**
 * `test` for all specs: fails a test when the page logs an uncaught error or an API call
 * answers with a server error, even if every assertion passed.
 */
export const test = base.extend<{ pageErrors: string[] }>({
	pageErrors: [
		async ({ page }, use) => {
			const errors: string[] = [];
			page.on('pageerror', (e) => errors.push(`uncaught: ${e.message}`));
			page.on('response', (r) => {
				if (r.status() >= 500) errors.push(`${r.status()} ${r.request().method()} ${r.url()}`);
			});
			await use(errors);
			expect(errors, 'page errors and failed API calls').toEqual([]);
		},
		{ auto: true }
	]
});

/** For `afterEach`: removes every device entered by hand. */
export async function removeDevices({ request }: { request: APIRequestContext }) {
	const devices = await (await request.get('/api/entities?kind=device')).json();
	for (const { id } of devices) {
		await request.delete(`/api/devices/${id}`, { headers: { 'X-Labdex-CSRF': '1' } });
	}
}

export { expect };
