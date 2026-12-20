# /// script
# requires-python = ">=3.11"
# dependencies = ["pymobiledevice3==11.72.0", "av==19.0.2"]
# ///
"""Open and test a web app in regular Safari on a USB-connected iPhone or iPad."""

import asyncio
import base64
import json
import os
import shutil
import sys
import tempfile
import uuid
from contextlib import AsyncExitStack, asynccontextmanager
from pathlib import Path

from PIL import Image
from screenshot_preview import write_screenshot_preview
from pymobiledevice3.lockdown import create_using_usbmux
from pymobiledevice3.remote.core_device.screen_capture_service import ScreenCaptureService
from pymobiledevice3.remote.userspace_tunnel import UserspaceRsdTunnel
from pymobiledevice3.services.web_protocol.cdp_target import CdpTarget
from pymobiledevice3.services.web_protocol.session_protocol import SessionProtocol
from pymobiledevice3.services.webinspector import SAFARI, WebinspectorService, WirTypes
from pymobiledevice3.usbmux import list_devices
from selector_tap import TapError, selector_gesture
from sequence import inspect_controls, run_plan, run_steps
from commands import arguments
from diagnostics import watch_script
from native_keys import FOCUS
from swipe import PATHS as SWIPE_PATHS, observe_after, swipe


MEASURE = watch_script("measure.js")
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


async def capture(target, udid, url, metrics, out, kind, field=None, *, screen=None):
    out = out.resolve()
    out.parent.mkdir(parents=True, exist_ok=True)
    guard = "location.href === " + json.dumps(url) + " && document.visibilityState === 'visible'"
    if not await evaluate(target, guard):
        raise ValueError("The test tab left the foreground before capture.")
    with tempfile.TemporaryDirectory(dir=out.parent) as tmp:
        path = Path(tmp) / "capture.png"
        if kind == "device" and screen is not None:
            display = await screen.active_display_unique_id()
            reply = await screen.capture_screenshot(display)
            path.write_bytes(reply["image"])
        elif kind == "device":
            # Older devices without CoreDevice still use the developer screenshot command.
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


async def device_report(inspector, ios, developer, url):
    # Do not send input or start a recording as a side effect of discovery.
    pages = await safari_pages(inspector)
    tab = "untested"
    if url:
        tab = "available" if await visible_match(inspector, pages, url) else "unavailable"
    native = "untested" if developer else "unavailable"
    return {"ios": ios, "usb": True, "webInspector": True,
            "developerMode": developer, "safariPages": len(pages),
            "capabilities": {"webInspector": "available", "foregroundTab": tab,
                             "nativeInput": native, "deviceScreenshot": native,
                             "recording": native}}


def command_timeout(options):
    steps = getattr(options, "steps", ())
    extra = sum(10 + s.duration + s.count * (s.interval + s.hold) + .2 * len(s.value or "") for s in steps)
    return (80 + extra + 40 * sum(s.kind == "screenshot" for s in steps)) * getattr(options, "repeat", 1)


def validate_device(args, developer):
    native = (any(s.native for s in getattr(args, "steps", ())) or args.action in ("record", "tap", "swipe", "pinch")
              or (getattr(args, "out", None) and getattr(args, "image", "device") == "device")
              or getattr(args, "screenshots", None))
    if native and not developer:
        raise ValueError("Developer Mode is off. Enable it for native input or full device PNGs. "
                         "Use --image page for a WebKit-only PNG.")
    return bool(native)


async def session(url, udid, ios, developer, target, resources):
    """Use stdin for a single client. Never replay a command after a disconnect."""
    print(json.dumps({"ready": True, "url": url, "ios": ios}), flush=True)
    tunnel = None
    completed = 0
    while line := await asyncio.to_thread(sys.stdin.readline):
        if not line.strip():
            continue
        argv = json.loads(line)
        if argv == []:
            break
        if not isinstance(argv, list) or not all(isinstance(s, str) for s in argv):
            raise ValueError("Expected a JSON array of command arguments.")
        if argv[0] not in ("run", "trace", "record", "viewport", "inspect", "reload"):
            raise ValueError("Use run, trace, record, viewport, inspect or reload in a session.")
        try:
            request = arguments([argv[0], url, *argv[1:]])
        except SystemExit as exc:
            raise ValueError("Invalid session arguments.") from exc
        async with asyncio.timeout(command_timeout(request)):
            if getattr(request, "check", False):
                report = await run(request)
            else:
                native = validate_device(request, developer)
                if native and tunnel is None:
                    tunnel = await resources.enter_async_context(
                        UserspaceRsdTunnel(serial=udid, remotepairing_fallback=False))
                report = await on_tab(request, udid, ios, target, resources, tunnel if native else None)
        completed += 1
        print(json.dumps({"command": completed, "result": report}), flush=True)
    return {"completedCommands": completed}


async def run(args):
    if getattr(args, "check", False):
        return {"valid": True, "scenario": args.scenario_name, "watch": args.watch,
                "steps": [{"type": s.kind, "name": s.name} for s in args.steps]}
    if args.action == "compare":
        from comparison import compare
        return compare(args.before, args.after, args.out, args.align, args.occurrence)
    if args.action == "review":
        from video_review import review_file
        return review_file(args.video, args.out, args.start, args.seconds, step=args.step, show_touches=args.show_touches)
    devices = [d for d in await list_devices() if d.is_usb and (not args.udid or d.serial == args.udid)]
    if len(devices) != 1:
        raise ValueError(f"{len(devices)} matching USB devices. Connect and trust one device or select --udid.")
    udid = devices[0].serial
    async with await create_using_usbmux(serial=udid, connection_type="USB", pair_timeout=12) as device:
        developer = await device.get_developer_mode_status()
        validate_device(args, developer)
        async with closing_service(WebinspectorService(device)) as inspector:
            await inspector.connect()
            if args.action == "doctor":
                return await device_report(inspector, device.product_version, developer, args.url)
            item = await get_tab(inspector, args.url, args.action in ("open", "keyboard"))
            async with attached(inspector, item) as target, AsyncExitStack() as resources:
                if args.action == "session":
                    return await session(args.url, udid, device.product_version, developer, target, resources)
                return await on_tab(args, udid, device.product_version, target, resources)


async def on_tab(args, udid, ios, target, resources, shared_rsd=None):
    if args.action == "reload":
        await reload_tab(target, args.url)
    selectors = list(getattr(args, "watch", []))
    if args.action == "keyboard":
        selectors = list(dict.fromkeys([args.field, *selectors]))
    measurement = expression(MEASURE, args.url, selectors)
    result = {"url": args.url, "ios": ios}

    async def evaluate_phase(script, *values):
        return await evaluate(target, expression(script, *values), gesture=script == FOCUS and values[-1] == "start")

    async def measure():
        return await evaluate(target, measurement)

    # Lazily connect once for standalone captures or screenshot-only scenarios.
    # Native gestures already have a capture service for calibration.
    screen = None

    async def screenshot(path, metrics, existing=None):
        nonlocal screen
        if existing is None and screen is None and int(ios.split(".")[0]) >= 17:
            rsd = shared_rsd or await resources.enter_async_context(
                UserspaceRsdTunnel(serial=udid, remotepairing_fallback=False))
            screen = await resources.enter_async_context(ScreenCaptureService(rsd))
        return await capture(target, udid, args.url, metrics, path, "device",
                             getattr(args, "field", None), screen=existing or screen)

    if args.action == "inspect":
        report = await inspect_controls(evaluate_phase, args.url, args.selector, args.limit)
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
        plan = await run_plan(args, udid, ios, measure, evaluate_phase,
                              lambda: reload_tab(target, args.url), screenshot, shared_rsd)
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
        if args.image == "device":
            result["screenshot"] = await screenshot(args.out, metrics)
        else:
            result["screenshot"] = await capture(target, udid, args.url, metrics, args.out,
                                                 args.image, getattr(args, "field", None))
    return result


if __name__ == "__main__":
    try:
        options = arguments()
        timeout = None if options.action == "session" else command_timeout(options)
        print(json.dumps(asyncio.run(asyncio.wait_for(run(options), timeout=timeout)), ensure_ascii=True))
    except TapError as error:
        print(json.dumps(error.details, ensure_ascii=True), file=sys.stderr)
        sys.exit(1)
    except Exception as error:
        print(json.dumps({"error": type(error).__name__, "message": str(error) or
                          "Device operation failed. Unlock the phone and check Web Inspector and USB pairing."}),
              file=sys.stderr)
        sys.exit(1)
