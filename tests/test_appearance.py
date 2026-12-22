import contextlib
import io
import json
import tempfile
import unittest
from pathlib import Path

import av
from PIL import Image

from test_diagnostics import timeline
from appearance import Appearance
from commands import arguments
from comparison import compare
from diagnostics import analyze


BOX = {"left": 0, "top": 0, "width": 1, "height": 1, "cssWidth": 128, "cssHeight": 128}


def samples(colors, times):
    region = Appearance(BOX)
    for color, ms in zip(colors, times, strict=True):
        image = Image.new("RGB", (64, 64), color)
        region.observe(image, ms, ms / 1000)
    return region.result([])


class AppearanceTests(unittest.TestCase):
    def test_flags_are_optional_repeatable_and_require_video(self):
        for action in ("record", "run", "trace"):
            base = [action, "https://example.test/", "--tap", "#go"]
            output = ["--out" if action == "record" else "--record", "out"]
            flags = ["--watch-appearance", "#a", "--watch-appearance", "#b", "--watch-appearance", "#a"]
            args = arguments(base + flags + output)
            self.assertTrue(args.diagnostics)
            self.assertEqual(args.watch_appearance, ["#a", "#b"])
            self.assertEqual(args.watch, ["#a", "#b"])
            self.assertFalse(args.track_visual)
            both = arguments(base + output + ["--track-visual", "#a"] + flags)
            self.assertEqual(both.watch, args.watch)
            with contextlib.redirect_stderr(io.StringIO()), self.assertRaises(SystemExit):
                arguments(base + flags)
            with contextlib.redirect_stderr(io.StringIO()), self.assertRaises(SystemExit):
                arguments(base + output + ["--watch-appearance", " "])

    def test_counts_gray_frames_at_actual_video_timestamps(self):
        result = samples(["white"] + ["#c9c9c9"] * 3 + ["white"], [0, 40, 50, 78, 91])
        stats = result["summary"]
        self.assertEqual((stats["minBrightness"], stats["maxBrightness"]), (201, 255))
        self.assertEqual((stats["flashFrames"], stats["changedFrames"]), (3, 3))
        self.assertEqual(stats["flashes"][0]["durationMs"], 51)
        self.assertEqual(stats["flashes"][0]["peakVideoSeconds"], .04)

    def test_hue_flash_is_visible_even_without_a_luminance_change(self):
        result = samples(["#ff0000", "#008200", "#ff0000"], [0, 15, 30])
        stats = result["summary"]
        self.assertLess(stats["maxBrightness"] - stats["minBrightness"], .1)
        self.assertEqual(stats["flashFrames"], 1)

    def test_interpolation_noise_and_long_changes_are_not_brief_flashes(self):
        for colors in (["white", "#cccccc", "#999999"], ["white", "#fafafa", "white"],
                       ["white", "black", "white"]):
            result = samples(colors, [0, 10, 350] if "black" in colors else [0, 10, 30])
            self.assertEqual(result["summary"]["flashFrames"], 0)
        self.assertEqual(samples(["#444444", "white", "#777777"], [0, 40, 90])["summary"]["flashFrames"], 1)
        self.assertEqual(samples(["#101010", "#070707", "#101010"], [0, 40, 90])["summary"]["flashFrames"], 1)

    def test_video_survives_node_loss_and_compares_only_aligned_frames(self):
        with tempfile.TemporaryDirectory() as tmp:
            root = Path(tmp)
            for name in ("before", "after"):
                dest = root / name
                dest.mkdir()
                data = timeline()
                for frame in data["frames"]:
                    if frame["ms"] >= 100:
                        frame["elements"] = [{"selector": "#title", "found": False}]
                with av.open(str(dest / "video.mp4"), "w") as video:
                    stream = video.add_stream("libx264", rate=40)
                    stream.width = stream.height = 128
                    for i in range(20):
                        image = Image.new("RGB", (128, 128), "white")
                        if i == 1 or name == "before" and 6 <= i <= 8:
                            image.paste("#999999", (0, 0, 128, 16))
                        frame = av.VideoFrame.from_image(image)
                        frame.pts = i
                        video.mux(stream.encode(frame))
                    video.mux(stream.encode(None))
                boxes = {"#title": BOX}
                summary = analyze(data, dest, dest, boxes if name == "before" else {}, boxes)
                if name == "before":
                    self.assertIn("error", summary["tracking"]["#title"])
                else:
                    self.assertNotIn("tracking", summary)
                stats = summary["appearance"]["#title"]
                self.assertEqual(stats["frames"], 20)
                self.assertEqual(stats["flashFrames"], 4 if name == "before" else 1)
                self.assertEqual(data["appearance"]["#title"]["points"][6]["ms"], 130)
                self.assertTrue(Path(summary["chart"]).is_file())
                summary["durationSeconds"] = .5
                (dest / "timeline.json").write_text(json.dumps({"summary": summary, "diagnostics": data}))
            result = compare(root / "before", root / "after", root / "comparison")
            row = next(row for row in result["comparison"] if row["metric"] == "flashFrames")
            self.assertEqual((row["before"], row["after"], row["delta"]), (3, 0, -3))
            self.assertIn("Possible flash frames", Path(result["table"]).read_text(encoding="utf-8"))
