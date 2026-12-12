# Keep mobile previews independent of Safari testing

Someone trying a design on an untethered phone needs the page to stay available even when no agent controls Safari. Conversely, an agent can test a page that already has a reachable URL. We will package preview hosting and Safari testing as separate skills that work together through the preview URL.

The preview skill will use Tailscale for access. It will reuse a project's existing preview workflow when available and support projects without a dedicated preview command. A standalone prototype can be previewed without integrating it into an app.

Prefer a build that updates on source changes so the device exercises the bundled app. A development server remains an option when the project needs one. Target Windows, macOS and Linux, with Windows as the primary test platform.

Agents can keep project-specific startup scripts, configuration, data seeding instructions and setup notes in a Git-ignored project directory such as `.mobile-preview/`. This lets the next agent reuse a working setup while leaving room for different build and server arrangements. When a change fits the development task, agents can also improve the project's existing preview tooling directly.
