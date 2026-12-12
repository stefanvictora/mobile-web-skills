"""Run a form scenario on a dedicated Safari test page."""
import asyncio
import json
import tempfile
from pathlib import Path

from device_actions import URL, cli, inspect

FORM = """() => {
    document.body.innerHTML = '<input id="field" autocomplete="off" autocorrect="off" autocapitalize="off">' +
      '<button id="submit">Save</button><div id="done" hidden>Saved</div>';
    const field = document.querySelector('#field');
    field.style.cssText = 'font:20px sans-serif;width:50vw';
    document.querySelector('#submit').onclick = () => {
        if (field.value === 'Ab') document.querySelector('#done').hidden = false;
    };
    return true;
}"""


async def main():
    await cli("open", URL)
    try:
        await inspect(FORM, URL)
        report = await cli("inspect", URL, "--interactive")
        assert [e["selector"] for e in report["elements"]] == ["#field", "#submit"], report
        assert report["elements"][1]["hittable"], report
        with tempfile.TemporaryDirectory() as work:
            result = await cli("trace", URL, "--type", "Abc", "--selector", "#field", "--then",
                               "--focused", "#field", "--then", "--key", "Backspace", "--then",
                               "--stable", "#submit", "--then", "--tap", "#submit", "--then", "--visible", "#done",
                               "--record", str(Path(work) / "form"), "--seconds", ".4")
            report = json.loads(Path(result["timeline"]).read_text(encoding="utf-8"))
            assert len(report["gestures"]) == 6 and report["status"] == "complete", report
            assert {"input", "pointerdown", "click"} <= {e["type"] for e in report["trace"]["events"]}
            print("native form and recording passed", flush=True)
    except iphone.TapError as error:
        print(error.details, flush=True)
        raise
    finally:
        await cli("reload", URL)


if __name__ == "__main__":
    asyncio.run(asyncio.wait_for(main(), 180))
