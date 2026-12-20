import asyncio
import contextlib
import io
import json
import sys
import tempfile
import unittest
from pathlib import Path
from unittest.mock import AsyncMock, MagicMock, patch

import av
from PIL import Image, ImageDraw

sys.path.insert(0, str(Path(__file__).resolve().parents[1] / "mobile-safari-testing" / "scripts"))
from commands import arguments
from comparison import compare
from diagnostics import START, STOP, READ, RELEASE, analyze
from screen_record import record, VideoCapture
from selector_tap import COLORS, TapError
from test_video_review import video_packets
from visual_tracking import motion, screen_box, VerticalTemplate


def timeline():
    return {"startSeconds": .02, "durationMs": 500, "events": [
        {"type": "pointerdown", "pointer": "touch", "trusted": False, "ms": 10},
        {"type": "touchstart", "trusted": True, "ms": 30}],
        "frames": [{"ms": t, "innerHeight": 100, "clientHeight": 90, "scrollY": 0,
                    "visual": {"height": 100 if t < 100 else 70, "offsetTop": 0, "pageTop": 0, "scale": 1},
                    "elements": [{"selector": "#title", "y": 10, "scrollTop": 0}]}
                   for t in range(0, 501, 10)], "droppedFrames": 0, "droppedEvents": 0, "unsupported": []}


class DiagnosticsTests(unittest.TestCase):
    def test_options_are_session_wide_and_require_video(self):
        for action in ("run", "trace", "record"):
            argv = [action, "https://example.test", "--tap", "#a", "--watch-caret",
                    "--then", "--wait", ".3", "--stacks", "--track-visual", "#title"]
            args = arguments(argv + ["--out" if action == "record" else "--record", "out"])
            self.assertTrue(args.diagnostics and args.watch_caret and args.stacks)
            self.assertEqual(args.watch, ["#title"])
            with contextlib.redirect_stderr(io.StringIO()), self.assertRaises(SystemExit):
                arguments(argv)
        self.assertFalse(arguments(["record", "https://example.test", "--out", "a"]).diagnostics)

    def test_marker_mapping_uses_browser_origin_and_rotation(self):
        screen = Image.new("RGB", (200, 300), "white")
        for i, x in enumerate((50, 150)):
            tile = Image.new("RGB", (3, 3))
            for j, color in enumerate(COLORS):
                tile.putpixel((j % 3, j // 3), tuple(bytes.fromhex(color[1:])))
            if i:
                tile.putpixel((1, 1), (0, 255, 0))
            screen.paste(tile.resize((15, 15), Image.Resampling.NEAREST), (x - 7, 133))
        for angle in (0, 90, 180, 270):
            with self.subTest(angle=angle):
                buf = io.BytesIO()
                screen.rotate(angle, expand=True).save(buf, "PNG")
                box = screen_box(buf.getvalue(), {"x": 25, "y": 50, "span": 50,
                    "rect": {"left": 5, "right": 60, "top": 10, "bottom": 20}})
                self.assertAlmostEqual(box["top"], 60.5 / 300)
                self.assertEqual(box["cssWidth"], 100)

    def test_video_moves_but_dom_stays_fixed(self):
        with tempfile.TemporaryDirectory() as tmp:
            root = Path(tmp)
            data = timeline()
            with av.open(str(root / "video.mp4"), "w") as movie:
                stream = movie.add_stream("libx264", rate=20)
                stream.width, stream.height = 120, 160
                for tick, shift in enumerate([0, 0, 2, 53, 53, 53, 53, 53, 53, 53, 53]):
                    image = Image.new("RGB", (120, 160), "white")
                    draw = ImageDraw.Draw(image)
                    draw.text((10, 10 + shift), "Heading", fill="black", font_size=16)
                    frame = av.VideoFrame.from_image(image)
                    frame.pts = tick
                    movie.mux(stream.encode(frame))
                movie.mux(stream.encode(None))
            summary = analyze(data, root, root, {"selector": "#title", "cssWidth": 120, "cssHeight": 160,
                "top": 10 / 160, "height": 25 / 160, "left": 0, "width": .8})
            self.assertNotIn("trackingError", summary)
            self.assertTrue(Path(summary["chart"]).exists())
            result = summary["tracking"]
            self.assertEqual(result["dom"]["movementPx"], 0)
            self.assertEqual(result["visual"]["movementPx"], 53)
            self.assertEqual(result["visual"]["largestJumpPx"], 51)
            self.assertEqual(result["visual"]["settlingMs"], 100)
            (root / "timeline.json").write_text(json.dumps({"diagnostics": data, "summary": {"durationSeconds": .55}}))
            report = compare(root, root, root / "comparison")
            self.assertAlmostEqual(report["before"]["touchSeconds"], .05)
            self.assertEqual(report["after"]["metrics"]["video y #title"]["jumps"], 1)
            with av.open(report["video"]) as video:
                self.assertEqual(len(list(video.decode(video=0))), 15)

    def test_missing_and_ambiguous_evidence_is_not_a_jump(self):
        strip = Image.new("L", (20, 100), 0)
        with self.assertRaises(ValueError):
            VerticalTemplate(strip, 0, 20)
        strip.paste(255, (0, 5, 20, 10))
        template = VerticalTemplate(strip, 0, 20)
        strip.paste(255, (0, 55, 20, 60))
        self.assertIsNone(template.match(strip)[0])
        points = [{"ms": ms, "dy": value} for ms, value in [(0, 0), (50, None), (100, 25)]]
        self.assertIsNone(motion(points, 0, 150)["largestJumpPx"])
        self.assertIsNone(motion(points, 0, 150)["settlingMs"])

    def test_failed_step_still_drains_in_chunks_and_releases_page_hooks(self):
        payload = json.dumps(timeline() | {"padding": "x" * 70000})
        calls = []
        async def evaluate(script, *args):
            calls.append(script)
            if script == STOP:
                return len(payload)
            if script == READ:
                return payload[args[1]:args[1]+65536]
            return True if script in (START, RELEASE) or script.startswith("url =>") else {"visible": False}

        packets = list(video_packets())
        async def stream(capture, transport):
            for packet in packets:
                capture.receive(packet, asyncio.get_running_loop().time() - .4)
            await asyncio.Event().wait()

        with tempfile.TemporaryDirectory() as tmp:
            dest = Path(tmp) / "clip"
            args = arguments(["record", "https://example.test/", "--out", str(dest), "--diagnostics",
                              "--visible", "#missing", "--timeout", "0"])
            with patch.multiple("screen_record", UserspaceRsdTunnel=MagicMock(), DeviceInfoService=MagicMock(),
                                DisplayService=MagicMock(return_value=AsyncMock()), select_display=lambda _: {"displayId": 1},
                                display_rotation=lambda _: 0, open_media_receiver=lambda *_: (MagicMock(), "address")), \
                 patch.object(VideoCapture, "read_stream", stream), self.assertRaises(TapError):
                asyncio.run(record(args, "usb", "27", AsyncMock(), evaluate))
            self.assertEqual(calls[-4:], [STOP, READ, READ, RELEASE])
            result = json.loads((dest / "timeline.json").read_text())
            self.assertNotIn("samples", result)
            self.assertEqual(result["summary"]["animationFrames"], 51)
            self.assertTrue((dest / "viewport-chart.png").exists())
