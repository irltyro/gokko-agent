# gokko-agent

Live [OpenCode](https://opencode.ai) status in the [Gokko](https://github.com/Ryoku-dev/ryostore/tree/main/barstyles/gokko) menu bar for [Ryoku](https://github.com/Ryoku-dev/ryoku).

The mod adds an **«Агент»** item after **«Справка»** in the Gokko menu bar and shows:

- whether OpenCode is **working**, **idle**, or **unavailable**;
- the **current action** in one short line (for example, `Ищет по коду`);
- the **file or folder** the current tool call works with — click it to reveal it in the file manager.

It is a thin, local-only bridge: no prompts, message text, tokens, or credentials leave the machine.

> Русская версия: [README.ru.md](README.ru.md)

## Features

- **Zero idle cost** — nothing is polled while the menu is closed.
- **Light** — one short-lived helper process per refresh, ~21 MB peak RSS, hard-capped at 200 MB.
- **No shell restart on every poll** — only one local HTTP request.
- **Survives Gokko updates** — an event-driven systemd path unit re-applies the patch, with a 10-minute timer as a safety net.
- **Reversible** — `uninstall` strips the patch and restores the saved upstream copy.
- **Local API only** — talks to the OpenCode server on the machine; no telemetry.

## Requirements

| Component | Version / notes |
|---|---|
| Ryoku with Gokko | tested with Ryoku 1.1.0 and Gokko 0.3.6 |
| OpenCode | v2 with the local service running (tested with v2.4.3) |
| Python | 3.10 or newer |
| systemd user session | optional, needed for auto-patching after Gokko updates |
| Nautilus | optional, used by “reveal file” |

Gokko must already be installed and active. The installer looks for Gokko in these places:

```
~/.local/share/ryoku/barstyles/gokko/upstream/MacBar.qml
~/.local/share/ryoku/barstyles/gokko/MacBar.qml
/usr/share/ryoku/barstyles/gokko/upstream/MacBar.qml
```

The active RyoStore view is detected from `~/.local/state/ryoku/store/barstyles.json`.

## Install

```bash
git clone https://github.com/irltyro/gokko-agent.git
cd gokko-agent
install -Dm755 gokko-agent ~/.local/bin/gokko-agent
gokko-agent install
```

Or download only the self-contained installer:

```bash
mkdir -p ~/.local/bin
curl -fsSL https://raw.githubusercontent.com/irltyro/gokko-agent/main/gokko-agent \
  -o ~/.local/bin/gokko-agent
chmod +x ~/.local/bin/gokko-agent
gokko-agent install
```

Do not use `sudo`; everything is installed for the current user.

Then open the **«Агент»** menu in the Gokko bar. If the bar does not reload, run:

```bash
ryoku reload
```

## Commands

```text
gokko-agent install        install/refresh the mod and the auto-patch units
gokko-agent apply          patch now (used by systemd)
gokko-agent status         show patch/helper/watcher state
gokko-agent doctor         check patch anchors without writing
gokko-agent auto-install   install/enable only the systemd units
gokko-agent auto-remove    disable/remove the systemd units
gokko-agent uninstall      remove the mod and restore the QML
```

Useful flags:

```text
--source PATH   patch a specific MacBar.qml
--store PATH    patch a specific RyoStore view
--no-store      do not touch the RyoStore view
--no-reload     do not run `ryoku reload`
--no-auto       do not install the watcher (`install`)
--dry-run       print what would change, write nothing
--quiet         only errors
```

## What `install` changes

- writes the helper to `~/.config/macbar/agent-status.py`;
- patches the Gokko source and the active RyoStore view;
- saves the untouched source to `~/.local/share/gokko-agent/pristine-MacBar.qml`;
- optionally writes `gokko-agent.{path,timer,service}` to `~/.config/systemd/user/`;
- runs `ryoku reload` only when a file actually changed.

The patch is idempotent: running `install` or `apply` again reports `изменений нет`.

## How it works

1. The helper reads the URL and password that OpenCode publishes in
   `~/.local/state/opencode/service.json`.
2. It calls the local OpenCode HTTP API with basic auth:
   - `/api/session` — recent sessions;
   - `/api/session/{id}/message?limit=2&order=desc&type=assistant` — only the two
     newest assistant messages;
   - `/api/session/active` — session liveness.
3. It extracts the last tool call, turns its name and arguments into a short
   action, and prints one JSON object.
4. Gokko starts the helper only while the **«Агент»** menu is open, once every
   two seconds. The helper exits immediately after printing.
5. If the API is briefly unavailable, the last known state is reused for 15
   seconds so the menu does not flash «недоступен».

A CLI fallback (`opencode api …`) is used only if the HTTP request fails.

## Privacy and security

- **Local only.** The helper connects to the URL published by OpenCode,
  normally `http://127.0.0.1:<port>`. It does not contact any other host.
- **No prompt text.** It reads only session metadata, assistant tool calls, and
  the newest two assistant messages. Message text is parsed for tool names and
  arguments; it is never printed, stored, or sent anywhere.
- **No secrets in output.** The OpenCode password is read from `service.json`
  and used for basic auth; it is never printed or cached.
- **Small cache.** `~/.cache/macbar/agent-last.json` stores only
  `state`, `status`, `action`, `session`, `file`, and timestamps.
- **No telemetry**, analytics, or update pings.
- **Reversible.** The unpatched Gokko file is saved before the first change.

## Resource use

| Situation | Processes | Memory | CPU |
|---|---|---|---|
| Menu closed | 0 | 0 MB | 0 |
| Menu open | 1 short-lived helper per 2 s | ~21 MB peak RSS | ~50 ms per call |
| Hard ceiling | — | 200 MB (`RLIMIT_AS` + systemd `MemoryMax`) | — |

The installer itself runs only when Gokko changes (path unit) or every 10
minutes (timer), and takes ~0.2 s.

## Uninstall

```bash
gokko-agent uninstall
```

This disables the auto-patch units and restores the original Gokko QML. To
remove every trace of the mod:

```bash
rm -f ~/.local/bin/gokko-agent
rm -f ~/.config/macbar/agent-status.py
rm -rf ~/.local/share/gokko-agent
rm -f ~/.cache/macbar/agent-last.json
```

## Troubleshooting

**The menu item is missing**

```bash
gokko-agent status
gokko-agent doctor
```

`doctor` checks the patch anchors without writing. If Gokko was updated and the
anchors changed, the installer reports a `PatchError`; the saved upstream copy
is still available for `uninstall`.

**The status says «недоступен»**

Make sure the OpenCode background service is running and that
`~/.local/state/opencode/service.json` exists. Check the helper directly:

```bash
python3 ~/.config/macbar/agent-status.py
```

It should print a single JSON object. If it prints `{"state": "offline", ...}`,
OpenCode is not answering on the published URL.

**The patch was applied but the bar looks unchanged**

```bash
ryoku reload
```

**“Reveal file” does nothing**

The current implementation uses `nautilus --select`. Install Nautilus or adapt
`revealAgentFile()` in the patched `MacBar.qml`.

## Development

```bash
make check   # unit tests + syntax check
make embed   # rebuild the embedded helper in the installer
```

Edit `agent-status.py`, run `make embed`, and commit both files. The test suite
verifies that the helper embedded in `gokko-agent` is byte-identical to
`agent-status.py`.

Repository layout:

```text
gokko-agent       self-contained installer/patcher (embeds the helper)
agent-status.py   helper source, also installed to ~/.config/macbar/
tools/            helper embedding script
tests/            unit tests
```

## Credits

- [Gokko](https://github.com/Ryoku-dev/ryostore/tree/main/barstyles/gokko) —
  macOS-inspired Liquid Glass barstyle for
  [Ryoku](https://github.com/Ryoku-dev/ryoku), by **aethctl** and the Ryoku
  contributors.
- [MacShell](https://github.com/0-ss/MacShell) — the upstream project Gokko is
  adapted from, by **Rickky (0-ss)** and contributors.
- This mod is independent and is not affiliated with the Ryoku or Gokko
  maintainers. Gokko source code is **not** redistributed here; the installer
  patches the copy that is already installed on the user's machine.

## License

MIT — see [LICENSE](LICENSE). Gokko and MacShell keep their own licenses and
copyright.
