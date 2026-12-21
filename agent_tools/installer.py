#!/usr/bin/env python3
"""Cross-platform installer/uninstaller for agent-tools.

Works on Linux, macOS, WSL, and native Windows (Python 3 stdlib only).
Uses `sys.executable` and resolved absolute paths in hook configs so hooks
run reliably under both Unix shells and Windows `cmd /c`.

Opt-in `--rules` copies clean-room `model-tiering.md` and `session-hygiene.md`
into drop-in rule folders (`~/.gemini/config/rules/`, `~/.claude/rules/`,
`~/.kiro/steering/`) without ever touching `~/.claude/CLAUDE.md`.
"""

from __future__ import annotations

import argparse
import json
import os
from pathlib import Path
import shlex
import shutil
import stat
import sys

PKG_DIR = Path(__file__).resolve().parent
RULES_DIR = PKG_DIR / "rules"
MANAGED_RULES = ("model-tiering.md", "session-hygiene.md")
IS_WINDOWS = os.name == "nt"


def quote_cmd(parts: list[str]) -> str:
    if not IS_WINDOWS:
        return " ".join(shlex.quote(p) for p in parts)
    quoted = [f'"{p}"' if (" " in p or "\t" in p) else p for p in parts]
    cmd = " ".join(quoted)
    if len(quoted) > 1 and cmd.startswith('"') and cmd.endswith('"'):
        return f'"{cmd}"'
    return cmd


def make_executable(path: Path) -> None:
    if not IS_WINDOWS:
        mode = path.stat().st_mode
        path.chmod(mode | stat.S_IXUSR | stat.S_IXGRP | stat.S_IXOTH)


def agy_config_dir() -> Path:
    return Path(os.environ.get("AGY_CONFIG_DIR") or (Path.home() / ".gemini" / "config")).expanduser()


def claude_config_dir() -> Path:
    return Path(os.environ.get("CLAUDE_CONFIG_DIR") or (Path.home() / ".claude")).expanduser()


def kiro_config_dir() -> Path:
    return Path(os.environ.get("KIRO_CONFIG_DIR") or (Path.home() / ".kiro")).expanduser()


def cli_bin_dir() -> Path:
    return Path(os.environ.get("AI_SESSIONS_BIN_DIR") or (Path.home() / ".local" / "bin")).expanduser()


def install_antigravity() -> None:
    cfg = agy_config_dir()
    hooks_dir = cfg / "hooks"
    hooks_dir.mkdir(parents=True, exist_ok=True)
    dst = (hooks_dir / "prefix-chat-date.py").resolve()
    shutil.copy2(PKG_DIR / "antigravity_hook.py", dst)
    make_executable(dst)

    hooks_json = cfg / "hooks.json"
    if hooks_json.exists():
        shutil.copy2(hooks_json, hooks_json.with_suffix(".json.bak"))
        data = json.loads(hooks_json.read_text(encoding="utf-8"))
    else:
        data = {}

    cmd = quote_cmd([sys.executable, str(dst)])
    data["prefix-chat-date"] = {
        "PreInvocation": [
            {
                "type": "command",
                "command": cmd,
                "timeout": 10,
            }
        ]
    }
    hooks_json.write_text(json.dumps(data, indent=2) + "\n", encoding="utf-8")
    print(f"[ok] Installed Antigravity hook -> {dst}")


def install_claude() -> None:
    cfg = claude_config_dir()
    hooks_dir = cfg / "hooks"
    hooks_dir.mkdir(parents=True, exist_ok=True)
    dst = (hooks_dir / "prefix-claude-date.py").resolve()
    shutil.copy2(PKG_DIR / "claude_hook.py", dst)
    make_executable(dst)

    settings_json = cfg / "settings.json"
    if settings_json.exists():
        shutil.copy2(settings_json, settings_json.with_suffix(".json.bak"))
        data = json.loads(settings_json.read_text(encoding="utf-8"))
    else:
        data = {}

    cmd = quote_cmd([sys.executable, str(dst)])
    hooks = data.setdefault("hooks", {})
    stop_entries = hooks.setdefault("Stop", [])

    found = False
    for entry in stop_entries:
        if not isinstance(entry, dict):
            continue
        for h in entry.get("hooks") or []:
            if isinstance(h, dict) and "prefix-claude-date.py" in str(h.get("command", "")):
                h["command"] = cmd
                found = True
    if not found:
        stop_entries.append(
            {
                "hooks": [
                    {
                        "type": "command",
                        "command": cmd,
                        "timeout": 5,
                    }
                ]
            }
        )

    settings_json.write_text(json.dumps(data, indent=2) + "\n", encoding="utf-8")
    print(f"[ok] Installed Claude Code hook -> {dst}")


def install_rules() -> None:
    """Copy clean-room rules into detected tool drop-in dirs without touching CLAUDE.md."""
    targets: list[tuple[str, Path]] = []
    if agy_config_dir().is_dir():
        targets.append(("Antigravity", agy_config_dir() / "rules"))
    if claude_config_dir().is_dir():
        targets.append(("Claude Code", claude_config_dir() / "rules"))
    if kiro_config_dir().is_dir():
        targets.append(("Kiro", kiro_config_dir() / "steering"))

    if not targets:
        print("[note] No ~/.gemini/config, ~/.claude, or ~/.kiro directories found for rules.")
        return

    for label, target_dir in targets:
        target_dir.mkdir(parents=True, exist_ok=True)
        for name in MANAGED_RULES:
            src = RULES_DIR / name
            dst = target_dir / name
            if src.is_file():
                content = src.read_text(encoding="utf-8")
                if label == "Antigravity" and not content.startswith("---\n"):
                    content = "---\ntrigger: always_on\n---\n\n" + content
                dst.write_text(content, encoding="utf-8")
        print(f"[ok] Installed {label} rules -> {target_dir}")


def install_cli() -> None:
    bin_dir = cli_bin_dir()
    bin_dir.mkdir(parents=True, exist_ok=True)
    dst = (bin_dir / "ai-sessions").resolve()
    shutil.copy2(PKG_DIR / "cli.py", dst)
    make_executable(dst)

    if IS_WINDOWS:
        shim = bin_dir / "ai-sessions.cmd"
        shim.write_text(f'@echo off\r\n"{sys.executable}" "{dst}" %*\r\n', encoding="utf-8")
        print(f"[ok] Installed CLI -> {shim}")
    else:
        print(f"[ok] Installed CLI -> {dst}")

    path_entries = [
        os.path.normcase(os.path.abspath(p))
        for p in os.environ.get("PATH", "").split(os.pathsep)
        if p
    ]
    if os.path.normcase(str(bin_dir.resolve())) not in path_entries:
        print(f"[note] Add {bin_dir} to your PATH to run 'ai-sessions' directly.")


def uninstall() -> None:
    agy_cfg = agy_config_dir()
    hooks_json = agy_cfg / "hooks.json"
    if hooks_json.is_file():
        data = json.loads(hooks_json.read_text(encoding="utf-8"))
        if data.pop("prefix-chat-date", None) is not None:
            hooks_json.write_text(json.dumps(data, indent=2) + "\n", encoding="utf-8")
    for f in (agy_cfg / "hooks" / "prefix-chat-date.py", agy_cfg / "hooks" / "agy-sessions-cache.json"):
        f.unlink(missing_ok=True)

    cc_cfg = claude_config_dir()
    settings_json = cc_cfg / "settings.json"
    if settings_json.is_file():
        data = json.loads(settings_json.read_text(encoding="utf-8"))
        stop = (data.get("hooks") or {}).get("Stop")
        if isinstance(stop, list):
            new_stop = []
            for entry in stop:
                if isinstance(entry, dict) and isinstance(entry.get("hooks"), list):
                    kept = [
                        h
                        for h in entry["hooks"]
                        if not (isinstance(h, dict) and "prefix-claude-date.py" in str(h.get("command", "")))
                    ]
                    if kept:
                        entry["hooks"] = kept
                        new_stop.append(entry)
                else:
                    new_stop.append(entry)
            if new_stop:
                data["hooks"]["Stop"] = new_stop
            else:
                data["hooks"].pop("Stop", None)
            if not data["hooks"]:
                data.pop("hooks", None)
            settings_json.write_text(json.dumps(data, indent=2) + "\n", encoding="utf-8")
    (cc_cfg / "hooks" / "prefix-claude-date.py").unlink(missing_ok=True)

    for rule_dir in (agy_cfg / "rules", cc_cfg / "rules", kiro_config_dir() / "steering"):
        for name in MANAGED_RULES:
            (rule_dir / name).unlink(missing_ok=True)

    bin_dir = cli_bin_dir()
    (bin_dir / "ai-sessions").unlink(missing_ok=True)
    (bin_dir / "ai-sessions.cmd").unlink(missing_ok=True)
    print("Uninstalled agent-tools hooks, managed rules, and CLI.")


def main() -> int:
    parser = argparse.ArgumentParser(
        description="Install or uninstall agent-tools hooks, optional rules, and the ai-sessions CLI."
    )
    parser.add_argument("--antigravity", action="store_true", help="Install Antigravity hook")
    parser.add_argument("--claude", action="store_true", help="Install Claude Code hook")
    parser.add_argument("--cli", action="store_true", help="Install standalone ai-sessions script into ~/.local/bin")
    parser.add_argument("--hooks-only", action="store_true", help="Install only Antigravity/Claude hooks (useful with `uv tool install`)")
    parser.add_argument("--rules", action="store_true", help="Install opt-in clean-room rules into detected rule/steering dirs")
    parser.add_argument("--all", action="store_true", help="Install hooks, CLI, and rules")
    parser.add_argument("--uninstall", action="store_true", help="Remove installed hooks, managed rules, and CLI")
    args = parser.parse_args()

    if args.uninstall:
        uninstall()
        return 0

    explicit = args.antigravity or args.claude or args.cli or args.all or args.hooks_only or args.rules
    do_agy = args.all or args.antigravity or ((not explicit or args.hooks_only) and agy_config_dir().is_dir())
    do_cc = args.all or args.claude or ((not explicit or args.hooks_only) and claude_config_dir().is_dir())
    do_cli = args.all or args.cli or (not explicit)
    do_rules = args.all or args.rules

    if do_agy:
        install_antigravity()
    if do_cc:
        install_claude()
    if do_cli:
        install_cli()
    if do_rules:
        install_rules()

    print("Done! Try running: ai-sessions")
    return 0


if __name__ == "__main__":
    sys.exit(main())
