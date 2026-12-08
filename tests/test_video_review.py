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
from video_review import inspect_clip, review_file, transition_frames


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
