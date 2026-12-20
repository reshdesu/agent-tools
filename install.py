#!/usr/bin/env python3
"""Cross-platform installer/uninstaller for agent-sessions.

Works on Linux, macOS, WSL, and native Windows (Python 3 stdlib only).
Uses `sys.executable` and resolved absolute paths in hook configs so hooks
run reliably under both Unix shells and Windows `cmd /c`.
"""

from __future__ import annotations

import argparse
import json
import os
from pathlib import Path
import shutil
import stat
import sys

REPO_DIR = Path(__file__).resolve().parent
IS_WINDOWS = os.name == "nt"


def quote_cmd(parts: list[str]) -> str:
    quoted = []
    for p in parts:
        if " " in p or "\t" in p:
            quoted.append(f'"{p}"')
        else:
            quoted.append(p)
    return " ".join(quoted)


def make_executable(path: Path) -> None:
    if not IS_WINDOWS:
        mode = path.stat().st_mode
        path.chmod(mode | stat.S_IXUSR | stat.S_IXGRP | stat.S_IXOTH)


def agy_config_dir() -> Path:
    return Path(os.environ.get("AGY_CONFIG_DIR") or (Path.home() / ".gemini" / "config")).expanduser()


def claude_config_dir() -> Path:
    return Path(os.environ.get("CLAUDE_CONFIG_DIR") or (Path.home() / ".claude")).expanduser()


def cli_bin_dir() -> Path:
    return Path(os.environ.get("AI_SESSIONS_BIN_DIR") or (Path.home() / ".local" / "bin")).expanduser()


def install_antigravity() -> None:
    cfg = agy_config_dir()
    hooks_dir = cfg / "hooks"
    hooks_dir.mkdir(parents=True, exist_ok=True)
    dst = (hooks_dir / "prefix-chat-date.py").resolve()
    shutil.copy2(REPO_DIR / "antigravity" / "prefix-chat-date.py", dst)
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
    shutil.copy2(REPO_DIR / "claude-code" / "prefix-claude-date.py", dst)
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

    # Replace any existing prefix-claude-date.py entry or append a new one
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


def install_cli() -> None:
    bin_dir = cli_bin_dir()
    bin_dir.mkdir(parents=True, exist_ok=True)
    dst = (bin_dir / "ai-sessions").resolve()
    shutil.copy2(REPO_DIR / "bin" / "ai-sessions", dst)
    make_executable(dst)

    if IS_WINDOWS:
        shim = bin_dir / "ai-sessions.cmd"
        shim.write_text(f'@echo off\r\n"{sys.executable}" "{dst}" %*\r\n', encoding="utf-8")
        print(f"[ok] Installed CLI -> {shim}")
    else:
        print(f"[ok] Installed CLI -> {dst}")

    path_entries = [os.path.normcase(os.path.abspath(p)) for p in os.environ.get("PATH", "").split(os.pathsep) if p]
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

    bin_dir = cli_bin_dir()
    (bin_dir / "ai-sessions").unlink(missing_ok=True)
    (bin_dir / "ai-sessions.cmd").unlink(missing_ok=True)
    print("Uninstalled agent-sessions hooks and CLI.")


def main() -> int:
    parser = argparse.ArgumentParser(
        description="Install or uninstall agent-sessions hooks and the ai-sessions CLI."
    )
    parser.add_argument("--antigravity", action="store_true", help="Install Antigravity hook")
    parser.add_argument("--claude", action="store_true", help="Install Claude Code hook")
    parser.add_argument("--cli", action="store_true", help="Install ai-sessions CLI")
    parser.add_argument("--all", action="store_true", help="Install all components regardless of detected dirs")
    parser.add_argument("--uninstall", action="store_true", help="Remove installed hooks and CLI")
    args = parser.parse_args()

    if args.uninstall:
        uninstall()
        return 0

    explicit = args.antigravity or args.claude or args.cli or args.all
    do_agy = args.all or args.antigravity or (not explicit and agy_config_dir().is_dir())
    do_cc = args.all or args.claude or (not explicit and claude_config_dir().is_dir())
    do_cli = args.all or args.cli or (not explicit)

    if do_agy:
        install_antigravity()
    if do_cc:
        install_claude()
    if do_cli:
        install_cli()

    print("Done! Try running: ai-sessions")
    return 0


if __name__ == "__main__":
    sys.exit(main())
