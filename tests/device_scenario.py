"""Run a form scenario on a dedicated Safari test page."""
import asyncio
import json
import tempfile
from pathlib import Path

from device_actions import URL, cli, inspect, iphone

FORM = """() => {
    document.body.innerHTML = '<input id="field" autocomplete="off" autocorrect="off" autocapitalize="off">' +
      '<button id="submit">Save</button><div id="done" hidden>Saved</div>';
    const field = document.querySelector('#field');
    field.onfocus = () => {
        field.value = '';
        document.querySelector('#done').hidden = true;
    };
    field.style.cssText = 'font:20px sans-serif;width:50vw';
    document.querySelector('#submit').onclick = () => {
        if (field.value === 'Ab') document.querySelector('#done').hidden = false;
    };
    return true;
}"""


async def main():
    await cli("open", URL)
    directory = tempfile.TemporaryDirectory()
    work = Path(directory.name)
    try:
        await inspect(FORM, URL)
        report = await cli("inspect", URL, "--interactive")
        assert [e["selector"] for e in report["elements"]] == ["#field", "#submit"], report
        assert report["elements"][1]["hittable"], report
        result = await cli("trace", URL, "--repeat", "3", "--keep-state", "--stop-on-failure",
                           "--type", "Abc", "--selector", "#field", "--then",
                           "--focused", "#field", "--then", "--key", "Backspace", "--then",
                           "--stable", "#submit", "--then", "--tap", "#submit", "--then", "--visible", "#done",
                           "--record", str(work / "form"), "--seconds", ".4")
        assert result["passed"] == 3, result
        for run in result["runs"]:
            report = json.loads(Path(run["timeline"]).read_text(encoding="utf-8"))
            assert len(report["gestures"]) == 6 and report["status"] == "complete", report
            assert {"input", "pointerdown", "click"} <= {e["type"] for e in report["trace"]["events"]}
        print("native form and recording passed", flush=True)
        await inspect(FORM, URL)
        scenario = work / "scenario.json"
        scenario.write_text(json.dumps({"steps": [{"type": "x", "selector": "#field"}, {"focused": "#field"}]}))
        repeated = await cli("run", URL, "--scenario", str(scenario), "--repeat", "2", "--keep-state")
        assert (repeated["passed"], repeated["failed"]) == (2, 0), repeated
        assert await inspect("() => document.querySelector('#field').value", URL) == "xx"
        print("JSON replay with native input passed", flush=True)
    except iphone.TapError as error:
        details = error.details.get("runs", [error.details])[-1]
        print(details.get("error"), details.get("step"), flush=True)
        print(await inspect("() => document.querySelector('#field')?.value ?? null", URL), flush=True)
        if "timeline" in details:
            path = Path(details["timeline"])
            print(json.loads(path.read_text(encoding="utf-8")).get("trace"), flush=True)
        raise
    finally:
        directory.cleanup()
        await cli("reload", URL)


if __name__ == "__main__":
    asyncio.run(asyncio.wait_for(main(), 180))
