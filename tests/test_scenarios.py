import contextlib
import io
import json
import sys
import tempfile
import unittest
from pathlib import Path
from unittest.mock import AsyncMock, patch

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT / "mobile-safari-testing" / "scripts"))
import iphone
from selector_tap import TapError
from sequence import run_plan, run_steps


def plan(*flags):
    return iphone.arguments(["run", "https://example.test/", *map(str, flags)])


class ScenarioTests(unittest.IsolatedAsyncioTestCase):
    async def test_session_keeps_one_tunnel_for_separate_commands_on_the_same_tab(self):
        requests = ['["viewport","--watch","#plus"]', '["run","--tap","#editor"]',
                    '["record","--out","clip","--tap","#done"]', '[]']
        output = io.StringIO()
        with patch("sys.stdin", io.StringIO("\n".join(requests))), contextlib.redirect_stdout(output), \
                patch("iphone.UserspaceRsdTunnel") as tunnel, patch("iphone.on_tab", return_value={}) as execute:
            async with contextlib.AsyncExitStack() as stack:
                report = await iphone.session("https://example.test/", "usb", "27", True, None, stack)
            self.assertEqual(report["completedCommands"], 3)
            tunnel.assert_called_once()
            tunnel.return_value.__aexit__.assert_awaited_once()
            calls = execute.await_args_list
            self.assertIsNone(calls[0].args[-1])
            self.assertIs(calls[1].args[-1], calls[2].args[-1])
            self.assertEqual(calls[2].args[0].url, "https://example.test/")
            self.assertEqual([json.loads(line).get("command") for line in output.getvalue().splitlines()],
                             [None, 1, 2, 3])

    async def test_session_stops_before_queued_input_on_failure(self):
        requests = '["run","--visible","#panel"]\n["run","--tap","#delete"]'
        with patch("sys.stdin", io.StringIO(requests)), contextlib.redirect_stdout(io.StringIO()), \
                patch("iphone.on_tab", side_effect=TapError("missing", "no panel")) as execute:
            async with contextlib.AsyncExitStack() as stack:
                with self.assertRaises(TapError):
                    await iphone.session("https://example.test/", "usb", "27", True, None, stack)
            execute.assert_awaited_once()

    async def test_examples_from_help_are_executable_offline(self):
        for action in ("run", "record", "trace"):
            output = io.StringIO()
            with contextlib.redirect_stdout(output), self.assertRaises(SystemExit) as exit:
                iphone.arguments([action, "--help"])
            self.assertEqual(exit.exception.code, 0)
            text = output.getvalue()
            example, _ = json.JSONDecoder().raw_decode(text[text.index('  {\n'):].lstrip())
            with tempfile.TemporaryDirectory() as tmp:
                path = Path(tmp) / "demo.json"
                path.write_text(json.dumps(example))
                args = plan("--scenario", path, "--check", "--watch", "#dialog", "--watch", "#other")
                with patch.object(iphone, "list_devices") as devices:
                    report = await iphone.run(args)
                    devices.assert_not_called()
                self.assertEqual(report["scenario"], "Open dialog")
                self.assertEqual(report["watch"], ["#dialog", "#other"])
                self.assertEqual(report["steps"][-1], {"type": "screenshot", "name": "Dialog visible"})
                self.assertEqual(list(Path(tmp).iterdir()), [path])

    async def test_keyboard_example_and_check_do_not_print_typed_values(self):
        args = plan("--scenario", ROOT / "examples/keyboard.json", "--check")
        self.assertEqual(args.steps[4].name, "Dismiss keyboard")
        self.assertEqual(args.watch, ["#panel", "#message"])
        check = plan("--type", "private", "--selector", "#field", "--check")
        self.assertNotIn("private", json.dumps(await iphone.run(check)))

    def test_invalid_scenarios_fail_at_parse_time(self):
        with tempfile.TemporaryDirectory() as tmp:
            path = Path(tmp) / "demo.json"
            for value in ({"steps": []}, {"steps": [{"tap": "#a"}], "url": "https://other.test"},
                          {"steps": [{"tap": "#a"}], "watch": "#a"}, {"name": 3, "steps": [{"wait": 1}]},
                          [{"tap": "#save"}], {}, {"steps": "invalid"},
                          {"steps": [{"name": "same", "wait": 1}, {"name": "same", "wait": 2}]},
                          {"steps": [{"name": "bad\nname", "wait": 2}]},
                          {"steps": [{"screenshot": ""}]}, {"steps": [{"wait": "2"}]}):
                path.write_text(json.dumps(value))
                with self.subTest(value=value), contextlib.redirect_stderr(io.StringIO()), self.assertRaises(SystemExit):
                    plan("--scenario", path, "--check")
            path.write_text('{"steps":[{"tap":"#save"}]}')
            for flags in (("--scenario", path, "--scenario", path), ("--scenario", path, "--tap", "#other"),
                          ("--screenshot", "abc"), ("--tap", "#x", "--show-touches"),
                          ("--wait", "1", "--record", "folder", "--show-touches")):
                with self.subTest(flags=flags), contextlib.redirect_stderr(io.StringIO()), self.assertRaises(SystemExit):
                    plan(*flags)

    async def test_name_is_present_on_success_and_failure(self):
        args = plan("--viewport", "start", "--name", "Before", "--then",
                    "--focused", "#input", "--timeout", "0", "--name", "Focus field")
        with self.assertRaises(TapError) as error:
            await run_steps(args, None, AsyncMock(return_value={"visible": True}), AsyncMock(return_value={"focused": False}))
        details = error.exception.details
        self.assertEqual(details["steps"][0]["name"], "Before")
        self.assertEqual((details["step"], details["name"]), (2, "Focus field"))

    async def test_checkpoint_output_is_isolated_across_repeats_and_labels_are_never_paths(self):
        with tempfile.TemporaryDirectory() as tmp:
            out = Path(tmp) / "shots"
            args = plan("--screenshot", "../outside", "--screenshots", out, "--repeat", 2)
            capture = AsyncMock(return_value={"kind": "device"})
            measure = AsyncMock(return_value={"visible": True})
            report = await run_plan(args, None, "27", measure, None, AsyncMock(), capture)
            self.assertEqual(report["passed"], 2)
            self.assertEqual([c.args[0] for c in capture.await_args_list],
                             [out / f"run-{n:03}" / "step-001.png" for n in (1, 2)])
            with self.assertRaises(FileExistsError):
                await run_plan(args, None, "27", measure, None, AsyncMock(), capture)
            self.assertEqual(capture.await_count, 2)
