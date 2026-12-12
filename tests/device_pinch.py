"""Verify page zoom and application-handled pinches in a dedicated iPhone Safari tab."""

import asyncio
import json

from device_selector_tap import cli, inspect


URL = "https://www.selenium.dev/selenium/web/web-form.html?iphone-pinch-probe=1"
PAGE = """() => {
    let meta = document.querySelector('meta[name=viewport]');
    if (!meta) {
        meta = document.createElement('meta');
        meta.name = 'viewport';
        document.head.append(meta);
    }
    meta.content = 'width=device-width, initial-scale=1, minimum-scale=1, maximum-scale=5, user-scalable=yes';
    const surface = document.createElement('main');
    surface.textContent = 'Pinch test';
    surface.style.cssText = 'height:160vh;background:white';
    document.body.replaceChildren(surface);
    return true;
}"""
MAP = """() => {
    const map = document.createElement('section');
    map.id = 'map';
    map.style.cssText = 'position:fixed;left:8vw;top:10vh;width:74vw;height:26vh;touch-action:none;background:#ccc';
    const tile = document.createElement('div');
    tile.id = 'tile';
    tile.style.cssText = 'width:40px;height:40px;background:navy';
    document.body.replaceChildren(map);
    map.append(tile);
    const distance = ([a, b]) => Math.hypot(a.clientX - b.clientX, a.clientY - b.clientY);
    let start, original;
    map.addEventListener('touchstart', event => {
        if (event.isTrusted && event.touches.length === 2) {
            start = distance(event.touches);
            original = tile.getBoundingClientRect().width;
        }
    }, {passive:true});
    map.addEventListener('touchmove', event => {
        if (event.isTrusted && start && event.touches.length === 2)
            tile.style.width = original * distance(event.touches) / start + 'px';
    }, {passive:true});
    map.addEventListener('touchend', () => {start = null}, {passive:true});
    return true;
}"""


async def check_pair(*options):
    for direction in ("out", "in"):
        result = await cli("pinch", URL, direction, *options)
        receipt = result["receipt"]
        assert receipt["trusted"] and receipt["hitTarget"], receipt
        assert len({c["id"] for c in receipt["contacts"]}) == 2, receipt
        scales = [result[phase]["visual"]["scale"] for phase in ("before", "after")]
        observed = scales
        if result["selector"]:
            observed = [result[phase]["elements"][0]["width"] for phase in ("before", "after")]
            assert abs(scales[0] - scales[1]) < .02, scales
        print(json.dumps({"direction": direction, "selector": result["selector"], "ios": result["ios"],
                          "twoTrustedContacts": True, "before": observed[0], "after": observed[1]}), flush=True)
        ratio = observed[1] / observed[0]
        assert (ratio > 1.15 if direction == "out" else ratio < .85), result


async def check_zoom_steps():
    await inspect("""() => {
        const field = document.createElement('textarea');
        field.style.cssText = 'position:fixed;inset:0;width:100%;height:100%;font-size:20px';
        document.body.replaceChildren(field);
        return true;
    }""", URL)
    result = await cli("run", URL, "--viewport", "before", "--then",
                       "--pinch", "out", "--factor", "1.6", "--then", "--wait", ".6", "--then",
                       "--viewport", "zoomed", "--then", "--pinch", "in", "--factor", "1.6",
                       "--then", "--wait", ".6", "--then", "--viewport", "restored")
    before, zoomed, restored = [s["viewport"]["visual"]["scale"] for s in result["steps"]
                                if s["type"] == "viewport"]
    assert zoomed > before * 1.1 and restored < zoomed * .95, (before, zoomed, restored)
    print("Viewport pinch sequence", before, zoomed, restored, flush=True)


async def main():
    await cli("open", URL)
    try:
        await inspect(PAGE, URL)
        await check_zoom_steps()
        await inspect(PAGE, URL)
        await check_pair()
        await inspect(MAP, URL)
        await check_pair("--selector", "#map", "--axis", "horizontal", "--factor", "1.8", "--watch", "#tile")
        missing = await cli("pinch", URL, "out", "--selector", "#missing", expected=1)
        assert missing["error"] == "selector_count" and missing["dispatched"] is False, missing
        too_small = await cli("pinch", URL, "out", "--selector", "#tile", "--factor", "20", expected=1)
        assert too_small["error"] == "target_unavailable" and too_small["dispatched"] is False, too_small
    finally:
        await cli("reload", URL)


if __name__ == "__main__":
    asyncio.run(main())
