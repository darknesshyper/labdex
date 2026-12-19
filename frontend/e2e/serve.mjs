// Starts one Labdex backend for the end-to-end tests: the real app serving the built UI,
// with its own empty data directory so every run starts from the same state.
//
//   node e2e/serve.mjs <name> <port>     name: demo | auth | setup | config
import { spawn } from 'node:child_process';
import { existsSync, mkdirSync, rmSync } from 'node:fs';
import { dirname, join } from 'node:path';
import { fileURLToPath } from 'node:url';

const here = dirname(fileURLToPath(import.meta.url));
const [name, port] = process.argv.slice(2);

// What makes each server different. The password is made up and only used here.
const variants = {
	demo: { LABDEX_DEMO: '1' },
	auth: { LABDEX_DEMO: '1', LABDEX_AUTH: 'password', LABDEX_PASSWORD: 'e2e-demo-password' },
	setup: {}, // no demo data and no config.yaml: the first-start screen
	config: { LABDEX_CONFIG_EDIT: 'true' } // like setup, but config.yaml can be edited in the UI
};
if (!(name in variants) || !port) {
	console.error('usage: node e2e/serve.mjs <demo|auth|setup|config> <port>');
	process.exit(2);
}

const build = join(here, '..', 'build');
if (!existsSync(join(build, 'index.html'))) {
	console.error('frontend/build is missing. Run "npm run build" first.');
	process.exit(1);
}

const dataDir = join(here, '.data', name);
rmSync(dataDir, { recursive: true, force: true });
mkdirSync(dataDir, { recursive: true });

// A LABDEX_* variable from the developer's shell must not change what a server is.
const inherited = Object.fromEntries(
	Object.entries(process.env).filter(([key]) => !key.toUpperCase().startsWith('LABDEX_'))
);

const child = spawn(
	'uv',
	['run', 'uvicorn', 'app.main:app', '--host', '127.0.0.1', '--port', port],
	{
		cwd: join(here, '..', '..', 'backend'),
		stdio: 'inherit',
		shell: process.platform === 'win32',
		env: {
			...inherited,
			LABDEX_DATA_DIR: dataDir,
			LABDEX_CONFIG_FILE: join(dataDir, 'config.yaml'),
			LABDEX_STATIC_DIR: build,
			LABDEX_SCAN_INTERVAL_HOURS: '0', // no scheduled scan in the middle of a test
			...variants[name]
		}
	}
);
for (const signal of ['SIGINT', 'SIGTERM']) process.on(signal, () => child.kill(signal));
child.on('exit', (code) => process.exit(code ?? 0));
