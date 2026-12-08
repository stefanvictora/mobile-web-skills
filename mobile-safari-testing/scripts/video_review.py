"""Create a timestamped contact sheet from the actual presentation times of a video."""

import bisect
import json
import math
import tempfile
from contextlib import contextmanager
from pathlib import Path

import av
from PIL import Image, ImageChops, ImageDraw, ImageOps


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
    total = sum(changes[first + 1:last + 1])
    if not total:
        return sorted({first, last}) if next_start is not None or limit != 12 else []
    selected = {first, last}
    cumulative = 0
    step = 1
    for i in range(first + 1, last + 1):
        cumulative += changes[i]
        while step <= limit - 2 and cumulative >= total * step / (limit - 1):
            selected.add(i)
            step += 1
    return sorted(selected)


def review_video(source, directory, *, start=0, seconds=None, tap_time=None, gesture_window=None, gesture_windows=None):
    windows = list(gesture_windows or [])
    if not windows and gesture_window:
        windows = [gesture_window]
    if not windows and tap_time is not None:
        windows = [(tap_time, tap_time)]
    times, duration, changes = inspect_clip(source, score_motion=bool(windows))
    if start >= duration and start > 0:
        raise ValueError("The selected time window starts beyond the end of the video.")
    end = duration if seconds is None else min(duration, start + seconds)
    selected = set()
    for i, window in enumerate(windows):
        next_start = windows[i + 1][0] if i + 1 < len(windows) else None
        selected.update(transition_frames(times, changes, *window, limit=max(2, 12 // len(windows)), next_start=next_start))
    selected = sorted(selected)
    if not selected:
        points = [start + (end - start) * i / 11 for i in range(12)]
        # A variable-rate stream can hold the same image across several requested times.
        selected = sorted({max(0, bisect.bisect_right(times, point) - 1) for point in points})
    thumbs = []
    with av.open(str(source)) as video:
        for i, frame in enumerate(video.decode(video=0)):
            if i in selected:
                # Downsample before RGB conversion to keep full-resolution recordings affordable.
                ratio = min(320 / frame.width, 390 / frame.height, 1.0)
                small = frame.reformat(width=max(1, round(frame.width * ratio)),
                                       height=max(1, round(frame.height * ratio)), format="rgb24")
                thumbs.append(small.to_image().rotate(frame.rotation, expand=True))
            if i == selected[-1]:
                break
    columns = min(4, len(thumbs))
    cell_w, cell_h = thumbs[0].size
    sheet = Image.new("RGB", (columns * cell_w, math.ceil(len(thumbs) / columns) * (cell_h + 24)), "#181818")
    draw = ImageDraw.Draw(sheet)
    for n, (index, thumb) in enumerate(zip(selected, thumbs)):
        x, y = (n % columns) * cell_w, (n // columns) * (cell_h + 24)
        sheet.paste(ImageOps.contain(thumb, (cell_w, cell_h)), (x, y))
        draw.text((x + 5, y + cell_h + 4), f"{times[index]:.3f} s   frame {index}", fill="white")
    sheet.save(directory / "frames.jpg", quality=92)
    return {"durationSeconds": round(duration, 4), "frames": len(times),
            "maxFrameGapMs": round(max((b-a for a, b in zip(times, times[1:])), default=0) * 1000, 1),
            "sheetFrames": [{"index": i, "seconds": round(times[i], 4)} for i in selected]}


def publish_report(directory, destination, report):
    (directory / "timeline.json").write_text(json.dumps(report, indent=2), encoding="utf-8")
    return {"video": report["video"], "sheet": str(destination / "frames.jpg"),
            "timeline": str(destination / "timeline.json"), **report["summary"]}


def review_file(source, destination, start, seconds):
    source, destination = source.resolve(), destination.resolve()
    with output_bundle(destination) as work:
        summary = review_video(source, work, start=start, seconds=seconds)
        return publish_report(work, destination, {"video": str(source), "summary": summary})
