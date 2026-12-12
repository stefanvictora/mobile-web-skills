"""Native HID input on the US keyboard layout. Never echo text in a report."""
import asyncio

from pymobiledevice3.remote.core_device import hid_service as hid
from selector_tap import TapError

KEYS = {"Enter": hid.KEY_ENTER, "Backspace": hid.KEY_BACKSPACE, "Tab": hid.KEY_TAB,
        "Escape": hid.KEY_ESC, "Space": hid.KEY_SPACE, "ArrowUp": hid.KEY_UP, "ArrowDown": hid.KEY_DOWN,
        "ArrowLeft": hid.KEY_LEFT, "ArrowRight": hid.KEY_RIGHT}

FOCUS = """(url, selector, token, action) => {
    if (action === 'stop') {
        window[token]?.stop();
        return true;
    }
    if (location.href !== url || document.visibilityState !== 'visible') return false;
    if (action === 'count') return window[token]?.count ?? 0;
    let el = document.activeElement;
    if (selector) {
        const matches = document.querySelectorAll(selector);
        if (matches.length !== 1) return false;
        el = matches[0];
        if (el.matches(':disabled') || el.readOnly || !(el.isContentEditable ||
            el.matches('textarea,input:not([type]),input:is([type=text],[type=search],[type=email],[type=url],[type=tel],[type=password],[type=number])')))
            return false;
        if (action === 'start') el.focus();
        if (document.activeElement !== el) return false;
    }
    if (action === 'start') {
        const state = {count: 0, el, stop() {
            window.removeEventListener('keydown', observe, true);
            clearTimeout(timer);
            delete window[token];
        }};
        function observe(e) {
            if (e.isTrusted && !e.repeat && e.key !== 'Shift' && (!selector || e.composedPath().includes(el)))
                state.count++;
        }
        window[token] = state;
        window.addEventListener('keydown', observe, true);
        const timer = setTimeout(state.stop, 300000);
    }
    return window[token]?.el === el;
}"""


async def send_keys(service, device_id, step, check=None, confirm=None):
    text = step.value
    strokes = [(KEYS[text], False)] if step.kind == "key" else [hid.ASCII_TO_HID[c] for c in text]
    for index, (usage, shift) in enumerate(strokes, 1):
        if check:
            await check()
        modifiers = (hid.KEY_LEFT_SHIFT,) if shift else ()
        try:
            if shift:
                await service.send_keyboard(device_id, modifiers)
                await asyncio.sleep(.05)
            await service.send_keyboard(device_id, (*modifiers, usage))
            await asyncio.sleep(.05)
        finally:
            await service.send_keyboard(device_id, ())
        await asyncio.sleep(.05)
        if confirm and not await confirm(index):
            raise TapError("unconfirmed", "Safari did not confirm the expected keydown. Check the field before retrying.",
                           dispatched=True, confirmedKeys=index - 1)
    return {"input": "native-keyboard", "dispatched": True, "selector": step.selector,
            "confirmedKeys": len(strokes) if confirm else None,
            **({"key": text} if step.kind == "key" else {"characters": len(text)})}
