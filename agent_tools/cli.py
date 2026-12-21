#!/usr/bin/env python3
"""Unified session lister for Antigravity (AGY), Claude Code (CC), and Kiro CLI (KIRO).

Displays recent sessions across tools in one chronological timeline using
the shared `[DD/MM HH:MM]` format (auto-adding `/YY` for prior years, or
customizable via `AI_SESSION_DATE_FORMAT`).

Cross-platform & Windows+WSL overrides:
  AGY_CONFIG_DIR     Path to Antigravity config dir (default: ~/.gemini/config)
  CLAUDE_CONFIG_DIR  Path to Claude Code config dir (default: ~/.claude)
  KIRO_DATA_DIR      Path to Kiro CLI data dir (default: ~/.local/share/kiro-cli)
"""

from __future__ import annotations

import argparse
from datetime import datetime, timezone
import json
import os
from pathlib import Path
import re
import sqlite3
import sys
import urllib.request

DEFAULT_DATE_FORMAT = "[%d/%m %H:%M]"
PRIOR_YEAR_DATE_FORMAT = "[%d/%m/%y %H:%M]"
CUSTOM_DATE_FORMAT = os.environ.get("AI_SESSION_DATE_FORMAT") or ""
DATE_FORMAT = CUSTOM_DATE_FORMAT or DEFAULT_DATE_FORMAT

AGY_CONFIG_DIR = Path(
    os.environ.get("AGY_CONFIG_DIR") or (Path.home() / ".gemini" / "config")
).expanduser()
CLAUDE_CONFIG_DIR = Path(
    os.environ.get("CLAUDE_CONFIG_DIR") or (Path.home() / ".claude")
).expanduser()
KIRO_CONFIG_DIR = Path(
    os.environ.get("KIRO_CONFIG_DIR") or (Path.home() / ".kiro")
).expanduser()
AGY_CACHE_PATH = AGY_CONFIG_DIR / "hooks" / "agy-sessions-cache.json"

PREFIX_RE = re.compile(
    r"^(?:\[\d{2}/\d{2} \d{2}:\d{2}\]|\[\d{4}-\d{2}-\d{2} \d{2}:\d{2}\]|\[\d{2}/\d{2}/\d{2}(?:\s+\d{2}:\d{2})?\])\s*"
)


def path_basename(raw_path: str) -> str:
    """Extract the final path component safely across POSIX and Windows paths."""
    cleaned = raw_path.strip().rstrip("/\\")
    if not cleaned:
        return "-"
    parts = [p for p in re.split(r"[\\/]", cleaned) if p]
    return parts[-1] if parts else "-"


def strip_known_prefix(title: str, create_dt: datetime) -> str:
    """Strip any matching custom or built-in timestamp prefix from a title."""
    t = title.strip()
    expected = create_dt.strftime(DATE_FORMAT)
    if t.startswith(f"{expected} "):
        t = t[len(expected) + 1 :].strip()
    elif t == expected:
        return ""
    return PREFIX_RE.sub("", t).strip()


def format_display_ts(create_dt: datetime, current_year: int) -> str:
    if CUSTOM_DATE_FORMAT:
        return create_dt.strftime(CUSTOM_DATE_FORMAT)
    if create_dt.year != current_year:
        return create_dt.strftime(PRIOR_YEAR_DATE_FORMAT)
    return create_dt.strftime(DEFAULT_DATE_FORMAT)


def default_kiro_data_dir() -> Path:
    if os.environ.get("KIRO_DATA_DIR"):
        return Path(os.environ["KIRO_DATA_DIR"]).expanduser().resolve()
    if os.name == "nt":
        local_app = os.environ.get("LOCALAPPDATA")
        if local_app:
            return (Path(local_app) / "kiro-cli").resolve()
    if sys.platform == "darwin":
        return (Path.home() / "Library" / "Application Support" / "kiro-cli").resolve()
    return (Path.home() / ".local" / "share" / "kiro-cli").resolve()


def parse_iso_local(ts: str | None) -> datetime | None:
    if not ts:
        return None
    cleaned = ts.strip()
    if cleaned.endswith("Z"):
        cleaned = cleaned[:-1] + "+00:00"
    cleaned = re.sub(r"(\.\d{6})\d+", r"\1", cleaned)
    try:
        dt = datetime.fromisoformat(cleaned)
        if dt.tzinfo is None:
            dt = dt.replace(tzinfo=timezone.utc)
        return dt.astimezone()
    except ValueError:
        return None


def fetch_agy_live() -> list[dict] | None:
    ls_addr = os.environ.get("ANTIGRAVITY_LS_ADDRESS", "")
    csrf = os.environ.get("ANTIGRAVITY_CSRF_TOKEN", "")
    if not ls_addr or not csrf:
        return None
    try:
        items = []
        page_token = ""
        while True:
            req_body = {"pageSize": 100, "includeArchived": True}
            if page_token:
                req_body["pageToken"] = page_token
            req = urllib.request.Request(
                f"http://{ls_addr}/product.v1.ConversationService/ListConversations",
                data=json.dumps(req_body).encode("utf-8"),
                method="POST",
                headers={
                    "Content-Type": "application/json",
                    "Connect-Protocol-Version": "1",
                    "x-antigravity-csrf-token": csrf,
                },
            )
            with urllib.request.urlopen(req, timeout=2) as resp:
                data = json.loads(resp.read().decode("utf-8"))
            for conv in data.get("conversations") or []:
                meta = conv.get("metadata") or {}
                ann = conv.get("annotations") or {}
                state = conv.get("state") or {}
                if meta.get("parentConversationId"):
                    continue
                items.append(
                    {
                        "id": conv.get("id", ""),
                        "title": (ann.get("title") or state.get("summary") or "").strip(),
                        "projectId": meta.get("projectId", ""),
                        "createTime": meta.get("createTime", ""),
                        "updateTime": state.get("updateTime", ""),
                        "archived": bool(ann.get("archived", False)),
                        "pinned": bool(ann.get("pinned", False)),
                    }
                )
            page_token = data.get("nextPageToken") or ""
            if not page_token:
                break
        try:
            AGY_CACHE_PATH.parent.mkdir(parents=True, exist_ok=True)
            tmp = AGY_CACHE_PATH.with_suffix(".tmp")
            tmp.write_text(
                json.dumps(
                    {"updatedAt": datetime.now().astimezone().isoformat(), "conversations": items},
                    indent=2,
                ),
                encoding="utf-8",
            )
            tmp.replace(AGY_CACHE_PATH)
        except Exception:
            pass
        return items
    except Exception:
        return None


def load_agy_project_names() -> dict[str, str]:
    mapping: dict[str, str] = {}
    proj_dir = AGY_CONFIG_DIR / "projects"
    if not proj_dir.is_dir():
        return mapping
    for p in proj_dir.glob("*.json"):
        try:
            data = json.loads(p.read_text(encoding="utf-8"))
            pid = data.get("id") or p.stem
            name = data.get("name")
            if pid and name:
                mapping[str(pid)] = str(name)
        except Exception:
            continue
    return mapping


def load_agy_sessions(include_archived: bool) -> list[dict]:
    raw = fetch_agy_live()
    if raw is None and AGY_CACHE_PATH.is_file():
        try:
            raw = json.loads(AGY_CACHE_PATH.read_text(encoding="utf-8")).get("conversations") or []
        except Exception:
            raw = []
    if not raw:
        return []

    proj_names = load_agy_project_names()
    out = []
    for c in raw:
        if not include_archived and c.get("archived"):
            continue
        create_dt = parse_iso_local(c.get("createTime")) or parse_iso_local(c.get("updateTime"))
        update_dt = parse_iso_local(c.get("updateTime")) or create_dt
        if not create_dt:
            continue
        raw_proj = c.get("projectId") or ""
        if not raw_proj or raw_proj == "outside-of-project":
            proj = "-"
        else:
            proj = proj_names.get(raw_proj, raw_proj)
        title = strip_known_prefix(c.get("title") or "(untitled)", create_dt) or "(untitled)"
        out.append(
            {
                "tool": "AGY",
                "id": c.get("id", ""),
                "project": proj,
                "title": title,
                "create_dt": create_dt,
                "sort_dt": update_dt or create_dt,
                "archived": bool(c.get("archived", False)),
            }
        )
    return out


def decode_claude_project(dirname: str) -> str:
    cleaned = dirname.strip("-")
    parts = [p for p in cleaned.split("-") if p]
    if not parts:
        return "-"
    home_str = str(Path.home()).replace("\\", "/").replace(":", "")
    home_parts = [p for p in home_str.strip("/").split("/") if p]
    if [p.lower() for p in parts[: len(home_parts)]] == [p.lower() for p in home_parts]:
        parts = parts[len(home_parts) :]
    if parts and parts[0].lower() in ("development", "dev", "projects", "code", "src") and len(parts) > 1:
        parts = parts[1:]
    return "/".join(parts) if parts else "~"


def extract_claude_user_text(obj: dict) -> str | None:
    if obj.get("type") != "user" or obj.get("isSidechain"):
        return None
    msg = obj.get("message")
    if not isinstance(msg, dict):
        return None
    content = msg.get("content")
    text = ""
    if isinstance(content, str):
        text = content
    elif isinstance(content, list):
        for block in content:
            if isinstance(block, dict) and block.get("type") == "text" and isinstance(block.get("text"), str):
                text = block["text"]
                break
    text = text.strip()
    if not text or text.startswith("<"):
        return None
    return text.splitlines()[0].strip()


def load_claude_sessions(max_scan: int = 80) -> list[dict]:
    projects_dir = CLAUDE_CONFIG_DIR / "projects"
    if not projects_dir.is_dir():
        return []
    files = sorted(projects_dir.glob("*/*.jsonl"), key=lambda p: p.stat().st_mtime, reverse=True)[:max_scan]
    out = []
    for p in files:
        custom_title = None
        ai_title = None
        fallback_prompt = None
        cwd_val = None
        first_dt = None
        last_dt = None
        saw_sidechain_only = True
        try:
            with p.open("r", encoding="utf-8", errors="replace") as fh:
                for line in fh:
                    if not line.strip():
                        continue
                    try:
                        obj = json.loads(line)
                    except json.JSONDecodeError:
                        continue
                    if obj.get("isSidechain") is False:
                        saw_sidechain_only = False
                    if cwd_val is None and isinstance(obj.get("cwd"), str) and obj["cwd"].strip():
                        cwd_val = obj["cwd"].strip()
                    ts = obj.get("timestamp")
                    if isinstance(ts, str):
                        parsed = parse_iso_local(ts)
                        if parsed is not None:
                            if first_dt is None:
                                first_dt = parsed
                            last_dt = parsed
                    t = obj.get("type")
                    if t == "custom-title" and obj.get("customTitle"):
                        custom_title = str(obj["customTitle"]).strip()
                    elif t == "ai-title" and obj.get("aiTitle"):
                        ai_title = str(obj["aiTitle"]).strip()
                    elif fallback_prompt is None and t == "user":
                        fallback_prompt = extract_claude_user_text(obj)
        except Exception:
            continue

        title = custom_title or ai_title or (None if saw_sidechain_only else fallback_prompt)
        if not title:
            continue
        mtime_dt = datetime.fromtimestamp(p.stat().st_mtime).astimezone()
        create_dt = first_dt or mtime_dt
        sort_dt = last_dt or create_dt
        title = strip_known_prefix(title, create_dt) or "(untitled)"
        project = path_basename(cwd_val) if cwd_val else decode_claude_project(p.parent.name)
        out.append(
            {
                "tool": "CC",
                "id": p.stem,
                "project": project,
                "title": title,
                "create_dt": create_dt,
                "sort_dt": sort_dt,
                "archived": False,
            }
        )
    return out


def extract_kiro_title(raw_value: str) -> str:
    try:
        data = json.loads(raw_value)
    except Exception:
        return "(kiro session)"
    if isinstance(data, dict):
        for key in ("title", "name", "summary"):
            val = data.get(key)
            if isinstance(val, str) and val.strip():
                return val.strip()
        history = data.get("history") or data.get("messages") or []
        if isinstance(history, list):
            for entry in history:
                if isinstance(entry, list) and entry:
                    entry = entry[0]
                if isinstance(entry, dict):
                    user = entry.get("user") or entry
                    content = user.get("content") if isinstance(user, dict) else None
                    if isinstance(content, dict):
                        prompt = content.get("Prompt") or content.get("prompt")
                        if isinstance(prompt, dict) and isinstance(prompt.get("prompt"), str):
                            return prompt["prompt"].strip().splitlines()[0]
                    elif isinstance(content, str) and content.strip():
                        return content.strip().splitlines()[0]
    return "(kiro session)"


def open_sqlite_readonly(db_path: Path) -> sqlite3.Connection:
    """Open SQLite read-only with fallbacks for UNC/WSL/DrvFS paths."""
    resolved = db_path.resolve()
    try:
        uri = f"{resolved.as_uri()}?mode=ro"
        return sqlite3.connect(uri, uri=True, timeout=1.0)
    except (ValueError, sqlite3.OperationalError):
        pass
    try:
        uri = f"{resolved.as_uri()}?mode=ro&immutable=1"
        return sqlite3.connect(uri, uri=True, timeout=1.0)
    except (ValueError, sqlite3.OperationalError):
        return sqlite3.connect(str(resolved), timeout=1.0)


def load_kiro_v3_sessions(max_scan: int = 80) -> list[dict]:
    """Load Kiro CLI v3 (KAS) JSON sessions from ~/.kiro/sessions/*/*.json."""
    sessions_dir = KIRO_CONFIG_DIR / "sessions"
    if not sessions_dir.is_dir():
        return []
    candidates = list(sessions_dir.glob("*/*.json")) + list(sessions_dir.glob("*.json"))
    files = sorted(candidates, key=lambda p: p.stat().st_mtime, reverse=True)[:max_scan]
    out = []
    for p in files:
        try:
            data = json.loads(p.read_text(encoding="utf-8"))
        except Exception:
            continue
        if not isinstance(data, dict):
            continue
        session_id = str(data.get("session_id") or p.stem).strip()
        if not session_id:
            continue
        mtime_dt = datetime.fromtimestamp(p.stat().st_mtime).astimezone()
        create_dt = parse_iso_local(data.get("created_at")) or mtime_dt
        update_dt = parse_iso_local(data.get("updated_at")) or create_dt
        cwd_val = str(data.get("cwd") or "").strip()
        proj = path_basename(cwd_val) if cwd_val else "-"
        raw_title = str(data.get("title") or "").strip() or "(kiro session)"
        title = strip_known_prefix(raw_title, create_dt) or "(kiro session)"
        out.append(
            {
                "tool": "KIRO",
                "id": session_id,
                "project": proj,
                "title": title,
                "create_dt": create_dt,
                "sort_dt": update_dt,
                "archived": False,
            }
        )
    return out


def load_kiro_sessions(max_scan: int = 50) -> list[dict]:
    out = load_kiro_v3_sessions(max_scan=max_scan)
    seen_ids = {s["id"] for s in out}

    db_path = default_kiro_data_dir() / "data.sqlite3"
    if not db_path.is_file():
        return out
    try:
        con = open_sqlite_readonly(db_path)
        try:
            rows = con.execute(
                "SELECT key, conversation_id, value, created_at, updated_at "
                "FROM conversations_v2 ORDER BY updated_at DESC LIMIT ?",
                (max_scan,),
            ).fetchall()
        finally:
            con.close()
    except Exception:
        return out

    for key, conv_id, value, created_ms, updated_ms in rows:
        cid = str(conv_id)
        if cid in seen_ids:
            continue
        try:
            create_dt = datetime.fromtimestamp(created_ms / 1000.0, tz=timezone.utc).astimezone()
            update_dt = datetime.fromtimestamp(updated_ms / 1000.0, tz=timezone.utc).astimezone()
        except Exception:
            continue
        proj = path_basename(str(key)) if key else "-"
        title = strip_known_prefix(extract_kiro_title(str(value)), create_dt) or "(kiro session)"
        out.append(
            {
                "tool": "KIRO",
                "id": cid,
                "project": proj,
                "title": title,
                "create_dt": create_dt,
                "sort_dt": update_dt,
                "archived": False,
            }
        )
    return out


def main() -> int:
    parser = argparse.ArgumentParser(
        description="List Antigravity, Claude Code, and Kiro CLI sessions together."
    )
    parser.add_argument("-n", "--limit", type=int, default=20, help="Max sessions to show (default: 20)")
    parser.add_argument(
        "--tool",
        choices=["agy", "cc", "kiro", "all"],
        default="all",
        help="Filter by tool",
    )
    parser.add_argument("-p", "--project", default="", help="Filter by project or title substring")
    parser.add_argument("-a", "--all", action="store_true", help="Include archived Antigravity chats")
    args = parser.parse_args()

    sessions: list[dict] = []
    if args.tool in ("all", "agy"):
        sessions.extend(load_agy_sessions(include_archived=args.all))
    if args.tool in ("all", "cc"):
        sessions.extend(load_claude_sessions())
    if args.tool in ("all", "kiro"):
        sessions.extend(load_kiro_sessions())

    if args.project:
        needle = args.project.lower()
        sessions = [s for s in sessions if needle in s["project"].lower() or needle in s["title"].lower()]

    sessions.sort(key=lambda s: s["sort_dt"], reverse=True)
    sessions = sessions[: args.limit]

    if not sessions:
        print("No sessions found.")
        return 0

    use_color = sys.stdout.isatty() and not os.environ.get("NO_COLOR")
    if use_color and os.name == "nt":
        os.system("")  # Enable VT100 ANSI escapes in Windows 10/11 terminals
    colors = {
        "AGY": "\033[36m" if use_color else "",
        "CC": "\033[33m" if use_color else "",
        "KIRO": "\033[35m" if use_color else "",
    }
    c_dim = "\033[2m" if use_color else ""
    c_rst = "\033[0m" if use_color else ""
    current_year = datetime.now().astimezone().year

    for s in sessions:
        ts = format_display_ts(s["create_dt"], current_year)
        badge = f"{colors.get(s['tool'], '')}{s['tool']:<4}{c_rst}"
        proj = s["project"][:14]
        title = s["title"]
        if len(title) > 56:
            title = title[:53] + "..."
        if s["tool"] == "CC":
            extra = f"{c_dim}claude --resume {s['id'][:8]}{c_rst}"
        elif s["tool"] == "KIRO":
            extra = f"{c_dim}kiro-cli --resume-id {s['id']}{c_rst}"
        elif s["archived"]:
            extra = f"{c_dim}(archived){c_rst}"
        else:
            extra = ""
        print(f"{ts:<16}  {badge}  {proj:<14}  {title}  {extra}".rstrip())

    return 0


if __name__ == "__main__":
    sys.exit(main())
