# Make the preview server optional

A single mandatory proxy would simplify feature support, but would force projects with working preview servers to change their request path. Let agents combine serving static files, proxying a local server, exposing it through Tailscale and managing a session independently. An agent can also use the project's own launch command or build a project-specific solution.

Report the capabilities of the running session so the agent knows which actions are available. For example, a project command may rebuild on edits while still requiring a manual reload. A missing convenience feature should not block an otherwise usable preview.

The built-in server defaults to the host user's Tailscale identity. For an existing route, check who can reach the app and report broader or unverified access. Check what the preview address changes for authentication, writes and storage before seeding data. A local server can still write to a remote service.

When a device test needs a reachable URL, the Safari skill can use the preview skill. When someone wants to verify behavior on a connected device, the preview skill can hand its address to the Safari skill. Someone viewing the preview manually needs neither USB nor device automation.
