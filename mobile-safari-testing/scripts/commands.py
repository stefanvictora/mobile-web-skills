"""Open and test a web app in regular Safari on a USB-connected iPhone or iPad."""

import argparse
import json
import math
import os
from dataclasses import dataclass, replace
from pathlib import Path
from urllib.parse import urlsplit, urlunsplit

from native_keys import KEYS, hid
from swipe import PATHS as SWIPE_PATHS


def parse_url(value):
    p = urlsplit(value)
    if p.scheme not in ("http", "https") or not p.hostname:
        raise argparse.ArgumentTypeError("Use an http(s) URL reachable from the phone.")
    return urlunsplit((p.scheme, p.netloc, p.path or "/", p.query, p.fragment))


def duration_seconds(value):
    number = float(value)
    if not 0 < number <= 12:
        raise argparse.ArgumentTypeError("--duration must be greater than zero and at most 12 seconds")
    return number


def pinch_factor(value):
    number = float(value)
    if not math.isfinite(number) or number <= 1:
        raise argparse.ArgumentTypeError("--factor must be finite and greater than 1")
    return number


@dataclass(frozen=True)
class Step:
    kind: str
    selector: str | None
    direction: str | None
    duration: float
    factor: float | None
    axis: str | None
    hold: float = .05
    count: int = 1
    interval: float = .1
    to: str | None = None
    value: str | None = None
    limit: int | None = None
    name: str | None = None
    point: tuple[float, float] | None = None

    @property
    def condition(self):
        return self.kind in CONDITIONS

    @property
    def touch(self):
        return not self.condition and self.kind not in ("wait", "type", "key", "inspect", "viewport", "screenshot")

    @property
    def native(self):
        return self.touch or self.kind in ("type", "key")


def tap_options(parser, kind, args, prefix=""):
    if args.count is not None and (kind != "tap" or not 1 <= args.count <= 100):
        parser.error(prefix + "--count requires tap and a value from 1 to 100")
    count = 2 if kind == "double-tap" else args.count or 1
    if args.interval is not None and (count == 1 or not 0 <= args.interval <= 2):
        parser.error(prefix + "--interval requires multiple taps and 0 to 2 seconds")
    return count, .1 if args.interval is None else args.interval


CONDITIONS = ("visible", "hidden", "focused", "stable")
ACTIONS = CONDITIONS + ("type", "key", "tap", "tap_screen", "double_tap", "long_press", "swipe", "pinch", "wait", "drag",
                        "flick", "two_finger_tap", "inspect", "viewport", "screenshot")
OPTIONS = ("selector", "duration", "factor", "axis", "count", "interval", "to", "hold", "timeout", "limit", "name")


def valid_label(value):
    return isinstance(value, str) and bool(value.strip()) and value.isprintable()


def finish_step(parser, args, *, required):
    fields = {k: getattr(args, k) for k in ACTIONS + OPTIONS if getattr(args, k) is not None}
    if not fields and not required:
        return  # Manual recording.
    prefix = f"step {len(args.steps) + 1}: "
    label = fields.pop("name", None)
    if label is not None and not valid_label(label):
        parser.error(prefix + "supply a nonempty, single-line name")
    step = parse_step(parser, args, fields, prefix)
    if step.kind == "screenshot" and label is None:
        label = step.value
    if label and any(s.name == label for s in args.steps):
        parser.error(prefix + f"duplicate step name {label!r}")
    args.steps += (replace(step, name=label),)


def parse_step(parser, args, fields, prefix):
    kinds = fields.keys() & ACTIONS
    if len(kinds) != 1:
        parser.error(prefix + "choose one action per step, separated by --then")
    name, = kinds
    kind = name.replace("_", "-")
    allowed = {"tap": {"count", "interval"}, "tap-screen": set(), "double-tap": {"interval"}, "long-press": {"duration"},
               "swipe": {"selector", "duration"}, "pinch": {"selector", "duration", "factor", "axis"},
               "drag": {"to", "hold", "duration"}, "wait": set(),
               "flick": {"selector", "duration"}, "two-finger-tap": {"axis"},
               "type": {"selector"}, "key": set(), "inspect": {"limit"}, "viewport": set(), "screenshot": set()}
    extra = fields.keys() - {name} - ({"timeout"} if kind in CONDITIONS else allowed[kind])
    if extra:
        parser.error(prefix + f"unexpected options for {kind}: {sorted(extra)}")
    if kind == "inspect":
        limit = 50 if args.limit is None else args.limit
        if not args.inspect.strip() or not 1 <= limit <= 500:
            parser.error(prefix + "supply a CSS scope and a limit between 1 and 500")
        return Step(kind, args.inspect, None, 0, None, None, limit=limit)
    if kind in ("viewport", "screenshot"):
        if not valid_label(fields[name]):
            parser.error(prefix + f"supply a label for {kind}")
        return Step(kind, None, None, 0, None, None, value=fields[name])
    if kind in ("type", "key"):
        value = fields[name]
        if kind == "type":
            if not (args.selector or "").strip():
                parser.error(prefix + "--type requires --selector CSS")
            if not value or any(c not in hid.ASCII_TO_HID or not c.isprintable() for c in value):
                parser.error(prefix + "type requires printable US ASCII text")
        return Step(kind, args.selector, None, 0, None, None, value=value)
    if kind in CONDITIONS:
        timeout = 3 if args.timeout is None else args.timeout
        if not fields[name].strip() or not 0 <= timeout <= 60 or (kind == "stable" and timeout < .15):
            parser.error(prefix + "supply CSS and a timeout of 0-60 seconds (stable needs at least 0.15)")
        return Step(kind, fields[name], None, timeout, None, None)
    if kind == "wait":
        return Step(kind, None, None, args.wait, None, None)
    if kind == "tap-screen":
        if not all(0 <= n <= 1 for n in args.tap_screen):
            parser.error(prefix + "--tap-screen requires native panel coordinates in [0, 1]")
        return Step(kind, None, None, 0, None, None, point=tuple(args.tap_screen))
    count, interval = tap_options(parser, kind, args, prefix)
    selector = args.selector if kind in ("swipe", "pinch", "flick") else fields[name]
    if (selector is None and kind != "pinch") or (selector is not None and not selector.strip()):
        parser.error(prefix + "supply a nonempty CSS selector")
    factor = (args.factor or 2) if kind == "pinch" else None
    axis = (args.axis or "auto") if kind == "pinch" else None
    hold = (args.duration or .8) if kind == "long-press" else .05
    if kind == "drag":
        if not (args.to or "").strip() or args.to == selector:
            parser.error(prefix + "drag requires a distinct --to CSS target")
        hold = .5 if args.hold is None else args.hold
        if not 0 <= hold <= 12:
            parser.error(prefix + "--hold must be between 0 and 12 seconds")
    direction = args.swipe or args.flick or args.pinch
    duration = args.duration or (.1 if kind == "flick" else .3)
    if kind == "two-finger-tap":
        direction, duration, axis = "in", .05, args.axis or "auto"
    return Step(kind, selector, direction, duration, factor, axis, hold, count, interval, args.to)


class StepOption(argparse.Action):
    def __call__(self, parser, namespace, values, option_string=None):
        if getattr(namespace, self.dest, None) is not None:
            if self.dest == "scenario":
                parser.error("supply --scenario only once")
            parser.error(f"repeated {option_string} in one step, separate actions with --then")
        setattr(namespace, self.dest, values)


def add_steps(cmd):
    actions = cmd.add_argument_group("one action per step (use --then between steps)")
    actions.add_argument("--tap-screen", action=StepOption, nargs=2, type=float, metavar=("X", "Y"),
                         help="tap native panel fractions (0-1) without a DOM target or touch receipt")
    for name, help_text in {
        "tap": "tap one visible target, optionally with --count and --interval",
        "double-tap": "tap twice, optionally with --interval",
        "long-press": "hold one finger for --duration seconds (default 0.8)",
        "two-finger-tap": "tap with two fingers along --axis",
        "drag": "hold this target, then drag to the required --to CSS",
    }.items():
        actions.add_argument("--" + name, action=StepOption, metavar="CSS", help=help_text)
    for name in ("swipe", "flick"):
        actions.add_argument("--" + name, action=StepOption, choices=SWIPE_PATHS,
                             help=f"move a finger on --selector CSS (required, default {0.1 if name == 'flick' else 0.3}s)")
    actions.add_argument("--pinch", action=StepOption, choices=("in", "out"), help="pinch the viewport or --selector CSS")
    actions.add_argument("--inspect", action=StepOption, metavar="CSS", help="inspect controls within a unique scope")
    actions.add_argument("--viewport", action=StepOption, metavar="LABEL", help="measure viewport and --watch targets here")
    actions.add_argument("--screenshot", action=StepOption, metavar="LABEL", help="save a full-screen PNG and preview in the recording or --screenshots directory")
    actions.add_argument("--type", action=StepOption, metavar="TEXT", help="type printable US ASCII into --selector CSS")
    actions.add_argument("--key", action=StepOption, choices=KEYS, help="send a key to the active element")
    actions.add_argument("--wait", action=StepOption, type=duration_seconds, metavar="SECONDS", help="pause for up to 12 seconds")
    for condition, meaning in zip(CONDITIONS, ("visible in the viewport", "missing or outside the visible area",
                                              "focused", "visible and stationary for 150 ms")):
        actions.add_argument("--" + condition, action=StepOption, metavar="CSS", help="wait until " + meaning)

    options = cmd.add_argument_group("options for the current step")
    options.add_argument("--name", action=StepOption, help="unique step name for errors, frame sheets and review --step")
    options.add_argument("--limit", action=StepOption, type=int, help="result limit for --inspect (1-500, default 50)")
    options.add_argument("--selector", action=StepOption, metavar="CSS", help="target for swipe, flick, pinch or type")
    options.add_argument("--timeout", action=StepOption, type=float, help="condition timeout (default 3s, 0 asserts now, --stable needs at least 0.15s)")
    options.add_argument("--to", action=StepOption, metavar="CSS", help="drag destination")
    options.add_argument("--hold", action=StepOption, type=float, help="seconds held before dragging (default 0.5)")
    options.add_argument("--count", action=StepOption, type=int, help="tap count (1-100)")
    options.add_argument("--interval", action=StepOption, type=float, help="seconds between taps (default 0.1)")
    options.add_argument("--duration", action=StepOption, type=duration_seconds, metavar="SECONDS",
                         help="travel or long-press time")
    options.add_argument("--factor", action=StepOption, type=pinch_factor, help="pinch ratio (default 2)")
    options.add_argument("--axis", action=StepOption, choices=("auto", "horizontal", "vertical"))


class NextStep(argparse.Action):
    def __call__(self, parser, namespace, values, option_string=None):
        finish_step(parser, namespace, required=True)
        for field in ACTIONS + OPTIONS:
            setattr(namespace, field, None)


def unique_keys(pairs):
    result = {}
    for key, value in pairs:
        if key in result:
            raise ValueError(f"duplicate JSON key {key!r}")
        result[key] = value
    return result


def read_scenario(parser, args):
    if args.steps or any(getattr(args, k) is not None for k in ACTIONS + OPTIONS):
        parser.error("choose either a scenario file or inline actions")
    try:
        scenario = json.loads(args.scenario.read_text(encoding="utf-8-sig"), object_pairs_hook=unique_keys)
    except (OSError, ValueError) as exc:
        parser.error(f"cannot read {args.scenario}: {exc}")
    if not isinstance(scenario, dict):
        parser.error('expected a JSON scenario object, e.g. {"steps": [{"tap": "#open"}]}')
    extra = scenario.keys() - {"name", "watch", "steps"}
    if extra:
        parser.error(f"unknown scenario fields: {sorted(extra)} (expected name, watch, steps)")
    if "name" in scenario and not valid_label(scenario["name"]):
        parser.error("scenario name must be a nonempty single-line string")
    args.scenario_name = scenario.get("name")
    watch = scenario.get("watch", [])
    if not isinstance(watch, list) or not all(isinstance(s, str) and s.strip() for s in watch):
        parser.error("scenario watch must be an array of nonempty CSS selectors")
    args.watch = list(dict.fromkeys([*watch, *args.watch]))
    rows = scenario.get("steps")
    if not isinstance(rows, list) or not rows:
        parser.error("scenario steps must be a nonempty array")
    step_parser = argparse.ArgumentParser(add_help=False, allow_abbrev=False, exit_on_error=False)
    add_steps(step_parser)
    for i, row in enumerate(rows, 1):
        if not isinstance(row, dict):
            parser.error(f"step {i}: expected a JSON object")
        fields = {}
        for key, value in row.items():
            field = key.replace("-", "_")
            if field not in ACTIONS + OPTIONS or field in fields:
                parser.error(f"step {i}: invalid option {key}")
            if field == "tap_screen":
                if not isinstance(value, list) or len(value) != 2 or any(type(n) not in (int, float) for n in value):
                    parser.error(f"step {i}: expected tap-screen coordinates [x, y]")
            elif field in ("duration", "hold", "wait", "interval", "factor", "count", "timeout", "limit"):
                if type(value) not in (int, float) or (field in ("count", "limit") and type(value) is not int):
                    parser.error(f"step {i}: expected numeric {key}")
            elif not isinstance(value, str):
                parser.error(f"step {i}: expected string {key}")
            fields[field] = value
        # Apply the same argparse choices, units and bounds as inline actions.
        point = fields.pop("tap_screen", None)
        flags = ["--" + k.replace("_", "-") + "=" + str(v) for k, v in fields.items()]
        if point is not None:
            flags.extend(["--tap-screen", *map(str, point)])
        try:
            parsed = step_parser.parse_args(flags)
        except argparse.ArgumentError as exc:
            parser.error(f"step {i}: {exc}")
        parsed.steps = args.steps
        finish_step(parser, parsed, required=True)
        args.steps = parsed.steps


def scenario_help(action):
    record = "--out" if action == "record" else "--record"
    intro = {"run": "Execute a scenario, optionally with --events or --record.",
             "trace": "Run with event tracing enabled. Check trace.events for focus, scroll and errors.",
             "record": "Record a scenario or omit steps and act when the recorder reports ready."}
    return f"""{intro[action]}
Use the exact URL visible in Safari. Start with iphone.py open URL or inspect URL.
Use one action per step. Times are seconds. For example:

  iphone.py {action} URL --tap '#open' --then --visible '#dialog' {record} artifacts/open
  iphone.py {action} URL --scenario demo.json {record} artifacts/demo --show-touches

demo.json (name and watch are optional):
  {{
    "name": "Open dialog",
    "watch": ["#dialog"],
    "steps": [
      {{"tap": "#open", "name": "Open"}},
      {{"stable": "#dialog", "timeout": 2}},
      {{"viewport": "ready"}},
      {{"screenshot": "Dialog visible"}}
    ]
  }}

Use flag names without -- and JSON numbers for times and counts.
Examples: {{"type": "Alex", "selector": "#name"}}, {{"wait": 0.5}}, {{"tap-screen": [0.896, 0.571]}}.
Check screen coordinates on a current device screenshot. Screen taps have no DOM receipt.
Use unique names. A screenshot label doubles as its step name by default.
During recording screenshots come from the video. For device PNGs without video:
  iphone.py run URL --scenario demo.json --screenshots artifacts/images
Check the file offline with iphone.py run URL --scenario demo.json --check.
Native input and full-screen capture require Developer Mode and a mounted image.
Recording (iOS 27+) includes the whole display. Open frames.jpg first, then
timeline.json for measurements and video.mp4 for playback. For a closer look:
  iphone.py review artifacts/demo --step Open --out artifacts/detail

Results are JSON. On a failed step, check step, name and dispatched on stderr
before retrying. Repeats reload the page but preserve stored data."""


def arguments(argv=None):
    parser = argparse.ArgumentParser(description=__doc__, epilog=(
        "Use inspect URL on a visible tab or open URL to bring up the page. Use run URL --tap CSS --then --visible CSS for a flow. "
        "See run --help for a complete JSON example and offline validation with --check."))
    parser.add_argument("--udid", default=os.environ.get("PYMOBILEDEVICE3_UDID"),
                        help="USB device when several are connected")
    commands = parser.add_subparsers(dest="action", required=True)
    doctor = commands.add_parser("doctor", help="check USB, Web Inspector, Developer Mode and optionally a visible URL")
    doctor.add_argument("url", nargs="?", type=parse_url, help="check the foreground tab without opening a page")
    session = commands.add_parser("session", help="reuse a visible Safari tab for commands on stdin",
        description="Send one JSON argument array per line, omitting the fixed URL. Supports run, trace, record, "
                    "viewport, inspect and reload. Stops at EOF, [] or the first error.",
        epilog='Example line: ["run", "--tap", "#editor", "--then", "--focused", "#editor"]')
    session.add_argument("url", type=parse_url)
    compare = commands.add_parser("compare", help="compare two recordings at a touch or focus change")
    compare.add_argument("before", type=Path)
    compare.add_argument("after", type=Path)
    compare.add_argument("--align", choices=("touch", "focus", "focus-transfer"), default="touch")
    compare.add_argument("--occurrence", type=int, default=1, help="one-based event number for alignment")
    compare.add_argument("--out", type=Path, metavar="NEW_DIR", help="also save video, paired screenshots and JSON")
    review = commands.add_parser("review", help="inspect a recording directory or local MOV/MP4 offline",
        formatter_class=argparse.RawDescriptionHelpFormatter,
        description="Create frames.jpg and timeline.json offline. Recording directories highlight motion around inputs.\n"
                    "Use --step or a time range for evenly spaced samples. The original video stays unchanged.",
        epilog="  iphone.py review artifacts/demo --step 'Dismiss keyboard' --out artifacts/detail\n"
               "  iphone.py review clip.mov --start 1.2 --seconds 0.6 --out artifacts/detail")
    review.add_argument("video", type=Path, help="recording directory or MOV/MP4 file")
    review.add_argument("--out", type=Path, required=True, metavar="NEW_DIR", help="new directory for the review")
    window = review.add_mutually_exclusive_group()
    window.add_argument("--start", type=float, metavar="SECONDS", help="sample evenly from this time, e.g. 0 for the full clip")
    window.add_argument("--step", help="exact step name in a recording directory, includes 0.1s before and 1.5s after")
    review.add_argument("--seconds", type=float, help="override length of the window shown on the sheet")
    review.add_argument("--show-touches", action="store_true", help="render touches.mp4 for the entire recording directory")
    for action, description in {
        "open": "open or reuse a foreground Safari tab",
        "reload": "reload the visible test tab and wait for its new document",
        "viewport": "measure the visible tab and selected elements",
        "keyboard": "open the URL, focus a text field and measure before/after",
        "screenshot": "capture the foreground test URL",
        "trace": "run steps with a timestamped Safari event log",
        "run": "execute steps on one device connection, optionally record them",
        "wait": "wait for a target state, or assert it immediately with --timeout 0",
        "type": "focus a field and type printable US ASCII on a native keyboard",
        "key": "send a named key to the active element",
        "inspect": "list interactive elements, unique selectors and touch blockers",
        "record": "record a short device video with a frame sheet and viewport measurements",
        "tap": "perform a native screen tap on a CSS selector or normalized panel coordinates",
        "drag": "hold and drag between two visible CSS targets",
        "flick": "quick swipe on a CSS target (default 0.1 seconds)",
        "two-finger-tap": "tap a CSS target with two stationary fingers",
        "double-tap": "tap a CSS target twice",
        "long-press": "hold a finger on a CSS target (default 0.8 seconds)",
        "swipe": "swipe one finger across the foreground test tab",
        "pinch": "move two fingers together or apart on the page or a CSS target",
    }.items():
        sequence = action in ("trace", "run", "record")
        usage = None
        if sequence:
            steps = "--scenario FILE | ACTION [--then ACTION ...]"
            flow = f"--out NEW_DIR [{steps}]" if action == "record" else f"({steps})"
            usage = f"%(prog)s URL {flow} [options]"
        cmd = commands.add_parser(action, help=description, allow_abbrev=False,
            usage=usage, formatter_class=argparse.RawDescriptionHelpFormatter,
            description=scenario_help(action) if sequence else description)
        cmd.add_argument("url", type=parse_url, help="http(s) URL reachable from the device")
        if action == "type":
            cmd.add_argument("--selector", required=True, metavar="CSS")
            cmd.add_argument("--text", required=True, dest="type")
        if action == "key":
            cmd.add_argument("key", choices=KEYS)
        if action == "inspect":
            cmd.add_argument("--interactive", action="store_true", help="list interactive elements (default)")
            cmd.add_argument("--selector", default="html", metavar="CSS", help="scope to one subtree")
            cmd.add_argument("--limit", type=int, default=50)
        if action == "wait":
            for condition in CONDITIONS:
                cmd.add_argument("--" + condition, metavar="CSS")
            cmd.add_argument("--timeout", type=float, help="condition timeout in seconds (default 3, 0 asserts now)")
        if action in ("viewport", "keyboard", "trace", "run", "record", "swipe", "pinch"):
            cmd.add_argument("--watch", action="append", default=[], metavar="CSS", help="measure this element throughout (repeatable, adds to scenario watch)")
        if sequence:
            cmd.add_argument("--out" if action == "record" else "--record", dest="out", type=Path,
                             required=action == "record", metavar="NEW_DIR", help="save a silent video, frame sheet and timeline in a new directory")
            if action != "record":
                cmd.add_argument("--screenshots", type=Path, metavar="NEW_DIR", help="save screenshot steps here when running without video")
            cmd.add_argument("--show-touches", action="store_true", help="also save touches.mp4 with estimated native touch positions")
            cmd.add_argument("--diagnostics", action="store_true", help="record browser animation frames, scroll/focus calls and viewport-chart.png")
            cmd.add_argument("--stacks", action="store_true", help="include JS call stacks (implies --diagnostics)")
            cmd.add_argument("--watch-caret", action="store_true", help="sample selection and caret geometry (implies --diagnostics)")
            cmd.add_argument("--track-visual", action="append", default=[], metavar="CSS",
                             help="track a visible element vertically in video (repeatable, implies --diagnostics)")
            cmd.add_argument("--watch-appearance", action="append", default=[], metavar="CSS",
                             help="detect flashes and color changes in the initial screen area of CSS (repeatable, implies --diagnostics)")
            cmd.add_argument("--check", action="store_true", help="validate syntax offline without device access or file output")
            cmd.add_argument("--events", action="store_true", default=action == "trace",
                             help="trace touch, focus, scroll, viewport, DOM and errors")
            cmd.add_argument("--fast", action="store_true", help="pre-calibrate selector gestures before the first input")
            cmd.add_argument("--repeat", type=int, default=1, help="run 1-100 times, reloading between runs")
            cmd.add_argument("--keep-state", action="store_true", help="skip reload between runs")
            cmd.add_argument("--stop-on-failure", action="store_true", help="end repetitions on first failed step")
            cmd.add_argument("--scenario", type=Path, action=StepOption, metavar="FILE",
                             help="load a JSON object with steps and optional name and watch")
            cmd.set_defaults(steps=(), scenario_name=None, screenshots=None)
            add_steps(cmd)
            cmd.add_argument("--then", action=NextStep, nargs=0, help="start the next step")
            cmd.add_argument("--seconds", type=float, help="video or trace tail, or manual clip length (0.25 to 12 seconds)")
        if action == "two-finger-tap":
            cmd.add_argument("--selector", dest="two_finger_tap", required=True, metavar="CSS")
            cmd.add_argument("--axis", choices=("auto", "horizontal", "vertical"))
        if action == "flick":
            cmd.add_argument("flick", choices=SWIPE_PATHS)
            cmd.add_argument("--selector", required=True, metavar="CSS")
            cmd.add_argument("--duration", type=duration_seconds)
        if action == "drag":
            cmd.add_argument("--from", dest="drag", required=True, metavar="CSS")
            cmd.add_argument("--to", required=True, metavar="CSS")
            cmd.add_argument("--hold", type=float, help="seconds held before moving (default 0.5)")
        if action == "keyboard":
            cmd.add_argument("--field", required=True, metavar="CSS")
        if action in ("keyboard", "screenshot"):
            cmd.add_argument("--out", type=Path, required=action == "screenshot", metavar="FILE.png",
                             help="save the full PNG and a smaller FILE.preview.jpg alongside it")
            cmd.add_argument("--image", choices=("device", "page"), default="device",
                             help="device includes system UI; page crops WebKit content to the visual viewport")
        if action == "tap":
            cmd.add_argument("--count", type=int, help="number of taps on a CSS target (1-100)")
        if action in ("tap", "double-tap"):
            cmd.add_argument("--interval", type=float, help="seconds from release to next tap (default 0.1)")
        if action == "double-tap":
            cmd.add_argument("--selector", required=True, metavar="CSS")
            cmd.set_defaults(count=None)
        if action == "long-press":
            cmd.add_argument("--selector", required=True, metavar="CSS")
            cmd.add_argument("--duration", type=duration_seconds, default=.8)
        if action in ("tap", "swipe", "pinch"):
            cmd.add_argument("--selector", metavar="CSS", help="unique CSS selector in the visible document")
        if action == "tap":
            cmd.add_argument("x", nargs="?", type=float, help="0..1 in the panel's native orientation")
            cmd.add_argument("y", nargs="?", type=float)
        if action == "swipe":
            cmd.add_argument("direction", nargs="?", choices=SWIPE_PATHS,
                             help="finger movement on the screen as held (up scrolls down the page)")
            cmd.add_argument("--points", nargs=4, type=float, metavar=("X1", "Y1", "X2", "Y2"),
                             help="custom start and end, fractions of the whole screen from top left")
        if action == "pinch":
            cmd.add_argument("direction", choices=("in", "out"), help="in brings fingers together, out spreads them")
            cmd.add_argument("--factor", type=pinch_factor, help="ratio of wide to narrow pinch spacing (default: 2)")
            cmd.add_argument("--axis", choices=("auto", "horizontal", "vertical"),
                             help="axis of finger travel (auto prefers the longer visible dimension)")
        if action in ("swipe", "pinch", "drag"):
            cmd.add_argument("--duration", type=duration_seconds, metavar="SECONDS",
                             help="drag time in seconds (default: 0.3, maximum: 12)")
    args = parser.parse_args(argv)
    if args.action == "compare" and args.occurrence < 1:
        parser.error("--occurrence must be positive")
    if args.action == "inspect" and not 1 <= args.limit <= 500:
        parser.error("--limit must be between 1 and 500")
    if args.action in ("drag", "two-finger-tap", "flick", "wait", "type", "key"):
        args.steps = ()
        for field in ACTIONS + OPTIONS:
            if not hasattr(args, field):
                setattr(args, field, None)
        finish_step(parser, args, required=True)
    if args.action in ("tap", "double-tap"):
        count, interval = tap_options(parser, args.action, args)
        if count > 1 and not (args.selector or "").strip():
            parser.error("multiple taps require --selector CSS")
        if args.selector:
            args.steps = (Step(args.action, args.selector, None, .3, None, None, count=count, interval=interval),)
    if args.action == "long-press":
        if not args.selector.strip():
            parser.error("--selector requires nonempty CSS")
        args.steps = (Step(args.action, args.selector, None, .3, None, None, args.duration),)
    if args.action in ("trace", "run", "record"):
        for flag in ("track_visual", "watch_appearance"):
            selectors = getattr(args, flag)
            if any(not css.strip() for css in selectors):
                parser.error(f"--{flag.replace('_', '-')} requires a nonempty CSS selector")
            setattr(args, flag, list(dict.fromkeys(selectors)))
        if args.stacks or args.watch_caret or args.track_visual or args.watch_appearance:
            args.diagnostics = True
        if args.diagnostics and not args.out:
            parser.error("--diagnostics, --stacks, --watch-caret, --track-visual and --watch-appearance require a recording (--record NEW_DIR)")
        args.watch = list(dict.fromkeys([*args.watch, *args.track_visual, *args.watch_appearance]))
        if args.seconds is not None and not (args.out or args.events):
            parser.error("--seconds requires recording or tracing, use --wait for a delay")
        if args.seconds is None:
            args.seconds = 3 if args.out else .4
        if not 1 <= args.repeat <= 100:
            parser.error("--repeat must be between 1 and 100")
        if args.scenario:
            read_scenario(parser, args)
        else:
            finish_step(parser, args, required=args.action != "record" or bool(args.steps))
        shots = any(step.kind == "screenshot" for step in args.steps)
        if args.screenshots and (args.out or not shots):
            parser.error("--screenshots requires screenshot steps without video. Recordings include them automatically.")
        if shots and not (args.out or args.screenshots or args.check):
            parser.error("screenshot steps need --screenshots NEW_DIR or --record NEW_DIR")
        if args.show_touches and not (args.out and any(step.touch for step in args.steps)):
            parser.error("--show-touches requires a recording with at least one automated touch gesture")
    if args.action == "pinch":
        args.factor = 2 if args.factor is None else args.factor
        args.axis = args.axis or "auto"
        if args.selector is not None and not args.selector.strip():
            parser.error("--selector requires a nonempty CSS selector")
    if args.action == "swipe":
        if args.selector is not None and (not args.direction or args.points or not args.selector.strip()):
            parser.error("use --selector CSS with one swipe direction")
        if bool(args.direction) == bool(args.points):
            parser.error("swipe requires a direction or --points X1 Y1 X2 Y2")
        if args.points and (not all(0 <= n <= 1 for n in args.points) or args.points[:2] == args.points[2:]):
            parser.error("--points requires distinct start and end points with coordinates in [0, 1]")
    if args.action in ("swipe", "pinch"):
        args.duration = .3 if args.duration is None else args.duration
    if args.action == "tap":
        if args.selector is not None:
            if not args.selector.strip() or args.x is not None or args.y is not None:
                parser.error("use --selector CSS alone, or supply two panel coordinates")
        elif not all(n is not None and 0 <= n <= 1 for n in (args.x, args.y)):
            parser.error("tap requires --selector CSS or two coordinates in [0, 1]")
    if args.action == "review":
        if args.start is not None and (not math.isfinite(args.start) or args.start < 0):
            parser.error("--start requires a finite nonnegative number")
        if args.seconds is not None and not (math.isfinite(args.seconds) and args.seconds > 0):
            parser.error("--seconds requires a finite positive number")
    if args.action in ("trace", "run", "record") and not .25 <= args.seconds <= 12:
        parser.error("--seconds must lie between 0.25 and 12")
    if args.action in ("screenshot", "keyboard") and args.out and args.out.suffix.lower() != ".png":
        parser.error("--out requires a .png filename")
    return args
