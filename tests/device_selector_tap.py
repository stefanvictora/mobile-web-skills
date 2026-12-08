"""Exercise the actual CLI on a connected device, using only a dedicated Safari test tab."""
import asyncio
import json
import sys
from datetime import datetime, timezone
from pathlib import Path

sys.dont_write_bytecode = True
SCRIPTS = Path(__file__).resolve().parents[1] / "mobile-safari-testing" / "scripts"
CLI = Path(sys.argv[1]).resolve() if __name__ == "__main__" and len(sys.argv) > 1 else SCRIPTS / "iphone.py"
sys.path.insert(0, str(SCRIPTS))
import iphone

URL = "https://www.selenium.dev/selenium/web/web-form.html?iphone-selector-probe=1"
FIXTURE = """() => {
    const root = document.createElement('main');
    root.innerHTML = '<h1>Selector tap test</h1><label>First field <input id="first"></label>' +
      '<div style="position:relative;margin:20px 0;width:240px"><input id="covered">' +
      '<div id="cover" style="position:absolute;inset:0;background:#ccc">Overlay</div></div>';
    for (const input of root.querySelectorAll('input'))
        input.style.cssText = 'display:block;width:240px;height:42px;font-size:16px;box-sizing:border-box';
    document.body.replaceChildren(root);
    window.scrollTo(0,0);
    window.probeTouches = [];
    window.addEventListener('pointerdown', e => window.probeTouches.push(
      {target: e.target.id, trusted: e.isTrusted, type: e.pointerType}), true);
    return true;
}"""
OBSERVE = """() => ({focus:document.activeElement.id, height:visualViewport.height,
    touches:window.probeTouches, markers:document.querySelectorAll('canvas[popover]').length})"""


async def inspect(js, url=URL):
    async with await iphone.create_using_usbmux(connection_type="USB") as device:
        async with iphone.closing_service(iphone.WebinspectorService(device)) as inspector:
            await inspector.connect()
            page = await iphone.get_tab(inspector, url, False)
            async with iphone.attached(inspector, page) as target:
                return await iphone.evaluate(target, iphone.expression(js))


async def cli(*args, expected=0):
    proc = await asyncio.create_subprocess_exec(sys.executable, "-B", str(CLI), *args,
        stdout=asyncio.subprocess.PIPE, stderr=asyncio.subprocess.PIPE)
    stdout, stderr = await asyncio.wait_for(proc.communicate(), 95)
    if proc.returncode != expected:
        raise AssertionError((stdout + stderr).decode(errors="replace")[-2000:])
    return json.loads((stdout if expected == 0 else stderr).decode().splitlines()[-1])


async def main():
    await cli("open", URL)
    await cli("reload", URL)
    await inspect(FIXTURE)
    try:
        before = await inspect(OBSERVE)
        tap = await cli("tap", URL, "--selector", "#first")
        await asyncio.sleep(.5)
        first = await inspect(OBSERVE)
        assert first["focus"] == "first" and first["touches"] == [
            {"target": "first", "trusted": True, "type": "touch"}] and first["markers"] == 0, first
        blocked = await cli("tap", URL, "--selector", "#covered", expected=1)
        after = await inspect(OBSERVE)
        assert (blocked["error"], blocked["dispatched"], blocked["blocker"]) == (
            "target_obscured", False, "div#cover"), blocked
        assert after == first, after
        await inspect("() => {document.getElementById('cover').style.right='30%'; return true}")
        partial = await cli("tap", URL, "--selector", "#covered")
        last = await inspect(OBSERVE)
        assert (last["focus"], last["markers"], last["touches"]) == ("covered", 0, [
            *first["touches"], {"target": "covered", "trusted": True, "type": "touch"}]), last
        print(json.dumps({"testedAt": datetime.now(timezone.utc).isoformat(),
                          "url": URL, "ios": tap["ios"], "before": before, "firstTap": tap["receipt"],
                          "afterFirst": first, "blocked": blocked, "afterBlocked": after,
                          "partialTap": partial["receipt"], "afterPartial": last}, indent=2))
    finally:
        await cli("reload", URL)


if __name__ == "__main__":
    asyncio.run(main())
