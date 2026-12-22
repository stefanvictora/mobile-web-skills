"""Compare recording bundles at corresponding touch and focus events, offline."""
import json
from fractions import Fraction

import av
from PIL import Image, ImageDraw, ImageOps

from appearance import metrics as appearance_metrics
from diagnostics import touch_times, visual_series
from keyboard_transition import focus_changes
from video_review import output_bundle
from visual_tracking import motion, visual_motion, watched_series, window_points


def anchors(timeline):
    data = timeline.get("diagnostics", {})
    touches = [(at, "browser") for at in touch_times(data)]
    browser_touches = bool(touches)
    for gesture in timeline.get("gestures", []):
        at = gesture["startSeconds"]
        receipt = gesture.get("receipt") or {}
        if gesture["type"] == "tap-screen" and gesture.get("dispatched"):
            if not any(abs(at - t) < .15 for t, _ in touches):
                touches.append((at, "screen tap dispatch (unconfirmed)"))
        elif not browser_touches and receipt.get("trusted") and receipt.get("hitTarget"):
            touches.extend((at + offset, "confirmed gesture dispatch") for offset in gesture.get("tapStartSeconds", [0]))
    result = {"touch": sorted(touches), "focus": [], "focus-transfer": []}
    for event in focus_changes(data.get("events", [])):
        if event["type"] in ("focus", "focus-transfer"):
            result[event["type"]].append((data["startSeconds"] + event["ms"] / 1000, "browser"))
    return result


def load_recording(directory, align, occurrence):
    timeline = json.loads((directory / "timeline.json").read_text(encoding="utf-8"))
    events = anchors(timeline)
    if not 1 <= occurrence <= len(events[align]):
        raise ValueError(f"No {align} #{occurrence} in {directory}. Found {len(events[align])}.")
    at, source = events[align][occurrence - 1]
    duration = timeline["summary"]["durationSeconds"]
    if not 0 <= at < duration:
        raise ValueError(f"Alignment outside video in {directory}.")
    info = {"directory": str(directory), "anchorSeconds": at, "alignment": source}
    if align == "touch":
        info["touchSeconds"] = at
    return timeline, info, duration - at, events


def metrics(timeline, anchor, duration):
    data = timeline.get("diagnostics", {})
    frames = data.get("frames") or timeline.get("samples", [])
    start = (anchor - data.get("startSeconds", 0)) * 1000
    end = start + duration * 1000
    series = {"DOM y " + css: points for css, points in watched_series(frames).items()}
    for frame in frames:
        at = frame["ms"] if "ms" in frame else frame["seconds"] * 1000
        for key in ("height", "offsetTop", "pageTop"):
            series.setdefault("visualViewport." + key, []).append({"ms": at, "dy": frame["visual"].get(key)})
    result = {name: motion(points, start, end) for name, points in series.items()}
    for selector, points in visual_series(data).items():
        result["video y " + selector] = visual_motion(points, start, end)
    for selector, region in data.get("appearance", {}).items():
        points = window_points(region.get("points", []), start, end)
        result["appearance " + selector] = appearance_metrics(points)
    return result


def comparison_rows(before, after):
    def row(name, metric, a, b):
        delta = round(b - a, 2) if a is not None and b is not None else None
        return {"series": name, "metric": metric, "before": a, "after": b, "delta": delta}

    rows = [row("keyboard", "focusTransfers", before["focusTransfers"], after["focusTransfers"])]
    left, right = before["metrics"], after["metrics"]
    for name in dict.fromkeys([*left, *right]):
        if name.startswith("appearance "):
            keys = ("minBrightness", "maxBrightness", "changedFrames", "flashFrames")
        elif name.startswith(("DOM y ", "video y ")):
            keys = ("visibleMovementPx", "visibleJumps", "movementPx", "jumps")
        else:
            continue
        for key in keys:
            a, b = left.get(name, {}).get(key), right.get(name, {}).get(key)
            if a is not None or b is not None:
                rows.append(row(name, key, a, b))
    return rows


def paint(image, frame, side, caption):
    thumb = ImageOps.contain(frame.to_image().rotate(frame.rotation, expand=True), (472, 858))
    x = 480 * side
    image.paste(thumb, (x + (480 - thumb.width) // 2, 36 + (858 - thumb.height) // 2))
    ImageDraw.Draw(image).text((x + 16, 10), caption, fill="white", font_size=16)


def write_summary(path, report):
    labels = {"focusTransfers": "Focus transfers", "visibleMovementPx": "Visible movement (px)",
              "visibleJumps": "Visible jumps", "movementPx": "Movement (px)", "jumps": "Jumps",
              "minBrightness": "Minimum brightness", "maxBrightness": "Maximum brightness",
              "changedFrames": "Changed frames", "flashFrames": "Possible flash frames"}
    lines = ["# Safari recording comparison", "",
             f"Aligned at {report['align']} #{report['occurrence']} for {report['durationSeconds']:.3f} s.",
             "", "| Series | Metric | Before | After | Change |", "| --- | --- | ---: | ---: | ---: |"]
    for row in report["comparison"]:
        name = " ".join(row["series"].splitlines()).replace("|", r"\|").replace("`", "'")
        values = [str(row[key]) if row[key] is not None else "—" for key in ("before", "after", "delta")]
        lines.append("| " + " | ".join([f"`{name}`", labels[row["metric"]], *values]) + " |")
    lines.extend(["", "Visible movement uses CSS and viewport geometry. A dash means insufficient data.",
                  "", "[Side-by-side video](comparison.mp4) · [Full metrics](comparison.json)", ""])
    for pair in report["screenshots"]:
        lines.append(f"[{pair['event']} #{pair['occurrence']}]({pair['file']})")
    path.write_text("\n".join(lines) + "\n", encoding="utf-8")


def render(paths, offsets, duration, destination, pairs):
    rate = 30
    with av.open(str(paths[0])) as a, av.open(str(paths[1])) as b, av.open(str(destination), "w") as out:
        stream = out.add_stream("libx264", rate=rate)
        stream.width, stream.height = 960, 900
        stream.pix_fmt = "yuv420p"
        stream.options = {"preset": "veryfast", "crf": "18"}
        sources = [v.decode(video=0) for v in (a, b)]
        current = [next(s) for s in sources]
        origin = [f.time for f in current]
        following = [next(s, None) for s in sources]
        pending = [sorted(pairs, key=lambda p: p[key], reverse=True) for key in ("beforeSeconds", "afterSeconds")]

        def advance(side, until):
            # Capture each half at its own event PTS, even if later events drift apart.
            while True:
                next_frame = following[side]
                boundary = next_frame.time - origin[side] if next_frame else float("inf")
                label = ("before", "after")[side]
                while pending[side]:
                    pair = pending[side][-1]
                    at = pair[label + "Seconds"]
                    if at >= boundary or at > until:
                        break
                    pending[side].pop()
                    path = destination.parent / pair["file"]
                    # Keep memory bounded when the two recordings diverge in time.
                    if path.exists():
                        with Image.open(path) as saved:
                            image = saved.copy()
                    else:
                        image = Image.new("RGB", (960, 900), "#152033")
                    paint(image, current[side], side, f"{label.title()}    {pair['event']} #{pair['occurrence']}    {at:.3f} s")
                    image.save(path)
                if next_frame is None or boundary > until:
                    return
                current[side] = next_frame
                following[side] = next(sources[side], None)

        for tick in range(max(1, round(duration * rate))):
            image = Image.new("RGB", (960, 900), "#152033")
            for i, label in enumerate(("Before", "After")):
                advance(i, offsets[i] + tick / rate)
                paint(image, current[i], i, f"{label}    +{tick / rate:.3f} s")
            encoded = av.VideoFrame.from_image(image)
            encoded.pts, encoded.time_base = tick, Fraction(1, rate)
            out.mux(stream.encode(encoded))
        out.mux(stream.encode(None))
        for i in range(2):
            if pending[i]:
                advance(i, float("inf"))


def compare(before, after, out=None, align="touch", occurrence=1):
    records = [load_recording(path, align, occurrence) for path in (before, after)]
    duration = min(r[2] for r in records)
    report = {"durationSeconds": round(duration, 4), "align": align, "occurrence": occurrence}
    for label, (timeline, info, _, events) in zip(("before", "after"), records):
        at = info["anchorSeconds"]
        transfers = sum(at <= t <= at + duration for t, _ in events["focus-transfer"])
        data = timeline.get("diagnostics", {})
        known = not data.get("droppedEvents") and any("isTextInput" in e for e in data.get("events", []))
        report[label] = {**info, "metrics": metrics(timeline, at, duration),
                         "focusTransfers": transfers if known else None}
    report["comparison"] = comparison_rows(report["before"], report["after"])
    if out:
        pairs = []
        for kind in ("touch", "focus", "focus-transfer"):
            for i, ((a, _), (b, _)) in enumerate(zip(records[0][3][kind], records[1][3][kind]), 1):
                pairs.append({"event": kind, "occurrence": i, "beforeSeconds": a, "afterSeconds": b,
                              "file": f"{kind}-{i:03}.png"})
        with output_bundle(out) as work:
            render([p / "video.mp4" for p in (before, after)], [r[1]["anchorSeconds"] for r in records],
                   duration, work / "comparison.mp4", pairs)
            report["screenshots"] = pairs
            report["video"] = str(out.resolve() / "comparison.mp4")
            report["table"] = str(out.resolve() / "comparison.md")
            write_summary(work / "comparison.md", report)
            (work / "comparison.json").write_text(json.dumps(report, indent=2), encoding="utf-8")
    return report
