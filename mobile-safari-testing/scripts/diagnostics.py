"""Collect an in-page animation timeline and plot it on the browser clock."""
import asyncio
import json
import uuid
from contextlib import suppress
from pathlib import Path

from PIL import Image, ImageDraw, ImageFont

def watch_script(name):
    helper = Path(__file__).with_name("watch.js").read_text(encoding="utf-8")
    script = Path(__file__).with_name(name).read_text(encoding="utf-8")
    return f"(() => {{ {helper}\nreturn ({script}); }})()"


START = watch_script("diagnostics.js")
STOP = "key => window[key]?.stop?.() ?? 0"
READ = "(key, offset) => window[key].read(offset)"
RELEASE = "key => window[key]?.release?.() ?? false"


class Diagnostics:
    def __init__(self, args, evaluate):
        self.args = args
        self.evaluate = evaluate
        self.key = "__iphone_diagnostics_" + uuid.uuid4().hex
        self.started = False
        self.offset = None

    async def start(self, origin):
        clock = asyncio.get_running_loop().time
        before = clock()
        self.started = True  # Clean up the page even if the inspector reply is interrupted.
        if not await self.evaluate(START, self.args.url, self.key, self.args.watch,
                                   self.args.stacks, self.args.watch_caret, self.args.watch_appearance):
            raise ValueError("Expected the visible test tab before diagnostics.")
        after = clock()
        self.offset = (before + after) / 2 - origin
        self.round_trip = (after - before) * 1000

    async def finish(self):
        if not self.started:
            return {"error": "diagnostics_not_started"}
        try:
            async with asyncio.timeout(15):
                size = await self.evaluate(STOP, self.key)
                if not size:
                    return {"error": "diagnostics_lost"}
                chunks = [await self.evaluate(READ, self.key, i) for i in range(0, size, 65536)]
                report = json.loads("".join(chunks))
                report.update(startSeconds=round(self.offset, 6), startRoundTripMs=round(self.round_trip, 2))
                return report
        except Exception as exc:
            return {"error": "diagnostics_lost", "message": str(exc) or type(exc).__name__}
        finally:
            with suppress(Exception):
                await asyncio.wait_for(self.evaluate(RELEASE, self.key), 2)


def touch_times(data):
    touches = []
    for event in data.get("events", []):
        if event.get("trusted") and (event["type"] == "touchstart" or
                                     event["type"] == "pointerdown" and event.get("pointer") == "touch"):
            touches.append(event)
    # A single finger normally emits both events. Use one event family per clip.
    kind = "pointerdown" if any(e["type"] == "pointerdown" for e in touches) else "touchstart"
    return [data["startSeconds"] + e["ms"] / 1000 for e in touches if e["type"] == kind]


def first_touch(data):
    return next(iter(touch_times(data)), None)


def visual_series(data):
    tracks = data.get("tracking", {})
    # Saved single-target recordings can also be reviewed offline.
    if isinstance(tracks.get("points"), list):
        return {tracks["summary"]["selector"]: tracks["points"]}
    return {selector: track["points"] for selector, track in tracks.items() if "points" in track}


def chart(data, path):
    frames = data["frames"]
    series = [
        ("window.innerHeight", [f["innerHeight"] for f in frames]),
        ("document.clientHeight", [f["clientHeight"] for f in frames]),
        ("window.scrollY", [f["scrollY"] for f in frames]),
    ]
    for field in ("height", "offsetTop", "pageTop", "scale"):
        series.append(("visual." + field, [f["visual"][field] for f in frames]))
    for i, element in enumerate(frames[0]["elements"]):
        for field in ("y", "scrollTop"):
            series.append((element["selector"] + " " + field, [f["elements"][i].get(field) for f in frames]))
        if "effectiveVisible" in element:
            series.append((element["selector"] + " visible", [int(f["elements"][i]["effectiveVisible"]) for f in frames]))
        if element["selector"] in data.get("appearance", {}):
            series.append((element["selector"] + " opacity", [f["elements"][i].get("effectiveOpacity") for f in frames]))
    if "caret" in frames[0]:
        series.append(("caret y", [(f["caret"].get("rect") or {}).get("y") for f in frames]))
    frame_times = [f["ms"] for f in frames]
    series = [(label, values, frame_times) for label, values in series]
    for selector, points in visual_series(data).items():
        series.append((selector + " video dy", [p["dy"] for p in points], [p["ms"] for p in points]))
    appearance_rows = {}
    for selector, region in data.get("appearance", {}).items():
        points = region.get("points", [])
        for field, label in (("brightness", "brightness"), ("outsidePercent", "outside %")):
            appearance_rows[len(series)] = field, points
            series.append((selector + " " + label, [p[field] for p in points], [p["ms"] for p in points]))
    markers = {"touch": "#126b54", "focus": "#9c3994", "resize": "#bb550c",
               "scroll": "#2166b3", "JS": "#a32238"}
    left, right, top, row = 272, 1250, 130, 77
    bottom = top + row * len(series)
    image = Image.new("RGB", (1300, bottom + 45), "#f6f8fa")
    draw = ImageDraw.Draw(image)
    font = ImageFont.load_default(size=15)
    ink = "#182841"
    title = "Safari viewport   /   ms from diagnostics start   /   geometry in CSS px"
    if appearance_rows:
        title += "   /   brightness 0–255   /   orange marks possible flashes"
    draw.text((20, 12), title,
              font=ImageFont.load_default(size=19), fill=ink)
    def x(ms):
        return left + round(ms * (right - left) / max(1, data["durationMs"]))

    for tick in range(11):
        ms = data["durationMs"] * tick / 10
        draw.line((x(ms), 46, x(ms), bottom), fill="#dbe2ea")
        draw.text((x(ms), bottom + 12), str(round(ms)), anchor="mt", fill=ink, font=font)
    for i, (kind, color) in enumerate(markers.items()):
        y = 44 + i * 16
        draw.text((20, y), kind, fill=color, font=font)
        for event in data["events"]:
            name = event["type"]
            group = ("JS" if name.startswith("JS ") else "touch" if name in ("pointerdown", "touchstart")
                     else "focus" if name in ("focus", "blur") else name.split(".")[-1])
            if group == kind:
                at = x(event["ms"])
                draw.line((at, y, at, y + 13), fill=color, width=2)
    for i, (label, values, times) in enumerate(series):
        y = top + i * row
        draw.line((20, y, right, y), fill="#dbe2ea")
        draw.text((20, y + 14), label if len(label) <= 29 else "..." + label[-26:], fill=ink, font=font)
        valid = [v for v in values if v is not None]
        if not valid:
            continue
        low, high = min(valid), max(valid)
        draw.text((20, y + 39), f"{low:.2f} to {high:.2f}", fill="#4a6078", font=font)
        field, samples = appearance_rows.get(i, (None, None))
        if field == "outsidePercent":
            low, high = 0, 100
        elif field == "brightness" and high - low < 20:
            # Do not magnify sub-unit compression noise into a full-height jump.
            low = max(0, min(235, (low + high) / 2 - 10))
            high = low + 20
        last = None
        for j, (ms, v) in enumerate(zip(times, values)):
            if v is None or not 0 <= ms <= data["durationMs"]:
                last = None
                continue
            ratio = (v - low) / (high - low) if high > low else .5
            point = (x(ms), y + 63 - round(50 * ratio))
            flash = samples and samples[j]["flash"]
            draw.line((last or point, point), fill="#d85304" if flash else "#116793", width=2)
            last = point
    image.save(path)


def analyze(data, work, dest, tracking_boxes, appearance_boxes=None):
    """Keep raw data and video even when an optional analysis fails."""
    if not data.get("frames"):
        return {"diagnosticsError": data.get("error", "No animation frames received.")}
    frames = data["frames"]
    summary = {"animationFrames": len(frames), "droppedFrames": data["droppedFrames"],
               "droppedEvents": data["droppedEvents"], "unsupported": data["unsupported"],
               "firstTouchSeconds": first_touch(data),
               "maxAnimationGapMs": round(max((b["ms"] - a["ms"] for a, b in zip(frames, frames[1:])), default=0), 2)}
    if tracking_boxes or appearance_boxes:
        from visual_tracking import track
        try:
            tracking, appearance = track(work / "video.mp4", data, tracking_boxes, appearance_boxes or {})
            for name, results in (("tracking", tracking), ("appearance", appearance)):
                if results:
                    data[name] = results
                    summary[name] = {css: result["summary"] for css, result in results.items()}
        except Exception as exc:
            if tracking_boxes:
                summary["trackingError"] = str(exc)
            if appearance_boxes:
                summary["appearanceError"] = str(exc)
    from keyboard_transition import keyboard_transitions
    if transitions := keyboard_transitions(data):
        summary["keyboardTransitions"] = transitions
    try:
        chart(data, work / "viewport-chart.png")
        summary["chart"] = str(dest / "viewport-chart.png")
    except Exception as exc:
        summary["chartError"] = str(exc)
    return summary
