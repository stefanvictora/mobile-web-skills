function selectorGesture(url, selector, key, action, colors, direction) {
  const state = window[key];
  if (action === 'cleanup') {
    state?.cleanup();
    return true;
  }
  const fail = (error, message, details = {}) => ({error, message, ...details});
  if (location.href !== url || document.visibilityState !== 'visible')
    return fail('tab_changed', 'The test URL left the foreground.');
  if (action === 'receipt') return state?.receipt ?? null;

  let matches;
  try { matches = document.querySelectorAll(selector); }
  catch { return fail('invalid_selector', 'Invalid CSS selector.'); }
  if (matches.length !== 1)
    return fail('selector_count', 'Expected exactly one matching element.', {count: matches.length});
  const el = matches[0];
  if (el.matches(':disabled') || el.closest('[inert]') ||
      !el.checkVisibility({opacityProperty: true, visibilityProperty: true}))
    return fail('target_unavailable', 'The selected element is hidden, disabled or inert.');

  const hit = (x, y) => document.elementFromPoint(x, y);
  const identify = node => node ? node.localName + (node.id ? '#' + node.id : '') : null;
  const viewport = window.visualViewport;
  const geometry = () => [viewport.width, viewport.height, viewport.pageLeft, viewport.pageTop,
    viewport.offsetLeft, viewport.offsetTop, viewport.scale, screen.orientation.angle];

  let blocker;
  const hittable = ({x, y}) => {
    const top = hit(x, y);
    if (el.contains(top)) return true;
    blocker ??= identify(top);
    return false;
  };
  if (action === 'arm') {
    if (!state || state.el !== el || JSON.stringify(geometry()) !== state.geometry)
      return fail('target_moved', 'The document or viewport changed during calibration.');
    for (const {marker, x, y} of state.markers) {
      const rect = marker.getBoundingClientRect();
      if (Math.abs(rect.x + rect.width / 2 - x) > 0.6 || Math.abs(rect.y + rect.height / 2 - y) > 0.6)
        return fail('target_moved', 'A calibration marker moved.');
      marker.remove();
    }
    if (!state.path.every(hittable))
      return fail('target_moved', 'The selected gesture is no longer hittable.', {blocker});
    window.addEventListener('pointerdown', state.observe, {capture: true, passive: true});
    return {ready: true};
  }

  const visibleRects = () => Array.from(el.getClientRects(), rect => ({
    left: Math.max(rect.left, viewport.offsetLeft), top: Math.max(rect.top, viewport.offsetTop),
    right: Math.min(rect.right, viewport.offsetLeft + viewport.width),
    bottom: Math.min(rect.bottom, viewport.offsetTop + viewport.height),
  })).filter(r => r.right > r.left && r.bottom > r.top);
  let rects = visibleRects();
  if (!rects.length) {
    el.scrollIntoView({block: 'center', inline: 'nearest', behavior: 'instant'});
    rects = visibleRects();
  }
  if (!rects.length) return fail('outside_viewport', 'No target rectangle in the visual viewport.');
  function* candidates(rect) {
    const point = (fx, fy) => ({x: rect.left + fx * (rect.right - rect.left),
                                y: rect.top + fy * (rect.bottom - rect.top)});
    if (direction) {
      const horizontal = direction === 'left' || direction === 'right';
      for (const [low, high] of [[.15, .85], [.1, .45], [.55, .9]]) {
        for (const lane of [.5, .25, .75]) {
          const path = [0, .25, .5, .75, 1].map(t => {
            const axis = low + (high - low) * t;
            return horizontal ? point(axis, lane) : point(lane, axis);
          });
          // Leave enough physical space for the two distinct calibration markers.
          if (Math.hypot(path[4].x - path[0].x, path[4].y - path[0].y) * viewport.scale >= 18)
            yield direction === 'left' || direction === 'up' ? path.reverse() : path;
        }
      }
    } else {
      for (const fy of [.5, .2, .8, .05, .95])
        for (const fx of [.5, .2, .8, .05, .95]) yield [point(fx, fy)];
    }
  }
  let path;
  for (const rect of rects) {
    for (const candidate of candidates(rect))
      if (candidate.every(hittable)) { path = candidate; break; }
    if (path) break;
  }
  if (!path) return fail(blocker ? 'target_obscured' : 'target_unavailable',
    'No usable gesture fits the visible target.', {blocker});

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
    path, el, markers: [], geometry: JSON.stringify(geometry()), receipt: null,
    observe(event) {
      if (!session.receipt && event.isTrusted && event.pointerType === 'touch') {
        session.receipt = {event: event.type, trusted: true, pointerType: event.pointerType,
          hitTarget: event.composedPath().includes(el), target: identify(event.target),
          clientX: event.clientX, clientY: event.clientY};
      }
    },
    cleanup() {
      for (const {marker} of session.markers) marker.remove();
      window.removeEventListener('pointerdown', session.observe, true);
      clearTimeout(session.timer);
      delete window[key];
    },
  };
  window[key] = session;
  session.timer = setTimeout(session.cleanup, 60000);
  const start = path[0];
  placeMarker(start, colors);
  const result = {clientPoint: [start.x, start.y]};
  if (direction) {
    const end = path.at(-1);
    placeMarker(end, colors.with(4, '#00ff00'));
    result.clientEndPoint = [end.x, end.y];
  }
  return result;
}
