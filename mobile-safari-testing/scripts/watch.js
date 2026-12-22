function watchedElements(selectors, id, appearance) {
  const viewport = window.visualViewport;
  const styles = new Map();
  function style(node) {
    if (!styles.has(node)) styles.set(node, getComputedStyle(node));
    return styles.get(node);
  }
  return selectors.map(selector => {
    const node = document.querySelector(selector);
    if (!node) return {selector, found: false, effectiveVisible: false};
    const {x, y, width, height} = node.getBoundingClientRect();
    const {display, visibility, opacity} = style(node);
    // Computed visibility already accounts for inheritance and explicit child overrides.
    let effectiveOpacity = Number(opacity);
    let rendered = display !== 'none' && visibility === 'visible' && width > 0 && height > 0;
    for (let parent = node.parentElement; parent; parent = parent.parentElement) {
      const css = style(parent);
      effectiveOpacity *= Number(css.opacity);
      if (css.display === 'none' || css.contentVisibility === 'hidden') rendered = false;
    }
    const intersects = !viewport || (x + width > viewport.offsetLeft && y + height > viewport.offsetTop &&
      x < viewport.offsetLeft + viewport.width && y < viewport.offsetTop + viewport.height);
    const effectiveVisible = rendered && effectiveOpacity > 0 && intersects &&
      (node.checkVisibility?.({contentVisibilityAuto: true, visibilityProperty: true}) ?? true);
    return {selector, found: true, ...(id ? {nodeId: id(node)} : {}), focused: node === document.activeElement,
      x, y, width, height, scrollTop: node.scrollTop, display, visibility, opacity: Number(opacity),
      effectiveOpacity, effectiveVisible,
      ...(appearance?.has(selector) ? {backgroundColor: style(node).backgroundColor} : {})};
  });
}
