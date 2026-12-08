"""Verify that a carousel swipe reveals the image targeted by a pinch in one iPhone video."""

import asyncio
import base64
import io
import json
import sys
import tempfile
from pathlib import Path

from PIL import Image, ImageDraw
from device_record_gestures import blue_areas
from device_selector_tap import cli, inspect
from device_swipe import CAROUSEL


URL = "https://www.selenium.dev/selenium/web/web-form.html?iphone-record-sequence=1"


def gallery():
    thumbnail = Image.new("RGB", (96, 60), "skyblue")
    ImageDraw.Draw(thumbnail).polygon([(0, 60), (30, 12), (53, 40), (74, 20), (96, 60)], fill="navy")
    encoded = io.BytesIO()
    thumbnail.save(encoded, format="PNG")
    src = "data:image/png;base64," + base64.b64encode(encoded.getvalue()).decode()
    return """() => {
        const carousel = document.querySelector('#carousel');
        const [first, second] = carousel.children;
        first.style.background = 'coral';
        second.style.background = 'linen';
        const photo = document.createElement('img');
        photo.src = SRC;
        photo.id = 'photo';
        photo.alt = 'Mountains';
        photo.style.cssText = 'display:block;width:96px;margin:auto;touch-action:none';
        carousel.addEventListener('scroll', () => {
            if (!photo.isConnected && carousel.scrollLeft >= .95 * carousel.clientWidth)
                second.replaceChildren(photo);
        });
        const span = ([a,b]) => Math.hypot(a.clientX-b.clientX, a.clientY-b.clientY);
        let initial;
        photo.addEventListener('touchstart', e => {
            if (e.isTrusted && e.touches.length === 2) initial = span(e.touches);
        }, {passive:true});
        photo.addEventListener('touchmove', e => {
            if (initial && e.isTrusted && e.touches.length === 2)
                photo.style.width = 96 * span(e.touches) / initial + 'px';
        }, {passive:true});
        return !photo.isConnected;
    }""".replace("SRC", json.dumps(src))


async def main(destination):
    await cli("open", URL)
    try:
        await inspect(CAROUSEL, URL)
        assert await inspect(gallery(), URL)
        result = await cli("record", URL, "--swipe", "left", "--selector", "#carousel", "--then",
                           "--pinch", "out", "--selector", "#photo", "--factor", "1.8",
                           "--watch", "#photo", "--watch", "#carousel article", "--seconds", ".7",
                           "--out", str(destination))
        report = json.loads(Path(result["timeline"]).read_text(encoding="utf-8"))
        first, second = report["gestures"]
        assert [(g["type"], g["selector"]) for g in (first, second)] == [("swipe", "#carousel"), ("pinch", "#photo")]
        assert all(g["receipt"]["hitTarget"] and g["receipt"]["trusted"] for g in (first, second))
        assert len({c["id"] for c in second["receipt"]["contacts"]}) == 2
        assert 0 < first["startSeconds"] < first["endSeconds"] < second["startSeconds"] < second["endSeconds"] < result["durationSeconds"]
        assert not first["before"]["elements"][0]["found"]
        image_width = second["before"]["elements"][0]["width"]
        final_width = report["samples"][-1]["elements"][0]["width"]
        shift = first["before"]["elements"][1]["x"] - second["before"]["elements"][1]["x"]
        assert shift > 100 and final_width > image_width * 1.4
        areas = blue_areas(result["video"])
        assert len(areas) == result["frames"] and areas[-1] > areas[0] + 30
        assert any(areas[0] + 10 < area < areas[-1] - 10 for area in areas)
        print(json.dumps({"ios": report["ios"], "video": result["video"], "frames": len(areas),
                          "seconds": result["durationSeconds"], "slideShift": shift,
                          "imageWidthBeforePinch": image_width, "imageWidthAfterPinch": final_width}), flush=True)
        await inspect("""() => {
            window.sequenceTouches = 0;
            document.querySelector('#photo').addEventListener('pointerdown', e => {
                if (e.isTrusted) window.sequenceTouches++;
            });
            return true;
        }""", URL)
        with tempfile.TemporaryDirectory() as work:
            aborted = Path(work) / "aborted"
            failure = await cli("record", URL, "--tap", "#photo", "--then", "--tap", "#missing",
                                "--then", "--tap", "#photo", "--out", str(aborted), expected=1)
            assert (failure["step"], failure["completedSteps"], failure["dispatched"]) == (2, 1, False), failure
            assert not aborted.exists()
        assert await inspect("() => window.sequenceTouches", URL) == 1
    finally:
        await cli("reload", URL)


if __name__ == "__main__":
    if len(sys.argv) > 1:
        asyncio.run(main(Path(sys.argv[1])))
    else:
        with tempfile.TemporaryDirectory() as work:
            asyncio.run(main(Path(work) / "clip"))
