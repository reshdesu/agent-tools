# agent-sessions

Standardized `[DD/MM HH:MM]` session naming across **Antigravity** and **Claude Code**, plus a unified terminal timeline (`ai-sessions`) that also reads **Kiro CLI** sessions.

Zero external dependencies — pure Python 3 standard library. Works on **Linux**, **macOS**, **WSL**, and **native Windows**.

## Support matrix

| Tool | Auto-naming hook | Unified `ai-sessions` timeline | Backfill | Where it lives |
| :--- | :---: | :---: | :---: | :--- |
| **Antigravity** | Yes (`PreInvocation`) | Yes (`AGY`) | Yes | `antigravity/` + `bin/ai-sessions` |
| **Claude Code** | Yes (`Stop`) | Yes (`CC`) | Yes | `claude-code/` + `bin/ai-sessions` |
| **Kiro CLI** | — *(read-only SQLite)* | Yes (`KIRO`) | — | `bin/ai-sessions` |

## What it does

1. **Antigravity auto-naming** (`antigravity/prefix-chat-date.py`)
   - Automatically prepends each chat's local creation time (`[20/12 18:02] Title`) to new Antigravity conversations without clobbering auto-generated titles or touching subagents.
   - Works around Antigravity's hook runner omitting `ANTIGRAVITY_LS_ADDRESS` / `ANTIGRAVITY_CSRF_TOKEN`: on Turn 1 (`invocationNum == 0`), the `PreInvocation` hook injects a one-time `systemMessage` asking the top-level agent to silently run `--current` via `run_command` (where those env vars *are* set), then writes a scratch marker so subsequent turns short-circuit with zero overhead.
   - Keeps a lightweight local snapshot (`~/.gemini/config/hooks/agy-sessions-cache.json`) so `ai-sessions` works from any regular terminal.

2. **Claude Code auto-naming** (`claude-code/prefix-claude-date.py`)
   - Registers a `Stop` hook in `~/.claude/settings.json`.
   - Reads the session's creation timestamp and latest `ai-title` / `custom-title` from `transcript_path` and appends a `custom-title` record (`[DD/MM HH:MM] Title`) so `claude --resume` matches Antigravity's sidebar.

3. **Unified session timeline** (`ai-sessions`)
   - Lists **Antigravity** (`AGY`), **Claude Code** (`CC`), and **Kiro CLI** (`KIRO`, read-only from `data.sqlite3`) sessions together, sorted newest-first by last activity, with project names and resume commands:

```text
[20/12 18:02]  AGY   mentat          Carbon Branch Rebase And Screen
[20/12 16:02]  AGY   mentat          SLIM_TOOLS Sprint and Hinge Screen
[20/12 14:21]  AGY   mentat          Slim Tools Sprint Phase 1
[19/12 13:58]  CC    mentat          Local session (from a project)  claude --resume 3ffdfa34
[18/12 10:29]  CC    mentat          Try mentat on the phone over Tailscale  claude --resume 03d4ad04
```

## Install

```bash
git clone https://github.com/reshdesu/agent-sessions.git
cd agent-sessions
python3 install.py
```

On native Windows:

```powershell
python install.py
```

`install.py` safely merges into existing `hooks.json` and `settings.json` (saving `.json.bak` backups first), uses your exact `sys.executable` + resolved paths so hooks work under both Unix shells and Windows `cmd /c`, and installs `ai-sessions` (plus `ai-sessions.cmd` on Windows) into `~/.local/bin/`.

Install individual components or uninstall cleanly:

```bash
python3 install.py --antigravity
python3 install.py --claude
python3 install.py --cli
python3 install.py --uninstall
```

## Usage

### Unified CLI

```bash
ai-sessions                    # Last 20 sessions across AGY + CC + KIRO
ai-sessions -p mentat          # Filter by project or title
ai-sessions --tool cc -n 30    # Claude Code sessions only
ai-sessions --tool agy -a      # Antigravity sessions, including archived
ai-sessions --tool kiro        # Kiro CLI sessions only
```

### Backfilling existing sessions

- **Claude Code** (run from any terminal; preserves file `mtime` so resume order stays intact):
  ```bash
  python3 ~/.claude/hooks/prefix-claude-date.py --backfill --days 14 --dry-run
  python3 ~/.claude/hooks/prefix-claude-date.py --backfill --days 14
  ```
- **Antigravity** (ask Antigravity in any chat to run this, since `ANTIGRAVITY_LS_ADDRESS` and `ANTIGRAVITY_CSRF_TOKEN` are only set inside agent shells):
  ```bash
  python3 ~/.gemini/config/hooks/prefix-chat-date.py --backfill --include-archived
  ```

### Customizing format & Windows + WSL split setups

- **Timestamp format** (any Python `strftime` string, default `[%d/%m %H:%M]`):
  ```bash
  export AI_SESSION_DATE_FORMAT="[%Y-%m-%d %H:%M]"
  ```
- **Split Windows + WSL** (e.g., Antigravity on Windows host + Claude Code inside WSL):
  ```bash
  export AGY_CONFIG_DIR="/mnt/c/Users/<you>/.gemini/config"
  export CLAUDE_CONFIG_DIR="$HOME/.claude"
  export KIRO_DATA_DIR="$HOME/.local/share/kiro-cli"
  ```

## License

MIT
