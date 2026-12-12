# Keep a preview session available across agent turns

A person may open a preview after the agent has finished, and another agent may continue the work later. Ending an agent turn would be a convenient time to release resources, but it would also break that handoff. A preview session therefore has its own lifetime. A later agent can find, reuse or stop it.

The same session can switch between automatic reloads for a person and explicit reloads for an agent. An automatic reload during a device test could discard the keyboard, selection or scroll state under investigation.

For watch builds, keep the last successful build available until a complete replacement is ready. Report build failures to the agent and leave the open page undisturbed.

Remember the preferred HTTPS port per project or worktree so a bookmark can work across sessions. If it is occupied, leave the existing route alone and report the new preview address.

To avoid leaving forgotten sessions running, expire them after four hours of inactivity when activity can be observed reliably. Source edits and actual use count as activity. Background heartbeats do not. Otherwise use a configurable maximum lifetime and report that limit. An agent can extend the session or disable expiry. Clean up only resources started for this session.
