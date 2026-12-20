"""Summarize likely keyboard transitions using the existing browser and video clocks."""

from diagnostics import visual_series
from visual_tracking import motion, watched_series, window_points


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
    visibility = {key: value for key, value in stats.items() if key.startswith("visible")}
    return {**visibility, "motionStartMs": round(moving - start, 1) if moving is not None else None,
            "settlingMs": stats["settlingMs"], "movementPx": stats["movementPx"],
            "largestStepPx": stats["largestJumpPx"],
            "reversals": turns if stats["movementPx"] is not None and not stats["missing"] else None,
            "finalPositionErrorPx": error}


def is_transfer(blur, focus):
    if blur["type"] != "blur" or focus["type"] != "focus":
        return False
    if not (blur.get("isTextInput") and focus.get("isTextInput")):
        return False
    if blur.get("targetId") is not None and blur["targetId"] == focus.get("targetId"):
        return False
    links = [(a["relatedTargetId"], b.get("targetId")) for a, b in ((blur, focus), (focus, blur))
             if a.get("relatedTargetId") is not None]
    # Safari sometimes omits relatedTarget. Only pair adjacent, nearly simultaneous events then.
    return all(a == b for a, b in links) if links else focus["ms"] - blur["ms"] <= 50


def focus_changes(events):
    changes = []
    previous = None
    for event in events:
        if event["type"] not in ("focus", "blur") or event.get("target") in (None, "window", "document"):
            continue
        prior, previous = previous, event
        if event.get("isTextInput") is False:
            continue
        if prior and is_transfer(prior, event):
            changes[-1] = {**prior, "type": "focus-transfer", "toTarget": event["target"],
                           "toTargetId": event.get("targetId")}
            continue
        # Older recordings lack editability. A simultaneous generic focus cannot
        # establish a text transfer and should not cut off the preceding blur.
        if (changes and changes[-1]["type"] == "blur" and event["type"] == "focus"
                and "isTextInput" not in event and event["ms"] == changes[-1]["ms"]
                and event["target"].split("#")[0] not in ("input", "textarea")):
            continue
        changes.append(event)
    return changes


def viewport_summary(points, start, end, reference):
    heights = []
    for point in points:
        height = round(point["dy"], 2)
        if not heights or heights[-1] != height:
            heights.append(height)
    settled = motion(points, start, end)["settlingMs"]
    restored = reference is not None and abs(heights[-1] - reference) <= 2
    return {"heights": heights, "settledMs": settled, "restoredMs": settled if restored else None}


def keyboard_transitions(data):
    frames = data.get("frames", [])
    events = focus_changes(data.get("events", []))
    if not frames or not events:
        return []
    # A resize event can precede the next animation frame or capture a short-lived height.
    visual = [{"ms": f["ms"], "dy": f["visual"]["height"], "scale": f["visual"]["scale"]} for f in frames]
    visual.extend({"ms": e["ms"], "dy": e["height"], "scale": e["scale"]} for e in data["events"]
                  if e["type"] == "visualViewport.resize")
    visual.sort(key=lambda p: p["ms"])
    views = {"visualViewport": visual,
             "layoutViewport": [{"ms": f["ms"], "dy": f["clientHeight"]} for f in frames],
             "innerHeight": [{"ms": f["ms"], "dy": f["innerHeight"]} for f in frames]}
    watched = {selector: {"dom": points} for selector, points in watched_series(frames).items()}
    for selector, points in visual_series(data).items():
        watched.setdefault(selector, {})["visual"] = points
    transitions = []
    baseline = {}
    for i, event in enumerate(events):
        start = event["ms"]
        if event["type"] == "focus-transfer":
            transitions.append({"type": "focus-transfer", "focusEventMs": start, "target": event["target"],
                                "targetId": event.get("targetId"), "toTarget": event["toTarget"],
                                "toTargetId": event["toTargetId"]})
            continue
        end = min(start + 2000, frames[-1]["ms"])
        # A transfer can occur while the keyboard is still opening.
        for j in range(i + 1, len(events)):
            following = events[j]
            if following["type"] != "focus-transfer":
                end = min(end, following["ms"] - .01)
                break
        windows = {key: window_points(series, start, end) for key, series in views.items()}
        view = windows["visualViewport"]
        if (len(view) < 2 or any(not w or w[0]["ms"] > start for w in windows.values())
                or any(p["scale"] != view[0]["scale"] for p in view)):
            continue
        opening = event["type"] == "focus"
        change = view[-1]["dy"] - view[0]["dy"]
        if (opening and change > -100) or (not opening and change < 100):
            continue
        entry = {"type": "opening" if opening else "dismissal", "target": event["target"],
                 "focusEvent": event["type"], "focusEventMs": start, "viewportDeltaPx": round(change, 2),
                 "elements": {}}
        if opening:
            baseline = {}
        for key, window in windows.items():
            entry[key] = viewport_summary(window, start, end, baseline.get(key))
            if opening:
                baseline[key] = window[0]["dy"]
        layout, visible = entry["layoutViewport"], entry["visualViewport"]
        a, b = layout["settledMs"], visible["settledMs"]
        same_height = abs(layout["heights"][-1] - visible["heights"][-1]) <= 2
        entry["viewportMismatchMs"] = round(abs(b - a), 1) if same_height and None not in (a, b) else None
        entry["viewportSettledMs"] = b
        if not opening:
            entry["viewportRestoredMs"] = visible["restoredMs"]
        for selector, sources in watched.items():
            element = {}
            for source, points in sources.items():
                key = (selector, source)
                element[source] = describe(points, start, end, baseline.get(key))
                if opening:
                    before = window_points(points, start, start)
                    if before:
                        baseline[key] = before[0]["dy"]
            entry["elements"][selector] = element
        transitions.append(entry)
        if not opening:
            baseline = {}
    return transitions
