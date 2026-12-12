"""Exercise native actions exclusively in a dedicated iPhone test tab."""
import asyncio

from device_selector_tap import iphone, inspect


async def cli(*args):
    return await iphone.run(iphone.arguments(list(args)))


URL = "https://www.selenium.dev/selenium/web/web-form.html?iphone-actions=1"
FIXTURE = """() => {
    document.body.innerHTML = '<button id="a">First</button><button id="b">Second</button>';
    for (const el of document.querySelectorAll('button'))
        el.style.cssText = 'touch-action:none;user-select:none;-webkit-touch-callout:none;width:38vw;height:18vh;margin:4vw';
    window.events = [];
    for (const type of ['pointerdown', 'pointerup', 'pointercancel'])
        window.addEventListener(type, e => {
            if (e.isTrusted) events.push([type, type === 'pointerdown' ? e.target.id :
                document.elementFromPoint(e.clientX,e.clientY)?.id, e.timeStamp, e.clientX, e.clientY]);
        }, true);
    return true;
}"""


async def main():
    await cli("open", URL)
    await cli("reload", URL)
    try:
        await inspect(FIXTURE, URL)
        await cli("long-press", URL, "--selector", "#a", "--duration", ".65")
        events = await inspect("() => events", URL)
        assert events[1][2] - events[0][2] > 550, events
        await cli("tap", URL, "--selector", "#b", "--count", "3", "--interval", ".08")
        events = await inspect("() => events", URL)
        assert [e[1] for e in events] == ["a"] * 2 + ["b"] * 6, events
        assert events[6][2] - events[2][2] < 650, events
        result = await cli("run", URL, "--fast", "--tap", "#a", "--then", "--wait", ".06",
                           "--then", "--tap", "#b")
        assert result["completedSteps"] == 3, result
        events = await inspect("() => events.slice(-4)", URL)
        assert [e[1] for e in events] == ["a", "a", "b", "b"], events
        assert 45 <= events[2][2] - events[1][2] < 500, events
        print("fast", events, flush=True)
        result = await cli("run", URL, "--drag", "#a", "--to", "#b", "--hold", ".2", "--duration", ".3",
                           "--then", "--two-finger-tap", "#b", "--then", "--flick", "up", "--selector", "#a")
        assert len(result["steps"][1]["receipt"]["contacts"]) == 2
        assert all(g["receipt"]["hitTarget"] for g in result["steps"])
        drag = await inspect("() => events.slice(12,14)", URL)
        assert [e[1] for e in drag] == ["a", "b"] and drag[1][2] - drag[0][2] >= 440, drag
        print("drag", drag, flush=True)
        await inspect("""() => {
            document.querySelector('#a').onclick = e => e.target.remove();
            events.length = 0;
            return true;
        }""", URL)
        try:
            await cli("tap", URL, "--selector", "#a", "--count", "3", "--interval", ".18")
        except iphone.TapError as error:
            assert error.details["dispatched"] is True, error.details
        else:
            raise AssertionError("A removed target cannot receive all taps")
        assert await inspect("() => events.filter(e => e[0] === 'pointerdown').length", URL) == 1
    finally:
        await cli("reload", URL)


if __name__ == "__main__":
    asyncio.run(asyncio.wait_for(main(), 240))
