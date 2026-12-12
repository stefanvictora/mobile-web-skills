import contextlib
import io
import json
import sys
import tempfile
import unittest
from pathlib import Path
from unittest.mock import patch

sys.path.insert(0, str(Path(__file__).resolve().parents[1] / "mobile-safari-testing" / "scripts"))
from iphone import arguments


def cli(action, *flags):
    with patch.object(sys, "argv", ["iphone.py", action, "https://example.test/", *flags]):
        return arguments()


class Actions(unittest.IsolatedAsyncioTestCase):
    def test_double_and_rapid_taps_share_recording_options(self):
        plan = cli("record", "--double-tap", "#a", "--then", "--tap", "#b",
                   "--count", "4", "--interval", ".08", "--out", "clip")
        self.assertEqual([(s.count, s.interval) for s in plan.steps], [(2, .1), (4, .08)])
        self.assertEqual(cli("double-tap", "--selector", "#a").steps[0], plan.steps[0])

    def test_long_press_in_a_recording_keeps_its_own_hold_time(self):
        plan = cli("record", "--long-press", "#message", "--duration", ".8",
                   "--then", "--tap", "#copy", "--out", "clip")
        self.assertEqual([(s.kind, s.selector, s.hold) for s in plan.steps],
                         [("long-press", "#message", .8), ("tap", "#copy", .05)])
