import { execFileSync } from 'node:child_process';

export const executable = process.platform === 'win32' ? 'tailscale.exe' : 'tailscale';

function read(...args) {
  const output = execFileSync(executable, [...args, '--json'], {
    encoding: 'utf8', windowsHide: true, timeout: 8000, stdio: ['ignore', 'pipe', 'pipe'],
  });
  return JSON.parse(output);
}

export function identity() {
  const { BackendState, Self, User } = read('status', '--peers=false');
  const owner = User?.[Self?.UserID]?.LoginName;
  const host = Self?.DNSName?.replace(/\.$/, '');
  if (BackendState !== 'Running' || !owner || !host) throw Error('Sign in to Tailscale on the host.');
  return { owner, host };
}

export function serveStatus() {
  return read('serve', 'status');
}

export function routes(config, port) {
  const nested = Object.values(config?.Foreground ?? {}).flatMap(child => routes(child, port));
  const funnel = Object.entries(config?.AllowFunnel ?? {}).some(([key, on]) => on && key.endsWith(':' + port));
  if (config?.TCP?.[port] || funnel) nested.push({ funnel, web: config?.Web });
  return nested;
}

export function published(config, url, target) {
  const matches = routes(config, url.port || 443);
  if (matches.some(r => r.funnel)) throw Error('Public Funnel route detected. Choose a private Serve port.');
  const proxy = matches.find(r => r.web?.[url.host]?.Handlers?.['/']?.Proxy);
  return !!proxy && (!target || proxy.web[url.host].Handlers['/'].Proxy === target);
}
