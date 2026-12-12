# Test web apps on iPhone and iPad with Codex

The `mobile-safari-testing` skill lets a Codex agent test a web app in Safari on a USB-connected iPhone or iPad. The agent can tap a field, swipe a carousel or pinch a map using a CSS selector, measure the visual viewport with the keyboard open, and capture a screenshot of the whole display.

## Run from the repository

From the repository root, use `uv` in PowerShell to check the device connection and list the available commands.

```powershell
$cli = './mobile-safari-testing/scripts/iphone.py'
uv run --python 3.14 --script $cli doctor
uv run --python 3.14 --script $cli --help
```

To use the skill across projects, copy the entire `mobile-safari-testing` folder into your personal Codex skills directory and invoke it with `$mobile-safari-testing`. For device setup and examples covering the keyboard, native taps, and screenshots, see the [skill guide](mobile-safari-testing/SKILL.md).

To inspect an animation, use `record` to capture a short device video, a sheet of timestamped frames, and viewport measurements. See [Record a keyboard transition](mobile-safari-testing/SKILL.md#record-a-keyboard-transition), [Record a swipe or pinch](mobile-safari-testing/SKILL.md#record-a-swipe-or-pinch), and [Review a recording](mobile-safari-testing/SKILL.md#review-a-recording).

## Replay a mobile interaction

Use the same steps for a quick run, an event trace or a screen recording. Replace the URL and selectors with those in your test app.

```powershell
$url = 'https://staging.example.org/inbox'
uv run --python 3.14 --script $cli open $url
uv run --python 3.14 --script $cli inspect $url
uv run --python 3.14 --script $cli run $url --long-press '#message' --then --visible '#menu'
uv run --python 3.14 --script $cli trace $url --tap '#close' --then --hidden '#menu' --record artifacts/close
```

For quick interactions, use `tap --count` on one target or `run --fast` across stable targets. For dependent steps, let the default mode resolve targets as the page changes. See [Choose an action](mobile-safari-testing/SKILL.md#choose-an-action) for drag and drop, keyboard input and gestures, and [Run a scenario](mobile-safari-testing/SKILL.md#run-a-scenario) for JSON replay, assertions and repetitions.

## Tests

The first command runs the offline tests. The device tests use dedicated Safari tabs to verify selector taps, native scrolling, two-finger page zoom and application-handled pinches.

```powershell
uv run --python 3.14 --with pymobiledevice3==11.72.0 --with av==19.0.2 python -m unittest discover -s tests
uv run --python 3.14 --with pymobiledevice3==11.72.0 python tests/device_selector_tap.py
uv run --python 3.14 --with pymobiledevice3==11.72.0 python tests/device_swipe.py
uv run --python 3.14 --with pymobiledevice3==11.72.0 python tests/device_pinch.py
uv run --python 3.14 --with pymobiledevice3==11.72.0 --with av==19.0.2 python tests/device_record_gestures.py
uv run --python 3.14 --with pymobiledevice3==11.72.0 --with av==19.0.2 python tests/device_record_sequence.py
uv run --python 3.14 --with pymobiledevice3==11.72.0 --with av==19.0.2 python tests/device_actions.py
uv run --python 3.14 --with pymobiledevice3==11.72.0 --with av==19.0.2 python tests/device_scenario.py
```
