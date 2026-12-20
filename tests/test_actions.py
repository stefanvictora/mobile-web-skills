import contextlib
import io
import json
import sys
import tempfile
import unittest
from pathlib import Path
from unittest.mock import AsyncMock, patch

sys.path.insert(0, str(Path(__file__).resolve().parents[1] / "mobile-safari-testing" / "scripts"))
from iphone import arguments


def cli(action, *flags):
    return arguments([action, "https://example.test/", *flags])


class Actions(unittest.IsolatedAsyncioTestCase):
    async def test_native_screen_tap_has_timing_and_overlay_but_no_dom_receipt(self):
        from sequence import Sequence
        from touch_video import contacts
        for action in ("run", "trace", "record"):
            flags = ["--out" if action == "record" else "--record", "out", "--show-touches"]
            args = cli(action, "--tap-screen", ".896", ".571", "--name", "Dismiss keyboard",
                       "--then", "--viewport", "after", "--fast", *flags)
            panel = AsyncMock()
            services = AsyncMock()
            services.__aenter__.return_value = (None, None, panel)
            seq = Sequence(args, AsyncMock(return_value={"visible": True}), None, iter(range(6)).__next__)
            with patch("sequence.touch_services", return_value=services):
                await seq.execute(None)
            panel.tap.assert_awaited_once_with(.896, .571)
            tap = seq.results[0]
            self.assertEqual((tap["type"], tap["name"], tap["startSeconds"], tap["endSeconds"]),
                             ("tap-screen", "Dismiss keyboard", 1, 2))
            self.assertTrue(tap["dispatched"])
            self.assertNotIn("receipt", tap)
            self.assertEqual(list(contacts(seq.results)), [(1, 1, 2, [[.896, .571, .896, .571]])])

    async def test_screen_tap_checks_tab_and_never_retries_uncertain_dispatch(self):
        from sequence import Sequence
        from selector_tap import TapError
        args = cli("run", "--tap-screen", "0", "1")
        for visible in (False, True):
            seq = Sequence(args, AsyncMock(return_value={"visible": visible}), None, lambda: 1)
            panel = AsyncMock()
            panel.tap.side_effect = TimeoutError()
            with self.assertRaises(TapError) as error:
                await seq.play((None, None, panel), {})
            self.assertIs(error.exception.details["dispatched"], None if visible else False)
            self.assertEqual(panel.tap.await_count, int(visible))

    def test_screen_tap_bounds_and_scenario(self):
        for values in (["1"], ["1", "2"], ["-1", "0"], ["nan", "0"], ["0", "inf"],
                       ["0", "0", "--selector", "#x"], ["0", "0", "--count", "2"]):
            with contextlib.redirect_stderr(io.StringIO()), self.assertRaises(SystemExit):
                cli("run", "--tap-screen", *values)
        with tempfile.TemporaryDirectory() as tmp:
            path = Path(tmp) / "scenario.json"
            for value in (None, [True, 1], [.2], [1, 2], "0 1"):
                path.write_text(json.dumps({"steps": [{"tap-screen": value}]}))
                with contextlib.redirect_stderr(io.StringIO()), self.assertRaises(SystemExit):
                    cli("run", "--scenario", str(path))
            path.write_text('{"steps":[{"tap-screen":[0.896,0.571],"name":"Done"}]}')
            self.assertEqual(cli("run", "--scenario", str(path)).steps,
                             cli("run", "--tap-screen", ".896", ".571", "--name", "Done").steps)

    async def test_doctor_only_checks_the_requested_tab_and_never_opens_it(self):
        import iphone
        inspector = AsyncMock()
        pages = [object()]
        with patch.object(iphone, "safari_pages", return_value=pages), patch.object(
                iphone, "visible_match", side_effect=[pages[0], None]) as match:
            report = await iphone.device_report(inspector, "27.1", False, arguments(["doctor"]).url)
            self.assertEqual(report["safariPages"], 1)
            self.assertEqual(report["capabilities"]["nativeInput"], "unavailable")
            self.assertEqual(report["capabilities"]["foregroundTab"], "untested")
            match.assert_not_awaited()
            url = arguments(["doctor", "https://example.test"]).url
            for expected in ("available", "unavailable"):
                report = await iphone.device_report(inspector, "27.1", True, url)
                self.assertEqual(report["capabilities"]["foregroundTab"], expected)
                self.assertEqual(report["capabilities"]["recording"], "untested")
                match.assert_awaited_with(inspector, pages, "https://example.test/")
            inspector.open_app.assert_not_called()

    async def test_measure_and_inspect_mid_flow_without_native_services(self):
        from sequence import STATE, run_steps
        plan = cli("run", "--viewport", "before", "--watch", "#panel", "--then",
                   "--inspect", "#form", "--limit", "3", "--then", "--viewport", "after")
        measure = AsyncMock(side_effect=[{"visible": True, "scroll": {"y": y}} for y in (0, 40, 50)])
        evaluate = AsyncMock(return_value={"total": 4, "truncated": True, "elements": []})
        result = await run_steps(plan, None, measure, evaluate)
        evaluate.assert_awaited_once_with(STATE, plan.url, "#form", 3)
        before, controls, after = result["steps"]
        self.assertEqual((before["label"], before["viewport"]["scroll"]["y"]), ("before", 0))
        self.assertTrue(controls["truncated"])
        self.assertEqual(after["viewport"]["scroll"]["y"], 40)
        self.assertEqual(result["after"]["scroll"]["y"], 50)
        self.assertFalse(any(step["dispatched"] for step in result["steps"]))

    async def test_observations_stop_if_the_tab_or_scope_changed(self):
        from sequence import run_steps
        from selector_tap import TapError
        for flags, code in ((["--viewport", "before"], "tab_changed"), (["--inspect", "#a"], "selector_count")):
            plan = cli("run", *flags, "--then", "--inspect", "html")
            evaluate = AsyncMock(return_value={"error": code, "message": "Unavailable"})
            with self.assertRaises(TapError) as error:
                await run_steps(plan, None, AsyncMock(return_value={"visible": False}), evaluate)
            details = error.exception.details
            self.assertEqual((details["error"], details["step"], details["dispatched"]), (code, 1, False))
            self.assertLessEqual(evaluate.await_count, 1)

    def test_viewport_pinch_and_observations_match_json_and_inline(self):
        plan = cli("record", "--out", "clip", "--pinch", "out", "--factor", "1.5", "--then",
                   "--viewport", "zoomed", "--then", "--inspect", "html", "--limit", "5")
        self.assertIsNone(plan.steps[0].selector)
        self.assertTrue(plan.steps[0].touch)
        with tempfile.TemporaryDirectory() as work:
            path = Path(work) / "actions.json"
            path.write_text(json.dumps({"steps": [{"pinch": "out", "factor": 1.5}, {"viewport": "zoomed"},
                                                  {"inspect": "html", "limit": 5}]}))
            self.assertEqual(plan.steps, cli("trace", "--scenario", str(path)).steps)

    async def test_unconfirmed_text_does_not_continue_typing(self):
        from native_keys import send_keys
        from selector_tap import TapError
        step, = cli("type", "--selector", "#field", "--text", "ab").steps
        reports = []

        class Keyboard:
            async def send_keyboard(self, service_id, usages):
                reports.append(tuple(usages))

        async def missing(index):
            return False

        with self.assertRaises(TapError) as error:
            await send_keys(Keyboard(), 42, step, confirm=missing)
        self.assertEqual(error.exception.details["confirmedKeys"], 0)
        self.assertTrue(error.exception.details["dispatched"])
        self.assertEqual(reports, [(4,), ()])

    async def test_standalone_wait_works_without_a_touch_session_or_sequence_options(self):
        from sequence import run_steps
        plan = cli("wait", "--hidden", "#loader")

        async def sample(*args):
            return {"visible": False} if args else {"visible": True}

        result = await run_steps(plan, None, sample, sample)
        self.assertEqual(result["completedSteps"], 1)
        self.assertEqual(result["steps"][0]["type"], "hidden")

    def test_json_duplicate_keys_cannot_silently_change_the_requested_target(self):
        with tempfile.TemporaryDirectory() as work:
            path = Path(work) / "actions.json"
            path.write_text('{"steps":[{"tap":"#save","tap":"#delete"}]}')
            with contextlib.redirect_stderr(io.StringIO()), self.assertRaises(SystemExit):
                cli("run", "--scenario", str(path))

    async def test_native_burst_aborts_if_the_target_disappears_after_one_press(self):
        from selector_tap import send_taps, TapError
        step, = cli("tap", "--selector", "#open", "--count", "3", "--interval", "0").steps
        touches = []

        class Panel:
            async def tap(self, *point):
                touches.append(point)

        async def removed():
            raise TapError("selector_count", "No target", count=0)

        with self.assertRaises(TapError) as error:
            await send_taps(Panel(), step, (.4, .6), removed)
        self.assertEqual(touches, [(.4, .6)])
        self.assertTrue(error.exception.details["dispatched"])
        self.assertEqual(error.exception.details["completedTaps"], 1)

    def test_bad_sequences_fail_before_input_instead_of_overwriting_an_action(self):
        for flags in [
            ["--viewport", " "],
            ["--inspect", "html", "--limit", "0"],
            ["--inspect", "html", "--limit", "501"],
            ["--inspect", ""],
            ["--tap", "#a", "--limit", "3"],
            ["--tap", "#a", "--tap", "#b"],
            ["--tap", "#a", "--then", "--drag", "#b"],
            ["--tap", "#a", "--then", "--type", "ü", "--selector", "#field"],
            ["--double-tap", "#a", "--interval", "nan"],
            ["--tap", "#a", "--then", "--visible", "#a", "--timeout", "-1"],
            ["--tap", "#a", "--seconds", "2"],
        ]:
            with self.subTest(flags=flags), contextlib.redirect_stderr(io.StringIO()), self.assertRaises(SystemExit):
                cli("run", *flags)

    async def test_repeat_reloads_between_runs_and_keeps_failures_in_the_summary(self):
        from sequence import run_plan
        from selector_tap import TapError
        plan = cli("run", "--visible", "#done", "--timeout", "0", "--repeat", "3")
        states = iter([True, False, True])
        resets = []

        async def sample(*args):
            return {"visible": next(states)} if args else {}

        async def reset():
            resets.append(True)

        with self.assertRaises(TapError) as error:
            await run_plan(plan, None, "27", sample, sample, reset)
        report = error.exception.details
        self.assertEqual((report["passed"], report["failed"], len(resets)), (2, 1, 2))
        self.assertEqual(report["runs"][1]["error"], "assertion_failed")

    async def test_trace_returns_page_events_even_when_an_assertion_fails(self):
        from sequence import run_steps
        from selector_tap import TapError
        plan = cli("trace", "--visible", "#done", "--timeout", "0", "--events")

        async def page(script, url, *args):
            if args[-1] == "start":
                return True
            if args[-1] == "stop":
                return {"events": [{"type": "pointercancel", "ms": 42}], "dropped": 0}
            return {"visible": False}

        with self.assertRaises(TapError) as error:
            await run_steps(plan, None, None, page)
        self.assertEqual(error.exception.details["trace"]["events"][0]["type"], "pointercancel")

    async def test_native_type_and_key_release_shift_and_do_not_echo_input(self):
        plan = cli("run", "--type", "Ab", "--selector", "#field", "--then", "--key", "Backspace")
        from native_keys import send_keys
        reports = []

        class Keyboard:
            async def send_keyboard(self, service_id, usages):
                reports.append(tuple(usages))

        for step in plan.steps:
            report = await send_keys(Keyboard(), 42, step)
            self.assertNotIn("Ab", json.dumps(report))
        self.assertEqual(reports, [(225,), (225, 4), (), (5,), (), (42,), ()])
        self.assertEqual(cli("type", "--selector", "#field", "--text", "Ab").steps[0], plan.steps[0])

    def test_interactive_inspection_allows_scoping_and_bounded_output(self):
        plan = cli("inspect", "--interactive", "--selector", "#checkout", "--limit", "12")
        self.assertEqual((plan.selector, plan.limit), ("#checkout", 12))

    async def test_assertion_fails_before_input_with_the_last_observed_state(self):
        from sequence import run_steps
        from selector_tap import TapError
        args = cli("run", "--visible", "#panel", "--timeout", "0")

        async def sample(*args):
            return {"visible": False, "found": False}

        with self.assertRaises(TapError) as error:
            await run_steps(args, None, sample, sample)
        details = error.exception.details
        self.assertEqual((details["error"], details["step"], details["dispatched"]), ("assertion_failed", 1, False))
        self.assertFalse(details["state"]["found"])

    async def test_wait_stable_needs_motion_to_stop_and_reports_failure_state(self):
        from sequence import wait_for_target
        step, = cli("wait", "--stable", "#panel", "--timeout", "1").steps
        positions = iter([1, 2, 3, 3, 3, 3, 3, 3])

        async def sample(*args):
            return {"visible": True, "rect": [next(positions), 0, 100, 50]}

        observed = await wait_for_target(step, "https://example.test/", sample)
        self.assertEqual(observed["state"]["rect"][0], 3)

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
            path.write_text(json.dumps({"steps": [{"tap": "#a"}, {"wait": .15}, {"double-tap": "#b"}]}))
            other = cli("run", "--scenario", str(path))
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
