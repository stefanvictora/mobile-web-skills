#!/usr/bin/env node
import { randomUUID } from 'node:crypto';
import { spawn } from 'node:child_process';
import { closeSync, openSync, readFileSync, realpathSync, statSync } from 'node:fs';
import path from 'node:path';
import { parseArgs } from 'node:util';
import { setTimeout as sleep } from 'node:timers/promises';
import { control, ensureDir, serve, sessionDir } from './session.mjs';
import { identity, serveStatus } from './tailnet.mjs';

const help = `Run from the project directory with Node 22.13+:
  preview.mjs doctor
  preview.mjs start --static PUBLIC_DIRECTORY | --vite [--mode auto|manual]
  preview.mjs start --proxy LOCAL_PORT [--launch app.mjs]
  preview.mjs start --direct LOCAL_PORT [--launch app.mjs]
  preview.mjs start --project launcher.mjs --port HTTPS_PORT
  preview.mjs status | mode auto|manual | stop
  preview.mjs wait --after REVISION [--session ID] [--timeout SECONDS]
All starts accept --port and --timeout (default 90 seconds). One session per working directory.
Use --direct only for a server that handles access itself. It skips the owner check.
Launchers receive MOBILE_PREVIEW_ORIGIN, MOBILE_PREVIEW_PORT and optionally MOBILE_PREVIEW_UPSTREAM.`;

function number(text, name, min = 1, max = 65535) {
  const value = Number(text);
  if (!/^\d+$/.test(text) || !Number.isSafeInteger(value) || value < min || value > max) throw Error('Invalid ' + name);
  return value;
}

function options(args) {
  const kinds = ['vite', 'static', 'proxy', 'direct', 'project'].filter(k => args[k] !== undefined);
  if (kinds.length !== 1) throw Error('Choose exactly one source. See --help.');
  const [kind] = kinds;
  const managed = ['vite', 'static'].includes(kind);
  if (args.launch && !['direct', 'proxy'].includes(kind)) throw Error('--launch requires --proxy or --direct.');
  if (kind === 'project' && !args.port) throw Error('--project needs the HTTPS --port the launcher will publish.');
  if (args.mode && (!managed || !['auto', 'manual'].includes(args.mode))) throw Error('Use auto or manual with --static or --vite.');
  const launch = args.launch ?? args.project;
  if (launch !== undefined && !statSync(launch).isFile()) throw Error('Expected a Node launcher file.');
  const source = managed ? realpathSync(args.static ?? '.') :
    kind === 'project' ? null : number(args[kind], 'upstream port');
  if (managed && !statSync(source).isDirectory()) throw Error('Expected a directory.');
  return { kind, source, launch: launch && realpathSync(launch), mode: args.mode,
    port: args.port === undefined ? undefined : number(args.port, 'HTTPS port'),
    timeout: number(args.timeout ?? '90', 'timeout') };
}

async function start(opts, argv) {
  const current = await control('status');
  if (current) {
    if (current.kind !== opts.kind || current.source !== opts.source || current.launch !== opts.launch ||
        (opts.port && current.url && Number(new URL(current.url).port || 443) !== opts.port)) {
      throw Error('Another preview is active here. Inspect status or stop it first.');
    }
    if (current.status !== 'ready') throw Error('Preview is ' + current.status + '. Check status again.');
    if (opts.mode && current.mode !== opts.mode) return control(opts.mode, current.id);
    return current;
  }
  ensureDir();
  const id = randomUUID();
  const log = path.join(sessionDir, id + '.log');
  const fd = openSync(log, 'wx', 0o600);
  const child = spawn(process.execPath, [import.meta.filename, ...argv], {
    detached: true, windowsHide: true, stdio: ['ignore', fd, fd],
    env: { ...process.env, MOBILE_PREVIEW_WORKER: id },
  });
  closeSync(fd);
  child.unref();
  const until = Date.now() + (opts.timeout + 5) * 1000;
  while (Date.now() < until) {
    await sleep(200);
    if (child.exitCode !== null || child.signalCode) {
      throw Error('Startup failed. ' + readFileSync(log, 'utf8').trim().slice(-900) + ' Log: ' + log);
    }
    let state;
    try { state = await control('status'); }
    catch (error) {
      // A worker can exit during a probe. Report the actual startup error
      // from its log on the next iteration instead of the closed pipe.
      if (['EPIPE', 'ECONNRESET'].includes(error.code) || error.message === 'Preview controller disconnected.') continue;
      throw error;
    }
    if (state?.id === id && state.status === 'ready') return state;
  }
  if ((await control('status'))?.id === id) await control('stop', id);
  throw Error('Startup timed out. See ' + log);
}

async function main(argv) {
  const string = { type: 'string' };
  const { positionals: [action, param, ...extra], values } = parseArgs({
    args: argv, allowPositionals: true, options: {
      help: { type: 'boolean' }, vite: { type: 'boolean' }, static: string, proxy: string,
      direct: string, project: string, port: string, mode: string, launch: string,
      after: string, timeout: string, session: string,
    },
  });
  if (!action || values.help) return console.log(help);
  if (extra.length || (param && action !== 'mode')) throw Error(help);
  const allowed = {
    doctor: [], status: ['session'], mode: ['session'], stop: ['session'],
    wait: ['session', 'after', 'timeout'],
    start: ['vite', 'static', 'proxy', 'direct', 'project', 'port', 'mode', 'launch', 'timeout'],
  };
  if (!Object.hasOwn(allowed, action) || Object.keys(values).some(k => !allowed[action].includes(k))) throw Error(help);
  if (action === 'doctor') {
    identity();
    serveStatus();
    return { node: process.version, tailscale: 'running', identity: 'available', serveConfig: 'readable' };
  }
  if (action === 'start') {
    const opts = options(values);
    const worker = process.env.MOBILE_PREVIEW_WORKER;
    if (!worker) return start(opts, argv);
    delete process.env.MOBILE_PREVIEW_WORKER;
    if (!/^[a-f0-9-]{36}$/.test(worker)) throw Error('Invalid worker ID');
    return serve(opts, worker);
  }
  const state = await control('status');
  if (!state) {
    if (action === 'stop' || action === 'status') return { status: 'stopped' };
    throw Error('No preview in this working directory.');
  }
  if (values.session && state.id !== values.session) throw Error('Preview session changed.');
  if (action === 'status') return state;
  if (action === 'stop') {
    await control('stop', state.id);
    for (let i = 0; i < 50; i++) {
      await sleep(100);
      if ((await control('status'))?.id !== state.id) return { status: 'stopped', id: state.id };
    }
    throw Error('Controller is still stopping.');
  }
  if (!state.capabilities.watch) throw Error('This project controls its own builds and reload behavior.');
  if (action === 'mode') {
    if (!['auto', 'manual'].includes(param)) throw Error('Choose auto or manual.');
    return control(param, state.id);
  }
  const after = number(values.after, '--after revision', 0, Number.MAX_SAFE_INTEGER);
  const until = Date.now() + number(values.timeout ?? '90', 'timeout') * 1000;
  while (Date.now() < until) {
    const next = await control('status');
    if (next?.id !== state.id) throw Error('Preview session stopped or changed.');
    if (!next.building && next.error) throw Error(next.error);
    if (!next.building && next.revision > after) return next;
    await sleep(160);
  }
  throw Error('No successful build after revision ' + after);
}

try {
  const result = await main(process.argv.slice(2));
  if (result) console.log(JSON.stringify(result));
} catch (error) {
  console.error(JSON.stringify({ error: error.message }));
  process.exitCode = 1;
}
