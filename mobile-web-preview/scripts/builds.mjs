import { watch } from 'node:fs';
import { mkdtemp, readdir, readFile, rm, stat } from 'node:fs/promises';
import { createRequire } from 'node:module';
import { tmpdir } from 'node:os';
import path from 'node:path';
import { pathToFileURL } from 'node:url';

const ignored = new Set(['node_modules', '.git', '.next', '.mobile-preview', 'coverage']);
const sensitive = /\.(?:pem|key|pfx|p12|sqlite|db|env|log)$/i;

// Keep a complete, immutable release in memory. An incomplete build never
// replaces a live one, even if the build tool empties its destination first.
export async function snapshot(root) {
  const files = new Map();
  let bytes = 0;
  async function visit(dir, prefix) {
    for (const entry of await readdir(dir, { withFileTypes: true })) {
      if (entry.name.startsWith('.') || ignored.has(entry.name) || entry.isSymbolicLink()) continue;
      const file = path.join(dir, entry.name);
      const url = prefix + '/' + entry.name;
      if (entry.isDirectory()) await visit(file, url);
      else if (entry.isFile() && !sensitive.test(entry.name)) {
        bytes += (await stat(file)).size;
        if (bytes > 128 * 1024 ** 2) throw Error('Preview exceeds 128 MiB. Use a smaller public directory or --proxy.');
        files.set(url, await readFile(file));
      }
    }
  }
  await visit(root, '');
  if (!files.has('/index.html')) throw Error('Expected index.html in the public directory.');
  return files;
}

async function viteBuild(root) {
  const resolve = createRequire(path.join(root, 'package.json')).resolve;
  const { build } = await import(pathToFileURL(resolve('vite')).href);
  const outDir = await mkdtemp(path.join(tmpdir(), 'mobile-preview-'));
  try {
    await build({ root, logLevel: 'warn', build: { outDir, emptyOutDir: false, watch: null, write: true } });
    return await snapshot(outDir);
  } finally {
    await rm(outDir, { recursive: true, force: true });
  }
}

export function watchBuilds(root, vite, state, onFatal) {
  let timer, running = false, change = 0, closed = false;
  const releases = { current: null, previous: null };
  async function rebuild() {
    if (running || closed) return;
    running = true;
    const started = change;
    try {
      const files = vite ? await viteBuild(root) : await snapshot(root);
      if (change === started && !closed) {
        if (vite) releases.previous = releases.current;
        releases.current = files;
        state.revision++;
        state.error = null;
      }
    } catch (error) {
      if (change === started) state.error = error.message.slice(0, 2000);
    } finally {
      running = false;
      if (change !== started && !closed) schedule();
      else state.building = false;
    }
  }
  function schedule() {
    state.building = true;
    clearTimeout(timer);
    timer = setTimeout(rebuild, 180);
  }
  const watcher = watch(root, { recursive: true }, (_, name) => {
    if (name?.split(/[\\/]/).some(part => ignored.has(part) || (vite && part === 'dist'))) return;
    change++;
    schedule();
  });
  watcher.on('error', onFatal);
  state.building = true;
  void rebuild();
  return {
    releases,
    close() {
      closed = true;
      clearTimeout(timer);
      watcher.close();
    },
  };
}
