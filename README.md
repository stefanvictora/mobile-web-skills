# Mobile Web Skills

Preview a local web app on your phone and let your coding agent test it in Safari on a real iPhone or iPad.

| Skill | What you can ask for | What you need |
| --- | --- | --- |
| [mobile-web-preview](mobile-web-preview/SKILL.md) | Open an HTML prototype, watch a Vite build or share a local server over private HTTPS. | Node.js 22.13+ and Tailscale on the host, Tailscale on the phone |
| [mobile-safari-testing](mobile-safari-testing/SKILL.md) | Check keyboard overlap, replay native gestures, inspect controls or record a transition. | [uv](https://docs.astral.sh/uv/), USB and Safari Web Inspector for live tests |

Use either skill on its own. A preview works without USB. Safari tests work with any reachable test URL. You can also [review an existing recording](mobile-safari-testing/SKILL.md#review-a-recording) offline.

## Install for Codex

Download or clone this repository. From its root, run the [Skills CLI](https://github.com/vercel-labs/skills) with Node.js installed.

```sh
npx skills add . --agent codex --skill mobile-web-preview mobile-safari-testing --global --copy
```

For just one skill, keep only its name after `--skill`. If you prefer a manual install, copy the complete skill folder into [`$HOME/.agents/skills/`](https://developers.openai.com/codex/skills/). Restart Codex if the skills don't appear. The first Safari command lets uv provision Python 3.14 and the packages declared in the script.

## Try it

**Preview your app.** Sign in to Tailscale with the same account on both devices. The host needs the Tailscale CLI and HTTPS enabled for Serve. Ask Codex from your app directory.

> Use $mobile-web-preview to put my Vite app on my phone. Give me the private URL and reload Safari after each successful build.

**Check a layout.** Connect an unlocked iPhone or iPad by USB, trust the computer and turn on **Settings → Apps → Safari → Advanced → Web Inspector**. Open the page in Safari and keep it in front.

> Use $mobile-safari-testing to focus the email field on the checkout page. Measure how much space the keyboard takes and check whether the submit button is still visible.

**Try both with the included [keyboard demo](examples/keyboard/index.html).** Start in this repository with an ordinary webpage open in Safari.

> Preview only `examples/keyboard` in manual mode. On my connected iPhone, focus `#message` and check whether `#action` fits in the visible viewport. Report the measurements and stop the preview when done.

On a test iPhone, the keyboard hid the entire **Clear message** button. The layout height stayed constant, so measuring that alone would have missed the problem.

| Height in CSS pixels | Before focus | Keyboard open |
| --- | ---: | ---: |
| Layout viewport | 699 | 699 |
| Visual viewport | 699 | 369 |

[Reproduce the measurement and retest a fix](docs/development.md#try-the-checkout-on-a-device).

## Compatibility

- **Tested on Windows with an iPhone running iOS 27.2.1.** The demo covered a private static preview, keyboard measurement, an edit followed by a manual reload, and a native tap.
- **iPad, macOS and Linux** have not been verified in this setup. The command examples use PowerShell.
- **Native gestures, full-screen captures and recording** require additional [device setup](mobile-safari-testing/SKILL.md#troubleshoot-device-access), including Developer Mode and a mounted developer image. Web Inspector alone supports page inspection and keyboard measurements.

## Privacy and cleanup

- Serve only a dedicated public directory. The built-in gateway checks the host user's Tailscale identity. For `--direct` or a custom project launcher, verify who can reach the app before using private content.
- Previews stay up across agent turns. Ask the agent to stop the session when you finish. See [session management](mobile-web-preview/SKILL.md#session-ownership).
- Use isolated test data. A local app can still send real messages or write to a production backend. Device recordings may include notifications and keyboard suggestions. Review captures and traces before sharing them.

## Development

[Run tests and try the CLI](docs/development.md) · [Glossary](GLOSSARY.md) · [Architecture decisions](docs/adr/) · [MIT license](LICENSE)
