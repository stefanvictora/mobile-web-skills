function trace(url, key, action) {
  if (action === 'stop') return window[key]?.stop() ?? {error: 'trace_lost', events: []};
  if (location.href !== url || document.visibilityState !== 'visible') return false;
  const controller = new AbortController();
  const options = {capture: true, passive: true, signal: controller.signal};
  const started = performance.now(), events = [];
  let dropped = 0;
  function log(type, details) {
    if (events.length >= 1000) { dropped++; return; }
    events.push({ms: Math.round(performance.now() - started), type, ...details});
  }
  function viewport() {
    const {width, height, scale, pageLeft, pageTop} = visualViewport;
    log('viewport', {width, height, scale, pageLeft, pageTop});
  }
  viewport();
  for (const type of ['scroll', 'resize']) visualViewport.addEventListener(type, viewport, options);
  for (const type of ['pointerdown', 'pointerup', 'pointercancel', 'pointermove', 'touchstart', 'touchend',
      'touchcancel', 'click', 'dblclick', 'contextmenu', 'focus', 'blur', 'scroll', 'input', 'change',
      'keydown', 'keyup', 'submit', 'dragstart', 'drop', 'dragend', 'error', 'unhandledrejection']) {
    window.addEventListener(type, e => {
      const t = e.target;
      const target = t?.localName ? t.localName + (t.id ? '#' + t.id : '') : null;
      const details = {target, trusted: e.isTrusted};
      if (e.pointerType) Object.assign(details, {x: e.clientX, y: e.clientY, pointer: e.pointerType});
      if (type === 'error') Object.assign(details, {message: e.message?.slice(0, 200), line: e.lineno});
      if (type === 'unhandledrejection') details.message = String(e.reason).slice(0, 200);
      log(type, details);
    }, options);
  }
  const mutations = new MutationObserver(records => {
    const relevant = records.filter(r => r.type !== 'childList' ||
      [...r.addedNodes, ...r.removedNodes].some(n => !n.matches?.('canvas[popover][aria-hidden=true]')));
    if (relevant.length) log('mutation', {count: relevant.length});
  });
  mutations.observe(document.documentElement, {subtree: true, childList: true, attributes: true});
  function stop() {
    clearTimeout(timer);
    controller.abort();
    mutations.disconnect();
    delete window[key];
    return {events, dropped, durationMs: Math.round(performance.now() - started)};
  }
  const timer = setTimeout(stop, 300000);
  window[key] = {stop};
  return true;
}
