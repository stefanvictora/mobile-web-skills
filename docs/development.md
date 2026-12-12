# Development and testing

Each top-level skill directory is a complete installation. Keep its scripts and agent metadata together. The skills can share a [preview address](../GLOSSARY.md) without importing each other's code. See the [design decisions](adr/) and [preview acceptance scenarios](mobile-web-preview.md).

## Run offline tests

Run these commands from the repository root with Node.js 22.13+ and [uv](https://docs.astral.sh/uv/). The first Python run may download Python and packages. Match the dependency versions in [iphone.py](../mobile-safari-testing/scripts/iphone.py).

```powershell
node --test tests/mobile-preview.test.mjs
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

Use the [postcard example](../examples/keyboard/index.html) to exercise both skills. It runs entirely in the browser. Serve only the example directory. Start in manual mode to keep the keyboard open during edits.

```powershell
$session = node $preview start --static ./examples/keyboard --mode manual | ConvertFrom-Json
$url = $session.url
uv run --python 3.14 --script $cli keyboard $url --field '#message' --watch '#action'
```

Check that the field has focus. Compare the button's bottom edge (`y + height`) with the bottom of the visible area (`visual.offsetTop + visual.height`). An iPad floating keyboard may overlap a control without changing the viewport.

The default layout pins the button to the bottom of the layout viewport. The `?fixed` variant puts the same button in normal flow just below the field. To record the comparison, start with the original tab visible. Reload it to dismiss the keyboard, then tap the field in each version. The last step verifies that the postcard opens.

```powershell
uv run --python 3.14 --script $cli reload $url
uv run --python 3.14 --script $cli record $url --tap '#message' --watch '#action' --out artifacts/before
$fixed = $url + '?fixed'
uv run --python 3.14 --script $cli open $fixed
uv run --python 3.14 --script $cli record $fixed --tap '#message' --then --wait 1.65 --then --viewport focused --then --tap '#action' --then --visible '#edit' --watch '#action' --out artifacts/after
```

Open `frames.jpg` in each output directory. Use `timeline.json` for the touch receipts and viewport samples. The small colored squares visible during some taps are calibration markers. Use new output directories when repeating the test. For a closer look, [review a time range](../mobile-safari-testing/SKILL.md#review-a-recording) from either video. Before publishing, check for private URLs, notifications and keyboard suggestions.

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
