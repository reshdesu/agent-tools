# agent-tools

Work-safe, zero-dependency toolkit for **Antigravity**, **Claude Code**, and **Kiro CLI**:
- Standardized `[DD/MM HH:MM]` session naming hooks
- Unified terminal timeline (`ai-sessions`) across all three tools
- Opt-in clean-room agent rules (`model-tiering.md`, `session-hygiene.md`) for personal or work machines

Pure Python 3 standard library. Works on **Linux**, **macOS**, **WSL**, and **native Windows**. MIT licensed.

## Support matrix

| Tool | Auto-naming hook | Unified `ai-sessions` timeline | Backfill | Opt-in `--rules` |
| :--- | :---: | :---: | :---: | :--- |
| **Antigravity** | Yes (`PreInvocation`) | Yes (`AGY`) | Yes | `~/.gemini/config/rules/` |
| **Claude Code** | Yes (`Stop`) | Yes (`CC`) | Yes | `~/.claude/rules/` *(never touches `CLAUDE.md`)* |
| **Kiro CLI** | — *(read-only v3 JSON + v2 SQLite)* | Yes (`KIRO`) | — | `~/.kiro/steering/` |

## Quick install

### Option A: One-line with `uv` (recommended)

**Install or update everything (CLI + hooks + clean-room rules):**

```bash
uv tool install --reinstall git+https://github.com/reshdesu/agent-tools && agent-tools-install --hooks-only --rules
```

**Install or update CLI + hooks only (no rules):**

```bash
uv tool install --reinstall git+https://github.com/reshdesu/agent-tools && agent-tools-install --hooks-only
```

Or try the timeline CLI without installing anything:

```bash
uvx --from git+https://github.com/reshdesu/agent-tools ai-sessions
```

### Option B: Clone & run `install.py` (zero dependencies)

```bash
git clone https://github.com/reshdesu/agent-tools.git
cd agent-tools
python3 install.py --all                  # everything: hooks + CLI + rules (Windows: python install.py --all)
```

Or install only the pieces you want:

```bash
python3 install.py                        # hooks + CLI only (non-invasive default)
python3 install.py --rules                # clean-room rules only
python3 install.py --uninstall            # cleanly removes hooks, managed rules & CLI
```

*(On native Windows, add `%USERPROFILE%\.local\bin` to `PATH` if it isn't already.)*

## What's included

### 1. Session naming hooks
- **Antigravity** (`~/.gemini/config/hooks/prefix-chat-date.py`): Prepends each chat's local creation time (`[20/12 18:02] Title`) via `ConversationService`, skipping subagents and already-dated chats. Keeps a local snapshot (`agy-sessions-cache.json`) so `ai-sessions` works from any terminal after the first chat turn or backfill.
- **Claude Code** (`~/.claude/hooks/prefix-claude-date.py`): Appends a `custom-title` record (`[20/12 18:02] Title`) on `Stop` so `claude --resume` matches Antigravity's sidebar.

### 2. Unified session timeline (`ai-sessions`)
Lists **Antigravity** (`AGY`), **Claude Code** (`CC`), and **Kiro CLI** (`KIRO`) sessions sorted newest-first, showing last-active age, project folder path, git branch, model, turn count, context %, and resume commands by default (with automatic `/YY` for prior-year sessions):

```text
Today (3)
[21/12 13:12]  AGY    21m  mentat       Morning Briefing and M1 Gate Status ★
               └─ ~/development/mentat @main
[21/12 13:23]  KIRO   12m  my-repo      Investigate failing build
               └─ ~/development/my-repo · sonnet-4.5 · 4t · 12% ctx → kiro-cli --resume-id 80a93d33-...

This Week (2)
[19/12 13:58]  CC      2d  mentat       Local session (from a project)
               └─ ~/development/mentat @main · opus-4-5 · 14t → claude --resume 3ffdfa34
```

```bash
ai-sessions                    # Last 20 sessions across AGY + CC + KIRO (with folder & metadata)
ai-sessions -c                 # Compact single-line view
ai-sessions --json             # Structured JSON output for scripts / jq
ai-sessions -p my-repo         # Filter by project, path, or title
ai-sessions --tool cc -n 30    # Claude Code sessions only
ai-sessions --tool agy -a      # Antigravity sessions, including archived
ai-sessions --tool kiro        # Kiro CLI sessions only
```

### 3. Opt-in clean-room rules (`--rules`)
Work-safe, portable Markdown rules with zero internal model codenames or project-specific gates:
- **`model-tiering.md`**: Effort/risk dispatch matrix using generic capability tiers (`Fast` / `Standard` / `Frontier`), `<=15`-line inline edit floor, and `2×` failure escalation.
- **`session-hygiene.md`**: Fresh-chat rotation triggers (post-compaction, phase pivot, `~25`-turn ceiling), copy-paste handoff block, and background-task checks.

## Backfilling & customization

- **Claude Code backfill** (preserves file `mtime`):
  ```bash
  python3 ~/.claude/hooks/prefix-claude-date.py --backfill --days 14 --dry-run
  python3 ~/.claude/hooks/prefix-claude-date.py --backfill --days 14
  ```
- **Antigravity backfill** (ask Antigravity in any chat to run):
  ```bash
  python3 ~/.gemini/config/hooks/prefix-chat-date.py --backfill --include-archived
  ```
- **Custom timestamp format** (any Python `strftime` string, default `[%d/%m %H:%M]`):
  ```bash
  export AI_SESSION_DATE_FORMAT="[%Y-%m-%d %H:%M]"
  ```
- **Split Windows + WSL setups**:
  ```bash
  export AGY_CONFIG_DIR="/mnt/c/Users/<you>/.gemini/config"
  export CLAUDE_CONFIG_DIR="$HOME/.claude"
  export KIRO_CONFIG_DIR="$HOME/.kiro"
  export KIRO_DATA_DIR="$HOME/.local/share/kiro-cli"
  ```

## License

MIT
