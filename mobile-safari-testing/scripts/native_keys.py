"""Native HID input on the US keyboard layout. Never echo text in a report."""
import asyncio

from pymobiledevice3.remote.core_device import hid_service as hid

KEYS = {"Enter": hid.KEY_ENTER, "Backspace": hid.KEY_BACKSPACE, "Tab": hid.KEY_TAB,
        "Escape": hid.KEY_ESC, "Space": hid.KEY_SPACE, "ArrowUp": hid.KEY_UP, "ArrowDown": hid.KEY_DOWN,
        "ArrowLeft": hid.KEY_LEFT, "ArrowRight": hid.KEY_RIGHT}

FOCUS = """(url, selector, focus) => {
    if (location.href !== url || document.visibilityState !== 'visible') return false;
    if (!selector) return true;
    const matches = document.querySelectorAll(selector);
    if (matches.length !== 1) return false;
    const el = matches[0];
    if (el.matches(':disabled') || el.readOnly || !(el.isContentEditable ||
        el.matches('textarea,input:not([type]),input:is([type=text],[type=search],[type=email],[type=url],[type=tel],[type=password],[type=number])')))
        return false;
    if (focus) el.focus();
    return document.activeElement === el;
}"""


async def send_keys(service, device_id, step, check=None):
    text = step.value
    strokes = [(KEYS[text], False)] if step.kind == "key" else [hid.ASCII_TO_HID[c] for c in text]
    for usage, shift in strokes:
        if check:
            await check()
        modifiers = (hid.KEY_LEFT_SHIFT,) if shift else ()
        try:
            if shift:
                await service.send_keyboard(device_id, modifiers)
                await asyncio.sleep(.025)
            await service.send_keyboard(device_id, (*modifiers, usage))
            await asyncio.sleep(.025)
        finally:
            await service.send_keyboard(device_id, ())
        await asyncio.sleep(.02)
    return {"input": "native-keyboard", "dispatched": True, "selector": step.selector,
            **({"key": text} if step.kind == "key" else {"characters": len(text)})}
