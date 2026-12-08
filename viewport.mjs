// Node 22+ · Ein Messpunkt im geöffneten Tab über die lokale CDP-Bridge.
import { once } from 'node:events';
import { readFileSync } from 'node:fs';
import { setTimeout as delay } from 'node:timers/promises';
import { parseArgs } from 'node:util';

const measureSource = readFileSync(new URL('./mobile-safari-testing/scripts/measure.js', import.meta.url), 'utf8');

function focusInput(expectedURL, selector) {
  if (location.href !== expectedURL) throw new Error('Der Test-Tab hat die URL gewechselt.');
  const field = document.querySelector(selector);
  if (!field || !(field.matches('input, textarea') || field.isContentEditable) || field.disabled || field.readOnly) {
    throw new Error('Kein editierbares Feld für den angegebenen Selektor.');
  }
  if (field === document.activeElement) throw new Error('Das Testfeld hat bereits Fokus.');
  field.focus();
  return document.activeElement === field;
}

async function evaluate(socket, signal, id, expression, userGesture = false) {
  const listeners = new AbortController();
  const options = { signal: listeners.signal };
  try {
    signal.throwIfAborted();
    return await new Promise((resolve, reject) => {
      socket.addEventListener('close', () => reject(new Error('Tab-Verbindung geschlossen.')), options);
      signal.addEventListener('abort', () => reject(signal.reason), options);
      socket.addEventListener('message', event => {
        try {
          const message = JSON.parse(event.data);
          if (message.id !== id) return;
          if (message.error) throw new Error(message.error.message);
          const { result, exceptionDetails, wasThrown } = message.result;
          if (exceptionDetails || wasThrown) throw new Error(result?.description || 'Auswertung im Tab fehlgeschlagen.');
          resolve(result.value);
        } catch (error) { reject(error); }
      }, options);
      socket.send(JSON.stringify({ id, method: 'Runtime.evaluate', params: { expression, returnByValue: true, userGesture } }));
    });
  } finally {
    listeners.abort();
  }
}

async function snapshot(pageURL, selectors, focus) {
  const port = Number(process.env.IOS_CDP_PORT || 9222);
  if (!Number.isInteger(port) || port < 1 || port > 65535) throw new Error('Ungültiger lokaler CDP-Port.');
  const bridge = 'http://127.0.0.1:' + port;
  const signal = AbortSignal.timeout(12000);
  const response = await fetch(bridge + '/json/list', { signal });
  if (!response.ok) throw new Error('Tabliste nicht verfügbar (HTTP ' + response.status + ').');
  const tabs = (await response.json()).filter(tab => tab.type === 'page' && tab.url === pageURL);
  if (tabs.length !== 1) throw new Error('Erwartet wird genau ein geöffneter Tab mit der Test-URL. Treffer: ' + tabs.length);

  const socket = new WebSocket(tabs[0].webSocketDebuggerUrl);
  try {
    await once(socket, 'open', { signal });
    const args = JSON.stringify(pageURL) + ',';
    const expression = '(' + measureSource + ')(' + args + JSON.stringify(selectors) + ')';
    const before = await evaluate(socket, signal, 1, expression);
    if (!before?.layout) throw new Error('Safari hat keinen Messpunkt geliefert.');
    if (!focus) return before;
    const focusExpression = '(' + focusInput.toString() + ')(' + args + JSON.stringify(focus) + ')';
    if (!await evaluate(socket, signal, 2, focusExpression, true)) throw new Error('Das Testfeld erhielt keinen Fokus.');
    await delay(1200, undefined, { signal });
    const after = await evaluate(socket, signal, 3, expression);
    if (!after?.layout) throw new Error('Safari hat keinen zweiten Messpunkt geliefert.');
    return { before, after, visualHeightDelta: after.visual && before.visual ? after.visual.height - before.visual.height : null };
  } finally {
    socket.close();
  }
}

try {
  const { values, positionals: [url, ...selectors] } = parseArgs({
    allowPositionals: true, options: { help: { type: 'boolean' }, focus: { type: 'string' } },
  });
  if (!url || values.help) {
    console.log('node viewport.mjs <exakte Test-URL> [--focus CSS-Feld] [CSS-Selektor ...]');
    process.exitCode = values.help ? 0 : 2;
  } else {
    if (values.focus && !selectors.includes(values.focus)) selectors.unshift(values.focus);
    console.log(JSON.stringify(await snapshot(new URL(url).href, selectors, values.focus), null, 2));
  }
} catch (error) {
  console.error(JSON.stringify({ error: error.message, detail: error.cause?.message }));
  process.exitCode = 1;
}
