function measure(expectedURL, selectors) {
  if (location.href !== expectedURL) throw new Error('Der Test-Tab hat die URL gewechselt.');
  const viewport = window.visualViewport;
  const elements = selectors.map(selector => {
    const node = document.querySelector(selector);
    if (!node) return { selector, found: false };
    const { x, y, width, height } = node.getBoundingClientRect();
    return { selector, found: true, focused: node === document.activeElement, x, y, width, height };
  });
  return {
    timestamp: new Date().toISOString(),
    visible: document.visibilityState === 'visible',
    layout: { width: document.documentElement.clientWidth, height: document.documentElement.clientHeight },
    inner: { width: window.innerWidth, height: window.innerHeight },
    visual: viewport && {
      width: viewport.width, height: viewport.height,
      offsetLeft: viewport.offsetLeft, offsetTop: viewport.offsetTop,
      pageLeft: viewport.pageLeft, pageTop: viewport.pageTop, scale: viewport.scale,
    },
    scroll: { x: window.scrollX, y: window.scrollY },
    activeTag: document.activeElement?.tagName ?? null,
    elements,
  };
}
