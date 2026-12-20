"""Check live WebKit hooks and a known vertical displacement in a device recording."""
import asyncio
import json
import sys
import tempfile
from pathlib import Path

from device_selector_tap import cli, inspect

URL = "https://www.selenium.dev/selenium/web/web-form.html?iphone-diagnostics=1"
FIXTURE = """() => {
    document.body.innerHTML = '<h1 id="title" style="position:absolute;top:24px;left:22px;font:700 26px system-ui">Scroll test</h1>' +
      '<div id="editor" contenteditable="true" style="margin:160px 22px 16px;padding:12px;border:1px solid;font:18px system-ui">Tap here</div>' +
      '<div id="tools" tabindex="-1" style="margin:22px;height:40px;overflow:auto"><div style="height:120px">Toolbar</div></div>' +
      '<div id="nav" style="position:absolute;top:24px;right:22px;font:700 22px system-ui">Settings</div>';
    const editor = document.querySelector('#editor'), tools = document.querySelector('#tools');
    window.originalScroll = window.scrollTo;
    window.originalFocus = HTMLElement.prototype.focus;
    editor.addEventListener('focus', () => {
        window.scrollTo(0, 0);
        tools.scrollTop = 5;
        tools.scrollTo({top: 10});
        editor.scrollIntoView({block: 'nearest'});
        editor.focus({preventScroll: true});
        document.querySelector('#title').style.transform = 'translateY(53px)';
        setTimeout(() => tools.focus({preventScroll: true}), 950);
    }, {once: true});
    editor.addEventListener('blur', () => document.querySelector('#title').style.transform = 'none');
    return true;
}"""


async def main(destination):
    await cli("open", URL)
    try:
        await inspect(FIXTURE, URL)
        result = await cli("record", URL, "--tap", "#editor", "--watch", "#tools",
                           "--track-visual", "#title", "--track-visual", "#nav", "--watch-caret", "--stacks",
                           "--seconds", "2.5", "--out", str(destination))
        print(json.dumps(result), flush=True)
        report = json.loads(Path(result["timeline"]).read_text(encoding="utf-8"))
        data = report["diagnostics"]
        assert result["firstTouchSeconds"] and Path(result["chart"]).is_file()
        assert await inspect("() => originalScroll === window.scrollTo && originalFocus === HTMLElement.prototype.focus", URL)
        calls = {e["type"]: e for e in data["events"] if e["type"].startswith("JS ")}
        for call in ("window.scrollTo", "element.scrollTop", "element.scrollTo", "element.scrollIntoView", "element.focus"):
            assert calls["JS " + call]["stack"], calls
        assert calls["JS element.focus"]["args"][0]["preventScroll"]
        assert any(f["caret"].get("rect") and f["caret"]["active"] == "div#editor" for f in data["frames"])
        assert result["tracking"]["#title"]["dom"]["movementPx"] == 53
        assert abs(result["tracking"]["#title"]["visual"]["movementPx"] - 53) <= 2
        assert result["tracking"]["#nav"]["visual"]["movementPx"] <= 2
        assert any(e["type"] == "focus" and e["target"] == "div#tools" and not e["isTextInput"]
                   for e in data["events"])
        opened, closed = result["keyboardTransitions"]
        assert opened["type"] == "opening" and closed["type"] == "dismissal"
        assert closed["visualViewport"]["restoredMs"] is not None
    finally:
        await cli("reload", URL)


if __name__ == "__main__":
    if len(sys.argv) > 1:
        asyncio.run(main(Path(sys.argv[1])))
    else:
        with tempfile.TemporaryDirectory() as work:
            asyncio.run(main(Path(work) / "diagnostics"))
