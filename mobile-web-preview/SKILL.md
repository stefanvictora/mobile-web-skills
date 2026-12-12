---
name: mobile-web-preview
description: Make a local web app, watch build or HTML prototype available on a phone or tablet over private Tailscale HTTPS. Start or reuse a preview, wait for edits, and coordinate Safari reloads during mobile UI development or device tests.
---

# Preview a local app on a mobile device

Run from the project or worktree directory. Resolve `scripts/preview.mjs` relative to the directory containing this SKILL.md. The PowerShell example assumes a user installation under `$HOME/.agents/skills`. Adjust the path for other installations. Node 22.13+ and a signed-in Tailscale CLI are needed on the host. The phone needs Tailscale and permission to reach the host's HTTPS port. A person using Safari needs no USB connection.

```powershell
$preview = Join-Path $HOME '.agents/skills/mobile-web-preview/scripts/preview.mjs'
node $preview status
node $preview doctor
```

`status` finds this directory's session across agent turns. Reuse a suitable running preview. `doctor` checks the host when setup is uncertain. Run the CLI in the same host context as Tailscale. In a sandbox, `EPERM` on a named pipe can mean the session exists outside the sandbox. Use the host's approval flow to retry there. If Serve needs HTTPS enabled, surface its setup link from the session log. Leave tailnet policy and other Serve routes alone.

## Choose a way to serve the app

Inspect the project's scripts and development notes. Reuse existing infrastructure when practical. The following commands are alternatives. Each prints JSON with a URL, session ID, access scope, mode and capabilities. A null capability is unverified. Give the user the actual URL and say whether to reload manually. A published route alone does not establish that the phone can reach it.

```powershell
node $preview start --static ./prototype
node $preview start --vite
node $preview start --proxy 3000
node $preview start --proxy 3000 --launch .mobile-preview/start.mjs
node $preview start --project scripts/mobile-preview.mjs --port 8443
```

- **Static** serves a dedicated public directory with an `index.html`. Use a small folder for a standalone prototype. Only put files intended for the device there. Never serve a repository or a private data directory. Each saved change produces a snapshot. This does not validate JavaScript or coordinate a multi-file compiler.
- **Vite** uses the project's installed Vite and config to build into a fresh temporary directory on edits. It works for browser apps with static output. Run any required code generation first. Check that the config and plugins respect a custom output directory. Development-only API proxies do not run in a static build. Managed snapshots are limited to 128 MiB each.
- **Proxy** forwards HTTP and WebSocket traffic to the given port on `127.0.0.1`, preserving the public Host and Origin. Prefer this for SSR and API backends. Both proxy and managed previews restrict access to the host user's Tailscale login. Keep backends on loopback. The app controls its own HMR and builds in proxy mode.
- **Project** runs a Node entry point that already starts its own Tailscale Serve route on the specified HTTPS port. Set the project's port variable to match. For a loopback service that already handles access and needs Serve's identity headers, `start --direct 4174` skips the built-in gateway. Both paths report unverified access. Check the actual restriction and communicate who else might have access before using private content.

For `--proxy` or `--direct`, omit `--launch` to leave a running server under its original owner's control. A launcher is a foreground Node script relative to the project. It receives `MOBILE_PREVIEW_ORIGIN`, `MOBILE_PREVIEW_PORT` (HTTPS), and for upstream servers `MOBILE_PREVIEW_UPSTREAM` (local port). Map these to the app's settings. Keep the launcher alive for the lifetime of its child processes. Verify the app through HTTPS after startup, especially for redirects, login and API writes.

An agent can use other launchers, improve the project's workflow, or save helpers and notes in a Git-ignored project folder such as `.mobile-preview/`. Review existing scripts before running them. Use a separate test dataset that can be seeded and reset. Verify where uploads, messages and other external writes go when the origin changes. Keep real data separate. If isolation is unclear, explain the limitation before destructive testing.

## Iterate

For manual review, managed previews default to `auto`. A small same-origin script polls the build revision in the visible tab. An app's content security policy or service worker can prevent updates. Report this and use explicit reloads where appropriate.

For a reproducible device test, use `--mode manual` on first start or switch the running session. Read the current revision **before editing**. Wait for any previous build to finish before taking that baseline.

```powershell
$before = node $preview mode manual | ConvertFrom-Json
# Edit the source now.
node $preview wait --session $before.id --after $before.revision --timeout 60
```

On failure, inspect `status` and the local log, correct the source and wait again. A failed Vite build leaves the last successful release available. A revision confirms publication on the host. Verify the intended change on the device separately.

When the optional `mobile-safari-testing` skill and a USB device are available, use its `open` or reuse the exact foreground URL. Inspect the starting state before replaying a gesture. A previous run may already have activated the target. After publication use `reload` on that URL, then repeat the same interaction and compare measurements. Allow for redirects and deep links. Return to `mode auto` when handing a managed preview back for manual review. With a project-controlled server use its own build signal and reload behavior instead.

## Session ownership

`start` reuses a matching session. `mode auto` or `mode manual` changes it in place. Each working directory gets a preferred HTTPS port. Use `--port` to select a specific free one. Separate worktrees can run concurrently when their upstream ports, files and data are isolated. Cookies can be shared across ports on the same host.

Leave a requested preview available for the user. Stop temporary tests with `node $preview stop --session $before.id` from the same directory. Check `status` if unsure. Sessions have no automatic expiry. Stopping leaves project data intact. Use `tailscale serve status --json` to diagnose route conflicts. Never reset shared Serve configuration to clear a preview.
