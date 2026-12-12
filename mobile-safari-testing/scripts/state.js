function state(url, selector, limit) {
  if (location.href !== url || document.visibilityState !== 'visible')
    return {error: 'tab_changed', message: 'Bring the exact test URL to the foreground.'};
  let matches;
  try { matches = document.querySelectorAll(selector); }
  catch { return {error: 'invalid_selector', message: 'Invalid CSS selector.', selector}; }
  if (matches.length > 1 || (limit && !matches.length))
    return {error: 'selector_count', message: 'Choose one target.', count: matches.length, selector};
  const el = matches[0];
  if (limit) {
    const query = 'button,input:not([type=hidden]),textarea,select,a[href],summary,[contenteditable=true],' +
      '[tabindex],[onclick],[role]:is([role=button],[role=link],[role=switch],[role=checkbox],[role=tab],[role=slider],[role=menuitem])';
    const targets = [...(el.matches(query) ? [el] : []), ...el.querySelectorAll(query)];
    const unique = node => {
      const path = [];
      for (let n = node; n; n = n.parentElement) {
        const id = n.id && '#' + CSS.escape(n.id);
        if (id && document.querySelectorAll(id).length === 1) {
          path.unshift(id);
          break;
        }
        let index = 1;
        for (let p = n.previousElementSibling; p; p = p.previousElementSibling) index++;
        path.unshift(n.localName + ':nth-child(' + index + ')');
      }
      return path.join(' > ');
    };
    const elements = targets.slice(0, limit).map(node => {
      const css = unique(node);
      const info = state(url, css);
      const enabled = !node.matches(':disabled') && !node.closest('[inert],[aria-disabled=true]');
      const role = node.getAttribute('role') || ({a: 'link', textarea: 'textbox', select: 'combobox',
        input: ({text: 'textbox', search: 'searchbox', range: 'slider'})[node.type] || node.type})[node.localName] || node.localName;
      const labels = (node.getAttribute('aria-labelledby') || '').split(/\s+/)
        .map(id => document.getElementById(id)?.textContent).join(' ').trim();
      const name = labels || node.getAttribute('aria-label') || node.labels?.[0]?.textContent ||
        (node.isContentEditable ? '' : node.innerText) || node.placeholder || node.title || '';
      let hittable = false, blocker;
      if (enabled && info.visible) {
        const r = node.getBoundingClientRect(), v = visualViewport;
        const x = Math.max(r.left, v.offsetLeft), y = Math.max(r.top, v.offsetTop);
        const w = Math.min(r.right, v.offsetLeft + v.width) - x, h = Math.min(r.bottom, v.offsetTop + v.height) - y;
        for (const fx of [.5, .2, .8]) for (const fy of [.5, .2, .8]) {
          const hit = document.elementFromPoint(x + w * fx, y + h * fy);
          if (node.contains(hit)) hittable = true;
          else if (hit) blocker ??= unique(hit);
        }
      }
      return {selector: css, role, name: name.trim().slice(0, 100), enabled, hittable,
        blocker: hittable ? undefined : blocker, ...info};
    });
    return {elements, total: targets.length, truncated: targets.length > limit};
  }
  if (!el) return {found: false, visible: false, focused: false, rect: null};
  const {x, y, width, height} = el.getBoundingClientRect();
  const v = visualViewport;
  const visible = width > 0 && height > 0 && x + width > v.offsetLeft && y + height > v.offsetTop &&
    x < v.offsetLeft + v.width && y < v.offsetTop + v.height &&
    el.checkVisibility({opacityProperty: true, visibilityProperty: true});
  return {found: true, visible, focused: document.activeElement === el, rect: [x, y, width, height]};
}
