# Security

`gokko-agent` runs locally as the current user and only talks to the OpenCode
API endpoint published in `~/.local/state/opencode/service.json`.

- The OpenCode password is read from that file, used for basic auth, and never
  printed, cached, or transmitted anywhere else.
- The helper prints only the state, a short action description, a session
  title, and a file path. It does not print prompt or message text.
- The installer patches files under the user's home directory and optionally
  writes systemd user units. It does not use `sudo` and does not modify system
  files.
- No telemetry, analytics, or update checks are performed.

If you find a security issue, please use GitHub's private vulnerability
reporting for this repository instead of opening a public issue with details.
