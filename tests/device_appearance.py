"""Verify a transient dimming, a permanent change and a steady control on one device."""
import asyncio
import json
import sys
import tempfile
from pathlib import Path

from device_selector_tap import cli, inspect

URL = "https://www.selenium.dev/selenium/web/web-form.html?iphone-appearance=1"
FIXTURE = """() => {
    document.body.innerHTML = '<main style="margin:30px;background:black">' +
        '<section><div id="panel"></div></section><div id="steady"></div><div id="next"></div></main>' +
        '<button style="margin-left:30px;padding:12px;font-size:18px">Switch view</button>';
    for (const node of document.querySelectorAll('main div'))
        node.style.cssText = 'height:90px;background:white';
    document.querySelector('button').onclick = () => {
        const original = location.href;
        history.replaceState(null, '', '#other-view');
        const panel = document.querySelector('#panel');
        panel.parentElement.style.opacity = '.75';
        document.querySelector('#next').style.background = '#6496de';
        setTimeout(() => {
            const replacement = panel.cloneNode();
            replacement.id = 'replacement';
            panel.parentElement.replaceWith(replacement);
        }, 140);
        setTimeout(() => history.replaceState(null, '', original), 800);
    };
    return true;
}"""


async def main(dest):
    await cli("open", URL)
    try:
        await inspect(FIXTURE, URL)
        result = await cli("record", URL, "--tap", "button", "--watch-appearance", "#panel",
                           "--watch-appearance", "#steady", "--watch-appearance", "#next",
                           "--seconds", "1.2", "--out", str(dest))
        stats = result["appearance"]
        print(json.dumps(stats), flush=True)
        assert stats["#panel"]["flashFrames"] >= 1
        assert stats["#panel"]["minEffectiveOpacity"] == .75
        assert stats["#steady"]["changedFrames"] == 0
        assert stats["#next"]["changedFrames"] > 0 and stats["#next"]["flashFrames"] == 0
        data = json.loads((dest / "timeline.json").read_text())["diagnostics"]
        assert not data["frames"][-1]["elements"][0]["found"]
    finally:
        await cli("reload", URL)


if __name__ == "__main__":
    if len(sys.argv) > 1:
        asyncio.run(main(Path(sys.argv[1])))
    else:
        with tempfile.TemporaryDirectory() as work:
            asyncio.run(main(Path(work)))
