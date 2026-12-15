"""Illustrate confirmed touch paths over a copy of the native display stream."""
from fractions import Fraction

import av
from PIL import ImageDraw


def contacts(steps):
    for step in steps:
        paths = step.get("panelPaths")
        # Older recordings store native points for taps only.
        if not paths and step.get("input") in ("native-panel-tap", "native-panel-long-press") and step.get("point"):
            paths = [step["point"] * 2]
        if not paths:
            continue
        start, end = step["startSeconds"], step["endSeconds"]
        offsets = step.get("tapStartSeconds", [0])
        for i, offset in enumerate(offsets):
            at = start + offset
            until = start + offsets[i + 1] if i + 1 < len(offsets) else end
            if len(offsets) > 1:
                until = min(until, at + .09)
            hold = step.get("hold", 0) if step["type"] == "drag" else 0
            yield at, at + hold, until, paths


def draw_contacts(image, at, touches):
    draw = ImageDraw.Draw(image, "RGBA")
    radius = max(5, round(min(image.size) * .029))
    for start, moving, end, paths in touches:
        if not start <= at < end + .16:
            continue
        t = min(1, max(0, (at - moving) / max(.001, end - moving)))
        fade = 1 - max(0, at - end) / .16
        for x, y, x2, y2 in paths:
            cx, cy = (x + (x2-x)*t) * image.width, (y + (y2-y)*t) * image.height
            r = radius * (1.4 - .4 * fade)
            box = (cx-r, cy-r, cx+r, cy+r)
            draw.ellipse(box, fill=(0, 144, 255, round(114*fade)), outline=(0, 55, 120, round(220*fade)),
                         width=max(2, radius // 5))
            draw.ellipse(box, outline=(255, 255, 255, round(255*fade)), width=max(1, radius // 10))


def render_touches(source, destination, steps):
    touches = list(contacts(steps))
    if not touches:
        raise ValueError("No completed touch paths in this recording.")
    # Render on the raw panel before applying the same display matrix as the
    # original. Sample held frames too: a tap may fall entirely between two PTS.
    rate = 30
    with av.open(str(source)) as video, av.open(str(destination), "w") as movie:
        frames = video.decode(video=0)
        current = next(frames)
        origin = current.pts * current.time_base
        stream = movie.add_stream("libx264", rate=rate)
        stream.width, stream.height = current.width, current.height
        stream.pix_fmt = "yuv420p"
        stream.options = {"preset": "veryfast", "crf": "18"}
        stream.set_display_rotation(current.rotation)
        tick = 0
        while current is not None:
            following = next(frames, None)
            end = (following.pts * following.time_base if following is not None
                   else (current.pts + current.duration) * current.time_base)
            while tick < (end - origin) * rate:
                at = tick / rate
                image = current.to_image()
                draw_contacts(image, at, touches)
                frame = av.VideoFrame.from_image(image)
                frame.pts, frame.time_base = tick, Fraction(1, rate)
                movie.mux(stream.encode(frame))
                tick += 1
            current = following
        movie.mux(stream.encode(None))
