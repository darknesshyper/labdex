import { defineConfig, devices } from '@playwright/test';

// End-to-end tests: a real browser against the real backend with the demo homelab.
// Each project gets its own server (see e2e/serve.mjs), started and stopped by Playwright.
// Nothing here reaches a network other than localhost.
const servers = { demo: 8811, auth: 8812, setup: 8813, config: 8814 } as const;
const url = (name: keyof typeof servers) => `http://127.0.0.1:${servers[name]}`;

export default defineConfig({
	testDir: 'e2e',
	outputDir: 'e2e/.results',
	// The tests of one server share its database (notes, tasks, scans), so they run in order.
	fullyParallel: false,
	workers: 1,
	forbidOnly: !!process.env.CI,
	retries: process.env.CI ? 1 : 0,
	reporter: process.env.CI ? [['github'], ['html', { open: 'never', outputFolder: 'e2e/.report' }]] : 'list',
	use: {
		...devices['Desktop Chrome'],
		locale: 'en-US',
		trace: 'retain-on-failure'
	},
	projects: [
		{ name: 'demo', testMatch: 'demo/*.spec.ts', use: { baseURL: url('demo') } },
		{ name: 'auth', testMatch: 'auth/*.spec.ts', use: { baseURL: url('auth') } },
		{ name: 'setup', testMatch: 'setup/*.spec.ts', use: { baseURL: url('setup') } },
		{ name: 'config', testMatch: 'config/*.spec.ts', use: { baseURL: url('config') } }
	],
	webServer: (Object.keys(servers) as (keyof typeof servers)[]).map((name) => ({
		command: `node e2e/serve.mjs ${name} ${servers[name]}`,
		url: `${url(name)}/api/health`,
		reuseExistingServer: false,
		timeout: 120_000
	}))
});
