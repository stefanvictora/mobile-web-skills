import { createHash } from 'node:crypto';
import { execFileSync, spawn } from 'node:child_process';
import { once } from 'node:events';
import { lstatSync, mkdirSync, readFileSync, writeFileSync, realpathSync, unlinkSync } from 'node:fs';
import { homedir } from 'node:os';
import path from 'node:path';
import net from 'node:net';
import { setTimeout as sleep } from 'node:timers/promises';
import { executable, identity, serveStatus, routes, published } from './tailnet.mjs';
import { watchBuilds } from './builds.mjs';
import { gateway } from './web.mjs';

const windows = process.platform === 'win32';
const root = realpathSync(process.cwd());
const hash = text => createHash('sha256').update(text).digest('hex').slice(0, 24);
const key = hash(windows ? root.toLowerCase() : root);
const cache = path.join(homedir(), '.cache', 'mobile-web-preview', key);
export const sessionDir = cache;
const preference = path.join(cache, 'port');
const pipeRoot = windows ? '\\\\.\\pipe\\mobile-preview-' + hash(homedir()) + '-'
  : path.join('/tmp', 'mobile-preview-' + process.getuid());
const pipe = id => windows ? pipeRoot + id : path.join(pipeRoot, id);

export function ensureDir() {
  mkdirSync(cache, { mode: 0o700, recursive: true });
  if (!windows) {
    mkdirSync(pipeRoot, { mode: 0o700, recursive: true });
    const dir = lstatSync(pipeRoot);
    if (!dir.isDirectory() || dir.uid !== process.getuid() || (dir.mode & 0o077)) throw Error('Expected private socket directory.');
  }
}

// Keep the control channel off the web server. A phone can never stop a
// session or change its mode through the published URL.
export function control(command, expected) {
  return new Promise((resolve, reject) => {
    const socket = net.connect(pipe(key));
    let response = '';
    socket.setTimeout(8000, () => socket.destroy(Error('Preview controller timed out.')));
    socket.on('error', e => {
      if (['ENOENT', 'ECONNREFUSED'].includes(e.code) && !expected) resolve(null);
      else reject(e);
    });
    socket.on('connect', () => socket.write(command + (expected ? ' ' + expected : '') + '\n'));
    socket.setEncoding('utf8');
    socket.on('data', chunk => { response += chunk; });
    socket.on('end', () => {
      try {
        const state = JSON.parse(response);
        if (expected && state.id !== expected) reject(Error('Preview session changed.'));
        else resolve(state);
      } catch { reject(Error('Preview controller disconnected.')); }
    });
  });
}

async function listen(server, address) {
  server.listen(address);
  try { await once(server, 'listening'); }
  catch (error) {
    if (windows || typeof address !== 'string' || error.code !== 'EADDRINUSE') throw error;
    // A hard-killed Unix process may leave a socket file. Never unlink a live listener.
    const probe = net.connect(address);
    try { await once(probe, 'connect'); throw error; }
    catch (e) { if (e.code !== 'ECONNREFUSED') throw error; }
    finally { probe.destroy(); }
    unlinkSync(address);
    server.listen(address);
    await once(server, 'listening');
  }
  return server;
}

async function reservePort(explicit) {
  const config = serveStatus();
  let preferred;
  try { preferred = Number(readFileSync(preference, 'utf8')); } catch {}
  const start = 8443 + parseInt(key.slice(0, 4), 16) % 512;
  const candidates = explicit ? [explicit] : [preferred, ...Array.from({ length: 64 }, (_, i) => start + i)];
  for (const port of candidates) {
    if (!Number.isInteger(port) || port < 1 || port > 65535 || routes(config, port).length) continue;
    try {
      const lock = await listen(net.createServer(socket => socket.destroy()), pipe('port-' + port));
      return { lock, port };
    } catch (e) { if (e.code !== 'EADDRINUSE') throw e; }
  }
  throw Error('Serve port already in use. Choose another --port.');
}

async function checkLoopback(port) {
  const socket = net.connect(port, '127.0.0.1');
  socket.setTimeout(1000, () => socket.destroy(Error('Connection timed out')));
  try { await once(socket, 'connect'); return true; }
  catch { return false; }
  finally { socket.destroy(); }
}

function stopChild(child) {
  if (!child?.pid || child.exitCode !== null || child.signalCode !== null) return;
  if (windows) {
    try { execFileSync('taskkill.exe', ['/pid', String(child.pid), '/t', '/f'], { windowsHide: true, stdio: 'ignore' }); }
    catch { child.kill(); }
  } else {
    try { process.kill(-child.pid, 'SIGTERM'); } catch { child.kill(); }
  }
}

export async function serve(options, id) {
  ensureDir();
  const { kind, source, launch, port: explicit, mode = 'auto' } = options;
  const managed = kind === 'static' || kind === 'vite';
  const ownGateway = managed || kind === 'proxy';
  const state = {
    id, root, kind, source, launch, status: 'starting', mode: managed ? mode : 'project',
    access: ownGateway ? 'owner' : 'unverified', revision: 0, building: false,
    capabilities: { watch: managed ? true : null, reloadControl: managed,
      lastGoodBuild: kind === 'vite' ? true : null, ownerCheck: ownGateway ? true : null },
    log: path.join(cache, id + '.log'),
  };
  let server, lock, controller, watcher, stopping = false;
  const children = [];
  async function shutdown(error) {
    if (stopping) return;
    stopping = true;
    state.status = 'stopping';
    if (error) console.error(error.message);
    watcher?.close();
    for (const child of children.reverse()) stopChild(child);
    server?.close();
    server?.closeAllConnections();
    lock?.close();
    controller?.close();
    process.exitCode = error ? 1 : 0;
    setTimeout(() => process.exit(process.exitCode), 2000).unref();
  }
  function run(file, args, extra = {}) {
    const child = spawn(file, args, {
      windowsHide: true, detached: !windows, stdio: ['ignore', 'inherit', 'inherit'],
      env: { ...process.env, ...extra },
    });
    children.push(child);
    child.on('error', shutdown);
    child.on('exit', code => shutdown(Error(`${file} exited (${code}).`)));
  }
  async function waitFor(test, reason) {
    const until = Date.now() + options.timeout * 1000;
    while (!stopping) {
      if (await test()) return;
      if (Date.now() > until) throw Error(reason);
      await sleep(250);
    }
    throw Error('Session stopped while starting.');
  }
  try {
    const controlServer = net.createServer(socket => {
      let input = '';
      socket.on('error', () => socket.destroy());
      socket.setTimeout(3000, () => socket.destroy());
      socket.on('data', chunk => {
        input += chunk;
        if (input.length > 128) return socket.destroy();
        if (!input.includes('\n')) return;
        const [command, expected] = input.trim().split(' ');
        if (command === 'status' || expected !== id) return socket.end(JSON.stringify(state));
        if (managed && ['auto', 'manual'].includes(command)) state.mode = command;
        if (command === 'stop') {
          socket.end(JSON.stringify({ id, status: 'stopping' }), () => shutdown());
        } else socket.end(JSON.stringify(state));
      });
    });
    controller = await listen(controlServer, pipe(key));
    process.once('SIGINT', () => shutdown());
    process.once('SIGTERM', () => shutdown());
    const { owner, host } = identity();
    const lease = await reservePort(explicit);
    lock = lease.lock;
    if (stopping) return lock.close();
    const url = new URL('https://' + host + ':' + lease.port);
    state.url = url.href;
    if (managed) {
      watcher = watchBuilds(source, kind === 'vite', state, shutdown);
      await waitFor(() => {
        if (state.error && !state.building) throw Error(state.error);
        return state.revision > 0;
      }, 'First build timed out.');
    }
    const upstream = ['proxy', 'direct'].includes(kind) ? source : undefined;
    if (launch && upstream && await checkLoopback(upstream)) throw Error('Launch port already occupied.');
    if (stopping) return;
    if (launch) run(process.execPath, [launch], { MOBILE_PREVIEW_ORIGIN: url.origin,
      MOBILE_PREVIEW_PORT: String(lease.port), ...(upstream && { MOBILE_PREVIEW_UPSTREAM: String(upstream) }) });
    if (upstream) await waitFor(() => checkLoopback(upstream), 'No upstream listening on 127.0.0.1:' + upstream);
    if (stopping) return;
    let target;
    if (kind !== 'project') {
      if (ownGateway) {
        server = await listen(gateway({ state, owner, releases: watcher?.releases, upstream }),
                              { host: '127.0.0.1', port: 0 });
        if (stopping) return server.close();
      }
      target = 'http://127.0.0.1:' + (server?.address().port || upstream);
      if (routes(serveStatus(), lease.port).length) throw Error('Serve port was taken during startup.');
      run(executable, ['serve', '--https=' + lease.port, target]);
    }
    await waitFor(() => published(serveStatus(), url, target), 'No matching private Serve route. Check HTTPS setup and the session log.');
    writeFileSync(preference, String(lease.port));
    state.status = 'ready';
  } catch (error) {
    await shutdown(error);
  }
}
