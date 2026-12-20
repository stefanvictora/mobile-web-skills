function diagnostics(url, key, selectors, stacks, watchCaret) {
  'use strict';
  if (location.href !== url || document.visibilityState !== 'visible') return false;
  const started = performance.now();
  const ms = () => Math.round((performance.now() - started) * 100) / 100;
  const frames = [], events = [], unsupported = [], restore = [];
  const controller = new AbortController();
  const options = {capture: true, passive: true, signal: controller.signal};
  const vv = window.visualViewport;
  const ids = new WeakMap();
  let nextId = 0, droppedFrames = 0, droppedEvents = 0, request, timer, stopped = false;
  const id = node => {
    if (!node) return null;
    if (!ids.has(node)) ids.set(node, ++nextId);
    return ids.get(node);
  };
  const name = node => node === window ? 'window' : node === document ? 'document' :
    node?.localName ? node.localName + (node.id ? '#' + node.id : '') : null;
  const box = ({x, y, width, height}) => ({x, y, width, height});
  const visual = () => ({width: vv.width, height: vv.height, scale: vv.scale,
    offsetTop: vv.offsetTop, offsetLeft: vv.offsetLeft, pageTop: vv.pageTop, pageLeft: vv.pageLeft});

  function focusDetails(target, relatedTarget) {
    const tagName = target?.tagName ?? null;
    const inputType = tagName === 'INPUT' ? target.type : null;
    const isContentEditable = Boolean(target?.isContentEditable);
    const textControl = tagName === 'TEXTAREA' ||
      ['text', 'search', 'email', 'tel', 'url', 'password', 'number'].includes(inputType);
    const isTextInput = textControl ? !target.disabled && !target.readOnly :
      tagName !== 'INPUT' && isContentEditable;
    return {tagName, inputType, isContentEditable, isTextInput, relatedTargetId: id(relatedTarget)};
  }

  function caret(elements) {
    const active = document.activeElement;
    const focus = {active: name(active), activeId: id(active), documentFocused: document.hasFocus()};
    if (active?.matches('input,textarea')) {
      return {...focus, start: active.selectionStart, end: active.selectionEnd,
        direction: active.selectionDirection, rect: null, source: 'native-control'};
    }
    const s = document.getSelection();
    if (!s?.rangeCount || !s.focusNode) return {...focus, rect: null, source: 'no-selection'};
    const node = s.focusNode;
    const selection = {anchorId: id(s.anchorNode), anchorOffset: s.anchorOffset,
      focusId: id(node), focusOffset: s.focusOffset, collapsed: s.isCollapsed};
    const range = document.createRange();
    range.setStart(node, s.focusOffset);
    range.collapse(true);
    let rect = Array.from(range.getClientRects()).find(r => r.height > 0);
    let source = 'range';
    if (!rect) {
      // Never insert a probe into the editor. An empty block is only a line estimate.
      const parent = node.nodeType === 1 ? node : node.parentElement;
      const block = parent?.getBoundingClientRect();
      if (!block?.height || parent.textContent || !parent.isContentEditable)
        return {...focus, ...selection, rect: null, source: 'unavailable'};
      rect = block;
      source = 'empty-block';
    }
    return {...focus, ...selection, source, rect: box(rect),
      inViewport: rect.top >= vv.offsetTop && rect.bottom <= vv.offsetTop + vv.height &&
        rect.left >= vv.offsetLeft && rect.right <= vv.offsetLeft + vv.width,
      gapsBelow: elements.filter(e => e.found).map(e => ({selector: e.selector, px: e.y - rect.bottom}))};
  }

  function sample() {
    if (frames.length >= 3600) droppedFrames++;
    else {
      const frame = {ms: ms(), innerHeight: window.innerHeight, clientHeight: document.documentElement.clientHeight,
        visual: visual(), scrollY: window.scrollY, elements: selectors.map(selector => {
          const el = document.querySelector(selector);
          return el ? {selector, found: true, nodeId: id(el), focused: el === document.activeElement,
            scrollTop: el.scrollTop, ...box(el.getBoundingClientRect())} : {selector, found: false};
        })};
      if (watchCaret) {
        try { frame.caret = caret(frame.elements); }
        catch { frame.caret = {source: 'unavailable', rect: null}; }
      }
      frames.push(frame);
    }
    request = requestAnimationFrame(sample);
  }

  function log(type, details) {
    if (events.length < 4000) events.push({ms: ms(), type, ...details});
    else droppedEvents++;
  }
  // Do not stringify arbitrary application objects or invoke option getters twice.
  function argument(value) {
    if (typeof value === 'string') return value.slice(0, 100);
    if (value == null || ['number', 'boolean'].includes(typeof value)) return value;
    const result = {};
    for (const field of ['left', 'top', 'behavior', 'block', 'inline', 'container', 'preventScroll', 'focusVisible']) {
      const d = Object.getOwnPropertyDescriptor(value, field);
      if (d) result[field] = ['number', 'boolean', 'string'].includes(typeof d.value) ? d.value : '[unread]';
    }
    return result;
  }

  function hook(owner, prop, type, slot = 'value') {
    const descriptor = Object.getOwnPropertyDescriptor(owner, prop);
    const original = descriptor?.[slot];
    if (typeof original !== 'function') { unsupported.push(type); return; }
    function wrapped(...args) {
      if (!stopped) {
        try {
          log(type, {target: name(this), targetId: id(this), args: args.map(argument),
            ...(stacks ? {stack: new Error().stack?.slice(0, 1500)} : {})});
        } catch { droppedEvents++; }
      }
      return Reflect.apply(original, this, args);
    }
    try {
      Object.defineProperty(owner, prop, {...descriptor, [slot]: wrapped});
      restore.push(() => {
        if (Object.getOwnPropertyDescriptor(owner, prop)?.[slot] === wrapped)
          Object.defineProperty(owner, prop, descriptor);
      });
    } catch { unsupported.push(type); }
  }

  function cleanup() {
    stopped = true;
    clearTimeout(timer);
    cancelAnimationFrame(request);
    controller.abort();
    for (const undo of restore) {
      try { undo(); } catch { unsupported.push('restore'); }
    }
    delete window[key];
  }
  function stop() {
    cleanup();
    const data = JSON.stringify({frames, events, droppedFrames, droppedEvents, unsupported, durationMs: ms()});
    // Limit individual Web Inspector replies. Retain the frozen data only during transfer.
    const expiry = setTimeout(() => delete window[key], 30000);
    window[key] = {read: offset => data.slice(offset, offset + 65536),
      release() { clearTimeout(expiry); delete window[key]; return true; }};
    return data.length;
  }

  try {
    for (const type of ['scroll', 'resize'])
      vv.addEventListener(type, () => log('visualViewport.' + type, visual()), options);
    for (const type of ['pointerdown', 'touchstart', 'focus', 'blur', 'scroll', 'resize', 'selectionchange']) {
      window.addEventListener(type, e => {
        const target = e.target;
        const scope = target === document || target === window ? 'window' : 'element';
        log(type === 'scroll' ? scope + '.scroll' : type, {
          target: name(target), targetId: id(target), trusted: e.isTrusted, pointer: e.pointerType,
          ...(type === 'focus' || type === 'blur' ? focusDetails(target, e.relatedTarget) : {}),
          scrollY: window.scrollY, scrollTop: target?.scrollTop});
      }, options);
    }
    for (const method of ['scroll', 'scrollTo', 'scrollBy']) {
      hook(window, method, 'JS window.' + method);
      hook(Element.prototype, method, 'JS element.' + method);
    }
    hook(Element.prototype, 'scrollIntoView', 'JS element.scrollIntoView');
    hook(Element.prototype, 'scrollTop', 'JS element.scrollTop', 'set');
    hook(HTMLElement.prototype, 'focus', 'JS element.focus');
    window[key] = {stop};
    window.addEventListener('pagehide', cleanup, options);
    timer = setTimeout(cleanup, 300000);
    request = requestAnimationFrame(sample);
    return true;
  } catch (error) {
    cleanup();
    throw error;
  }
}
