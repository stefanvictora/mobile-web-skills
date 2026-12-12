import test from 'node:test';
import assert from 'node:assert/strict';
import http from 'node:http';
import net from 'node:net';
import { once } from 'node:events';
import { mkdtemp, mkdir, writeFile, rm, unlink } from 'node:fs/promises';
import { tmpdir } from 'node:os';
import path from 'node:path';
import { setTimeout as sleep } from 'node:timers/promises';
import { snapshot, watchBuilds } from '../mobile-web-preview/scripts/builds.mjs';
import { gateway } from '../mobile-web-preview/scripts/web.mjs';
import { published, routes } from '../mobile-web-preview/scripts/tailnet.mjs';

const owner = 'tester@example.test';
const url = new URL('https://host.example.test:8443');
const headers = { host: url.host, 'tailscale-user-login': owner };

async function local(t, server) {
  server.listen(0, '127.0.0.1');
  await once(server, 'listening');
  t.after(() => { server.close(); server.closeAllConnections(); });
  return server.address().port;
}

function request(port, route, extra = {}, body) {
  return new Promise((resolve, reject) => {
    const req = http.request({ host: '127.0.0.1', port, path: route,
      method: body ? 'POST' : 'GET', headers: { ...headers, ...extra } }, res => {
      let text = '';
      res.setEncoding('utf8');
      res.on('data', chunk => { text += chunk; });
      res.on('end', () => resolve({ status: res.statusCode, headers: res.headers, text }));
    });
    req.on('error', reject);
    req.end(body);
  });
}

async function fixture(t) {
  const root = await mkdtemp(path.join(tmpdir(), 'preview-test-'));
  t.after(() => rm(root, { force: true, recursive: true }));
  await writeFile(path.join(root, 'index.html'), '<head></head><main>first</main>');
  return root;
}

test('Serve checks nested reservations, exact targets and public conflicts', () => {
  const target = 'http://127.0.0.1:4123';
  const config = { Foreground: { one: { TCP: { 8443: { HTTPS: true } },
    Web: { [url.host]: { Handlers: { '/': { Proxy: target } } } } } } };
  assert.equal(routes(config, 8444).length, 0);
  assert.equal(published(config, url, target), true);
  assert.equal(published(config, url, target + '4'), false);
  config.AllowFunnel = { [url.host]: true };
  assert.throws(() => published(config, url, target), /Funnel/);
});

test('snapshots skip private files and dependencies, including directory links', async t => {
  const root = await fixture(t);
  await mkdir(path.join(root, 'node_modules'));
  for (const name of ['.env', 'private.pem', 'node_modules/index.js', 'app.js']) {
    await writeFile(path.join(root, name), 'content');
  }
  const { symlink } = await import('node:fs/promises');
  await symlink(path.join(root, 'node_modules'), path.join(root, 'link'), 'junction');
  assert.deepEqual([...(await snapshot(root)).keys()].sort(), ['/app.js', '/index.html']);
});

test('managed gateway scopes HTML, assets and live revision to the owner', async t => {
  const state = { url: url.href, id: 's', mode: 'auto', revision: 1 };
  const current = await snapshot(await fixture(t));
  const port = await local(t, gateway({ state, owner, releases: { current } }));
  for (const route of ['/', '/__mobile_preview__/revision', '/__mobile_preview__/client.js']) {
    for (const extra of [{ host: 'other' }, { 'tailscale-user-login': '' },
      { 'tailscale-user-login': 'someone' }, { origin: 'https://other.invalid' }]) {
      assert.equal((await request(port, route, extra)).status, 403);
    }
  }
  const page = await request(port, '/route', { accept: 'text/html' });
  assert.match(page.text, /data-revision="s-1"/);
  assert.equal(page.headers['cache-control'], 'no-store');
  assert.equal((await request(port, '/missing.js')).status, 404);
  assert.equal((await request(port, '/%yy')).status, 400);
  assert.equal((await request(port, '/__mobile_preview__/client.js')).headers['content-type'], 'text/javascript');
  state.mode = 'manual';
  state.revision++;
  assert.deepEqual(JSON.parse((await request(port, '/__mobile_preview__/revision')).text),
                   { revision: 's-2', mode: 'manual' });
});

test('watch errors keep the last good release until recovery', async t => {
  const root = await fixture(t);
  const state = { revision: 0 };
  const watcher = watchBuilds(root, false, state, assert.fail);
  t.after(() => watcher.close());
  async function until(predicate) {
    for (let i = 0; i < 100; i++) {
      if (predicate()) return;
      await sleep(50);
    }
    assert.fail(JSON.stringify(state));
  }
  await until(() => state.revision === 1);
  const first = watcher.releases.current;
  await unlink(path.join(root, 'index.html'));
  await until(() => state.error);
  assert.equal(watcher.releases.current, first);
  assert.equal(state.revision, 1);
  await writeFile(path.join(root, 'index.html'), 'recovered');
  await until(() => state.revision === 2);
  assert.equal(state.error, null);
  assert.equal(watcher.releases.current.get('/index.html').toString(), 'recovered');
});

test('proxy streams same-origin writes, strips identity and passes separate cookies', async t => {
  const upstream = await local(t, http.createServer((req, res) => {
    assert.equal(req.headers.host, url.host);
    assert.equal(req.headers.origin, url.origin);
    assert.equal(req.headers['x-forwarded-proto'], 'https');
    assert.equal(req.headers['tailscale-user-login'], undefined);
    assert.equal(req.headers['x-forwarded-for'], undefined);
    res.setHeader('Set-Cookie', ['one=1', 'two=2']);
    req.pipe(res);
  }));
  const port = await local(t, gateway({ state: { url: url.href }, owner, upstream }));
  const response = await request(port, '/api', { origin: url.origin, 'x-forwarded-for': 'other' }, 'hello');
  assert.deepEqual(response.headers['set-cookie'], ['one=1', 'two=2']);
  assert.equal(response.text, 'hello');
});

test('WebSocket upgrades enforce the owner and relay the first data in both directions', async t => {
  const server = http.createServer();
  server.on('upgrade', (_req, socket, head) => {
    socket.write('HTTP/1.1 101 Switching Protocols\r\nConnection: Upgrade\r\nUpgrade: websocket\r\n\r\nready');
    if (head.length) socket.write(head);
    socket.pipe(socket);
  });
  const upstream = await local(t, server);
  const port = await local(t, gateway({ state: { url: url.href }, owner, upstream }));
  for (const login of ['other', owner]) {
    const socket = net.connect(port, '127.0.0.1');
    socket.setTimeout(3000, () => socket.destroy(Error('Upgrade timed out')));
    socket.write(`GET /ws HTTP/1.1\r\nHost: ${url.host}\r\nTailscale-User-Login: ${login}\r\nConnection: Upgrade\r\nUpgrade: websocket\r\n\r\nhello`);
    let response = '';
    for await (const chunk of socket) {
      response += chunk;
      if (response.includes('readyhello') || response.includes('403')) break;
    }
    assert.match(response, login === owner ? /101 .*readyhello/s : /403/);
  }
});
