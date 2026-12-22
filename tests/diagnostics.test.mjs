import test from 'node:test';
import assert from 'node:assert/strict';
import { readFileSync } from 'node:fs';
import { runInNewContext } from 'node:vm';

const script = readFileSync(new URL('../mobile-safari-testing/scripts/diagnostics.js', import.meta.url), 'utf8');
const watch = readFileSync(new URL('../mobile-safari-testing/scripts/watch.js', import.meta.url), 'utf8');

function page() {
  let top = 0, pending, now = 0;
  class Element {
    get scrollTop() { return top; }
    set scrollTop(value) { top = value; }
    scroll() {}
    scrollBy() {}
    scrollTo(x, y) { this.scrollTop = y; }
    scrollIntoView() { throw new Error('test error'); }
  }
  class HTMLElement extends Element {
    focus(options) { return options.preventScroll; }
    matches() { return false; }
  }
  const rect = {x: 2, y: 30, width: 40, height: 12, left: 2, right: 42, top: 30, bottom: 42};
  const el = Object.assign(new HTMLElement(), {id: 'editor', localName: 'div', nodeType: 1,
    isContentEditable: true, getBoundingClientRect: () => rect});
  const document = {activeElement: el, visibilityState: 'visible', documentElement: {clientHeight: 700},
    querySelector: () => el, hasFocus: () => true,
    getSelection: () => ({rangeCount: 1, focusNode: el, anchorNode: el, focusOffset: 0, anchorOffset: 0}),
    createRange: () => ({setStart() {}, collapse() {}, getClientRects: () => []})};
  const visualViewport = Object.assign(new EventTarget(), {width: 350, height: 400, offsetLeft: 0,
    offsetTop: 1, pageLeft: 0, pageTop: 3, scale: 1});
  const window = Object.assign(new EventTarget(), {visualViewport, innerHeight: 650, scrollY: 2,
    scroll() {}, scrollBy() {}, scrollTo() { return 7; }});
  const start = runInNewContext(watch + '\n(' + script + ')', {window, Element, HTMLElement, document,
    getComputedStyle: node => ({display: 'block', visibility: 'visible', opacity: '1', ...node.css}),
    location: {href: 'test'}, performance: {now: () => now}, AbortController,
    setTimeout: () => 1, clearTimeout() {}, requestAnimationFrame: cb => { pending = cb; return 1; },
    cancelAnimationFrame: () => { pending = null; }});
  return {start, window, el, Element, frame(ms) { now = ms; pending(); }};
}

test('frames, JS calls, viewport events and caret share a clock and hooks are restored', () => {
  const {start, window, el, Element, frame} = page();
  const original = window.scrollTo;
  const setter = Object.getOwnPropertyDescriptor(Element.prototype, 'scrollTop');
  assert.equal(start('test', 'probe', ['#editor'], true, true), true);
  frame(10);
  let reads = 0;
  assert.equal(el.focus({get preventScroll() { reads++; return true; }}), true);
  assert.equal(reads, 1);
  el.focus({preventScroll: true});
  el.scrollTo(0, 7);
  assert.equal(window.scrollTo({top: 12}), 7);
  assert.throws(() => el.scrollIntoView(), /test error/);
  window.visualViewport.dispatchEvent(new Event('resize'));
  frame(26);
  window.probe.stop();
  const data = JSON.parse(window.probe.read(0));
  window.probe.release();
  assert.equal(window.probe, undefined);
  assert.equal(window.scrollTo, original);
  assert.deepEqual(Object.getOwnPropertyDescriptor(Element.prototype, 'scrollTop'), setter);
  assert.deepEqual(data.frames.map(f => [f.ms, f.elements[0].scrollTop]), [[10, 0], [26, 7]]);
  assert.equal(data.frames[1].caret.source, 'empty-block');
  assert.equal(data.frames[1].caret.gapsBelow[0].px, -12);
  assert.equal(data.events[1].args[0].preventScroll, true);
  assert.ok(data.events[1].stack);
  assert.deepEqual(data.events.map(e => e.type), ['JS element.focus', 'JS element.focus',
    'JS element.scrollTo', 'JS element.scrollTop', 'JS window.scrollTo',
    'JS element.scrollIntoView', 'visualViewport.resize']);
  assert.deepEqual(data.unsupported, []);
});

test('watched elements include ancestor opacity, layout and viewport visibility', () => {
  const {start, window, el, frame} = page();
  el.parentElement = {css: {opacity: '.4'}};
  el.css = {opacity: '.5'};
  start('test', 'probe', ['#editor'], false, false);
  frame(1);
  el.parentElement.css.opacity = '0';
  frame(2);
  el.parentElement.css = {display: 'none'};
  frame(3);
  el.parentElement.css = {};
  el.css.visibility = 'hidden';
  frame(4);
  el.css.visibility = 'visible';
  window.visualViewport.offsetTop = 42;
  frame(5);
  window.probe.stop();
  const rows = JSON.parse(window.probe.read(0)).frames.map(f => f.elements[0]);
  window.probe.release();
  assert.equal(rows[0].opacity, .5);
  assert.equal(rows[0].effectiveOpacity, .2);
  assert.equal(rows[1].effectiveOpacity, 0);
  assert.equal(rows[3].visibility, 'hidden');
  assert.deepEqual(rows.map(row => row.effectiveVisible), [true, false, false, false, false]);
});

test('appearance watches capture background alpha alongside inherited opacity', () => {
  const {start, window, el, frame} = page();
  start('test', 'probe', ['#editor', '#other'], false, false, ['#editor']);
  el.css = {backgroundColor: 'rgba(0, 0, 0, 0.3)'};
  el.parentElement = {css: {opacity: '0.5'}};
  frame(10);
  window.probe.stop();
  const [watched, plain] = JSON.parse(window.probe.read(0)).frames[0].elements;
  assert.equal(watched.backgroundColor, el.css.backgroundColor);
  assert.equal(watched.effectiveOpacity, .5);
  assert.equal(plain.backgroundColor, undefined);
  window.probe.release();
});

test('a same-document route change permits only reading an existing trusted receipt', () => {
  const code = readFileSync(new URL('../mobile-safari-testing/scripts/selector-tap.js', import.meta.url), 'utf8');
  const document = {visibilityState: 'visible'};
  const window = {key: {receipt: {trusted: true}}};
  const gesture = runInNewContext('(' + code + ')', {window, location: {href: 'next'}, document});
  const phase = (action, allow = true) => gesture('old', 'button', 'key', action, [], null, null, null, 1, null, allow);
  assert.equal(phase('receipt').trusted, true);
  assert.equal(phase('arm').error, 'tab_changed');
  assert.equal(phase('receipt', false).error, 'tab_changed');
  document.visibilityState = 'hidden';
  assert.equal(phase('receipt').error, 'tab_changed');
  document.visibilityState = 'visible';
  delete window.key;
  assert.equal(phase('receipt').error, 'tab_changed');
});

test('focus metadata distinguishes editable targets without logging their values', () => {
  const {start, window, el} = page();
  start('test', 'probe', [], false, false);
  const field = {tagName: 'INPUT', localName: 'input', type: 'password', value: 'secret'};
  el.tagName = 'DIV';
  function send(type, target, relatedTarget = null) {
    const event = new Event(type);
    Object.defineProperties(event, {target: {value: target}, relatedTarget: {value: relatedTarget}});
    window.dispatchEvent(event);
  }
  send('blur', el, field);
  send('focus', field, el);
  send('focus', {...field, readOnly: true});
  send('focus', {...field, type: 'checkbox'});
  send('focus', {tagName: 'DIV', localName: 'div'});
  send('focus', {tagName: 'TEXTAREA', localName: 'textarea'});
  window.probe.stop();
  const json = window.probe.read(0);
  window.probe.release();
  assert.ok(!json.includes('secret'));
  const {events} = JSON.parse(json);
  assert.deepEqual(events.map(e => e.isTextInput), [true, true, false, false, false, true]);
  assert.equal(events[0].isContentEditable, true);
  assert.equal(events[0].relatedTargetId, events[1].targetId);
  assert.equal(events[1].relatedTargetId, events[0].targetId);
  assert.equal(events[1].tagName, 'INPUT');
  assert.equal(events[1].inputType, 'password');
});

test('pagehide cleans up without undoing a later application patch', () => {
  const {start, window, el} = page();
  const original = el.focus;
  start('test', 'probe', [], false, false);
  const replacement = () => 42;
  window.scrollTo = replacement;
  window.dispatchEvent(new Event('pagehide'));
  assert.equal(el.focus, original);
  assert.equal(window.scrollTo, replacement);
  assert.equal(window.probe, undefined);
});
