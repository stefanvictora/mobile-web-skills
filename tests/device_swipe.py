"""Verify that Safari receives native swipes and scrolls a nested surface on USB."""

import asyncio
import json

from device_selector_tap import cli, inspect


URL = "https://www.selenium.dev/selenium/web/web-form.html?iphone-swipe-probe=1"
FIXTURE = """() => {
    const surface = document.createElement('main');
    surface.style.cssText = 'position:fixed;inset:0;overflow:auto;background:white';
    const content = document.createElement('div');
    content.id = 'swipe-content';
    content.style.cssText = 'width:300vw;height:400vh';
    content.textContent = 'Swipe test';
    surface.append(content);
    document.body.replaceChildren(surface);
    window.touches = [];
    surface.addEventListener('touchstart', event => window.touches.push(event.isTrusted), {passive:true});
    return true;
}"""

CAROUSEL = """() => {
    const carousel = document.createElement('section');
    carousel.id = 'carousel';
    carousel.style.cssText = 'position:fixed;left:8vw;top:15vh;width:70vw;height:18vh;' +
      'display:flex;overflow-x:auto;scroll-snap-type:x mandatory;background:white';
    for (const label of ['First', 'Second', 'Third']) {
        const slide = document.createElement('article');
        slide.textContent = label;
        slide.style.cssText = 'flex:0 0 100%;scroll-snap-align:start;scroll-snap-stop:always';
        carousel.append(slide);
    }
    document.body.replaceChildren(carousel);
    window.carouselTouches = [];
    window.addEventListener('touchstart', event => window.carouselTouches.push({
        trusted: event.isTrusted, inside: carousel.contains(event.target)
    }), {capture:true, passive:true});
    return true;
}"""


async def main():
    await cli("open", URL)
    try:
        await inspect(FIXTURE, URL)
        observations = []
        for args, axis in [(("up",), "y"), (("--points", ".7", ".5", ".3", ".5", "--duration", ".4"), "x")]:
            result = await cli("swipe", URL, *args, "--watch", "#swipe-content")
            before, after = (result[phase]["elements"][0][axis] for phase in ("before", "after"))
            assert result["dispatched"] and before - after > 40, result
            observations.append({"axis": axis, "before": before, "after": after})
        touches = await inspect("() => window.touches", URL)
        assert touches == [True, True], touches
        await inspect(CAROUSEL, URL)
        selector = await cli("swipe", URL, "left", "--selector", "#carousel", "--watch", "#carousel article")
        observed = await inspect("""() => {
            const el = document.getElementById('carousel');
            return {left: el.scrollLeft, slideWidth: el.clientWidth, touches: window.carouselTouches};
        }""", URL)
        assert selector["receipt"]["hitTarget"] and selector["receipt"]["trusted"], selector
        assert observed["touches"] == [{"trusted": True, "inside": True}], observed
        assert abs(observed["left"] - observed["slideWidth"]) <= 1, observed
        assert selector["before"]["elements"][0]["x"] > selector["after"]["elements"][0]["x"], selector
        ambiguous = await cli("swipe", URL, "right", "--selector", "article", expected=1)
        assert (ambiguous["error"], ambiguous["count"], ambiguous["dispatched"]) == ("selector_count", 3, False), ambiguous
        await inspect("""() => {
            const cover = document.createElement('div');
            cover.id = 'cover';
            cover.style.cssText = 'position:fixed;inset:0;background:white;z-index:99';
            document.body.append(cover);
            return true;
        }""", URL)
        blocked = await cli("swipe", URL, "right", "--selector", "#carousel", expected=1)
        assert (blocked["error"], blocked["blocker"], blocked["dispatched"]) == ("target_obscured", "div#cover", False), blocked
        assert await inspect("() => window.carouselTouches.length", URL) == 1
        assert await inspect("() => document.querySelectorAll('canvas[popover]').length", URL) == 0
        print(json.dumps({"ios": result["ios"], "orientation": result["orientation"],
                          "trustedTouchStarts": touches, "contentMovement": observations,
                          "carousel": observed, "receipt": selector["receipt"], "blocked": blocked,
                          "ambiguous": ambiguous}))
    finally:
        await cli("reload", URL)


if __name__ == "__main__":
    asyncio.run(main())
