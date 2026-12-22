"""Map Safari gesture markers to the device panel and confirm the native touch target."""

import asyncio
import io
import re
import uuid
from contextlib import asynccontextmanager, nullcontext, suppress
from pathlib import Path

from PIL import Image, ImageChops, ImageCms


SCRIPT = Path(__file__).with_name("selector-tap.js").read_text(encoding="utf-8")
# The four different neighbours identify the marker's orientation in the captured raster.
COLORS = ("#000000", "#ff8000", "#000000", "#0040ff", "#ff00ff",
          "#00ffff", "#000000", "#ffff00", "#000000")
CARDINALS = ((255, 128, 0), (0, 255, 255), (255, 255, 0), (0, 64, 255))


class TapError(Exception):
    def __init__(self, error, message, dispatched=False, **details):
        super().__init__(message)
        self.details = dict(error=error, message=message, dispatched=dispatched, **details)


def locate_marker(image, *, endpoint=False):
    rgb = image.convert("RGB")
    if profile := image.info.get("icc_profile"):
        rgb = ImageCms.profileToProfile(rgb, ImageCms.ImageCmsProfile(io.BytesIO(profile)),
                                        ImageCms.createProfile("sRGB"), outputMode="RGB")
    width, height = rgb.size
    r, g, b = rgb.split()
    high = [255 if v >= 210 else 0 for v in range(256)]
    low = [255 if v <= 70 else 0 for v in range(256)]
    rb, green = (low, high) if endpoint else (high, low)
    mask = ImageChops.darker(ImageChops.darker(r.point(rb), b.point(rb)), g.point(green)).tobytes()
    candidates = set()
    for y in range(1, height - 1, 2):
        for run in re.finditer(b"\xff{3,}", mask[y * width:(y + 1) * width]):
            side = run.end() - run.start()
            x = (run.start() + run.end() - 1) // 2
            if x < side or x + side >= width:
                continue
            top = bottom = y
            while top > y - side and top > 0 and mask[(top - 1) * width + x]:
                top -= 1
            while bottom < y + side and bottom + 1 < height and mask[(bottom + 1) * width + x]:
                bottom += 1
            h = bottom - top + 1
            cy = (top + bottom) // 2
            if abs(h - side) > max(2, side * 0.2) or cy < h or cy + h >= height:
                continue
            samples = [rgb.getpixel(p) for p in ((x, cy-h), (x+side, cy), (x, cy+h), (x-side, cy))]
            for turns in range(4):
                if all(max(abs(a - b) for a, b in zip(samples[(i+turns) % 4], color)) <= 55
                       for i, color in enumerate(CARDINALS)):
                    candidates.add((x, cy, turns))
    if candidates:
        # Fractional zoom can shift the rounded center by one pixel between
        # scanlines. Separate markers cannot fit inside this 2x2 pixel box.
        xs, ys, rotations = zip(*candidates)
        if len(set(rotations)) == 1 and max(xs) - min(xs) <= 1 and max(ys) - min(ys) <= 1:
            return (min(xs) + max(xs)) / 2, (min(ys) + max(ys)) / 2, rotations[0]
    raise TapError("calibration_failed", "Expected one visible calibration marker on the device.",
                   markers=len(candidates))


def panel_point(image, display, *, endpoint=False):
    x, y, image_turns = locate_marker(image, endpoint=endpoint)
    orientation = display.get("currentOrientation")
    rotations = {"rot0": 0, "rot90": 1, "rot180": 2, "rot270": 3}
    if orientation not in rotations or not display.get("primary"):
        raise TapError("unknown_display", "Cannot map this display to the main touch panel.")
    turns = (-rotations[orientation] - image_turns) % 4
    width, height = image.size
    native_size = display.get("nativeSize")
    nx, ny = (x + .5) / width, (y + .5) / height
    for _ in range(turns):
        nx, ny = 1 - ny, nx
        width, height = height, width
    if not native_size or abs(width * native_size[1] - height * native_size[0]) > max(native_size):
        raise TapError("unknown_display", "Screenshot proportions disagree with the native display.")
    return [nx, ny]


async def tap_selector(udid, url, selector, evaluate_phase, *, rsd=None, on_dispatch=None):
    return await selector_gesture(udid, url, selector, evaluate_phase, rsd=rsd, on_dispatch=on_dispatch)


def pinch_paths(first, last, direction, factor):
    """Interpolate both contacts on the calibrated line, around its fixed midpoint."""
    inset = (1 - 1 / factor) / 2
    near_first = [a + inset * (b - a) for a, b in zip(first, last)]
    near_last = [b - inset * (b - a) for a, b in zip(first, last)]
    if direction == "out":
        return (*near_first, *first), (*near_last, *last)
    return (*first, *near_first), (*last, *near_last)


async def send_taps(hid, step, point, check):
    clock = asyncio.get_running_loop().time
    origin = clock()
    starts = []
    for i in range(step.count):
        if i:
            await asyncio.sleep(step.interval)
            try:
                await check()
            except TapError as exc:
                exc.details.update(dispatched=True, completedTaps=i, tapStartSeconds=starts)
                raise
        starts.append(clock() - origin)
        await hid.tap(*point)
    return {"count": step.count, "interval": step.interval, "tapStartSeconds": starts}


async def send_drag(hid, step, start, end):
    from pymobiledevice3.remote.core_device.hid_service import (
        DIGITIZER_EVENT_START, DIGITIZER_EVENT_POSITION, DIGITIZER_EVENT_END,
    )

    x, y = start
    await hid.send_digitizer(x, y, DIGITIZER_EVENT_START)
    try:
        await asyncio.sleep(step.hold)
        clock = asyncio.get_running_loop().time
        origin = clock()
        frames = max(2, round(step.duration * 60))
        for i in range(1, frames + 1):
            t = i / frames
            await asyncio.sleep(max(0, origin + step.duration * t - clock()))
            x, y = (a + (b - a) * t for a, b in zip(start, end))
            await hid.send_digitizer(x, y, DIGITIZER_EVENT_POSITION)
    finally:
        await hid.send_digitizer(x, y, DIGITIZER_EVENT_END)


@asynccontextmanager
async def touch_services(rsd):
    from pymobiledevice3.remote.core_device.device_info import DeviceInfoService
    from pymobiledevice3.remote.core_device.hid_service import IndigoHIDService
    from pymobiledevice3.remote.core_device.screen_capture_service import ScreenCaptureService

    async with DeviceInfoService(rsd) as info, ScreenCaptureService(rsd) as capture, IndigoHIDService(rsd) as hid:
        yield info, capture, hid


async def selector_gesture(udid, url, selector, evaluate_phase, *, rsd=None, **options):
    from pymobiledevice3.remote.userspace_tunnel import UserspaceRsdTunnel

    connection = nullcontext(rsd) if rsd is not None else UserspaceRsdTunnel(serial=udid, remotepairing_fallback=False)
    async with connection as device, touch_services(device) as services:
        async with prepare_gesture(services, url, selector, evaluate_phase, **options) as send:
            return await send()


@asynccontextmanager
async def prepare_gesture(services, url, selector, evaluate_phase, *, direction=None, duration=.3, factor=None,
                          axis=None, measure=None, on_dispatch=None, on_complete=None, step=None,
                          allow_route_receipt=False):
    from pymobiledevice3.remote.core_device.device_info import select_display

    info, capture, hid = services
    key = "__iphone_gesture_" + uuid.uuid4().hex
    gesture = step.kind if step else "pinch" if factor is not None else ("swipe" if direction else "tap")

    async def phase(action):
        value = await evaluate_phase(SCRIPT, url, selector, key, action, COLORS, direction, factor, axis,
                                     step.count if step else 1, step.to if step else None, allow_route_receipt)
        if isinstance(value, dict) and "error" in value:
            raise TapError(**value)
        return value

    async def send():
        dispatched = False
        try:
            await phase("arm")
            if on_dispatch is not None:
                on_dispatch()
            dispatched = None  # The device may receive the command even if this await fails.
            if gesture == "two-finger-tap":
                from pymobiledevice3.remote.core_device.hid_service import DIGITIZER_EVENT_START, DIGITIZER_EVENT_END
                await hid.send_digitizer(*point, DIGITIZER_EVENT_START, second=tuple(end))
                try:
                    await asyncio.sleep(duration)
                finally:
                    await hid.send_digitizer(*point, DIGITIZER_EVENT_END, second=tuple(end))
            elif gesture == "drag":
                await send_drag(hid, step, point, end)
            elif gesture == "pinch":
                await hid.drag(*first, second=second, duration=duration)
            elif gesture == "flick":
                await hid.drag(*point, *end, steps=6, duration=duration)
            elif direction:
                await hid.drag(*point, *end, duration=duration)
            elif step and step.count > 1:
                result.update(await send_taps(hid, step, point, lambda: phase("arm")))
            elif step and step.kind == "long-press":
                result.update(input="native-panel-long-press", hold=step.hold)
                await hid.tap(*point, hold=step.hold)
            else:
                await hid.tap(*point)
            dispatched = True
            if on_complete is not None:
                on_complete()
            for _ in range(10):
                receipt = await phase("receipt")
                if receipt:
                    if not receipt["hitTarget"]:
                        raise TapError("wrong_target", "Safari observed a touch on another element.",
                                       dispatched=True, receipt=receipt)
                    return {**result, "dispatched": True, "receipt": receipt}
                await asyncio.sleep(.075)
            raise TapError("unconfirmed", "Safari did not confirm the touch.", dispatched=True)
        except (Exception, asyncio.CancelledError) as exc:
            if isinstance(exc, TapError):
                if exc.details["dispatched"] is not True:
                    exc.details["dispatched"] = dispatched
                raise
            raise TapError(f"{gesture}_failed" if dispatched is False else "unconfirmed",
                   str(exc) or "The operation timed out.", dispatched=dispatched) from exc

    try:
        prepared = await phase("prepare")
        display = select_display(await info.get_display_info())
        # A frame can precede Safari painting the markers. Retry the frame once,
        # before any input, and always resolve both endpoints from the same frame.
        for attempt in range(2):
            reply = await capture.capture_screenshot(display.get("uniqueId"))
            try:
                with Image.open(io.BytesIO(reply["image"])) as image:
                    point = await asyncio.to_thread(panel_point, image, display)
                    if direction or gesture == "drag":
                        end = await asyncio.to_thread(panel_point, image, display, endpoint=True)
                break
            except TapError as exc:
                if attempt or exc.details["error"] != "calibration_failed" or exc.details.get("markers") != 0:
                    raise
        result = {"selector": selector, **prepared}
        if gesture == "drag":
            result.update(input="native-panel-drag", to=step.to, hold=step.hold, duration=duration)
        elif direction:
            result.update(input=f"native-panel-{gesture}", direction=direction, duration=duration,
                          orientation=display["currentOrientation"], before=await measure())
        else:
            result.update(input="native-panel-tap", point=point)
        if gesture == "pinch":
            first, second = pinch_paths(point, end, direction, factor)
            result["factor"] = factor
            result["panelPaths"] = [first, second]
        elif gesture == "two-finger-tap":
            result["panelPaths"] = [point + point, end + end]
        elif direction or gesture == "drag":
            result["panelPaths"] = [point + end]
        else:
            result["panelPaths"] = [point + point]
        latest = select_display(await info.get_display_info())
        if any(display.get(k) != latest.get(k) for k in ("displayId", "currentOrientation", "nativeSize")):
            raise TapError("display_changed", "Display changed during calibration.")
        await phase("park")
        yield send
    finally:
        with suppress(Exception):
            await asyncio.wait_for(phase("cleanup"), 2)
