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

from appearance import Appearance
from diagnostics import first_touch
from selector_tap import SCRIPT, COLORS, TapError, locate_marker


def screen_boxes(png, anchor):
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
    boxes = {}
    for target in anchor["targets"]:
        rect = target["rect"]
        boxes[target["selector"]] = {
            "left": (x + .5 + (rect["left"] - anchor["x"]) * scale) / width,
            "top": (y + .5 + (rect["top"] - anchor["y"]) * scale) / height,
            "width": (rect["right"] - rect["left"]) * scale / width,
            "height": (rect["bottom"] - rect["top"]) * scale / height,
            "cssWidth": width / scale, "cssHeight": height / scale}
    return boxes


async def calibrate(rsd, display, url, selectors, evaluate):
    key = "__iphone_visual_" + uuid.uuid4().hex

    async def phase(action):
        result = await evaluate(SCRIPT, url, selectors if action == "visual" else selectors[0], key, action, COLORS)
        if isinstance(result, dict) and "error" in result:
            raise TapError(**result)
        return result

    async with ScreenCaptureService(rsd) as screen:
        try:
            anchor = await phase("visual")
            for attempt in range(2):
                reply = await screen.capture_screenshot(display.get("uniqueId"))
                try:
                    boxes = await asyncio.to_thread(screen_boxes, reply["image"], anchor)
                    break
                except TapError as exc:
                    if attempt or exc.details.get("markers") != 0:
                        raise
            await phase("parkVisual")
            return boxes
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


def watched_series(frames):
    series = {}
    for frame in frames:
        ms = frame["ms"] if "ms" in frame else frame["seconds"] * 1000
        for el in frame["elements"]:
            series.setdefault(el["selector"], []).append({
                "ms": ms, "dy": el.get("y"), "nodeId": el.get("nodeId"),
                "effectiveVisible": el.get("effectiveVisible")})
    return series


def visible_motion(window):
    """Measure each continuous visible run independently, including across DOM replacement."""
    visible = pairs = jumps = 0
    movement = 0
    previous = None
    for point in window:
        if not point["effectiveVisible"] or point["dy"] is None:
            previous = None
            continue
        visible += 1
        y = point["dy"]
        if previous is None or point.get("nodeId") != previous.get("nodeId"):
            low = high = y
        else:
            pairs += 1
            low, high = min(low, y), max(high, y)
            movement = max(movement, high - low)
            jumps += abs(y - previous["dy"]) >= 8
        previous = point
    return {"visibleMovementPx": round(movement, 2) if pairs else None,
            "visibleJumps": jumps if pairs else None,
            "visibleSamples": visible if any(p["effectiveVisible"] is not None for p in window) else None}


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
    visibility = visible_motion(window) if points and "effectiveVisible" in points[0] else {}
    return {**visibility, "movementPx": round(max(valid) - min(valid), 2) if enough else None,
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


class Target:
    """Keep the template and match history separate for each selector."""
    def __init__(self, image, box, elements):
        self.elements = elements
        self.points = []
        left, top = round(box["left"] * image.width), round(box["top"] * image.height)
        w, h = round(box["width"] * image.width), round(box["height"] * image.height)
        if w < 6 or left < 0 or top < 0 or top + h > image.height or left + w > image.width:
            raise ValueError("Choose a visible target inside the display.")
        # Exclude focus rings and changing control borders from the template.
        dx, dy = min(5, w // 10), min(5, h // 10)
        self.left, self.width = left + dx, w - 2 * dx
        self.template = VerticalTemplate(self.strip(image), top + dy, h - 2 * dy)

    def strip(self, image, shift=0):
        x = self.left + shift
        return image.crop((x, 0, x + self.width, image.height)).resize((min(self.width, 96), image.height))

    def observe(self, image, ms, index, offset_delta):
        first, current = self.elements[0], self.elements[index]
        hint = None
        if self.points and current.get("y") is not None and first.get("y") is not None:
            hint = current["y"] - first["y"] - offset_delta
        dy, error, confidence = self.template.match(self.strip(image), hint)
        if dy is None and hint is not None:
            shift = round(current.get("x", 0) - first.get("x", 0))
            if shift and 0 <= self.left + shift <= image.width - self.width:
                dy, error, confidence = self.template.match(self.strip(image, shift), hint)
        if not self.points and (dy is None or abs(dy) > 2):
            raise ValueError("The initial video template is ambiguous. Choose a distinctive target.")
        self.points.append({"ms": ms, "dy": dy, "error": error, "confidence": confidence})


def track(source, data, boxes, appearance_boxes):
    """Decode and orient each video frame once for all calibrated targets."""
    frames = data["frames"]
    times = [f["ms"] for f in frames]
    panel = next(iter((boxes or appearance_boxes).values()))
    width = max(1, round(panel["cssWidth"]))
    height = max(1, round(panel["cssHeight"]))
    targets, results = {}, {}
    regions = {css: Appearance(box) for css, box in appearance_boxes.items()}

    def elements(selector):
        return [next(e for e in f["elements"] if e["selector"] == selector) for f in frames]

    with av.open(str(source)) as video:
        for i, frame in enumerate(video.decode(video=0)):
            size = (height, width) if frame.rotation % 180 else (width, height)
            small = frame.reformat(width=size[0], height=size[1], format="rgb24")
            rgb = small.to_image().rotate(frame.rotation, expand=True)
            if not i:
                origin = frame.time
            seconds = frame.time - origin
            ms = round((seconds - data["startSeconds"]) * 1000, 2)
            for region in regions.values():
                region.observe(rgb, ms, seconds)
            if not boxes or (i and not targets):
                continue
            image = rgb.convert("L")
            if not i:
                for selector, box in boxes.items():
                    try:
                        targets[selector] = Target(image, box, elements(selector))
                    except ValueError as exc:
                        results[selector] = {"summary": {"error": str(exc)}}
            index = max(0, bisect.bisect_right(times, ms) - 1)
            offset_delta = frames[index]["visual"]["offsetTop"] - frames[0]["visual"]["offsetTop"]
            for selector, target in list(targets.items()):
                try:
                    target.observe(image, ms, index, offset_delta)
                except ValueError as exc:
                    results[selector] = {"summary": {"error": str(exc)}}
                    del targets[selector]
            if not targets and not regions:
                break
    appearance = {css: region.result(elements(css)) for css, region in regions.items()}
    if not targets:
        return results, appearance
    touch = first_touch(data)
    start = (touch - data["startSeconds"]) * 1000 if touch is not None else 0
    end = data["durationMs"]
    watched = watched_series(frames)
    for selector, target in targets.items():
        results[selector] = {"summary": {"dom": motion(watched[selector], start, end),
                                         "visual": visual_motion(target.points, start, end)},
                             "calibration": boxes[selector], "points": target.points}
    return results, appearance
