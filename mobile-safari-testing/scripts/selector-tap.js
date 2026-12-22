function selectorGesture(url, selector, key, action, colors, direction, factor, axis, count = 1, to = null,
                         allowRouteReceipt = false) {
  const state = window[key];
  if (action === 'cleanup') {
    state?.cleanup();
    return true;
  }
  const fail = (error, message, details = {}) => ({error, message, ...details});
  // Only a completed gesture in this same document can be read after a route change.
  const routed = allowRouteReceipt && action === 'receipt' && state?.receipt?.trusted;
  if ((!routed && location.href !== url) || document.visibilityState !== 'visible')
    return fail('tab_changed', 'The test URL left the foreground.');
  if (action === 'receipt') return state?.receipt ?? null;

  const visualTargets = action === 'visual' ? selector : null;
  if (visualTargets) selector = visualTargets[0];
  let matches;
  try { matches = selector === null ? [document.documentElement] : document.querySelectorAll(selector); }
  catch { return fail('invalid_selector', 'Invalid CSS selector.'); }
  if (matches.length !== 1)
    return fail('selector_count', 'Expected exactly one matching element.', {count: matches.length});
  const el = matches[0];
  if ((action !== 'visual' && action !== 'parkVisual' && (el.matches(':disabled') || el.closest('[inert]'))) ||
      !el.checkVisibility({opacityProperty: true, visibilityProperty: true}))
    return fail('target_unavailable', 'The selected element is hidden, disabled or inert.');

  let destination;
  if (to) {
    let targets;
    try { targets = document.querySelectorAll(to); }
    catch { return fail('invalid_selector', 'Invalid drag destination.', {to}); }
    if (targets.length !== 1)
      return fail('selector_count', 'Expected one destination.', {to, count: targets.length});
    destination = targets[0];
    if (destination === el || destination.matches(':disabled') || destination.closest('[inert]') ||
        !destination.checkVisibility({opacityProperty: true, visibilityProperty: true}))
      return fail('target_unavailable', 'Choose a distinct visible destination.', {to});
  }
  const hit = (x, y) => document.elementFromPoint(x, y);
  const identify = node => node ? node.localName + (node.id ? '#' + node.id : '') : null;
  // Safari can report an internal editing node for a contact on a textarea.
  const containsContact = node => {
    while (node) {
      if (el.contains(node)) return true;
      const root = node.getRootNode();
      if (!(root instanceof ShadowRoot)) return false;
      node = root.host;
    }
    return false;
  };
  const viewport = window.visualViewport;
  const pinch = direction === 'in' || direction === 'out';
  const startEvent = pinch ? 'touchstart' : 'pointerdown';
  const geometry = () => [viewport.width, viewport.height, viewport.pageLeft, viewport.pageTop,
    viewport.offsetLeft, viewport.offsetTop, viewport.scale, screen.orientation.angle];

  let blocker;
  const hittable = ({x, y}) => {
    const top = hit(x, y);
    if (el.contains(top)) return true;
    blocker ??= identify(top);
    return false;
  };
  if (action === 'arm' || action === 'park' || action === 'parkVisual') {
    if (!state || state.el !== el || JSON.stringify(geometry()) !== state.geometry)
      return fail('target_moved', 'The document or viewport changed during calibration.');
    for (const {marker, x, y} of state.markers) {
      const rect = marker.getBoundingClientRect();
      if (Math.abs(rect.x + rect.width / 2 - x) > 0.6 || Math.abs(rect.y + rect.height / 2 - y) > 0.6)
        return fail('target_moved', 'A calibration marker moved.');
      marker.remove();
    }
    state.markers.length = 0;
    if (action !== 'arm') return true;
    if (to && (state.destination !== destination || !destination.contains(hit(state.end.x, state.end.y))))
      return fail('target_moved', 'Drag destination changed.', {to});
    if (!state.path.every(hittable))
      return fail('target_moved', 'The selected gesture is no longer hittable.', {blocker});
    window.addEventListener(startEvent, state.observe, {capture: true, passive: true});
    return {ready: true};
  }

  const visibleRects = (node = el) => Array.from(node.getClientRects(), rect => ({
    left: Math.max(rect.left, viewport.offsetLeft), top: Math.max(rect.top, viewport.offsetTop),
    right: Math.min(rect.right, viewport.offsetLeft + viewport.width),
    bottom: Math.min(rect.bottom, viewport.offsetTop + viewport.height),
  })).filter(r => r.right > r.left && r.bottom > r.top);
  let rects = selector === null ? [{
    left: viewport.offsetLeft, top: viewport.offsetTop,
    right: viewport.offsetLeft + viewport.width, bottom: viewport.offsetTop + viewport.height,
  }] : visibleRects();
  if (!rects.length && !to && action !== 'visual') {
    el.scrollIntoView({block: 'center', inline: 'nearest', behavior: 'instant'});
    rects = visibleRects();
  }
  if (!rects.length) return fail('outside_viewport', 'No target rectangle in the visual viewport.');
  function* candidates(rect) {
    const point = (fx, fy) => ({x: rect.left + fx * (rect.right - rect.left),
                                y: rect.top + fy * (rect.bottom - rect.top)});
    if (!direction) {
      for (const fy of [.5, .2, .8, .05, .95])
        for (const fx of [.5, .2, .8, .05, .95]) yield [point(fx, fy)];
      return;
    }

    const width = rect.right - rect.left, height = rect.bottom - rect.top;
    const swipeAxis = direction === 'left' || direction === 'right' ? 'horizontal' : 'vertical';
    let axes = [pinch ? axis : swipeAxis];
    if (axis === 'auto') axes = width >= height ? ['horizontal', 'vertical'] : ['vertical', 'horizontal'];
    let samples = [0, .25, .5, .75, 1];
    if (pinch && factor) {
      const inset = (1 - 1 / factor) / 2;
      samples = [0, inset / 2, inset, .5, 1 - inset, 1 - inset / 2, 1];
    }
    for (const candidateAxis of axes) {
      const horizontal = candidateAxis === 'horizontal';
      for (const [low, high] of [[.15, .85], [.1, .45], [.55, .9]]) {
        // Keep the calibration markers and the closest pair of contacts distinguishable.
        if ((high - low) * (horizontal ? width : height) * viewport.scale / (factor ?? 1) < 18) continue;
        for (const lane of [.5, .25, .75]) {
          const path = samples.map(t => {
            const along = low + (high - low) * t;
            return horizontal ? point(along, lane) : point(lane, along);
          });
          yield direction === 'left' || direction === 'up' ? path.reverse() : path;
        }
      }
    }
  }
  let path;
  for (const rect of rects) {
    for (const candidate of candidates(rect))
      if (action === 'visual' || candidate.every(hittable)) { path = candidate; break; }
    if (path) break;
  }
  if (!path) {
    if (pinch && !blocker)
      return fail('target_unavailable', 'No pinch fits. Use a smaller factor or a larger visible target.');
    return fail(blocker ? 'target_obscured' : 'target_unavailable', 'No usable gesture fits the visible target.', {blocker});
  }

  let drop;
  if (to) {
    for (const rect of visibleRects(destination)) {
      for (const [p] of candidates(rect)) {
        if (destination.contains(hit(p.x, p.y)) &&
            Math.hypot(path[0].x - p.x, path[0].y - p.y) * viewport.scale >= 18) {
          drop = p;
          break;
        }
      }
      if (drop) break;
    }
    if (!drop) return fail('target_unavailable', 'Both drag targets must be visible and hittable.', {to});
  }

  function placeMarker(point, palette) {
    const marker = document.createElement('canvas');
    session.markers.push({...point, marker});
    marker.width = marker.height = 3;
    const ctx = marker.getContext('2d');
    palette.forEach((color, i) => { ctx.fillStyle = color; ctx.fillRect(i % 3, Math.floor(i / 3), 1, 1); });
    marker.setAttribute('popover', 'manual');
    marker.setAttribute('aria-hidden', 'true');
    const size = 15 / viewport.scale;
    const styles = {all: 'initial', display: 'block', position: 'fixed', inset: 'auto', margin: 0,
      padding: 0, border: 0, width: size + 'px', height: size + 'px', 'image-rendering': 'pixelated',
      'pointer-events': 'none', left: '0px', top: '0px', 'color-scheme': 'only light'};
    for (const [name, value] of Object.entries(styles)) marker.style.setProperty(name, value, 'important');
    document.documentElement.append(marker);
    marker.showPopover();
    const origin = marker.getBoundingClientRect();
    marker.style.setProperty('left', (point.x - origin.left - origin.width / 2) + 'px', 'important');
    marker.style.setProperty('top', (point.y - origin.top - origin.height / 2) + 'px', 'important');
  }
  const session = {
    path, el, destination, end: drop, markers: [], geometry: JSON.stringify(geometry()), receipt: null, taps: [],
    observe(event) {
      if (session.receipt || !event.isTrusted) return;
      if (pinch && event.touches.length === 2) {
        const contacts = Array.from(event.touches, touch => ({
          target: identify(touch.target), hitTarget: containsContact(touch.target), id: touch.identifier,
          clientX: touch.clientX, clientY: touch.clientY,
        }));
        session.receipt = {event: event.type, trusted: true, contacts, hitTarget: contacts.every(c => c.hitTarget)};
      } else if (!pinch && event.pointerType === 'touch') {
        const tap = {event: event.type, trusted: true, pointerType: event.pointerType,
          hitTarget: event.composedPath().includes(el), target: identify(event.target),
          clientX: event.clientX, clientY: event.clientY};
        if (count === 1) session.receipt = tap;
        else {
          session.taps.push({...tap, milliseconds: event.timeStamp});
          if (session.taps.length === count)
            session.receipt = {trusted: true, hitTarget: session.taps.every(t => t.hitTarget), taps: session.taps};
        }
      }
    },
    cleanup() {
      for (const {marker} of session.markers) marker.remove();
      window.removeEventListener(startEvent, session.observe, true);
      clearTimeout(session.timer);
      delete window[key];
    },
  };
  window[key] = session;
  session.timer = setTimeout(session.cleanup, 300000);
  if (action === 'visual') {
    const targets = [{selector, rect: rects[0]}];
    for (const css of visualTargets.slice(1)) {
      const nodes = document.querySelectorAll(css);
      if (nodes.length !== 1)
        return fail('selector_count', 'Expected one visual target.', {selector: css, count: nodes.length});
      const rect = visibleRects(nodes[0])[0];
      if (!rect || !nodes[0].checkVisibility({opacityProperty: true, visibilityProperty: true}))
        return fail('target_unavailable', 'Visual target must be visible.', {selector: css});
      targets.push({selector: css, rect});
    }
    const y = viewport.offsetTop + viewport.height / 2;
    const span = viewport.width / 2, x = viewport.offsetLeft + span / 2;
    placeMarker({x, y}, colors);
    placeMarker({x: x + span, y}, colors.with(4, '#00ff00'));
    return {x, y, span, targets};
  }
  const start = path[0];
  placeMarker(start, colors);
  const result = {clientPoint: [start.x, start.y]};
  if (direction || to) {
    const end = drop ?? path.at(-1);
    placeMarker(end, colors.with(4, '#00ff00'));
    if (pinch) return {axis: start.x === end.x ? 'vertical' : 'horizontal',
      clientSpan: [[start.x, start.y], [end.x, end.y]]};
    result.clientEndPoint = [end.x, end.y];
  }
  return result;
}
