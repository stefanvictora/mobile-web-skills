import asyncio
import contextlib
import io
import json
import re
import struct
import sys
import tempfile
import unittest
from pathlib import Path
from types import SimpleNamespace
from unittest.mock import AsyncMock, MagicMock, patch

import av
from PIL import Image

sys.path.insert(0, str(Path(__file__).resolve().parents[1] / "mobile-safari-testing" / "scripts"))
from iphone import arguments
from screen_record import CLOCK, VideoCapture, record, write_mp4
from selector_tap import TapError
from video_review import inspect_clip, review_file, review_video, scenario_frames, transition_frames
from touch_video import contacts


def video_packets():
    encoder = av.CodecContext.create("libx265", "w")
    encoder.width, encoder.height, encoder.pix_fmt = 96, 160, "yuv420p"
    encoder.time_base = CLOCK
    encoder.options = {"preset": "ultrafast", "tune": "zerolatency",
                       "x265-params": "log-level=error:bframes=0:pools=none"}
    packets = []
    for i, t in enumerate((0, 1200, 2400, 9600)):
        image = Image.new("RGB", (96, 160), "white")
        image.paste("#6040a0", (0, 130 - 20*i, 96, 160))
        frame = av.VideoFrame.from_image(image)
        frame.pts, frame.time_base = t, CLOCK
        packets.extend(encoder.encode(frame))
    packets.extend(encoder.encode(None))
    seq = 65534
    for pkt in packets:
        nals = [n for n in re.split(b"\x00\x00(?:\x00)?\x01", bytes(pkt)) if n]
        for i, nal in enumerate(nals):
            marker = int(i == len(nals) - 1) << 7
            yield struct.pack("!BBHII", 128, marker | 96, seq % 65536,
                              (0xfffffe00 + pkt.pts) % 2**32, 99) + nal
            seq += 1


class VideoTests(unittest.TestCase):
    def test_partial_recording_keeps_checkpoint_and_failed_step_for_offline_review(self):
        packets = list(video_packets())

        async def stream(capture, transport):
            first = asyncio.get_running_loop().time() - .4
            for packet in packets:
                capture.receive(packet, first)
            await asyncio.Event().wait()

        with tempfile.TemporaryDirectory() as tmp:
            dest = Path(tmp) / "clip"
            args = arguments(["record", "https://example.test/", "--out", str(dest),
                              "--screenshot", "Before", "--then", "--visible", "#missing",
                              "--timeout", "0", "--name", "Find panel"])
            with patch.multiple("screen_record", UserspaceRsdTunnel=MagicMock(), DeviceInfoService=MagicMock(),
                                DisplayService=MagicMock(return_value=AsyncMock()), select_display=lambda _: {"displayId": 1},
                                display_rotation=lambda _: 0, open_media_receiver=lambda *_: (MagicMock(), "address")), \
                 patch.object(VideoCapture, "read_stream", stream):
                measure = AsyncMock(return_value={"visible": True, "visual": {}, "elements": []})
                with self.assertRaises(TapError) as error:
                    asyncio.run(record(args, "usb", "27", measure, AsyncMock(return_value={"visible": False})))
            self.assertEqual(error.exception.details["name"], "Find panel")
            timeline = json.loads((dest / "timeline.json").read_text())
            self.assertEqual(timeline["summary"]["namedSteps"], ["Before", "Find panel"])
            self.assertTrue(Path(timeline["summary"]["screenshots"][0]["path"]).exists())
            result = review_file(dest, dest.parent / "review", 0, None, step="Find panel")
            self.assertEqual(result["sheetFrames"][-1]["name"], "Find panel")

    def test_review_named_step_checkpoint_and_touch_overlay_preserve_original(self):
        capture = VideoCapture()
        for packet in video_packets():
            capture.receive(packet, 10.0)
        with tempfile.TemporaryDirectory() as tmp:
            root = Path(tmp).resolve()
            source = root / "video.mp4"
            write_mp4(source, capture, 90, .6)
            original = source.read_bytes()
            steps = [
                {"type": "tap", "name": "Dismiss", "startSeconds": .2, "endSeconds": .24,
                 "panelPaths": [[.5, .5, .5, .5]]},
                {"type": "screenshot", "name": "After", "startSeconds": .45, "endSeconds": .46},
            ]
            summary = review_video(source, root, steps=steps, destination=root)
            self.assertIn("After", [f.get("name") for f in summary["sheetFrames"]])
            shot = steps[1]["screenshot"]
            self.assertEqual((shot["index"], shot["width"], shot["height"]), (3, 160, 96))
            self.assertTrue(Path(shot["preview"]["path"]).exists())
            (root / "timeline.json").write_text(json.dumps({"gestures": steps, "video": "unused.mp4"}))
            report = review_file(root, root / "detail", 0, None, step="Dismiss", show_touches=True)
            self.assertEqual(source.read_bytes(), original)
            self.assertTrue(all(f["name"] == "Dismiss" for f in report["sheetFrames"]))
            with av.open(report["touches"]) as movie:
                frames = list(movie.decode(video=0))
                self.assertEqual(len(frames), 18)
                self.assertEqual(frames[0].rotation, -90)
                red, _, blue = frames[7].to_image().getpixel((48, 80))
                self.assertGreater(blue - red, 45)
            with self.assertRaisesRegex(ValueError, "Dismiss"):
                review_file(root, root / "bad", 0, None, step="missing")
            self.assertFalse((root / "bad").exists())

    def test_touch_intervals_include_repeated_taps_and_drag_hold(self):
        steps = [{"type": "double-tap", "input": "native-panel-tap", "point": [.2, .4],
                  "startSeconds": 1, "endSeconds": 1.3, "tapStartSeconds": [0, .2]},
                 {"type": "drag", "hold": .5, "startSeconds": 2, "endSeconds": 3,
                  "panelPaths": [[0, 0, 1, 1]]}]
        first, second, drag = contacts(steps)
        self.assertEqual(first[-1], [[.2, .4, .2, .4]])
        self.assertEqual(second[0], 1.2)
        self.assertEqual(drag[1], 2.5)

    def test_interrupted_stream_publishes_only_a_decodable_prefix(self):
        packets = list(video_packets())
        for has_frames in (False, True):
            with self.subTest(has_frames=has_frames), tempfile.TemporaryDirectory() as work:
                dest = Path(work) / "clip"
                args = SimpleNamespace(steps=(), out=dest, url="https://example.test/", seconds=.25)

                async def disconnect(capture, transport):
                    if has_frames:
                        first = asyncio.get_running_loop().time() - .4
                        for packet in packets:
                            capture.receive(packet, first)
                    raise OSError("USB disconnected")

                with patch.multiple("screen_record", UserspaceRsdTunnel=MagicMock(), DeviceInfoService=MagicMock(),
                                    DisplayService=MagicMock(return_value=AsyncMock()), select_display=lambda _: {"displayId": 1},
                                    display_rotation=lambda _: 0, open_media_receiver=lambda *_: (MagicMock(), "address")), \
                     patch.object(VideoCapture, "read_stream", disconnect):
                    measure = AsyncMock(return_value={"visible": True, "visual": {}, "elements": []})
                    error_type = TapError if has_frames else OSError
                    with self.assertRaisesRegex(error_type, "USB disconnected") as error:
                        asyncio.run(record(args, "usb", "27", measure, None))
                if has_frames:
                    detail = error.exception.details
                    timeline = json.loads(Path(detail["timeline"]).read_text())
                    self.assertEqual(timeline["failure"]["message"], "USB disconnected")
                    self.assertEqual((timeline["status"], timeline["summary"]["frames"]), ("partial", 4))
                    self.assertEqual(len(inspect_clip(Path(detail["video"]), False)[0]), 4)
                else:
                    self.assertFalse(dest.exists())

    def test_record_accepts_one_gesture_and_its_options(self):
        base = ["iphone.py", "record", "https://example.test/", "--out", "clip"]
        for flags in ([], ["--tap", "#field"], ["--swipe", "left", "--selector", "#list"],
                      ["--pinch", "in", "--selector", "#map", "--axis", "vertical", "--factor", "1.5"]):
            with self.subTest(flags=flags), patch.object(sys, "argv", base + flags):
                args = arguments()
                self.assertEqual(len(args.steps), int(bool(flags)))
                if args.steps:
                    self.assertEqual(args.steps[0].duration, .3)
                    self.assertEqual(args.steps[0].direction, args.swipe or args.pinch)
        for flags in (["--swipe", "up"], ["--selector", "#map"], ["--tap", "#a", "--swipe", "left"],
                      ["--pinch", "in", "--selector", " "], ["--pinch", "out", "--selector", "#m", "--factor", "1"],
                      ["--swipe", "up", "--selector", "#a", "--axis", "vertical"], ["--duration", ".5"],
                      ["--then", "--tap", "#a"], ["--tap", "#a", "--then"], ["--tap", "#a", "--then", "--swipe", "left"]):
            with self.subTest(flags=flags), patch.object(sys, "argv", base + flags):
                with contextlib.redirect_stderr(io.StringIO()), self.assertRaises(SystemExit) as error:
                    arguments()
                self.assertEqual(error.exception.code, 2)

    def test_then_keeps_step_options_local_and_recording_options_global(self):
        argv = ["iphone.py", "record", "https://example.test/", "--pinch", "in", "--selector", ".map",
                "--factor", "1.5", "--duration", "1.2", "--watch", ".tile", "--then", "--tap", "#next",
                "--seconds", "2", "--then", "--pinch", "out", "--selector", ".photo", "--out", "clip"]
        with patch.object(sys, "argv", argv):
            args = arguments()
        self.assertEqual([(s.kind, s.selector, s.factor, s.duration) for s in args.steps],
                         [("pinch", ".map", 1.5, 1.2), ("tap", "#next", None, .3), ("pinch", ".photo", 2, .3)])
        self.assertEqual((args.watch, args.seconds, args.out), ([".tile"], 2, Path("clip")))

    def test_frame_sheet_includes_motion_near_end_of_long_gesture(self):
        times = [0, .2, .5, 1, 2.5, 3.2, 4]
        changes = [0, 0, 12, 0, 50, 20, 0]
        self.assertIn(4, transition_frames(times, changes, .2, 3.2))

    def test_waits_and_measurements_leave_room_for_the_delayed_layout_jump(self):
        times = [i / 100 for i in range(400)]
        changes = [0] * len(times)
        changes[45:52] = changes[235:242] = [100, 800, 90, 75, 50, 30, 20]
        changes[263] = 2  # A blinking caret during the pause.
        changes[280] = 120
        taps = [{"startSeconds": at, "endSeconds": at + .07, "dispatched": True} for at in (.25, 2.15)]
        observation = {"dispatched": False, "startSeconds": 2.23, "endSeconds": 3.48}
        steps = [*taps, {**observation, "type": "wait"}, {**observation, "type": "viewport"}]
        selected = scenario_frames(times, changes, steps, None)
        self.assertEqual(selected, scenario_frames(times, changes, taps, None))
        self.assertLessEqual(len(selected), 12)
        self.assertTrue({279, 280}.issubset(selected))
        self.assertTrue(any(45 <= i <= 51 for i in selected))
        self.assertTrue(any(235 <= i <= 241 for i in selected))

    def test_many_inputs_still_show_motion_and_the_failure_frame(self):
        times = [i / 10 for i in range(180)]
        changes = [0] * len(times)
        steps = []
        for i in range(16):
            steps.append({"startSeconds": i + .2, "endSeconds": i + .3, "dispatched": True})
            changes[10*i + 5] = 900
        for count in (6, 9, 16):
            selected = scenario_frames(times, changes, steps[:count], {"error": "wait_timeout"})
            self.assertLessEqual(len(selected), 12)
            self.assertEqual(selected[-1], len(times) - 1)
            self.assertIn(5, selected)
            self.assertIn(10 * (count - 1) + 5, selected)

    def test_device_packets_to_variable_rate_mp4_and_rotated_sheet(self):
        capture = VideoCapture()
        for pkt in video_packets():
            capture.receive(pkt, 10.0)
        self.assertTrue(capture.ready.is_set())
        with tempfile.TemporaryDirectory() as tmp:
            path = Path(tmp) / "keyboard.mp4"
            write_mp4(path, capture, 90, .7)
            times, duration, changes = inspect_clip(path, score_motion=True)
            self.assertEqual(len(times), 4)
            for t, expected in zip(times, (0, .05, .1, .4)):
                self.assertAlmostEqual(t, expected, places=3)
            self.assertAlmostEqual(duration, .7, places=3)
            self.assertEqual(transition_frames(times, changes, .05), [0, 1, 2, 3])
            dest = Path(tmp) / "review"
            report = review_file(path, dest, .05, .08)
            self.assertEqual([frame["index"] for frame in report["sheetFrames"]], [1, 2])
            with Image.open(report["sheet"]) as sheet:
                self.assertEqual(sheet.size, (320, 120))
            self.assertTrue(Path(report["timeline"]).is_file())
            with self.assertRaises(ValueError):
                review_file(path, dest, 0, None)

    def test_explicit_start_zero_overrides_automatic_selection_for_a_recording(self):
        capture = VideoCapture()
        for packet in video_packets():
            capture.receive(packet, 10.0)
        with tempfile.TemporaryDirectory() as tmp:
            folder = Path(tmp)
            write_mp4(folder / "video.mp4", capture, 0, .7)
            (folder / "timeline.json").write_text(json.dumps({"gestures": [
                {"type": "tap", "dispatched": True, "startSeconds": .51, "endSeconds": .55}
            ]}))
            for name, flags, expected in (("auto", [], [3]), ("full", ["--start", "0"], [0, 1, 2, 3])):
                args = arguments(["review", tmp, "--out", str(folder / name), *flags])
                report = review_file(args.video, args.out, args.start, args.seconds)
                self.assertEqual([frame["index"] for frame in report["sheetFrames"]], expected)

    def test_packet_gap_aborts_and_invalid_clip_is_not_published(self):
        capture = VideoCapture()
        packets = iter(video_packets())
        capture.receive(next(packets), 0)
        next(packets)
        with self.assertRaisesRegex(ValueError, "packets were lost"):
            capture.receive(next(packets), .1)
        with tempfile.TemporaryDirectory() as tmp:
            dest = Path(tmp) / "review"
            with self.assertRaises(FileNotFoundError):
                review_file(Path(tmp) / "missing.mov", dest, 0, None)
            self.assertFalse(dest.exists())
