---
name: mobile-safari-testing
description: Test web apps in Safari on a USB-connected iPhone or iPad. Exercise native taps, swipes and two-finger pinches, check keyboard layout and visual viewport changes, and capture device screenshots. Record UI transitions or review existing screen recordings offline.
---

# Test a web app in iOS Safari

Run the CLI from the **project under test** so artifacts land in that project. Resolve `scripts/iphone.py` relative to this skill. The personal installation on Windows uses this path.

```powershell
$cli = Join-Path $env:USERPROFILE '.codex/skills/mobile-safari-testing/scripts/iphone.py'
```

For a live test, run `uv run --python 3.14 --script $cli doctor` and set `$url` to the page you want to test. Use a staging URL or a dev server listening on an address the phone can reach. In Safari, `localhost` points to the phone. For an existing video, go straight to [Review a recording](#review-a-recording).

## Read screenshots

For `screenshot` and `keyboard --out`, **open `screenshot.preview.path` first**. Use the JPEG to inspect layout, keyboard visibility and overlap. Open the full PNG at `screenshot.path` only when you need more detail, such as small text, fine lines or a pixel-level comparison. With `--out artifacts/test.png`, the preview is `artifacts/test.preview.jpg`. Reusing the output path replaces both files.

The default device image includes the native keyboard and Safari controls. To capture just the visible web content, use `--image page`. The output identifies the image type in `screenshot.kind`. Both types include a preview.

## Check keyboard layout

Choose a unique, editable field. Use `--watch` for elements that might move or become covered, such as a fixed footer or submit button. Repeat the flag to watch several elements.

```powershell
$url = 'https://staging.example.org/checkout'
uv run --python 3.14 --script $cli keyboard $url --field '#email' --watch 'button[type=submit]' --out artifacts/iphone-before.png
```

`keyboard` opens or reuses the visible test tab. It blurs the current field for the baseline, then focuses the selected field through WebKit with an emulated user gesture. Compare `before` and `viewport`. Check the field's `focused` flag, the watched rectangles and `visualHeightDelta` (after minus before, in CSS pixels). Check the preview for overlap. An iPad floating keyboard can cover a field while the visual viewport height stays constant.

After a UI change, reload the visible tab with `reload $url` and repeat with the same selectors and a fresh output path. Compare the field, button and available space before reporting the fix.

## Test a native tap

Use `tap --selector` to exercise touch handlers, check an obstructed target or open the keyboard with a native touch. Choose a CSS selector that matches exactly one element in the visible tab's main document.

```powershell
uv run --python 3.14 --script $cli open $url
uv run --python 3.14 --script $cli viewport $url --watch '#email'
uv run --python 3.14 --script $cli tap $url --selector '#email'
uv run --python 3.14 --script $cli viewport $url --watch '#email'
uv run --python 3.14 --script $cli screenshot $url --out artifacts/iphone-tapped.png
```

The CLI samples points on the visible target and briefly displays a marker to map a hittable point to the device panel. A successful `receipt.hitTarget` confirms that the element or a descendant received a trusted touch `pointerdown`.

- **`target_obscured`** — `blocker` identifies the element at the first sampled point. With `dispatched: false`, inspect what covers the target before retrying.
- **`calibration_failed` with `markers: 0`** — inspect a device screenshot. Safari's tab overview or a native text menu can cover the page while WebKit reports it as visible. Bring the test page forward, dismiss any covering menu and measure the baseline again. Also reset the baseline if someone taps the device during the test.
- **An error with `dispatched: true` or `null`** — check the page state before another tap. The action may already have taken effect, especially if it triggered navigation.

For a point inside a canvas or another target without its own DOM element, use `tap $url $x $y`. Derive the coordinates from a current device screenshot as fractions of the panel in its native orientation, accounting for rotation.

## Test a native swipe

Use `swipe $url up|down|left|right` in the visible test tab. Directions describe the finger on the screen as held. Use `up` to scroll further down a page. For a carousel or nested scroller, pass a unique CSS selector for its container. The CLI finds a hittable path inside it and reports whether a trusted touch started on the target or a descendant.

```powershell
uv run --python 3.14 --script $cli swipe $url up
uv run --python 3.14 --script $cli swipe $url left --selector '#carousel' --watch '#carousel .slide:first-child'
```

With a selector, check `receipt.hitTarget` for the start of the gesture and the watched slide for its effect. A `selector_count` error includes the number of matches. A `target_obscured` error identifies the blocker. If either reports `dispatched: false`, adjust the selector or clear the obstruction before retrying.

For a custom path inside a canvas, `swipe $url --points 0.8 0.7 0.2 0.7 --duration 0.4` moves left at 70% of the screen height. Values are start X/Y and end X/Y, from 0 to 1 across the whole screen as held, measured from the top left. Duration is in seconds.

Check the effect in the JSON. Compare `before.scroll.y` and `after.scroll.y` for page scrolling, or a watched child's `x` or `y` in `before.elements` and `after.elements` for a scrollable container. `dispatched` confirms device input. If the gesture navigates, or an animation is still running, inspect the resulting tab or take a screenshot before repeating it.

## Test a two-finger pinch

Use `out` to spread two fingers and zoom in, or `in` to bring them together and zoom out. Omit the selector for a gesture in the visible page. To target a map, image or canvas, pass its unique CSS selector.

```powershell
uv run --python 3.14 --script $cli pinch $url out
uv run --python 3.14 --script $cli pinch $url in --selector '#map' --factor 1.5 --watch '#map .tile'
```

By default the wider finger spacing is twice the narrower spacing. Set `--factor` above 1 to change that ratio and `--duration` for the travel time in seconds. The CLI fits the gesture to the visible area. Use `--axis horizontal` or `--axis vertical` when testing a control that responds along one axis.

Check `receipt.contacts` for the two trusted starting touches and `receipt.hitTarget` for whether both landed on the target. For page zoom, compare `before.visual.scale` and `after.visual.scale`. A map or canvas can handle the gesture itself while the page scale stays constant. Check its zoom indicator, a watched element's size, or a screenshot for that case. Use the observed change when reporting the result.

## Record a keyboard transition

On iOS 27+, open the test tab and record the action that triggers the transition. Use a new output directory for each run. Here `#composer` opens the keyboard and `.composer-bar` is the element whose position matters.

```powershell
uv run --python 3.14 --script $cli open $url
uv run --python 3.14 --script $cli record $url --tap '#composer' --watch '.composer-bar' --seconds 2 --out artifacts/keyboard-open
```

`record` waits for the first complete keyframe before sending input. To capture dismissal, start with the keyboard open and tap the app's dismiss control. For a manual recording, omit the gesture flags and act when the CLI reports it is ready. The silent video covers the entire display.

**Open `frames.jpg` first.** Each label gives the frame's video timestamp. For an automated gesture, the sheet selects up to twelve frames based on visible changes during and around the gesture. In `timeline.json`, the PC timestamps input and viewport measurements. Alignment with the video is approximate. Inspect `video.mp4` before attributing a gap between frames to an animation hitch.

## Record a swipe or pinch

Choose one gesture and a unique CSS selector. Use `--watch` on a moving slide or a scaling map feature to measure the effect visible in the video.

```powershell
uv run --python 3.14 --script $cli record $url --swipe left --selector '#carousel' --watch '#carousel .slide:first-child' --out artifacts/carousel-left
uv run --python 3.14 --script $cli record $url --pinch out --selector '#map' --factor 1.8 --duration 0.8 --seconds 2 --watch '#tile' --out artifacts/map-zoom
```

`--duration` controls finger travel. `--seconds` controls how long recording continues after the gesture (0.25–12 seconds). Pinches also accept `--axis`. Two small calibration markers can appear in the video before input starts. In `timeline.json`, use `gesture.startSeconds` and `gesture.endSeconds` to locate the input, `gesture.receipt.hitTarget` to confirm the target, and `samples` to check the effect. A pinch receipt includes both contacts.

### Combine gestures in one recording

Use `--then` when the next gesture depends on the state produced by the previous one. For example, swipe a carousel, then pinch the image on its active slide. Choose the active-slide selector used by the app.

```powershell
uv run --python 3.14 --script $cli record $url --swipe left --selector '#carousel' --then --pinch out --selector '#carousel [aria-current="true"] img' --factor 1.8 --watch '#carousel [aria-current="true"] img' --out artifacts/gallery-zoom
```

Each step takes its own gesture options. `--out` and `--watch` apply to the whole clip. `--seconds` sets the tail after the last gesture. The recorder resolves each selector when its step starts and briefly waits for a following target to appear or settle. Keep the same test URL visible throughout. Read `timeline.json` → `gestures` in order for each confirmed target, touch receipt and time range.

If a step fails after video has started, `record` exits with an error and returns the saved `video`, `sheet` and `timeline` paths in its JSON on stderr. Open the last frame in `frames.jpg` and check `timeline.json` → `failure` in a recording marked `partial`. Use `seconds` to locate the failure in the clip and `selector`, `blocker` or `count` to distinguish a visible obstruction from a selector mismatch. `step` is one-based, `completedSteps` counts confirmed gestures, and `dispatched` refers to the reported step. Check the current page state before retrying. Saving a clip requires a decodable frame; a `saveError` describes a failure while publishing it.

## Review a recording

Use `review` offline on an existing MOV or MP4, including a `video.mp4` from `record`. Narrow the frame sheet to the transition with `--start` and `--seconds`. This example covers 1.2–1.8 seconds and writes to a new directory.

```powershell
uv run --python 3.14 --script $cli review ./recording.mov --start 1.2 --seconds 0.6 --out artifacts/keyboard-detail
```

## Troubleshoot device access

- **USB and Web Inspector.** Unlock the device, trust the PC and enable **Settings → Apps → Safari → Advanced → Web Inspector**. If several devices are connected, list them with `uvx --from pymobiledevice3==11.72.0 pymobiledevice3 usbmux list`, then pass `--udid ID` before the subcommand.
- **Safari tab.** To open a new tab, start with an ordinary webpage loaded in Safari. `open` preserves that page. Measurements require the exact visible URL, including path, query and fragment. After a redirect, use the final URL.
- **Developer Mode.** Full-device images and native gestures require Developer Mode and a mounted developer image. Confirm Developer Mode on the device after its restart. For initial setup or after a reboot, mount the image with `uvx --from pymobiledevice3==11.72.0 pymobiledevice3 mounter auto-mount`.
