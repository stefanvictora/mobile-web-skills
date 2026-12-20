"""Create a timestamped contact sheet from the actual presentation times of a video."""

import bisect
import json
import math
import tempfile
from contextlib import contextmanager
from pathlib import Path

import av
from PIL import Image, ImageChops, ImageDraw, ImageOps

from screenshot_preview import write_screenshot_preview


@contextmanager
def output_bundle(destination):
    destination = destination.resolve()
    if destination.exists():
        raise ValueError(f"Choose a new output directory: {destination}")
    destination.parent.mkdir(parents=True, exist_ok=True)
    with tempfile.TemporaryDirectory(dir=destination.parent) as temp:
        work = Path(temp) / "bundle"
        work.mkdir()
        yield work
        work.rename(destination)


def inspect_clip(source, score_motion):
    times = []
    changes = []
    previous = None
    with av.open(str(source)) as video:
        if not video.streams.video:
            raise ValueError("No video track found.")
        duration = None
        for frame in video.decode(video=0):
            if frame.time is None or (times and frame.time < times[-1]):
                raise ValueError("The clip has missing or unordered presentation timestamps.")
            times.append(frame.time)
            duration = float(frame.duration * frame.time_base)
            if score_motion:
                # Large moving surfaces dominate; slight video compression noise is ignored.
                thumbnail = frame.reformat(width=64, height=96, format="rgb24").to_image().convert("L")
                score = 0
                if previous is not None:
                    histogram = ImageChops.difference(thumbnail, previous).histogram()
                    score = sum((delta - 8) * pixels for delta, pixels in enumerate(histogram) if delta > 8)
                changes.append(score)
                previous = thumbnail
    if not times:
        raise ValueError("The video contains no decodable frames.")
    return [t - times[0] for t in times], times[-1] - times[0] + (duration or 0), changes


def transition_frames(times, changes, at, ended_at=None, *, limit=12, next_start=None):
    first = max(0, bisect.bisect_right(times, max(0, at - .1)) - 1)
    end = (at if ended_at is None else ended_at) + 1.5
    if next_start is not None:
        end = min(end, next_start - .1)
    last = max(first, bisect.bisect_right(times, end) - 1)
    selected = {first, last}
    peak_index = max(range(first + 1, last + 1), key=changes.__getitem__, default=first)
    peak = changes[peak_index] if peak_index > first else 0
    # With only one or two slots per input, prioritize the strongest change.
    if limit == 1:
        return [peak_index if peak else last]
    if limit == 2 and peak and peak_index < last:
        return [peak_index, last]
    if not peak or limit == 2:
        return sorted(selected)

    # A second layout jump after a pause needs the images on both sides.
    # Ignore tiny changes such as a blinking caret when identifying pauses.
    motion = [i for i in range(first + 1, last + 1) if changes[i] >= peak * .01]
    jumps = [i for prev, i in zip(motion, motion[1:])
             if times[i] - times[prev] >= .15 and changes[i] >= peak * .1]
    if limit >= 4 and jumps:
        jump = max(jumps, key=changes.__getitem__)
        selected.update((jump - 1, jump))

    # Soften single-frame cuts so slower motion gets a share of the remaining slots.
    weights = [(i, math.sqrt(changes[i])) for i in motion if i not in selected]
    total = sum(weight for _, weight in weights)
    slots = limit - len(selected)
    cumulative = 0
    step = 1
    for i, weight in weights:
        cumulative += weight
        while step <= slots and cumulative >= total * step / (slots + 1):
            selected.add(i)
            step += 1
    return sorted(selected)


def scenario_frames(times, changes, steps, failure):
    # Waiting, checking a condition or measuring layout does not end an animation.
    inputs = [s for s in steps if s.get("dispatched") is True]
    if not inputs:
        return []
    selected = {len(times) - 1} if failure else set()
    available = 12 - len(selected)
    indices = range(len(inputs))
    if len(inputs) > available:
        indices = [round(i * (len(inputs) - 1) / (available - 1)) for i in range(available)]
    base, extra = divmod(available, len(indices))
    for i in indices:
        action = inputs[i]
        following = inputs[i + 1]["startSeconds"] if i + 1 < len(inputs) else None
        selected.update(transition_frames(times, changes, action["startSeconds"], action["endSeconds"],
                                          limit=base + (i < extra), next_start=following))
    return sorted(selected)


def save_checkpoint(frame, index, seconds, number, directory, destination):
    png = directory / f"step-{number:03}.png"
    jpeg = png.with_suffix(".preview.jpg")
    image = frame.to_image().rotate(frame.rotation, expand=True)
    image.save(png)
    preview = write_screenshot_preview(png, jpeg)
    return {"kind": "video-frame", "index": index, "seconds": seconds,
            "width": image.width, "height": image.height, "bytes": png.stat().st_size,
            "path": str(destination / png.name), "preview": {"path": str(destination / jpeg.name), **preview}}


def review_video(source, directory, *, start=None, seconds=None, steps=(), destination=None, label=None, failure=None):
    automatic = start is None and seconds is None and any(s.get("dispatched") is True for s in steps)
    if start is None:
        start = 0
    times, duration, changes = inspect_clip(source, score_motion=automatic)
    if start >= duration and start > 0:
        raise ValueError("The selected time window starts beyond the end of the video.")
    end = duration if seconds is None else min(duration, start + seconds)
    selected = scenario_frames(times, changes, steps, failure) if automatic else []
    if not selected:
        points = [start + (end - start) * i / 11 for i in range(12)]
        # A variable-rate stream can hold the same image across several requested times.
        selected = sorted({max(0, bisect.bisect_right(times, point) - 1) for point in points})
    checkpoints = {}
    if destination:
        for number, step in enumerate(steps, 1):
            if step["type"] == "screenshot":
                index = max(0, bisect.bisect_right(times, step["startSeconds"]) - 1)
                checkpoints.setdefault(index, []).append((number, step))
    last = max(selected[-1], max(checkpoints, default=0))
    thumbs = []
    with av.open(str(source)) as video:
        for i, frame in enumerate(video.decode(video=0)):
            for number, step in checkpoints.get(i, []):
                step["screenshot"] = save_checkpoint(frame, i, times[i], number, directory, destination)
            if i in selected:
                # Downsample before RGB conversion to keep full-resolution recordings affordable.
                ratio = min(320 / frame.width, 390 / frame.height, 1.0)
                small = frame.reformat(width=max(1, round(frame.width * ratio)),
                                       height=max(1, round(frame.height * ratio)), format="rgb24")
                thumbs.append(small.to_image().rotate(frame.rotation, expand=True))
            if i == last:
                break
    columns = min(4, len(thumbs))
    cell_w, cell_h = thumbs[0].size
    names = named_windows(steps, failure)
    named = [(max(0, bisect.bisect_right(times, at - .1) - 1), name) for name, (at, _) in names.items()]
    row_h = cell_h + (42 if named or label else 24)
    sheet = Image.new("RGB", (columns * cell_w, math.ceil(len(thumbs) / columns) * row_h), "#181818")
    draw = ImageDraw.Draw(sheet)
    frames = []
    for n, (index, thumb) in enumerate(zip(selected, thumbs)):
        x, y = (n % columns) * cell_w, (n // columns) * row_h
        sheet.paste(ImageOps.contain(thumb, (cell_w, cell_h)), (x, y))
        draw.text((x + 5, y + cell_h + 4), f"{times[index]:.3f} s   frame {index}", fill="white")
        entry = {"index": index, "seconds": round(times[index], 4)}
        name = label or next((name for at, name in reversed(named) if at <= index), None)
        if name:
            entry["name"] = name
            caption = name[:cell_w]
            while caption and draw.textlength(caption + "...") > cell_w - 10:
                caption = caption[:-1]
            draw.text((x + 5, y + cell_h + 21), caption + ("..." if caption != name else ""), fill="#88d9ff")
        frames.append(entry)
    sheet.save(directory / "frames.jpg", quality=92)
    return {**({"namedSteps": list(names)} if names else {}),
            "durationSeconds": round(duration, 4), "frames": len(times),
            "maxFrameGapMs": round(max((b-a for a, b in zip(times, times[1:])), default=0) * 1000, 1),
            "sheetFrames": frames}


def publish_report(directory, destination, report):
    (directory / "timeline.json").write_text(json.dumps(report, indent=2), encoding="utf-8")
    return {"video": report["video"], "sheet": str(destination / "frames.jpg"),
            "timeline": str(destination / "timeline.json"), **report["summary"]}


def named_windows(steps, failure):
    windows = {s["name"]: (s["startSeconds"], s["endSeconds"]) for s in steps if s.get("name")}
    if failure and failure.get("name") and failure.get("attemptSeconds") is not None:
        windows.setdefault(failure["name"], (failure["attemptSeconds"], failure["seconds"]))
    return windows


def review_file(source, destination, start, seconds, *, step=None, show_touches=False):
    source, destination = source.resolve(), destination.resolve()
    timeline = {}
    if source.is_dir():
        if step is not None or show_touches or (source / "timeline.json").is_file():
            timeline = json.loads((source / "timeline.json").read_text(encoding="utf-8"))
        source = source / "video.mp4"
    elif step is not None or show_touches:
        raise ValueError("For --step or --show-touches pass the recording directory containing timeline.json and video.mp4.")
    steps = timeline.get("gestures", [])
    failure = timeline.get("failure")
    if step is not None:
        windows = named_windows(steps, failure)
        if step not in windows:
            raise ValueError(f"Unknown step {step!r}. Named steps: {list(windows) or 'none'}")
        at, end = windows[step]
        start = max(0, at - .1)
        if seconds is None:
            seconds = end + 1.5 - start
    with output_bundle(destination) as work:
        summary = review_video(source, work, start=start, seconds=seconds, label=step, steps=steps, failure=failure)
        if "diagnostics" in timeline:
            from keyboard_transition import keyboard_transitions
            data = timeline["diagnostics"]
            begin = start or 0
            end = begin + seconds if seconds else summary["durationSeconds"]
            transitions = [t for t in keyboard_transitions(data)
                           if begin <= data["startSeconds"] + t["focusEventMs"] / 1000 <= end]
            if transitions:
                summary["keyboardTransitions"] = transitions
        if show_touches:
            from touch_video import render_touches
            render_touches(source, work / "touches.mp4", steps)
            summary["touches"] = str(destination / "touches.mp4")
        return publish_report(work, destination, {"video": str(source), "summary": summary})
