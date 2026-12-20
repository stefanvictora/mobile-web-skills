# Development and testing

Each top-level skill directory is a complete installation. Keep its scripts and agent metadata together. The skills can share a [preview address](../GLOSSARY.md) without importing each other's code. See the [design decisions](adr/) and [preview acceptance scenarios](mobile-web-preview.md).

## Run offline tests

Run these commands from the repository root with Node.js 22.13+ and [uv](https://docs.astral.sh/uv/). The first Python run may download Python and packages. Match the dependency versions in [iphone.py](../mobile-safari-testing/scripts/iphone.py).

```powershell
node --test tests/mobile-preview.test.mjs tests/diagnostics.test.mjs
uv run --python 3.14 --with pymobiledevice3==11.72.0 --with av==19.0.2 python -m unittest discover -s tests
```

The [Windows workflow](../.github/workflows/tests.yml) runs both suites on pushes and pull requests. The preview tests need loopback sockets. Neither suite needs a phone or a Tailscale account.

## Try the checkout on a device

From the repository root in PowerShell, check both connections. Start with an ordinary page visible in Safari. See [device setup](../mobile-safari-testing/SKILL.md#troubleshoot-device-access) if the USB check fails.

```powershell
$preview = './mobile-web-preview/scripts/preview.mjs'
$cli = './mobile-safari-testing/scripts/iphone.py'
node $preview doctor
uv run --python 3.14 --script $cli doctor
```

The [keyboard example](../examples/keyboard/index.html) is a standalone reproduction of a panel that jumps as the iPhone keyboard closes. It needs no build or backend. Serve only the example directory and use manual reloads so the page stays put during recording.

```powershell
$session = node $preview start --static ./examples/keyboard --mode manual | ConvertFrom-Json
$url = $session.url
$fixed = $url + '?fixed'
```

The [keyboard scenario](../examples/keyboard.json) measures the panel at rest, while typing and after dismissal. Validate it offline with any HTTP(S) URL. With [native gestures and recording](../README.md#set-up-native-gestures-and-recording) available, run the same two taps on both versions. Use fresh output directories for each pair of recordings.

```powershell
$scenario = './examples/keyboard.json'
uv run --python 3.14 --script $cli run $url --scenario $scenario --check
uv run --python 3.14 --script $cli open $url
uv run --python 3.14 --script $cli run $url --scenario $scenario --record artifacts/before --seconds 1
uv run --python 3.14 --script $cli open $fixed
uv run --python 3.14 --script $cli run $fixed --scenario $scenario --record artifacts/after --seconds 1
uv run --python 3.14 --script $cli review artifacts/before --step 'Dismiss keyboard' --out artifacts/detail
```

Open each `timeline.json` and look at the samples just after **Done**. Compare the field's `focused` flag, the panel's `height` and `visual.height`. The original keeps three extra lines in the text field until Safari reports the larger viewport. In `?fixed`, the CSS also checks `:focus`, so the panel shrinks as soon as the field loses focus.

Check `frames.jpg` or [review a time range](../mobile-safari-testing/SKILL.md#review-a-recording) from the video. Small colored squares during taps are calibration markers. Check for private URLs, notifications and keyboard suggestions before sharing.

To try your own CSS changes instead, edit the original layout and save. Wait for the new revision with `node $preview wait --session $session.id --after $session.revision --timeout 60`, then reload the original URL in the foreground and measure again.

Stop the session you started when finished. Skip this if you reused someone else's running preview.

```powershell
node $preview stop --session $session.id
```

## Run the device tests

Connect one unlocked test device with Developer Mode and a mounted developer image. The scripts use dedicated Safari tabs on the Selenium test site. Keep Safari in front and avoid interacting with the device while a test is running. Recording tests can capture the entire display.

```powershell
foreach ($test in Get-ChildItem tests/device_*.py) {
    uv run --python 3.14 --with pymobiledevice3==11.72.0 --with av==19.0.2 python $test.FullName
    if ($LASTEXITCODE -ne 0) { throw "Failed device test $($test.Name)" }
}
```

## Replay an interaction

For an existing app, substitute your reachable URL and selectors. Keep the final URL after redirects. A trace can include page text, input events and a recording. Use test data and review artifacts before sharing them.

```powershell
$url = 'https://staging.example.org/inbox'
uv run --python 3.14 --script $cli open $url
uv run --python 3.14 --script $cli inspect $url
uv run --python 3.14 --script $cli run $url --viewport before --then --long-press '#message' --then --visible '#menu' --then --inspect '#menu' --then --viewport after
uv run --python 3.14 --script $cli trace $url --tap '#close' --then --hidden '#menu' --record artifacts/close
```

See [scenarios](../mobile-safari-testing/SKILL.md#run-a-scenario) for JSON replay and assertions, and [recording review](../mobile-safari-testing/SKILL.md#review-a-recording) for offline analysis.
