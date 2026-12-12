# Give agents an isolated set of preview data

Reusing the developer's usual data would make realistic examples readily available, but a device test may exercise destructive actions. Where the app supports isolation, the agent can seed a separate, reusable dataset and freely create, modify and delete test records within it.

If isolation cannot be established, the agent must explain the limitation before attempting destructive tests. Permission to manipulate preview data does not extend to the developer's own records.

Stopping a session preserves preview data for later work. An agent can also start with an empty dataset or restore a known baseline for a repeatable scenario.

Support concurrent previews where each worktree can have its own ports, build output and preview data. Separate ports alone do not isolate browser cookies. If the application cannot keep sessions independent, explain the conflict before running them together.
