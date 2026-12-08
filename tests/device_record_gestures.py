"""Record two selector gestures on iPhone and verify their effects in the decoded videos."""

import asyncio
import json
import sys
import tempfile
from pathlib import Path

import av
from PIL import Image

from device_pinch import MAP
from device_selector_tap import cli, inspect
from device_swipe import CAROUSEL


URL = "https://www.selenium.dev/selenium/web/web-form.html?iphone-record-gestures=1"


def blue_areas(path):
    areas = []
    with av.open(str(path)) as clip:
        for frame in clip.decode(video=0):
            image = frame.reformat(width=120, height=200, format="rgb24").to_image()
            areas.append(sum(n for n, (r, g, b) in image.getcolors(120 * 200)
                             if b > r + 65 and b > g + 50))
    return areas


async def check_recording(root, kind, direction, selector, watch, options):
    output = await cli("record", URL, "--" + kind, direction, "--selector", selector,
                       "--watch", watch, "--duration", ".8", "--seconds", ".7",
                       "--out", str(root / kind), *options)
    report = json.loads(Path(output["timeline"]).read_text(encoding="utf-8"))
    gesture = report["gesture"]
    assert (gesture["type"], gesture["direction"], gesture["selector"]) == (kind, direction, selector), gesture
    assert gesture["receipt"]["trusted"] and gesture["receipt"]["hitTarget"], gesture
    assert 0 < gesture["startSeconds"] < gesture["endSeconds"] < output["durationSeconds"], report
    assert report["samples"][0]["seconds"] < gesture["startSeconds"], report
    assert report["samples"][-1]["seconds"] > gesture["endSeconds"], report
    before = gesture["before"]["elements"][0]
    after = report["samples"][-1]["elements"][0]
    if kind == "swipe":
        assert before["x"] - after["x"] > 50, (before, after)
    else:
        assert len({c["id"] for c in gesture["receipt"]["contacts"]}) == 2, gesture
        assert after["width"] > 1.4 * before["width"], (before, after)
    with Image.open(output["sheet"]) as sheet:
        sheet.verify()
    areas = blue_areas(output["video"])
    assert len(areas) == output["frames"] and areas[-1] > areas[0] + 8, areas
    assert any(areas[0] + 3 < area < areas[-1] - 3 for area in areas[1:-1]), areas
    print(json.dumps({"gesture": kind, "ios": report["ios"], "video": output["video"],
                      "frames": len(areas), "seconds": output["durationSeconds"],
                      "before": before, "after": after}), flush=True)


async def main(root):
    await cli("open", URL)
    try:
        await inspect(CAROUSEL, URL)
        await inspect("""() => {
            const slides = document.querySelectorAll('#carousel article');
            slides[0].style.background = 'coral';
            slides[1].style.background = 'navy';
            return true;
        }""", URL)
        await check_recording(root, "swipe", "left", "#carousel", "#carousel article", [])
        await inspect(MAP, URL)
        await check_recording(root, "pinch", "out", "#map", "#tile", ["--axis", "horizontal", "--factor", "2"])
    finally:
        await cli("reload", URL)


if __name__ == "__main__":
    if len(sys.argv) > 1:
        asyncio.run(main(Path(sys.argv[1])))
    else:
        with tempfile.TemporaryDirectory() as work:
            asyncio.run(main(Path(work)))
