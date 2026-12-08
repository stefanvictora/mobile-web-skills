import re
import struct
import sys
import tempfile
import unittest
from pathlib import Path

import av
from PIL import Image

sys.path.insert(0, str(Path(__file__).resolve().parents[1] / "mobile-safari-testing" / "scripts"))
from screen_record import CLOCK, VideoCapture, write_mp4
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
