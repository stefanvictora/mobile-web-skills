"""Compare recording bundles at the first trusted contact, offline."""
import json
from fractions import Fraction

import av
from PIL import Image, ImageDraw, ImageOps

from diagnostics import first_touch
from video_review import output_bundle
from visual_tracking import motion, visual_motion


def load_recording(directory):
    timeline = json.loads((directory / "timeline.json").read_text(encoding="utf-8"))
    touch = first_touch(timeline.get("diagnostics", {}))
    source = "browser"
    if touch is None:
        source = "confirmed gesture dispatch"
        touch = next((g["startSeconds"] for g in timeline.get("gestures", [])
                      if g.get("receipt", {}).get("trusted") and g["receipt"].get("hitTarget")), None)
    if touch is None:
        source = "screen tap dispatch (unconfirmed)"
        touch = next((g["startSeconds"] for g in timeline.get("gestures", [])
                      if g["type"] == "tap-screen" and g.get("dispatched")), None)
    if touch is None:
        raise ValueError(f"No touch in {directory}. Record a tap or use --diagnostics for manual touches.")
    duration = timeline["summary"]["durationSeconds"]
    if not 0 <= touch < duration:
        raise ValueError(f"Touch outside video in {directory}.")
    return timeline, {"directory": str(directory), "touchSeconds": touch, "alignment": source}, duration - touch


def metrics(timeline, touch, duration):
    data = timeline.get("diagnostics", {})
    frames = data.get("frames") or timeline.get("samples", [])
    start = (touch - data.get("startSeconds", 0)) * 1000
    end = start + duration * 1000
    series = {}
    for frame in frames:
        at = frame["ms"] if "ms" in frame else frame["seconds"] * 1000
        for key in ("height", "offsetTop", "pageTop"):
            series.setdefault("visualViewport." + key, []).append({"ms": at, "dy": frame["visual"].get(key)})
        for element in frame["elements"]:
            series.setdefault("DOM y " + element["selector"], []).append({"ms": at, "dy": element.get("y")})
    result = {name: motion(points, start, end) for name, points in series.items()}
    if "tracking" in data:
        track = data["tracking"]
        result["video y " + track["summary"]["selector"]] = visual_motion(track["points"], start, end)
    return result


def render(paths, offsets, duration, destination):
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
        for tick in range(round(duration * rate)):
            image = Image.new("RGB", (960, 900), "#152033")
            draw = ImageDraw.Draw(image)
            for i, label in enumerate(("Before", "After")):
                while following[i] is not None and following[i].time - origin[i] <= offsets[i] + tick / rate:
                    current[i] = following[i]
                    following[i] = next(sources[i], None)
                frame = current[i]
                thumb = ImageOps.contain(frame.to_image().rotate(frame.rotation, expand=True), (472, 858))
                x = 480 * i
                image.paste(thumb, (x + (480 - thumb.width) // 2, 36 + (858 - thumb.height) // 2))
                draw.text((x + 16, 10), f"{label}    +{tick / rate:.3f} s", fill="white", font_size=16)
            encoded = av.VideoFrame.from_image(image)
            encoded.pts, encoded.time_base = tick, Fraction(1, rate)
            out.mux(stream.encode(encoded))
        out.mux(stream.encode(None))


def compare(before, after, out=None):
    records = [load_recording(path) for path in (before, after)]
    duration = min(r[2] for r in records)
    report = {"durationSeconds": round(duration, 4)}
    for label, (timeline, info, _) in zip(("before", "after"), records):
        report[label] = {**info, "metrics": metrics(timeline, info["touchSeconds"], duration)}
    if out:
        with output_bundle(out) as work:
            render([p / "video.mp4" for p in (before, after)], [r[1]["touchSeconds"] for r in records],
                   duration, work / "comparison.mp4")
            report["video"] = str(out.resolve() / "comparison.mp4")
            (work / "comparison.json").write_text(json.dumps(report, indent=2), encoding="utf-8")
    return report
