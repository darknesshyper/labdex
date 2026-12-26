<script lang="ts">
	import { api, type SshKey } from '#lib/api.js';
	import { has, t } from '#lib/i18n/index.svelte.js';

	let {
		type,
		sshKey,
		onkey
	}: { type: string; sshKey: SshKey | null; onkey: (k: SshKey) => void } = $props();

	// What to run on the other side before the source works. Commands stay English.
	const commands: Record<string, string> = {
		proxmox: `pveum user add labdex@pve --comment "Labdex, read-only"
pveum aclmod / -user labdex@pve -role PVEAuditor
pveum user token add labdex@pve labdex --privsep 0`,
		proxmox_backup: `proxmox-backup-manager user create labdex@pbs --comment "Labdex, read-only"
proxmox-backup-manager acl update /datastore DatastoreAudit --auth-id labdex@pbs
proxmox-backup-manager user generate-token labdex@pbs labdex
proxmox-backup-manager acl update /datastore DatastoreAudit --auth-id 'labdex@pbs!labdex'`,
		docker: `# On the Docker host: a read-only API on port 2375 (keep it on your LAN)
docker run -d --name labdex-socket-proxy --restart unless-stopped \\
  -p 2375:2375 -v /var/run/docker.sock:/var/run/docker.sock:ro \\
  -e CONTAINERS=1 -e IMAGES=1 -e INFO=1 -e POST=0 \\
  tecnativa/docker-socket-proxy
# Optional: the Compose files of that host. Mount the folders that hold them under /hostfs
# and choose a token, for example with: openssl rand -hex 32
docker run -d --name labdex-agent --restart unless-stopped \\
  -p 8010:8000 -v /srv:/hostfs/srv:ro -e LABDEX_AGENT_TOKEN=YOUR_TOKEN \\
  ghcr.io/darknesshyper/labdex:latest \\
  uvicorn app.agent:serve --factory --host 0.0.0.0 --port 8000`,
		linux: `# On the host, as root
useradd --system --create-home --shell /bin/bash labdex
install -d -m 700 -o labdex -g labdex /home/labdex/.ssh
echo "PUBLIC_KEY" > /home/labdex/.ssh/authorized_keys
chown labdex:labdex /home/labdex/.ssh/authorized_keys
chmod 600 /home/labdex/.ssh/authorized_keys
# Optional, for "Match ports to root services":
echo 'labdex ALL=(root) NOPASSWD: /usr/bin/ss -tlnpH' > /etc/sudoers.d/labdex
chmod 440 /etc/sudoers.d/labdex`
	};

	const text = $derived(
		(commands[type] ?? '').replace('PUBLIC_KEY', sshKey?.public_key ?? 'ssh-ed25519 AAAA… labdex')
	);

	let creating = $state(false);
	let error = $state('');
	async function createKey() {
		creating = true;
		error = '';
		try {
			onkey(await api.createSshKey());
		} catch (e) {
			error = (e as Error).message;
		} finally {
			creating = false;
		}
	}

	let copied = $state<'' | 'ok' | 'failed'>('');
	async function copy() {
		try {
			await navigator.clipboard.writeText(text);
			copied = 'ok';
		} catch {
			copied = 'failed'; // no clipboard (plain http): select the text instead
		}
		setTimeout(() => (copied = ''), 2000);
	}
</script>

{#if has(`config.setup.${type}`)}
	<details class="rounded-md border border-line bg-surface-2 p-3 text-sm">
		<summary class="cursor-pointer font-medium">{t('config.setup_title')}</summary>
		<p class="mt-2 text-muted">{t(`config.setup.${type}`)}</p>
		{#if type === 'linux'}
			<div class="mt-2">
				{#if sshKey?.public_key}
					<p class="text-muted">{t('config.ssh_key_ready', { path: sshKey.path })}</p>
				{:else}
					<button
						type="button"
						class="btn border border-line-strong py-1 hover:bg-surface-2 disabled:opacity-50"
						onclick={createKey}
						disabled={creating}>{t('config.ssh_key_create')}</button
					>
					{#if error}<p class="mt-1 text-red-700 dark:text-red-400" role="alert">{error}</p>{/if}
				{/if}
			</div>
		{/if}
		{#if text}
			<div class="relative mt-2">
				<pre class="overflow-x-auto rounded border border-line bg-bg p-2 pr-16 text-xs">{text}</pre>
				<button
					type="button"
					class="btn absolute top-1 right-1 border border-line-strong bg-bg py-0.5 text-xs hover:bg-surface-2"
					onclick={copy}
					>{copied === 'ok'
						? t('config.copied')
						: copied === 'failed'
							? t('config.copy_failed')
							: t('config.copy')}</button
				>
			</div>
		{/if}
	</details>
{/if}
