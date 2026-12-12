import http from 'node:http';
import path from 'node:path';

const mime = {
  html: 'text/html; charset=utf-8', js: 'text/javascript', mjs: 'text/javascript',
  css: 'text/css', json: 'application/json', svg: 'image/svg+xml', png: 'image/png',
  jpg: 'image/jpeg', jpeg: 'image/jpeg', gif: 'image/gif', webp: 'image/webp',
  avif: 'image/avif', ico: 'image/x-icon', webmanifest: 'application/manifest+json',
  woff: 'font/woff', woff2: 'font/woff2', ttf: 'font/ttf', wasm: 'application/wasm',
  mp4: 'video/mp4', webm: 'video/webm', mp3: 'audio/mpeg', txt: 'text/plain', xml: 'application/xml',
};
const base = '/__mobile_preview__';

// The document carries its own revision so a build during page load isn't lost.
const client = `(() => {
  const revision = document.currentScript.dataset.revision;
  async function check() {
    try {
      if (!document.hidden) {
        const response = await fetch('${base}/revision', {cache: 'no-store', signal: AbortSignal.timeout(3000)});
        if (response.ok) {
          const next = await response.json();
          if (next.mode === 'auto' && next.revision !== revision) return location.reload();
        }
      }
    } catch {}
    setTimeout(check, 900);
  }
  check();
})();`;

function serveFiles(req, res, releases, state) {
  res.setHeader('Cache-Control', 'no-store');
  res.setHeader('X-Content-Type-Options', 'nosniff');
  if (!['GET', 'HEAD'].includes(req.method)) return res.writeHead(405).end();
  let key;
  try { key = decodeURIComponent(new URL(req.url, state.url).pathname); }
  catch { return res.writeHead(400).end(); }
  const revision = state.id + '-' + state.revision;
  if (key === base + '/revision') {
    return res.writeHead(200, { 'Content-Type': 'application/json' }).end(JSON.stringify({ revision, mode: state.mode }));
  }
  if (key === base + '/client.js') return res.writeHead(200, { 'Content-Type': mime.js }).end(client);
  if (key.endsWith('/')) key += 'index.html';
  const { current, previous } = releases;
  if (!current) return res.writeHead(503).end();
  if (!current.has(key) && !path.posix.extname(key) && req.headers.accept?.includes('text/html')) key = '/index.html';
  const ext = path.posix.extname(key).slice(1).toLowerCase();
  let body = current.get(key);
  if (!body && ext !== 'html') body = previous?.get(key);
  if (!body) return res.writeHead(404).end();
  if (ext === 'html') {
    const tag = `<script defer src="${base}/client.js" data-revision="${revision}"></script>`;
    const html = body.toString();
    body = /<\/head>/i.test(html) ? html.replace(/<\/head>/i, tag + '$&') : html + tag;
  }
  res.writeHead(200, { 'Content-Type': mime[ext] || 'application/octet-stream' }).end(body);
}

function proxyRequest(req, port, origin, upgrade = false) {
  const headers = { ...req.headers };
  for (const key of Object.keys(headers)) {
    if (/^(tailscale-|forwarded$|x-forwarded-|proxy-)/i.test(key)) delete headers[key];
  }
  headers['x-forwarded-host'] = origin.host;
  headers['x-forwarded-proto'] = 'https';
  if (!upgrade) delete headers.upgrade;
  return http.request({ hostname: '127.0.0.1', port, path: req.url, method: req.method, headers, agent: false });
}

export function gateway({ state, owner, releases, upstream }) {
  const origin = new URL(state.url);
  function allowed(req) {
    return req.headers.host === origin.host && !!owner && req.headers['tailscale-user-login'] === owner &&
      (!req.headers.origin || req.headers.origin === origin.origin) &&
      req.url.startsWith('/') && !req.url.startsWith('//');
  }
  const server = http.createServer((req, res) => {
    if (!allowed(req)) return res.writeHead(403).end();
    if (!upstream) return serveFiles(req, res, releases, state);
    const upstreamReq = proxyRequest(req, upstream, origin);
    upstreamReq.on('error', () => {
      if (res.headersSent) res.destroy();
      else res.writeHead(502).end('Local preview server unavailable');
    });
    upstreamReq.on('response', reply => {
      res.writeHead(reply.statusCode, reply.headers);
      reply.on('error', () => res.destroy()).pipe(res);
    });
    res.on('close', () => upstreamReq.destroy());
    req.pipe(upstreamReq);
  });
  server.on('upgrade', (req, socket, head) => {
    if (!upstream || !allowed(req) || req.headers.upgrade?.toLowerCase() !== 'websocket') {
      return socket.end('HTTP/1.1 403 Forbidden\r\n\r\n');
    }
    const upgrade = proxyRequest(req, upstream, origin, true);
    socket.on('error', () => socket.destroy());
    upgrade.on('error', () => socket.destroy());
    upgrade.on('response', reply => { reply.destroy(); socket.destroy(); });
    upgrade.on('upgrade', (res, peer, rest) => {
      const headers = Object.entries(res.headers).map(([k, v]) => k + ': ' + v);
      socket.write(['HTTP/1.1 101 Switching Protocols', ...headers, '', ''].join('\r\n'));
      if (rest.length) socket.write(rest);
      if (head.length) peer.write(head);
      peer.on('error', () => peer.destroy());
      socket.on('close', () => peer.destroy());
      peer.on('close', () => socket.destroy());
      socket.pipe(peer).pipe(socket);
    });
    upgrade.end();
  });
  return server;
}
