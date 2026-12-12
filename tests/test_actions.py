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
    def test_flick_and_two_finger_tap_use_short_distinct_gestures(self):
        plan = cli("run", "--flick", "up", "--selector", "#list", "--then", "--two-finger-tap", "#map")
        self.assertEqual([(s.kind, s.direction, s.duration) for s in plan.steps],
                         [("flick", "up", .1), ("two-finger-tap", "in", .05)])
        self.assertEqual(cli("two-finger-tap", "--selector", "#map").steps[0], plan.steps[1])

    async def test_drag_holds_then_moves_one_continuous_contact_to_destination(self):
        step, = cli("drag", "--from", "#a", "--to", "#b", "--hold", ".01", "--duration", ".02").steps
        from selector_tap import send_drag
        from pymobiledevice3.remote.core_device.hid_service import DIGITIZER_EVENT_START, DIGITIZER_EVENT_END
        events = []

        class Panel:
            async def send_digitizer(self, x, y, event):
                events.append((event, x, y))

        await send_drag(Panel(), step, (.1, .2), (.7, .8))
        self.assertEqual(events[0], (DIGITIZER_EVENT_START, .1, .2))
        self.assertEqual(events[-1], (DIGITIZER_EVENT_END, .7, .8))
        self.assertTrue(any(.1 < x < .7 for _, x, y in events))
        self.assertEqual(sum(event == DIGITIZER_EVENT_START for event, x, y in events), 1)

    def test_fast_targets_are_explicit_and_opt_in(self):
        plan = cli("run", "--fast", "--tap", "#first", "--then", "--tap", "#second")
        self.assertTrue(plan.fast)
        self.assertFalse(cli("run", "--tap", "#first").fast)

    def test_run_inline_and_json_have_the_same_steps_with_optional_video(self):
        plan = cli("run", "--tap", "#a", "--then", "--wait", ".15", "--then",
                   "--double-tap", "#b", "--record", "clip")
        self.assertEqual(plan.out, Path("clip"))
        self.assertEqual(plan.steps[1].duration, .15)
        with tempfile.TemporaryDirectory() as work:
            path = Path(work) / "actions.json"
            path.write_text(json.dumps([{"tap": "#a"}, {"wait": .15}, {"double-tap": "#b"}]))
            other = cli("run", "--steps", str(path))
            self.assertIsNone(other.out)
            self.assertEqual(plan.steps, other.steps)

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
