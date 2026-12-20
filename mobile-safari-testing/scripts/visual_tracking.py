"""Calibrate on the actual screen, then match a fixed template vertically in video."""
import asyncio
import io
import uuid
from contextlib import suppress

import av
from PIL import Image, ImageChops, ImageStat
from pymobiledevice3.remote.core_device.screen_capture_service import ScreenCaptureService

from diagnostics import first_touch
from selector_tap import SCRIPT, COLORS, TapError, locate_marker


def screen_box(png, anchor):
    with Image.open(io.BytesIO(png)) as image:
        x, y, turns = locate_marker(image)
        right, other_y, orientation = locate_marker(image, endpoint=True)
        width, height = image.size
    for _ in range(turns):
        x, y = y, width - 1 - x
        right, other_y = other_y, width - 1 - right
        width, height = height, width
    if orientation != turns or abs(other_y - y) > 3 or right <= x:
        raise ValueError("Inconsistent marker positions during visual calibration.")
    scale = (right - x) / anchor["span"]
    rect = anchor["rect"]
    return {"left": (x + .5 + (rect["left"] - anchor["x"]) * scale) / width,
            "top": (y + .5 + (rect["top"] - anchor["y"]) * scale) / height,
            "width": (rect["right"] - rect["left"]) * scale / width,
            "height": (rect["bottom"] - rect["top"]) * scale / height,
            "cssWidth": width / scale, "cssHeight": height / scale}


async def calibrate(rsd, display, url, selector, evaluate):
    key = "__iphone_visual_" + uuid.uuid4().hex

    async def phase(action):
        result = await evaluate(SCRIPT, url, selector, key, action, COLORS)
        if isinstance(result, dict) and "error" in result:
            raise TapError(**result)
        return result

    async with ScreenCaptureService(rsd) as screen:
        try:
            anchor = await phase("visual")
            for attempt in range(2):
                reply = await screen.capture_screenshot(display.get("uniqueId"))
                try:
                    box = await asyncio.to_thread(screen_box, reply["image"], anchor)
                    break
                except TapError as exc:
                    if attempt or exc.details.get("markers") != 0:
                        raise
            await phase("parkVisual")
            return {"selector": selector, **box}
        finally:
            with suppress(Exception):
                await asyncio.wait_for(phase("cleanup"), 2)


class VerticalTemplate:
    """Compare scanlines of a fixed x strip, retaining gaps for ambiguous matches."""
    def __init__(self, strip, top, height):
        self.top = top
        self.height = height
        template = strip.crop((0, top, strip.width, top + height))
        if height < 6 or ImageStat.Stat(template).stddev[0] < 8:
            raise ValueError("Choose a larger, higher-contrast target for --track-visual.")
        # Each scanline comparison yields a cost for every possible vertical position at once.
        self.count = strip.height - height + 1
        self.rows = []
        for y in range(0, height, max(1, height // 32)):
            line = template.crop((0, y, strip.width, y + 1))
            self.rows.append((y, line.resize((strip.width, self.count), Image.Resampling.NEAREST)))

    def match(self, strip):
        scores = [0] * self.count
        for offset, line in self.rows:
            region = strip.crop((0, offset, strip.width, offset + self.count))
            diff = ImageChops.difference(line, region)
            costs = diff.resize((1, self.count), Image.Resampling.BOX).tobytes()
            scores = [a + b for a, b in zip(scores, costs)]
        best = min(scores)
        y = scores.index(best)
        alternative = min((score for i, score in enumerate(scores) if abs(i - y) > 3), default=float("inf"))
        error = best / len(self.rows)
        if error > 12 or alternative <= best + len(self.rows) * 1.5:
            return None, round(error, 2)
        return y - self.top, round(error, 2)


def motion(points, start, end):
    """Include the held frame at contact and never bridge missing observations."""
    previous = [p for p in points if p["ms"] <= start]
    window = ([previous[-1]] if previous else []) + [p for p in points if start < p["ms"] <= end]
    valid = [p["dy"] for p in window if p["dy"] is not None]
    jumps = [abs(a["dy"] - b["dy"]) for a, b in zip(window, window[1:])
             if a["dy"] is not None and b["dy"] is not None]
    settled = None
    if window and window[-1]["dy"] is not None:
        since = end
        for point in reversed(window):
            if point["dy"] is None or abs(point["dy"] - window[-1]["dy"]) > 2:
                break
            since = max(start, point["ms"])
        if end - since >= 150:
            settled = round(since - start, 1)
    # A few successful matches before an occlusion must not read as zero motion.
    enough = len(valid) >= 2 and len(valid) >= .75 * len(window)
    return {"movementPx": round(max(valid) - min(valid), 2) if enough else None,
            "largestJumpPx": round(max(jumps), 2) if enough and jumps else None,
            "jumps": sum(delta >= 8 for delta in jumps) if enough and jumps else None,
            "settlingMs": settled if enough else None, "matched": len(valid), "missing": len(window) - len(valid)}


def track(source, data, box):
    selector = box["selector"]
    points = []
    with av.open(str(source)) as video:
        for i, frame in enumerate(video.decode(video=0)):
            if not i:
                origin = frame.time
                width = max(1, round(box["cssWidth"]))
                height = max(1, round(box["cssHeight"]))
                left, top = round(box["left"] * width), round(box["top"] * height)
                w, h = round(box["width"] * width), round(box["height"] * height)
                if w < 6 or left < 0 or top < 0 or top + h > height or left + w > width:
                    raise ValueError("Choose a visible target inside the display.")
                # Exclude focus rings and changing control borders from the template.
                dx, dy = min(5, w // 10), min(5, h // 10)
                left, top = left + dx, top + dy
                w, h = w - 2 * dx, h - 2 * dy
            size = (height, width) if frame.rotation % 180 else (width, height)
            small = frame.reformat(width=size[0], height=size[1], format="rgb24")
            image = small.to_image().rotate(frame.rotation, expand=True).convert("L")
            strip = image.crop((left, 0, left + w, height)).resize((min(w, 96), height))
            if not i:
                template = VerticalTemplate(strip, top, h)
            dy, error = template.match(strip)
            if not i and (dy is None or abs(dy) > 2):
                raise ValueError("The initial video template is ambiguous. Choose a distinctive target.")
            points.append({"ms": round((frame.time - origin - data["startSeconds"]) * 1000, 2),
                           "dy": dy, "error": error})
    touch = first_touch(data)
    start = (touch - data["startSeconds"]) * 1000 if touch is not None else 0
    end = data["durationMs"]
    dom = []
    for frame in data["frames"]:
        element = next(e for e in frame["elements"] if e["selector"] == selector)
        dom.append({"ms": frame["ms"], "dy": element.get("y")})
    return {"summary": {"selector": selector, "dom": motion(dom, start, end),
                        "visual": motion(points, start, end)}, "calibration": box, "points": points}
