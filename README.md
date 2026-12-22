# Mobile Web Skills

Two skills for coding agents to **preview local web apps and debug UI issues in Safari on a real iPhone or iPad**.

When the iPhone keyboard opens or closes, the editor can jump, a toolbar can flicker, or the line you're typing can scroll out of view. By the time you take a screenshot, everything may look fine again.

Your agent can record the interaction, inspect individual frames alongside viewport measurements, and replay the same gestures after a fix.

[How it works](#how-it-works) · [Install](#install-for-your-agent) · [Inspect the frames](#review-a-recording)

<p align="center">
  <img src="docs/media/keyboard-demo.gif" width="600" alt="After the agent taps Done, the note panel on the left jumps down a second time. The fixed panel on the right settles immediately.">
</p>

Watch the top edge of the note panel after **Done**. On the left, it jumps another **81 CSS pixels** when Safari updates the visible viewport. On the right, the panel returns to its normal height as soon as the text field loses focus.

*A minimal reproduction of a real keyboard bug. Both runs were recorded on the same iPhone, synchronized and slowed down. [Reproduce the test](docs/development.md#try-the-checkout-on-a-device).*

## How it works

| Task | How it works | Setup |
| --- | --- | --- |
| [Preview a local app](#preview-an-app) | The [Node.js CLI](mobile-web-preview/scripts/preview.mjs) creates a private HTTPS URL with Tailscale Serve. | Tailscale on both devices. No USB cable needed. |
| [Test in Safari](#test-in-safari) | The [Python CLI](mobile-safari-testing/scripts/iphone.py) uses `pymobiledevice3` to measure the viewport and check where taps land. | USB and Safari Web Inspector. |

The skills work independently. If your phone can already reach the app, skip Tailscale.

You can measure keyboard overlap with Developer Mode off. For native gestures and recording, [set up developer services](#set-up-native-gestures-and-recording).

## Install for your agent

Both skills follow the [Agent Skills format](https://agentskills.io/specification). Your agent needs permission to run local commands on the computer hosting the preview or connected to the phone.

With Node.js installed, run the [Skills CLI](https://github.com/vercel-labs/skills) from any directory. This example installs both skills for Codex. For another agent, replace `-a codex` with the flag below.

```sh
npx skills add stefanvictora/mobile-web-skills -a codex -g --copy -y
```

| Agent | Installer flag | Install directory |
| --- | --- | --- |
| [Codex](https://developers.openai.com/codex/skills/) | `-a codex` | `~/.agents/skills/` |
| [Claude Code](https://code.claude.com/docs/en/skills) | `-a claude-code` | `~/.claude/skills/` |
| [GitHub Copilot CLI](https://docs.github.com/en/copilot/how-tos/copilot-cli/customize-copilot/add-skills) | `-a github-copilot` | `~/.agents/skills/` |
| [OpenCode](https://opencode.ai/docs/skills/) | `-a opencode` | `~/.agents/skills/` |

<details>
<summary>Install one skill or copy the files manually</summary>

Add `--skill mobile-web-preview` or `--skill mobile-safari-testing` to the command above.

For a manual install, copy the entire `mobile-web-preview` or `mobile-safari-testing` folder into your agent's install directory. Restart the agent if the skill doesn't appear.

</details>

## Preview an app

Use [`mobile-web-preview`](mobile-web-preview/SKILL.md) for a static site, a Vite build or an existing local server.

1. **Computer** — Install Node.js 22.13+ and the Tailscale CLI. Sign in and enable HTTPS for Tailscale Serve.
2. **Phone** — Sign in to Tailscale with the same account.
3. **Coding agent** — Open your project and try this prompt.

> Use the `mobile-web-preview` skill to preview my Vite app on my phone. Give me the URL and reload the page after each successful build.

Open the URL on your phone. Previews stay online until you [stop them](mobile-web-preview/SKILL.md#session-ownership).

**Who can open the preview?** By default, the preview accepts requests only from devices signed in to your Tailscale account. If you use `--direct` or a custom launcher, check who has access. For static previews, serve only the folder you want to share.

## Test in Safari

Start with a [keyboard check](mobile-safari-testing/SKILL.md#check-keyboard-layout) using `mobile-safari-testing`.

1. **Computer** — Install [uv](https://docs.astral.sh/uv/). It sets up Python 3.14 and the dependencies on first use.
2. **iPhone or iPad** — Unlock the device, connect it by USB and trust the computer. Enable **Settings → Apps → Safari → Advanced → Web Inspector**.
3. **Coding agent** — Keep the test page visible in Safari and try this prompt.

> Use the `mobile-safari-testing` skill to focus the editor in my notes app. How far does the page scroll when the keyboard opens? Is the formatting toolbar still visible?

**Before testing**, use a test account and check which backend the app calls. A local preview can still send real messages or change production data.

### Set up native gestures and recording

Apple packages the tools for touch input and screen recording in a **Developer Disk Image**. Mounting it makes those tools available on the device until it restarts.

1. **Once on your iPhone or iPad** — Turn on [Developer Mode](https://developer.apple.com/documentation/xcode/enabling-developer-mode-on-a-device) under **Settings → Privacy & Security**. Restart when prompted, unlock the device and confirm. Full-screen screenshots also require this step.
2. **After each device restart** — Connect the unlocked device by USB. Run this command on your computer to [download and mount the matching image](https://doronz88.github.io/pymobiledevice3/guides/troubleshooting/). It reuses a cached copy when available.

```sh
uvx --from pymobiledevice3==11.72.0 pymobiledevice3 mounter auto-mount
```

<details>
<summary>Developer Mode is missing from Settings</summary>

With the device connected, run this on your computer to reveal the switch. Then follow step 1 above.

```sh
uvx --from pymobiledevice3==11.72.0 pymobiledevice3 amfi reveal-developer-mode
```

</details>

<details>
<summary>How does the agent verify a native tap?</summary>

The [Safari CLI](mobile-safari-testing/scripts/selector_tap.py) finds an element by CSS selector, sends a touch through the device’s input service and checks which element received it. The [device test](tests/device_selector_tap.py) verifies that Safari reports a trusted touch and that the CLI refuses to tap a covered field.

</details>

### Replay gestures and keyboard input

With developer services ready, your agent can [tap, long-press, swipe, drag, pinch, type text and send individual keys](mobile-safari-testing/SKILL.md#choose-an-action). Try this on a test page with a search field.

> Tap the search field and wait for focus. Take a screenshot, type "trail" and wait for the results to appear. Take another screenshot and save the steps so we can replay them after the fix.

For a quick check, chain actions with `--then`. For repeatable tests, save a [JSON scenario](mobile-safari-testing/SKILL.md#run-a-scenario) and validate its syntax offline with `run URL --scenario scenario.json --check`. Use `--screenshot LABEL` at each checkpoint and `--screenshots NEW_DIR` to capture them in one device connection. During recording, the CLI extracts those images from the video.

Typing supports printable US ASCII and can hide the onscreen keyboard. To test keyboard layout, tap the field and measure it before typing.

## Review a recording

On iOS 27+, [`record`](mobile-safari-testing/SKILL.md#record-a-keyboard-transition) saves a silent video, a timestamped contact sheet and a JSON timeline. You can also [review an existing MOV or MP4](mobile-safari-testing/SKILL.md#review-a-recording) offline without a connected device.

Open `frames.jpg` first. The automatic sheet highlights motion around inputs and can show adjacent frames on either side of a delayed jump. To sample the whole recording at regular intervals, use `review artifacts/before --start 0 --out artifacts/overview`.

For keyboard and scroll bugs, add [`--diagnostics`](mobile-safari-testing/SKILL.md#diagnose-scroll-and-keyboard-motion) to plot browser animation frames alongside scroll and focus calls. Use `--watch '#plus'` to separate visible movement from hidden layout changes or `--track-visual '.entry-heading'` to measure movement in the video. [Compare two recordings](mobile-safari-testing/SKILL.md#compare-recordings) with `compare artifacts/before artifacts/after --out artifacts/comparison` for a table, paired screenshots and synchronized video. For iterative tests, [`session URL`](mobile-safari-testing/SKILL.md#reuse-a-connection) keeps the device and Safari connections open across commands.

The [keyboard scenario](examples/keyboard.json) gives each tap a name. Use [the same file on both versions](docs/development.md#try-the-checkout-on-a-device), then review the transition by name with `review artifacts/before --step "Dismiss keyboard" --out artifacts/detail`. Add `--show-touches` for a separate video illustrating the automated gestures.

For a flash during a view change, use [`--watch-appearance '.backdrop'`](mobile-safari-testing/SKILL.md#check-for-background-flicker). The recorder measures color and brightness in the same screen area even when the view is replaced.

**Before sharing**, check the video and contact sheet for notifications, keyboard suggestions and private URLs. The recorder captures the entire screen.

In the original recording, the keyboard is already off screen in **frame 81**. One frame later, Safari reports a taller viewport and the panel shrinks from **343 to 262 CSS pixels**.

[![Eight frames from the unfixed example. The top edge of the note panel drops between frames 81 and 82.](docs/media/keyboard-frames.jpg)](docs/media/keyboard-frames.jpg)

*The timestamps refer to the cropped clip. We hid the private preview address before generating the sheet.*

## Compatibility and development

We tested both skills on Windows with an iPhone running iOS 27.2.1. We haven't verified iPad, macOS or Linux.

[Run tests and use the CLIs](docs/development.md) · [Glossary](GLOSSARY.md) · [Architecture decisions](docs/adr/) · [MIT license](LICENSE)
