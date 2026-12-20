import { test as base, expect } from '@playwright/test';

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

export { expect };
