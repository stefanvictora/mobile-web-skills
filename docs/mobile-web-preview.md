# Mobile web preview

The first release should let an agent take a local app or a standalone prototype from a source edit to a verified change in Safari without copying setup code from another repository.

## First release

- Start or reuse a preview from a project that has no special integration. Serve a static build, proxy an existing HTTP server, or use a project command. Prefer a watch build where practical.
- Give the user a stable Tailscale HTTPS address and explain who can reach it. Report which features the chosen setup supports. Keep the session discoverable across agent turns and allow it to be stopped independently.
- During manual use, reload after a successful build. During a device test, let the agent wait for that build and reload the visible tab explicitly. A failed build should be visible to the agent without disrupting the last working page.
- Keep project setup reusable. Check how the preview origin affects authentication, storage and external integrations before generating test data.

## Acceptance scenarios

| Scenario | Evidence |
| --- | --- |
| Standalone HTML prototype | A phone can open the URL and view an edit without a USB connection. |
| Vite project with no preview command | A successful build, a broken edit and a recovery demonstrate which version the phone receives. |
| Project with a custom preview launcher | The agent can reuse the existing mobile workflow and identify which capabilities it provides. |
| Next.js app with a database | A preview can accept a same-origin write to isolated test data. Check media storage separately before trying an upload. |
| Safari device test | A second agent can find the session, wait for an edit, reload the correct tab, replay an interaction and compare measurements. |

Use a fresh agent for a trial with only the skill and the task. Record any project knowledge it had to rediscover. Test on Windows first and keep macOS and Linux in scope.

## Follow-up

Prioritize automatic expiry, management of concurrent worktrees and baseline restoration after the first end-to-end loop works. The [session lifetime](adr/0002-preview-session-lifetime.md), [preview data](adr/0003-isolated-preview-data.md) and [optional server](adr/0004-composable-preview-tools.md) decisions describe the intended behavior.
