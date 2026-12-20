"""Summarize likely keyboard transitions using the existing browser and video clocks."""

from visual_tracking import motion, window_points


def describe(points, start, end, baseline):
    window = window_points(points, start, end)
    stats = motion(window, start, end)
    initial = window[0]["dy"] if window and window[0]["ms"] <= start else None
    final = window[-1]["dy"] if window else None
    moving = next((p["ms"] for p in window if initial is not None and p["dy"] is not None
                   and abs(p["dy"] - initial) > 2), None)
    # Ignore subpixel jitter and never infer a direction change across a tracking gap.
    turns = 0
    pivot = None
    direction = 0
    for p in window:
        y = p["dy"]
        if y is None or pivot is None:
            pivot, direction = y, 0
        elif abs(y - pivot) > 2:
            sign = 1 if y > pivot else -1
            turns += int(direction != 0 and sign != direction)
            pivot, direction = y, sign
        elif (y - pivot) * direction > 0:
            pivot = y
    error = None
    if baseline is not None and final is not None and stats["settlingMs"] is not None:
        error = round(abs(final - baseline), 2)
    return {"motionStartMs": round(moving - start, 1) if moving is not None else None,
            "settlingMs": stats["settlingMs"], "movementPx": stats["movementPx"],
            "largestStepPx": stats["largestJumpPx"],
            "reversals": turns if stats["movementPx"] is not None and not stats["missing"] else None,
            "finalPositionErrorPx": error}


def keyboard_transitions(data):
    frames = data.get("frames", [])
    events = [e for e in data.get("events", []) if e["type"] in ("focus", "blur") and e.get("target")
              and e["target"] not in ("window", "document")]
    if not frames or not events:
        return []
    viewport = [{"ms": f["ms"], "dy": f["visual"]["height"], "scale": f["visual"]["scale"]} for f in frames]
    watched = {el["selector"]: [{"ms": f["ms"], "dy": f["elements"][i].get("y")} for f in frames]
               for i, el in enumerate(frames[0]["elements"])}
    tracking = data.get("tracking")
    transitions = []
    baseline = {}
    for i, event in enumerate(events):
        start = event["ms"]
        end = min(start + 2000, frames[-1]["ms"])
        if i + 1 < len(events):
            end = min(end, events[i + 1]["ms"] - .01)
        view = window_points(viewport, start, end)
        if len(view) < 2 or view[0]["ms"] > start or any(p["scale"] != view[0]["scale"] for p in view):
            continue
        opening = event["type"] == "focus"
        change = view[-1]["dy"] - view[0]["dy"]
        if (opening and change > -100) or (not opening and change < 100):
            continue
        if opening:
            baseline = {"height": view[0]["dy"], "dom": {}}
            for selector, points in watched.items():
                baseline["dom"][selector] = window_points(points, start, end)[0]["dy"]
            if tracking:
                video = window_points(tracking["points"], start, end)
                if video and video[0]["ms"] <= start:
                    baseline["visual"] = video[0]["dy"]
        settled = motion(view, start, end)["settlingMs"]
        entry = {"type": "opening" if opening else "dismissal", "target": event["target"],
                 "focusEvent": event["type"], "focusEventMs": start, "viewportDeltaPx": round(change, 2),
                 "viewportSettledMs": settled, "elements": {}}
        if not opening:
            restored = baseline and abs(view[-1]["dy"] - baseline["height"]) <= 2
            entry["viewportRestoredMs"] = settled if restored else None
        for selector, points in watched.items():
            reference = baseline.get("dom", {}).get(selector) if not opening else None
            element = {"dom": describe(points, start, end, reference)}
            if tracking and selector == tracking["summary"]["selector"]:
                element["visual"] = describe(tracking["points"], start, end,
                                             baseline.get("visual") if not opening else None)
            entry["elements"][selector] = element
        transitions.append(entry)
        if not opening:
            baseline = {}
    return transitions
