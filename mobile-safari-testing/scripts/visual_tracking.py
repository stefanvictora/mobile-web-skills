"""Calibrate on the actual screen, then match a fixed template vertically in video."""
import asyncio
import bisect
import io
import uuid
from contextlib import suppress
from itertools import groupby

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
        self.contrast = ImageStat.Stat(template).stddev[0]
        if height < 6 or self.contrast < 8:
            raise ValueError("Choose a larger, higher-contrast target for --track-visual.")
        # Each scanline comparison yields a cost for every possible vertical position at once.
        self.count = strip.height - height + 1
        self.rows = []
        contrast = []
        for y in range(0, height, max(1, height // 32)):
            line = template.crop((0, y, strip.width, y + 1))
            contrast.append(ImageStat.Stat(line).stddev[0])
            self.rows.append((y, line.resize((strip.width, self.count), Image.Resampling.NEAREST)))
        # A sheet's background and edges can change while its lettering stays legible.
        ranked = sorted(range(len(contrast)), key=contrast.__getitem__, reverse=True)
        self.detail = set(ranked[:max(5, len(contrast) // 2)])

    def match(self, strip, hint=None):
        scores = [0] * self.count
        detail = [0] * self.count
        for index, (offset, line) in enumerate(self.rows):
            region = strip.crop((0, offset, strip.width, offset + self.count))
            diff = ImageChops.difference(line, region)
            costs = diff.resize((1, self.count), Image.Resampling.BOX).tobytes()
            scores = [a + b for a, b in zip(scores, costs)]
            if index in self.detail:
                detail = [a + b for a, b in zip(detail, costs)]
        result = self._candidate(scores, len(self.rows))
        if result[0] is not None:
            return result
        # Always search the full height first. Only use DOM to resolve a near tie
        # between plausible image matches, never as a replacement measurement.
        for costs, count in ((detail, len(self.detail)), (scores, len(self.rows))):
            candidate = self._candidate(costs, count, hint)
            if candidate[0] is not None:
                return candidate
        return result

    def _candidate(self, costs, count, hint=None):
        y = costs.index(min(costs))
        best = costs[y] / count
        if best > 16:
            return None, round(best, 2), 0

        def margin(at, candidates):
            return min(((costs[i] - costs[at]) / count for i in candidates if abs(i - at) > 3), default=255)

        separation = margin(y, range(self.count))
        # Tolerate a slightly blurred title only if it still stands well apart
        # from other matches and its own contrast dominates the residual.
        if best > 12 and (separation < 10 or self.contrast < best * 4):
            return None, round(best, 2), 0
        weight = 1
        if separation <= 1.5 and hint is not None:
            center = round(self.top + hint)
            nearby = range(max(0, center - 32), min(self.count, center + 33))
            if 0 <= center < self.count and len(nearby) >= 9:
                local = min(nearby, key=costs.__getitem__)
                if costs[local] / count <= min(10, best + 1.5):
                    y = local
                    separation = margin(y, nearby)
                    weight = .7
        if separation <= 1.5:
            return None, round(best, 2), 0
        error = costs[y] / count
        confidence = weight * (1 - error / 20) * min(1, separation / 6)
        return y - self.top, round(error, 2), round(confidence, 3)


def window_points(points, start, end):
    """Include the held frame at contact."""
    first = bisect.bisect_right(points, start, key=lambda p: p["ms"])
    last = bisect.bisect_right(points, end, key=lambda p: p["ms"])
    return points[max(0, first - 1):last]


def motion(points, start, end):
    """Never bridge missing observations."""
    window = window_points(points, start, end)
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


def visual_motion(points, start, end):
    summary = motion(points, start, end)
    if not summary["missing"]:
        return summary
    segments = (list(run) for valid, run in groupby(window_points(points, start, end),
                                                    key=lambda p: p["dy"] is not None) if valid)
    summary["segments"] = [
        {"startMs": round(max(0, part[0]["ms"] - start), 2), "endMs": round(part[-1]["ms"] - start, 2),
         **motion(part, max(start, part[0]["ms"]), part[-1]["ms"])} for part in segments if len(part) >= 2]
    return summary


def track(source, data, box):
    selector = box["selector"]
    frames = data["frames"]
    times = [f["ms"] for f in frames]
    elements = [next(e for e in f["elements"] if e["selector"] == selector) for f in frames]
    dom = [{"ms": t, "dy": el.get("y")} for t, el in zip(times, elements)]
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
            ms = round((frame.time - origin - data["startSeconds"]) * 1000, 2)
            index = max(0, bisect.bisect_right(times, ms) - 1)
            hint = None
            if i and elements[index].get("y") is not None and elements[0].get("y") is not None:
                hint = (elements[index]["y"] - elements[0]["y"]
                        - frames[index]["visual"]["offsetTop"] + frames[0]["visual"]["offsetTop"])
            dy, error, confidence = template.match(strip, hint)
            if dy is None and hint is not None:
                shift = round(elements[index].get("x", 0) - elements[0].get("x", 0))
                if shift and 0 <= left + shift <= width - w:
                    shifted = image.crop((left + shift, 0, left + shift + w, height)).resize(strip.size)
                    dy, error, confidence = template.match(shifted, hint)
            if not i and (dy is None or abs(dy) > 2):
                raise ValueError("The initial video template is ambiguous. Choose a distinctive target.")
            points.append({"ms": ms, "dy": dy, "error": error, "confidence": confidence})
    touch = first_touch(data)
    start = (touch - data["startSeconds"]) * 1000 if touch is not None else 0
    end = data["durationMs"]
    return {"summary": {"selector": selector, "dom": motion(dom, start, end),
                        "visual": visual_motion(points, start, end)}, "calibration": box, "points": points}
