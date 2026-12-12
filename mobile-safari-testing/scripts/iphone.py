# /// script
# requires-python = ">=3.11"
# dependencies = ["pymobiledevice3==11.72.0", "av==19.0.2"]
# ///
"""Open and test a web app in regular Safari on a USB-connected iPhone or iPad."""

import argparse
import asyncio
import base64
import io
import json
import math
import os
import shutil
import sys
import tempfile
import uuid
from contextlib import asynccontextmanager
from dataclasses import dataclass
from pathlib import Path
from urllib.parse import urlsplit, urlunsplit

from PIL import Image, ImageCms, ImageOps
from pymobiledevice3.lockdown import create_using_usbmux
from pymobiledevice3.services.web_protocol.cdp_target import CdpTarget
from pymobiledevice3.services.web_protocol.session_protocol import SessionProtocol
from pymobiledevice3.services.webinspector import SAFARI, WebinspectorService, WirTypes
from pymobiledevice3.usbmux import list_devices
from selector_tap import TapError, selector_gesture
from sequence import STATE, run_plan, run_steps
from native_keys import KEYS, hid
from swipe import PATHS as SWIPE_PATHS, observe_after, swipe


MEASURE = Path(__file__).with_name("measure.js").read_text(encoding="utf-8")
FIELD = """(url, selector, action) => {
    if (location.href !== url || document.visibilityState !== 'visible')
        throw Error('Bring the test URL to the foreground in Safari.');
    const matches = document.querySelectorAll(selector);
    if (matches.length !== 1) throw Error('Expected exactly one field, found ' + matches.length);
    const el = matches[0];
    if (el.matches(':disabled') || el.readOnly || !(el.isContentEditable ||
        el.matches('textarea, input:not([type]), input:is([type=text],[type=search],[type=email],[type=url],[type=tel],[type=password],[type=number])')))
        throw Error('The selector must identify an editable text field.');
    if (action === 'prepare') {
        if (document.activeElement?.matches('input,textarea,[contenteditable]')) document.activeElement.blur();
        el.scrollIntoView({block:'nearest', inline:'nearest', behavior:'instant'});
        return true;
    }
    el.focus();
    return document.activeElement === el;
}"""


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

    @property
    def condition(self):
        return self.kind in CONDITIONS

    @property
    def touch(self):
        return not self.condition and self.kind not in ("wait", "type", "key")

    @property
    def native(self):
        return self.touch or self.kind in ("type", "key")


def tap_options(parser, kind, args):
    if args.count is not None and (kind != "tap" or not 1 <= args.count <= 100):
        parser.error("--count requires tap and a value from 1 to 100")
    count = 2 if kind == "double-tap" else args.count or 1
    if args.interval is not None and (count == 1 or not 0 <= args.interval <= 2):
        parser.error("--interval requires multiple taps and 0 to 2 seconds")
    return count, .1 if args.interval is None else args.interval


CONDITIONS = ("visible", "hidden", "focused", "stable")
ACTIONS = CONDITIONS + ("type", "key", "tap", "double_tap", "long_press", "swipe", "pinch", "wait", "drag", "flick", "two_finger_tap")
OPTIONS = ("selector", "duration", "factor", "axis", "count", "interval", "to", "hold", "timeout")


def finish_step(parser, args, *, required):
    fields = {k: getattr(args, k) for k in ACTIONS + OPTIONS if getattr(args, k) is not None}
    if not fields and not required:
        return  # Manual recording.
    prefix = f"step {len(args.steps) + 1}: "
    kinds = fields.keys() & ACTIONS
    if len(kinds) != 1:
        parser.error(prefix + "choose one action per step, separated by --then")
    name, = kinds
    kind = name.replace("_", "-")
    allowed = {"tap": {"count", "interval"}, "double-tap": {"interval"}, "long-press": {"duration"},
               "swipe": {"selector", "duration"}, "pinch": {"selector", "duration", "factor", "axis"},
               "drag": {"to", "hold", "duration"}, "wait": set(),
               "flick": {"selector", "duration"}, "two-finger-tap": {"axis"},
               "type": {"selector"}, "key": set()}
    extra = fields.keys() - {name} - ({"timeout"} if kind in CONDITIONS else allowed[kind])
    if extra:
        parser.error(prefix + f"unexpected options for {kind}: {sorted(extra)}")
    if kind in ("type", "key"):
        value = fields[name]
        if kind == "type":
            if not (args.selector or "").strip():
                parser.error("--type requires --selector CSS")
            if not value or any(c not in hid.ASCII_TO_HID or not c.isprintable() for c in value):
                parser.error("type requires printable US ASCII text")
        args.steps += (Step(kind, args.selector, None, 0, None, None, value=value),)
        return
    if kind in CONDITIONS:
        timeout = 3 if args.timeout is None else args.timeout
        if not fields[name].strip() or not 0 <= timeout <= 60 or (kind == "stable" and timeout < .15):
            parser.error(prefix + "supply CSS and a timeout of 0–60 seconds (stable needs at least 0.15)")
        args.steps += (Step(kind, fields[name], None, timeout, None, None),)
        return
    if kind == "wait":
        args.steps += (Step(kind, None, None, args.wait, None, None),)
        return
    count, interval = tap_options(parser, kind, args)
    selector = args.selector if kind in ("swipe", "pinch", "flick") else fields[name]
    if not selector or not selector.strip():
        parser.error(prefix + "supply a nonempty CSS selector")
    factor = (args.factor or 2) if kind == "pinch" else None
    axis = (args.axis or "auto") if kind == "pinch" else None
    hold = (args.duration or .8) if kind == "long-press" else .05
    if kind == "drag":
        if not (args.to or "").strip() or args.to == selector:
            parser.error(prefix + "drag requires a distinct --to CSS target")
        hold = .5 if args.hold is None else args.hold
        if not 0 <= hold <= 12:
            parser.error("--hold must be between 0 and 12 seconds")
    direction = args.swipe or args.flick or args.pinch
    duration = args.duration or (.1 if kind == "flick" else .3)
    if kind == "two-finger-tap":
        direction, duration, axis = "in", .05, args.axis or "auto"
    args.steps += (Step(kind, selector, direction, duration, factor, axis,
                        hold, count, interval, args.to),)


class StepOption(argparse.Action):
    def __call__(self, parser, namespace, values, option_string=None):
        if getattr(namespace, self.dest, None) is not None:
            parser.error(f"repeated {option_string} in one step, separate actions with --then")
        setattr(namespace, self.dest, values)


def add_steps(cmd):
    actions = cmd.add_argument_group("one action per step (use --then between steps)")
    for name in ("tap", "double-tap", "long-press", "two-finger-tap", "drag"):
        actions.add_argument("--" + name, action=StepOption, metavar="CSS")
    for name in ("swipe", "flick"):
        actions.add_argument("--" + name, action=StepOption, choices=SWIPE_PATHS)
    actions.add_argument("--pinch", action=StepOption, choices=("in", "out"))
    actions.add_argument("--type", action=StepOption, metavar="TEXT", help="type into --selector CSS")
    actions.add_argument("--key", action=StepOption, choices=KEYS)
    actions.add_argument("--wait", action=StepOption, type=duration_seconds, metavar="SECONDS")
    for condition in CONDITIONS:
        actions.add_argument("--" + condition, action=StepOption, metavar="CSS")

    options = cmd.add_argument_group("options for the current step")
    options.add_argument("--selector", action=StepOption, metavar="CSS", help="target for swipe, flick, pinch or type")
    options.add_argument("--timeout", action=StepOption, type=float, help="condition timeout (default 3s, 0 asserts now)")
    options.add_argument("--to", action=StepOption, metavar="CSS", help="drag destination")
    options.add_argument("--hold", action=StepOption, type=float, help="seconds held before dragging (default 0.5)")
    options.add_argument("--count", action=StepOption, type=int, help="tap count (1–100)")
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


def read_steps(parser, args):
    if args.steps or any(getattr(args, k) is not None for k in ACTIONS + OPTIONS):
        parser.error("choose either --steps or inline actions")
    try:
        rows = json.loads(args.steps_file.read_text(encoding="utf-8-sig"))
    except (OSError, ValueError) as exc:
        parser.error(f"cannot read --steps: {exc}")
    if not isinstance(rows, list) or not rows:
        parser.error("--steps requires a nonempty JSON array")
    step_parser = argparse.ArgumentParser(add_help=False, allow_abbrev=False)
    add_steps(step_parser)
    for i, row in enumerate(rows, 1):
        if not isinstance(row, dict):
            parser.error(f"step {i}: expected a JSON object")
        fields = {}
        for key, value in row.items():
            field = key.replace("-", "_")
            if field not in ACTIONS + OPTIONS or field in fields:
                parser.error(f"step {i}: invalid option {key}")
            if field in ("duration", "hold", "wait", "interval", "factor", "count", "timeout"):
                if type(value) not in (int, float) or (field == "count" and type(value) is not int):
                    parser.error(f"step {i}: expected numeric {key}")
            elif not isinstance(value, str):
                parser.error(f"step {i}: expected string {key}")
            fields[field] = value
        # Apply the same argparse choices, units and bounds as inline actions.
        flags = ["--" + k.replace("_", "-") + "=" + str(v) for k, v in fields.items()]
        parsed = step_parser.parse_args(flags)
        parsed.steps = args.steps
        finish_step(parser, parsed, required=True)
        args.steps = parsed.steps


def arguments(argv=None):
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--udid", default=os.environ.get("PYMOBILEDEVICE3_UDID"),
                        help="USB device when several are connected")
    commands = parser.add_subparsers(dest="action", required=True)
    commands.add_parser("doctor", help="check the USB device, Web Inspector and Developer Mode")
    review = commands.add_parser("review", help="make timestamped frames from a local MOV or MP4")
    review.add_argument("video", type=Path)
    review.add_argument("--out", type=Path, required=True, metavar="NEW_DIR")
    review.add_argument("--start", type=float, default=0, metavar="SECONDS")
    review.add_argument("--seconds", type=float, help="length of the window shown on the sheet")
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
        cmd = commands.add_parser(action, help=description, allow_abbrev=False)
        sequence = action in ("trace", "run", "record")
        cmd.add_argument("url", type=parse_url)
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
            cmd.add_argument("--watch", action="append", default=[], metavar="CSS")
        if sequence:
            cmd.add_argument("--out" if action == "record" else "--record", dest="out", type=Path,
                             required=action == "record", metavar="NEW_DIR")
            cmd.add_argument("--events", action="store_true", default=action == "trace",
                             help="trace touch, focus, scroll, viewport, DOM and errors")
            cmd.add_argument("--fast", action="store_true", help="pre-calibrate all targets before the first input")
            cmd.add_argument("--repeat", type=int, default=1, help="run 1–100 times, reloading between runs")
            cmd.add_argument("--keep-state", action="store_true", help="skip reload between runs")
            cmd.add_argument("--stop-on-failure", action="store_true", help="end repetitions on first failed step")
            cmd.add_argument("--steps", dest="steps_file", type=Path, help="JSON array of steps instead of inline flags")
            cmd.set_defaults(steps=())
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
            cmd.add_argument("--count", type=int, help="number of taps on a CSS target (1–100)")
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
        if action == "pinch":
            cmd.add_argument("--factor", type=pinch_factor, help="ratio of wide to narrow pinch spacing (default: 2)")
            cmd.add_argument("--axis", choices=("auto", "horizontal", "vertical"),
                             help="axis of finger travel (auto prefers the longer visible dimension)")
        if action in ("swipe", "pinch", "drag"):
            cmd.add_argument("--duration", type=duration_seconds, metavar="SECONDS",
                             help="drag time in seconds (default: 0.3, maximum: 12)")
    args = parser.parse_args(argv)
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
        if args.seconds is not None and not (args.out or args.events):
            parser.error("--seconds requires recording or tracing, use --wait for a delay")
        if args.seconds is None:
            args.seconds = 3 if args.out else .4
        if not 1 <= args.repeat <= 100:
            parser.error("--repeat must be between 1 and 100")
        if args.steps_file:
            read_steps(parser, args)
        else:
            finish_step(parser, args, required=args.action != "record" or bool(args.steps))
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
        if not math.isfinite(args.start) or args.start < 0:
            parser.error("--start requires a finite nonnegative number")
        if args.seconds is not None and not (math.isfinite(args.seconds) and args.seconds > 0):
            parser.error("--seconds requires a finite positive number")
    if args.action in ("trace", "run", "record") and not .25 <= args.seconds <= 12:
        parser.error("--seconds must lie between 0.25 and 12")
    if args.action in ("screenshot", "keyboard") and args.out and args.out.suffix.lower() != ".png":
        parser.error("--out requires a .png filename")
    return args


@asynccontextmanager
async def closing_service(service):
    try:
        yield service
    finally:
        await service.close()


@asynccontextmanager
async def attached(inspector, item):
    app, page = item.application, item.page
    if page.web_connection_id and page.web_connection_id != inspector.connection_id:
        raise ValueError("This tab is in use by another debugger. Detach it and retry.")
    sid = str(uuid.uuid4()).upper()
    protocol = SessionProtocol(inspector, sid, app, page, method_prefix="")
    try:
        target = await asyncio.wait_for(CdpTarget.create(protocol), 5)
    except BaseException:
        await inspector.teardown_inspector_socket(sid, app.id_, page.id_)
        raise
    async with closing_service(target):
        yield target


async def evaluate(target, expression, gesture=False):
    reply = await target.send_message_with_result("Runtime.evaluate", {
        "expression": expression, "returnByValue": True, "emulateUserGesture": gesture,
    })
    result = reply.get("result", {})
    value = result.get("result", {})
    if result.get("wasThrown") or "value" not in value:
        raise RuntimeError(value.get("description") or reply.get("error", {}).get("message")
                           or "Safari did not return a value. Check the URL and unlock the device.")
    return value["value"]


def expression(function, *args):
    return f"({function})({', '.join(map(json.dumps, args))})"


async def safari_pages(inspector):
    pages = await inspector.get_open_application_pages(0.35)
    result = []
    for item in pages:
        app = item.application
        host = inspector.connected_application.get(app.host)
        if app.bundle == SAFARI or (host and host.bundle == SAFARI):
            if item.page.type_ in (WirTypes.WEB, WirTypes.WEB_PAGE):
                result.append(item)
    return result


async def visible_match(inspector, pages, url):
    for item in sorted(pages, key=lambda p: p.page.id_, reverse=True):
        if item.page.web_url == url:
            async with attached(inspector, item) as target:
                try:
                    visible = await evaluate(target, "location.href === " + json.dumps(url) +
                                             " && document.visibilityState === 'visible'")
                except (RuntimeError, TimeoutError):
                    continue  # Another tab at this URL can be suspended in the background.
                if visible:
                    return item
    return None


async def get_tab(inspector, url, may_open):
    if may_open:
        await inspector.open_app(SAFARI)
    pages = await safari_pages(inspector)
    match = await visible_match(inspector, pages, url)
    if match:
        return match
    if not may_open:
        raise ValueError("The exact URL is not visible in Safari. Use open first.")
    # Open a separate tab. Never navigate an unrelated tab to the test site.
    for item in sorted(pages, key=lambda page: bool(page.application.active), reverse=True):
        if item.page.web_connection_id:
            continue
        async with attached(inspector, item) as target:
            try:
                visible = await evaluate(target, "document.visibilityState === 'visible'")
            except (TimeoutError, RuntimeError):
                continue  # A suspended background page may never answer Web Inspector.
            if not visible:
                continue
            await evaluate(target, "void window.open(" + json.dumps(url) + ", '_blank', 'noopener'); true", True)
            break
    else:
        raise ValueError("Open one ordinary webpage in Safari as a starting tab, then retry.")
    for _ in range(20):
        match = await visible_match(inspector, await safari_pages(inspector), url)
        if match:
            return match
    raise ValueError("Safari did not show the requested URL. Check reachability, redirects, "
                     "and whether Safari opened the new tab in the background.")


async def reload_tab(target, url):
    previous = await evaluate(target, "performance.timeOrigin")
    await evaluate(target, "if (location.href !== " + json.dumps(url) +
                   ") throw Error('Test URL changed'); setTimeout(() => location.reload(), 0); true")
    for _ in range(40):
        await asyncio.sleep(0.25)
        try:
            ready = await evaluate(target, "location.href === " + json.dumps(url) +
                                   " && performance.timeOrigin !== " + json.dumps(previous) +
                                   " && document.readyState === 'complete'")
        except RuntimeError:
            continue  # WebKit is switching from the old document to the new one.
        if ready:
            return
    raise RuntimeError("The reloaded document did not finish loading at the expected URL.")


async def native(udid, *args):
    proc = await asyncio.create_subprocess_exec(
        sys.executable, "-m", "pymobiledevice3", "developer", *args,
        env={**os.environ, "PYMOBILEDEVICE3_UDID": udid},
        stdin=asyncio.subprocess.DEVNULL, stdout=asyncio.subprocess.PIPE, stderr=asyncio.subprocess.PIPE,
    )
    try:
        stdout, stderr = await asyncio.wait_for(proc.communicate(), 40)
    finally:
        if proc.returncode is None:
            proc.kill()
            await proc.wait()
    if proc.returncode:
        detail = (stderr or stdout).decode(errors="replace").strip()
        raise RuntimeError("Device service failed. Check Developer Mode and the mounted developer image. " + detail[-1200:])


def write_screenshot_preview(png, jpeg):
    with Image.open(png) as image:
        rgba = ImageOps.exif_transpose(image).convert("RGBA")
        rgba.thumbnail((1280, 1280), Image.Resampling.LANCZOS)
        rgb = Image.new("RGB", rgba.size, "white")
        rgb.paste(rgba, mask=rgba.getchannel("A"))
        if profile := image.info.get("icc_profile"):
            try:
                source = ImageCms.ImageCmsProfile(io.BytesIO(profile))
                pixels = rgb.convert("L") if source.profile.xcolor_space.strip() == "GRAY" else rgb
                rgb = ImageCms.profileToProfile(pixels, source, ImageCms.createProfile("sRGB"), outputMode="RGB")
            except (OSError, ImageCms.PyCMSError):
                pass  # An unreadable color profile can still accompany a valid screenshot.
        rgb.save(jpeg, "JPEG", quality=82, optimize=True)
        return {"width": rgb.width, "height": rgb.height, "bytes": jpeg.stat().st_size}


def publish_screenshot(png, jpeg, out, preview_out):
    # Serialize writers for the brief two-file publish. Both OS locks release on process exit.
    if os.name == "nt":
        lock_path = out.with_suffix(".preview.lock")
        fd = os.open(lock_path, os.O_CREAT | os.O_EXCL | os.O_TEMPORARY | os.O_RDWR)
    else:
        import fcntl
        fd = os.open(out.parent, os.O_RDONLY)
    try:
        if os.name != "nt":
            fcntl.flock(fd, fcntl.LOCK_EX)
        backup = jpeg.with_suffix(".bak")
        if preview_out.exists():
            shutil.copyfile(preview_out, backup)
        os.replace(jpeg, preview_out)
        try:
            os.replace(png, out)
        except OSError:
            if backup.exists():
                os.replace(backup, preview_out)
            else:
                preview_out.unlink()
            raise
    finally:
        os.close(fd)


async def capture(target, udid, url, metrics, out, kind, field=None):
    out = out.resolve()
    out.parent.mkdir(parents=True, exist_ok=True)
    guard = "location.href === " + json.dumps(url) + " && document.visibilityState === 'visible'"
    if not await evaluate(target, guard):
        raise ValueError("The test tab left the foreground before capture.")
    with tempfile.TemporaryDirectory(dir=out.parent) as tmp:
        path = Path(tmp) / "capture.png"
        if kind == "device":
            await native(udid, "dvt", "screenshot", str(path))
        else:
            v = metrics["visual"]
            rect = dict(x=round(v["pageLeft"]), y=round(v["pageTop"]),
                        width=round(v["width"]), height=round(v["height"]), coordinateSystem="Page")
            reply = await target.send_message_with_result("Page.snapshotRect", rect)
            data = reply.get("result", {}).get("dataURL", "")
            if not data.startswith("data:image/png;base64,"):
                raise RuntimeError("Safari did not return a PNG for the visible page.")
            path.write_bytes(base64.b64decode(data.split(",", 1)[1], validate=True))
        with Image.open(path) as image:
            if image.format != "PNG":
                raise RuntimeError("The device returned an unexpected image format.")
            size = image.size
            image.verify()
        jpeg = Path(tmp) / "preview.jpg"
        preview = write_screenshot_preview(path, jpeg)
        preview_out = out.with_suffix(".preview.jpg")
        png_bytes = path.stat().st_size
        final = await evaluate(target, expression(MEASURE, url, [field] if field else []))
        if not final["visible"] or final["visual"] != metrics["visual"]:
            raise ValueError("The foreground tab or its visual viewport changed during capture. Retry.")
        if field and not final["elements"][0].get("focused"):
            raise ValueError("The field lost focus during capture. Retry.")
        publish_screenshot(path, jpeg, out, preview_out)
    return {"preview": {"path": str(preview_out), **preview}, "path": str(out),
            "kind": kind, "width": size[0], "height": size[1], "bytes": png_bytes}


async def run(args):
    if args.action == "review":
        from video_review import review_file
        return review_file(args.video, args.out, args.start, args.seconds)
    devices = [d for d in await list_devices() if d.is_usb and (not args.udid or d.serial == args.udid)]
    if len(devices) != 1:
        raise ValueError(f"{len(devices)} matching USB devices. Connect and trust one device or select --udid.")
    udid = devices[0].serial
    async with await create_using_usbmux(serial=udid, connection_type="USB", pair_timeout=12) as device:
        developer = await device.get_developer_mode_status()
        needs_native = any(s.native for s in getattr(args, "steps", ())) or args.action in ("record", "tap", "swipe", "pinch") or (
            getattr(args, "out", None) and getattr(args, "image", "device") == "device")
        if needs_native and not developer:
            raise ValueError("Developer Mode is off. Enable it for native input or full device PNGs. "
                             "Use --image page for a WebKit-only PNG.")
        async with closing_service(WebinspectorService(device)) as inspector:
            await inspector.connect()
            if args.action == "doctor":
                pages = await safari_pages(inspector)
                return {"ios": device.product_version, "usb": True, "webInspector": True,
                        "developerMode": developer, "safariPages": len(pages)}
            item = await get_tab(inspector, args.url, args.action in ("open", "keyboard"))
            async with attached(inspector, item) as target:
                if args.action == "reload":
                    await reload_tab(target, args.url)
                selectors = list(getattr(args, "watch", []))
                if args.action == "keyboard":
                    selectors = list(dict.fromkeys([args.field, *selectors]))
                measurement = expression(MEASURE, args.url, selectors)
                result = {"url": args.url, "ios": device.product_version}

                async def evaluate_phase(script, *values):
                    return await evaluate(target, expression(script, *values))

                async def measure():
                    return await evaluate(target, measurement)

                if args.action == "inspect":
                    report = await evaluate_phase(STATE, args.url, args.selector, args.limit)
                    if "error" in report:
                        raise TapError(**report)
                    return {**result, **report}

                if args.action in ("swipe", "pinch"):
                    if args.action == "pinch" or args.selector is not None:
                        gesture = await selector_gesture(udid, args.url, args.selector, evaluate_phase,
                                                         direction=args.direction, duration=args.duration, measure=measure,
                                                         factor=getattr(args, "factor", None), axis=getattr(args, "axis", None))
                        return {**result, **await observe_after(gesture, measure)}
                    points = args.points or SWIPE_PATHS[args.direction]
                    return {**result, **await swipe(udid, points, args.duration, measure)}
                metrics = await measure()
                if not metrics["visible"]:
                    raise ValueError("Bring the test tab to the foreground in Safari.")
                if args.action in ("wait", "type", "key"):
                    return {**result, **await run_steps(args, udid, measure, evaluate_phase)}
                if args.action in ("trace", "run", "record"):
                    plan = await run_plan(args, udid, device.product_version, measure, evaluate_phase,
                                          lambda: reload_tab(target, args.url))
                    return {**result, **plan}
                if getattr(args, "steps", None):
                    step = args.steps[0]
                    return {**result, **await selector_gesture(udid, args.url, step.selector, evaluate_phase,
                                                              step=step, measure=measure, direction=step.direction,
                                                              duration=step.duration, axis=step.axis)}
                if args.action == "tap":
                    await native(udid, "core-device", "hid", "tap", str(args.x), str(args.y))
                    return {**result, "input": "native-panel-tap", "point": [args.x, args.y]}
                if args.action == "keyboard":
                    await evaluate(target, expression(FIELD, args.url, args.field, "prepare"))
                    await asyncio.sleep(0.8)
                    before = await measure()
                    if not await evaluate(target, expression(FIELD, args.url, args.field, "focus"), True):
                        raise ValueError("Safari did not focus the field.")
                    await asyncio.sleep(1.2)
                    metrics = await measure()
                    delta = metrics["visual"]["height"] - before["visual"]["height"]
                    result.update(input="webkit-focus", before=before, visualHeightDelta=delta,
                                  viewportShrank=delta < 0)
                    if not metrics["visible"] or not metrics["elements"][0]["focused"]:
                        raise ValueError("The target field lost focus before measurement.")
                result["viewport"] = metrics
                if getattr(args, "out", None):
                    result["screenshot"] = await capture(target, udid, args.url, metrics, args.out,
                                                         args.image, getattr(args, "field", None))
                return result


if __name__ == "__main__":
    try:
        options = arguments()
        extra = sum(10 + s.duration + s.count * (s.interval + s.hold) + .2 * len(s.value or "")
                    for s in getattr(options, "steps", ()))
        timeout = (80 + extra) * getattr(options, "repeat", 1)
        print(json.dumps(asyncio.run(asyncio.wait_for(run(options), timeout=timeout)), ensure_ascii=True))
    except TapError as error:
        print(json.dumps(error.details, ensure_ascii=True), file=sys.stderr)
        sys.exit(1)
    except Exception as error:
        print(json.dumps({"error": type(error).__name__, "message": str(error) or
                          "Device operation failed. Unlock the phone and check Web Inspector and USB pairing."}),
              file=sys.stderr)
        sys.exit(1)
