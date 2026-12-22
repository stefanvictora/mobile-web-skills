---
name: mobile-safari-testing
description: Test web apps in Safari on a USB-connected iPhone or iPad. Inspect interactive controls, replay and trace native gesture or typing scenarios, check keyboard layout and viewport changes, and capture device screenshots. Diagnose background flicker, record UI transitions or review existing screen recordings offline.
---

# Test a web app in iOS Safari

Run the CLI from the **project under test** so artifacts land in that project. Resolve `scripts/iphone.py` relative to the directory containing this SKILL.md. The PowerShell example assumes a user installation under `$HOME/.agents/skills`. Adjust the path for other installations.

```powershell
$cli = Join-Path $HOME '.agents/skills/mobile-safari-testing/scripts/iphone.py'
```

For a live test, set `$url` to the exact page the phone can reach. In Safari, `localhost` points to the phone. Reuse an existing URL or, when available, use `mobile-web-preview` to serve a local app or prototype over Tailscale. For controlled device tests, choose explicit reloads so a rebuild cannot interrupt a gesture. After a successful build, use `reload $url` when the test calls for a fresh page.

For an existing video, go straight to [Review a recording](#review-a-recording).

## Choose an action

If the exact page is already visible in Safari, start with the action you need. Otherwise use `open $url`. Keep that URL in the foreground during the test. The commands below are examples you can use independently. To test the checkout, set `$cli = './mobile-safari-testing/scripts/iphone.py'`.

```powershell
function Invoke-IPhone { uv run --python 3.14 --script $cli @args }
Invoke-IPhone open $url
Invoke-IPhone inspect $url --interactive
Invoke-IPhone run $url --tap '#show' --then --visible '#dialog' --then --tap '#close' --then --hidden '#dialog'
```

- **Check readiness** with `doctor` when the connection is uncertain. `doctor $url` also checks for the exact visible tab without opening it. In `capabilities`, `untested` means the probe did not exercise that service. Developer Mode alone cannot confirm native input or recording. With Web Inspector alone you can still inspect, measure, or capture a page with `screenshot $url --image page --out page.png`.
- **Find a target** with `inspect`. Use `--selector '#form'` to scope the search and `--limit 20` to bound the output. Check `total` and `truncated`. Names and roles are inferred from the main document. Custom controls may be missing. A sampled `hittable` point helps diagnose overlays. Re-inspect after layout changes, especially for positional selectors.
- **Test one gesture** with a standalone command. Use `run` for several steps, `trace` to diagnose events, and `--record NEW_DIR` on either to capture video. Existing `record $url --out NEW_DIR` accepts the same steps. Leave out steps on `record` for manual capture.
- **Verify an effect** with a condition. A trusted start confirms contact. Check the resulting UI separately, especially when Safari may open a native menu or the app may reject a drop.

| Action | Standalone after the launcher | Step inside `run`, `trace` or `record` |
| --- | --- | --- |
| Inspect controls | `inspect $url --selector '#form' --limit 10` | `--inspect '#form' --limit 10` |
| Measure layout | `viewport $url --watch '#dock'` | `--viewport before --watch '#dock'` |
| Pinch the viewport | `pinch $url out` | `--pinch out` |
| Hold | `long-press $url --selector '#message' --duration .8` | `--long-press '#message' --duration .8` |
| Two quick taps | `double-tap $url --selector '#photo'` | `--double-tap '#photo'` |
| Tap burst | `tap $url --selector '#like' --count 5 --interval .08` | `--tap '#like' --count 5 --interval .08` |
| Native screen point | `tap $url $x $y` | `--tap-screen $x $y --name 'Dismiss keyboard'` |
| Reorder | `drag $url --from '#a' --to '#b' --hold .5 --duration .3` | `--drag '#a' --to '#b' --hold .5 --duration .3` |
| Quick swipe | `flick $url up --selector '#feed'` | `--flick up --selector '#feed'` |
| Two stationary fingers | `two-finger-tap $url --selector '#map'` | `--two-finger-tap '#map'` |
| Enter text | `type $url --selector '#name' --text 'Alex'` | `--type 'Alex' --selector '#name'` |
| Named key | `key $url Backspace` | `--key Backspace` |
| Check a condition | `wait $url --focused '#name'` | `--focused '#name'` |

Time values are in seconds. Drag requires both targets visible together. The finger stays down through the hold and movement. A flick defaults to .1 seconds of travel. For repeated taps, `--interval` is the requested pause from release to the next press. Read `tapStartSeconds` for host dispatch times and `receipt.taps[].milliseconds` for page event timestamps.

`type` focuses a unique editable field and sends native keystrokes at the caret. It supports printable US ASCII, assumes a US hardware layout and can hide the software keyboard. Use `keyboard` for layout measurements with the onscreen keyboard. Use test data. Command histories, recordings and page errors can contain private information. `confirmedKeys` counts trusted keydowns observed by Safari. The app can still transform or reject input. Check the effect before sending Enter. If confirmation fails, inspect the current field before retrying.

## Run a scenario

Separate actions with `--then`. Keep each action's options in the same step. Choose `--visible`, `--hidden`, `--focused` or `--stable` with a unique selector. By default each condition waits up to 3 seconds. Set `--timeout 0` for an immediate assertion of visibility, absence or focus. Hidden includes missing and outside the visual viewport. Stable requires a visible rectangle unchanged for at least 150 ms. Use `--wait .15` for a deliberate pause.

```powershell
Invoke-IPhone trace $url --type 'Alex' --selector '#name' --then --tap '#save' --then --visible '#saved' --timeout 5
Invoke-IPhone run $url --watch '#dock' --viewport before --then --tap '#name' --then --focused '#name' --then --viewport focused --then --inspect '#form' --limit 10
Invoke-IPhone run $url --fast --tap '#plus' --then --wait .06 --then --tap '#minus' --record artifacts/quick
```

`--viewport LABEL` captures the current layout and all session-wide `--watch` targets at that step. `--inspect html` lists controls across the document. Both work without native input. Read `steps` in the response or `gestures` in a recording timeline. Focus can precede keyboard animation, so choose the measurement point for the effect under test.

For a watched element, check `display`, `visibility`, its own `opacity` and `effectiveOpacity` (multiplied through ancestors). `effectiveVisible` requires a rendered box, nonzero opacity and overlap with the visual viewport. CSS and geometry cannot establish whether another layer, clipping or a native control covers those pixels. Verify uncertain cases in the video.

Use the default mode when a step reveals or moves the next target. Use `--fast` only for targets already visible together. It calibrates selector gestures before the first input and rechecks the target at dispatch. A change can abort the plan. Host and device overhead affect timing. Subtract the previous `endSeconds` from the next `startSeconds` for the actual host gap.

For replay, save a JSON object with a nonempty `steps` array to `scenario.json`. Add a scenario `name` and a list of selectors to `watch` as needed. Keep the URL and output paths on the command line so the file works across builds. Each step uses flag names without the leading dashes and numbers for timing and counts. Use unique step names to find transitions in recordings and failures. Additional `--watch` flags extend the file's watch list.

```json
{
  "name": "Dialog dismissal",
  "watch": ["#dialog"],
  "steps": [
    {"tap": "#open", "name": "Open dialog"},
    {"stable": "#dialog", "timeout": 2},
    {"screenshot": "Dialog visible"},
    {"tap": "#close", "name": "Close dialog"},
    {"hidden": "#dialog"}
  ]
}
```

```powershell
Invoke-IPhone run $url --scenario scenario.json --check
Invoke-IPhone run $url --scenario scenario.json --screenshots artifacts/dialog-images
Invoke-IPhone run $url --scenario scenario.json --record artifacts/dialog --show-touches
Invoke-IPhone review artifacts/dialog --step 'Close dialog' --out artifacts/close-detail
```

Use `run --help` for examples and `--check` to validate syntax offline. It cannot verify selectors or device access. Inline steps take `--name 'Close dialog'` and `--screenshot 'Dialog visible'`. A screenshot label becomes its step name by default. Names are included in output, so keep them free of private data.

Without video, `--screenshots NEW_DIR` captures the full device at each checkpoint. Put several screenshots in one run to reuse the device connection. During recording the CLI exports the video frame displayed at the checkpoint's estimated timestamp after recording ends. Check `screenshot.index` and `screenshot.seconds` for the actual frame. Both modes write numbered PNGs with JPEG previews. Wait for the state you want before taking a screenshot.

The first run uses the current page. Further runs reload it unless you pass `--keep-state`. Reloading preserves persisted app and server data. Repeat only scenarios safe to replay. Multiple recordings use separate `run-001`, `run-002` directories. Check `passed`, `failed` and `runs`. A failure exits nonzero and prints JSON to stderr. Unknown dispatch or a setup failure can end the series early. Inspect `step`, `completedSteps`, `dispatched` and the last observed `state` before retrying.

`trace` is shorthand for `run --events`. It includes up to 1,000 page events, with milliseconds from trace start and a dropped count. Look for pointer cancellation, input, focus, scroll, viewport changes, mutations and JavaScript errors. By default it observes .4 seconds after the final step without video and 3 seconds with video. Adjust with `--seconds`. A navigation may discard the page log. Tracing includes activity during calibration.

## Reuse a connection

For repeated runs of one scenario, use `--repeat`. For different tests on the same visible tab, use `session $url` to keep Python, USB and Web Inspector connected. The first native command opens a tunnel shared by subsequent native commands. No background server is needed.

Send one JSON array per line on stdin. Omit the fixed URL and use strings for every argument, including numbers. This PowerShell example runs a short batch.

```powershell
@(
  '["viewport","--watch","#plus"]'
  '["run","--tap","#editor","--then","--focused","#editor"]'
  '["record","--tap","#done","--watch","#plus","--diagnostics","--out","artifacts/dismiss"]'
) | uv run --python 3.14 --script $cli session $url
```

For interactive use, run the launcher with `session $url`, wait for `ready`, then send `run`, `trace`, `record`, `viewport`, `inspect` or `reload` commands. Each response has a command number and `result`. State carries over between commands. Use `["reload"]` explicitly when needed. EOF, `[]` or the first failed command closes the session. Recheck the page before retrying interrupted input.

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

For native controls such as the keyboard checkmark, use `--tap-screen X Y` in `run`, `trace` or `record`. Both numbers range from 0 to 1 from the top left of the native panel. With the keyboard open, locate the control in a current device screenshot. Replace the example coordinates for your device, keyboard and orientation.

```powershell
Invoke-IPhone record $url --tap-screen 0.896 0.571 --name 'Dismiss keyboard' --diagnostics --watch '#sheet' --seconds 2 --out artifacts/dismiss
```

In JSON use `{"tap-screen":[0.896,0.571],"name":"Dismiss keyboard"}`. The CLI checks the foreground tab immediately before dispatch. Screen taps skip selector calibration, including in `--fast`. Check `point`, `startSeconds` and `endSeconds` in the step or recording's `gestures`. A successful dispatch has no DOM receipt. Verify the effect in the video or viewport before repeating a tap. If no trusted contact is available, `compare` can align at an unconfirmed screen tap dispatch.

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

## Diagnose scroll and keyboard motion

Use `--diagnostics` on `record`, `run --record` or `trace --record` when a jump happens between ordinary samples. Start with one short transition. Include the scroller and toolbar in `--watch`. For an editor, try the following with selectors from the page.

```powershell
Invoke-IPhone record $url --tap '#editor' --watch '#scroller' --watch '.toolbar' --diagnostics --stacks --watch-caret --track-visual '.entry-heading' --seconds 2 --out artifacts/before
Invoke-IPhone compare artifacts/before artifacts/after --out artifacts/comparison
```

The last three diagnostic flags each enable `--diagnostics` automatically. Omit them when unnecessary. The CLI collects measurements inside the main document and transfers the buffer after capture. Look at `viewport-chart.png` for timing, then inspect `timeline.json` → `diagnostics`.

- **Frames** replace ordinary `samples`. Each `frames[]` entry contains inner and layout heights, `visual` viewport geometry and zoom, `scrollY`, and watched rectangles with `scrollTop` in CSS pixels. A frame represents a requestAnimationFrame callback. Safari can skip callbacks or composite movement independently. Check `maxAnimationGapMs`, `droppedFrames` and `droppedEvents` in the summary. Limits are 3,600 frames and 4,000 events.
- **Timing** uses the same browser clock for frames and `events[]`. Estimate video seconds with `startSeconds + ms / 1000`. The start uses the midpoint of a Web Inspector round trip (`startRoundTripMs`). Video delivery introduces additional uncertainty. Avoid inferring exact ordering across clocks.
- **Scroll source**. Find `window.scroll`, `element.scroll` or `visualViewport.resize` and check nearby `JS ` calls. Diagnostics temporarily wraps window and element scrolling methods, the element scrollTop setter and HTML focus. `--stacks` adds call stacks, which can include private URLs. Check `unsupported` for missing hooks. Calls may come from CLI target preparation. Cached functions, other frames, user gestures and browser scrolling can bypass hooks. A missing call leaves the cause open. Repeat without diagnostics to check for timing effects.
- **Caret**. With `--watch-caret`, check focus and selection IDs, offsets and `caret.inViewport`. A positive `gapsBelow[].px` means the watched top edge is below the caret bottom. Geometry cannot prove visibility through overlays. An empty editable block may supply a line estimate (`empty-block`). Native inputs and textareas report selection offsets only. A null rectangle means unknown.
- **Video**. Repeat `--track-visual CSS` for separate targets, for example `--track-visual '.sheet-title' --track-visual '.task-list' --track-visual 'nav'`. Each selector adds a watch. All targets share one calibration and the same decoded frames. Choose unique, visible, high-contrast elements with stable content and horizontal position. The first video frame supplies the templates. Inspect `diagnostics.tracking[selector].points` for vertical displacement in initial CSS pixels. Zoom, occlusion, changing text and repeated patterns can break the match. Check `missing`, null displacements and per-target errors before drawing conclusions. Metrics require at least two valid observations and 75% coverage. Compare `dom` (rectangle y) and `visual` (video) under `summary.tracking[selector]` from the first trusted touch, or from diagnostics start without a touch.

The tracker searches the full height on every frame. When a match is uncertain, it retries using distinctive rows and the DOM position as a hint. Each point includes `confidence`, a heuristic from 0 to 1. Zero means no reliable match. With gaps, `summary.tracking[selector].visual.segments` reports each uninterrupted stretch with at least two matches. Segment times are relative to the analysis start. No step is measured across a gap.

### Check for background flicker

Use `--watch-appearance CSS` on `record`, `run --record` or `trace --record`. It enables diagnostics and adds a watch. Repeat it for a second area that should stay unchanged. Choose a unique, initially visible element with as little moving content as possible. Let both views settle at the ends of the clip.

```powershell
Invoke-IPhone record $url --tap '#next-view' --watch-appearance '.backdrop' --watch-appearance 'header' --seconds 2 --out artifacts/flicker
```

The video measurement stays at the **initial screen position** even if the element disappears. A route change in the same document can follow the last tap. Further input requires the original URL. A page reload ends the probe.

- Inspect `summary.appearance[selector]` in `timeline.json`. Check `minBrightness` and `maxBrightness` (0–255), `flashFrames` and `flashes[]`. Use `peakVideoSeconds` to locate a candidate in `video.mp4`. Duration uses the actual frame timestamps. The CLI reports the same metrics under `appearance`. Offline `compare` counts frames in the aligned window using each clip's original references.
- Check `diagnostics.appearance[selector].points` for each frame's mean RGB, brightness and affected area. The analysis insets the region by 5% on each side and samples a 32 × 32 grid. `changedFrames` counts frames where at least 5% of cells differ from the first frame by 7 or more in any RGB channel. `outsidePercent` counts the area that far outside the range between the first and last colors at each cell. A run with at least 5% outside for up to 300 ms is a possible flash. A smooth fade between endpoint colors normally stays inside this range.
- Check the orange marks in `viewport-chart.png` against the video. Moving content, overlays and calibration markers before a tap can trigger a match. Small or low-contrast changes and flashes between captured frames can be missed. For transparency, check `backgroundColor` and `effectiveOpacity` in the corresponding DOM frames. Video only shows the composited result.

### Read keyboard transitions

Check `summary.keyboardTransitions` or run `review DIR --out NEW_DIR` on a diagnostic recording. A likely opening or dismissal requires text focus or blur followed by a visual height change of at least 100 CSS pixels at constant zoom within two seconds. This can miss floating keyboards. `focusEventMs` uses the browser clock. Other times are relative to that event.

- Moving focus from an editor to a non-editable container keeps the dismissal window open. A direct switch between text fields produces `focus-transfer`, even without a height change. Inspect `isTextInput`, `isContentEditable`, `tagName`, `inputType` and `relatedTargetId` on focus and blur events. If Safari omits both related targets, adjacent text blur and focus events within 50 ms count as a transfer.
- Compare `layoutViewport` (document client height), `visualViewport` (frames and resize events) and `innerHeight` (window height). Each lists successive `heights`, `settledMs` and `restoredMs`. Zero means the final height already held at focus change. When layout and visual heights settle within 2 CSS pixels of each other, `viewportMismatchMs` gives the absolute difference between their settling times.
- Compare each watched element's `dom` and `visual` measurements under `elements[selector]`. Motion and reversals ignore changes up to 2 pixels. Record opening and dismissal together to measure restoration times and absolute `finalPositionErrorPx` against the pre-opening state. Missing evidence yields null.

### Compare recordings

Start with `summary.watched[selector]` for the whole clip. `movementPx` measures the full DOM range. `visibleMovementPx` is the largest vertical range within any continuous visible stretch. `visibleJumps` counts jumps only between consecutive visible samples. Hidden or missing samples break a stretch, as does a node replacement detected by diagnostics. Fewer than two consecutive visible samples give null. Use `--diagnostics` to catch short visibility changes.

```powershell
Invoke-IPhone compare artifacts/before artifacts/after --out artifacts/comparison
Invoke-IPhone compare artifacts/before artifacts/after --align focus-transfer --occurrence 2 --out artifacts/second-switch
```

Read `comparison` in the JSON or open `comparison.md` for paired values and deltas (after minus before). Use `--align touch` (default), `focus` (text focus entry) or `focus-transfer` (direct switch between text fields). `--occurrence` starts at 1. Focus analysis requires diagnostics. With `--out`, paired PNGs show the frame held at each clip's own estimated event time. The CLI pairs events of the same kind by occurrence across the full clips. Verify that both runs followed the same sequence.

Offline `compare` measures the common duration from the chosen event, using the original samples. Ordinary recordings use host dispatch times for touches. `--out NEW_DIR` also saves `comparison.json` and a side-by-side 30 fps `comparison.mp4`. Movement is peak-to-peak, a jump is a step of at least 8 CSS pixels between consecutive valid observations, and settling requires the final position to stay within 2 pixels for at least 150 ms. Missing matches interrupt consecutive measurements. Use the same sampling mode in both runs.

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

Each step takes its own options. `--out` and `--watch` apply to the whole clip. `--seconds` sets the tail after the last gesture. The recorder resolves each selector when its step starts and briefly waits for a following target to appear or settle. Keep the same test URL visible throughout. Read `timeline.json` → `gestures` in order for each confirmed target, touch receipt and time range.

If a step fails after video has started, `record` exits with an error and returns the saved `video`, `sheet` and `timeline` paths in its JSON on stderr. Open the last frame in `frames.jpg` and check `timeline.json` → `failure` in a recording marked `partial`. Use `seconds` to locate the failure in the clip and `selector`, `blocker` or `count` to distinguish a visible obstruction from a selector mismatch. `step` is one-based, `completedSteps` counts completed steps including waits, and `dispatched` refers to the reported step. Check the current page state before retrying. Saving a clip requires a decodable frame; a `saveError` describes a failure while publishing it.

## Review a recording

Use `review DIR --out NEW_DIR` to regenerate the automatic sheet from a recording directory. The sheet prioritizes motion around inputs and includes adjacent frames around delayed jumps when space permits. Waits and measurements share the preceding input's window. For evenly spaced samples across the whole clip add `--start 0`.

Use `review DIR --step 'Close dialog' --out NEW_DIR` to select the named step with 0.1 seconds of lead-in and 1.5 seconds of follow-up. Override the window length with `--seconds`. A named failure can also be reviewed in a partial recording.

Add `--show-touches` to an automated recording or to `review DIR` to generate a separate, full-length `touches.mp4`. Its rings illustrate completed gestures using calibrated paths and approximate host timing. Use the original `video.mp4` for timing analysis and Safari receipts to verify contact. Manual touches are unavailable.

Use `review` offline on an existing MOV or MP4, including a `video.mp4` from `record`. Narrow the frame sheet to the transition with `--start` and `--seconds`. This example covers 1.2–1.8 seconds and writes to a new directory.

```powershell
uv run --python 3.14 --script $cli review ./recording.mov --start 1.2 --seconds 0.6 --out artifacts/keyboard-detail
```

## Troubleshoot device access

- **USB and Web Inspector.** Unlock the device, trust the PC and enable **Settings → Apps → Safari → Advanced → Web Inspector**. If several devices are connected, list them with `uvx --from pymobiledevice3==11.72.0 pymobiledevice3 usbmux list`, then pass `--udid ID` before the subcommand.
- **Safari tab.** To open a new tab, start with an ordinary webpage loaded in Safari. `open` preserves that page. Measurements require the exact visible URL, including path, query and fragment. After a redirect, use the final URL.
- **Developer Mode.** Full-device images and native gestures require Developer Mode and a mounted developer image. Confirm Developer Mode on the device after its restart. For initial setup or after a reboot, mount the image with `uvx --from pymobiledevice3==11.72.0 pymobiledevice3 mounter auto-mount`.
