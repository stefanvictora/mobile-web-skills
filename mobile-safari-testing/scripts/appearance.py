"""Measure rendered color in fixed display regions, including gaps between views."""
from PIL import Image, ImageChops, ImageStat

CHANNEL_DELTA = 7
AREA_PERCENT = 5
MAX_FLASH_MS = 300


def coverage(diff):
    red, green, blue = diff.split()
    peak = ImageChops.lighter(red, ImageChops.lighter(green, blue))
    return round(100 * sum(peak.histogram()[CHANNEL_DELTA:]) / (peak.width * peak.height), 2)


def metrics(points):
    if not points:
        return {}
    values = [p["brightness"] for p in points]
    return {"frames": len(points), "minBrightness": min(values), "maxBrightness": max(values),
            "changedFrames": sum(p["changedPercent"] >= AREA_PERCENT for p in points),
            "flashFrames": sum(p["flash"] for p in points)}


def mark_flashes(points):
    """The first and last samples lie inside the endpoint envelope by definition."""
    flashes = []
    start = None
    for i, point in enumerate(points):
        if point["outsidePercent"] >= AREA_PERCENT:
            if start is None:
                start = i
        elif start is not None:
            duration = round(point["ms"] - points[start]["ms"], 2)
            if duration <= MAX_FLASH_MS:
                run = points[start:i]
                for sample in run:
                    sample["flash"] = True
                peak = max(run, key=lambda p: p["outsidePercent"])
                flashes.append({"startMs": points[start]["ms"], "durationMs": duration,
                                "frames": len(run), "peakVideoSeconds": peak["videoSeconds"],
                                "peakPercent": peak["outsidePercent"]})
            start = None
    return flashes


class Appearance:
    def __init__(self, box):
        self.box = box
        self.bounds = None
        self.samples = []
        self.points = []

    def inner_bounds(self, image):
        b = self.box
        left = max(0, min(image.width - 1, round(b["left"] * image.width)))
        top = max(0, min(image.height - 1, round(b["top"] * image.height)))
        right = min(image.width, left + max(1, round(b["width"] * image.width)))
        bottom = min(image.height, top + max(1, round(b["height"] * image.height)))
        # Leave room for resampling and small differences between screenshot and stream geometry.
        dx, dy = round((right - left) * .05), round((bottom - top) * .05)
        return left + dx, top + dy, right - dx, bottom - dy

    def observe(self, image, ms, seconds):
        if self.bounds is None:
            self.bounds = self.inner_bounds(image)
        # Retain only a small spatial grid. Averaging the entire area would hide local flashes.
        grid = image.resize((32, 32), Image.Resampling.BOX, box=self.bounds)
        self.samples.append(grid)
        rgb = ImageStat.Stat(grid).mean
        brightness = .299 * rgb[0] + .587 * rgb[1] + .114 * rgb[2]
        self.points.append({"ms": ms, "videoSeconds": round(seconds, 6), "flash": False,
                            "brightness": round(brightness, 2), "rgb": [round(c, 2) for c in rgb],
                            "changedPercent": coverage(ImageChops.difference(grid, self.samples[0]))})

    def result(self, elements):
        if not self.samples:
            return {"summary": {"error": "No video frames decoded."}}
        # A normal transition can interpolate between different starting and ending colors.
        first, last = self.samples[0], self.samples[-1]
        low, high = ImageChops.darker(first, last), ImageChops.lighter(first, last)
        for grid, point in zip(self.samples, self.points):
            outside = ImageChops.lighter(ImageChops.subtract(low, grid), ImageChops.subtract(grid, high))
            point["outsidePercent"] = coverage(outside)
        flashes = mark_flashes(self.points)
        opacities = [e["effectiveOpacity"] for e in elements if "effectiveOpacity" in e]
        summary = {**metrics(self.points), "flashes": flashes,
                   "minEffectiveOpacity": min(opacities, default=None),
                   "maxEffectiveOpacity": max(opacities, default=None)}
        return {"summary": summary, "calibration": self.box, "sampleBounds": self.bounds, "points": self.points}
