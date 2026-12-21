#!/usr/bin/env python3
"""Unified session lister for Antigravity (AGY), Claude Code (CC), and Kiro CLI (KIRO).

Displays recent sessions across tools in one chronological timeline using
the shared `[DD/MM HH:MM]` format (auto-adding `/YY` for prior years, or
customizable via `AI_SESSION_DATE_FORMAT`), with project folder path, last-active
age, git branch, model, turn count, and resume commands shown by default.

Cross-platform & Windows+WSL overrides:
  AGY_CONFIG_DIR     Path to Antigravity config dir (default: ~/.gemini/config)
  CLAUDE_CONFIG_DIR  Path to Claude Code config dir (default: ~/.claude)
  KIRO_CONFIG_DIR    Path to Kiro config dir (default: ~/.kiro)
  KIRO_DATA_DIR      Path to Kiro CLI legacy data dir (default: ~/.local/share/kiro-cli)
"""

from __future__ import annotations

import argparse
from datetime import datetime, timezone
import json
import os
from pathlib import Path
import re
import shutil
import sqlite3
import sys
from urllib.parse import unquote, urlparse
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


def shorten_home(raw_path: str) -> str:
    """Replace the user's home directory prefix with `~` for readability."""
    if not raw_path:
        return ""
    home = str(Path.home())
    if raw_path == home:
        return "~"
    if raw_path.startswith(home + "/") or raw_path.startswith(home + "\\"):
        return "~" + raw_path[len(home) :]
    return raw_path


def truncate_text(text: str, width: int, ell: str = "…") -> str:
    """Collapse whitespace and clip text cleanly to at most `width` chars."""
    clean = " ".join(text.split())
    if width <= 0:
        return ""
    if len(clean) <= width:
        return clean
    if width <= len(ell):
        return ell[:width]
    return clean[: width - len(ell)].rstrip() + ell


def compact_model_name(raw: str) -> str:
    """Shorten verbose model IDs for display while keeping raw IDs in --json."""
    m = raw.strip()
    if not m:
        return ""
    m = re.sub(r"^(?:us|eu|ap|global)\.[a-z0-9_-]+\.", "", m)
    m = re.sub(r"-v\d+:\d+$", "", m)
    m = re.sub(r"-20\d{6}$", "", m)
    m = re.sub(r"^claude-", "", m)
    return m


def compact_middle_path(path: str, ell: str = "…") -> str:
    """Compact ~/a/b/repo -> ~/…/repo when horizontal space is tight."""
    sep = "\\" if ("\\" in path and "/" not in path) else "/"
    parts = path.split(sep)
    if len(parts) <= 3:
        return path
    return f"{parts[0]}{sep}{ell}{sep}{parts[-1]}"


def activity_bucket(sort_dt: datetime, now: datetime) -> str:
    days = (now.date() - sort_dt.date()).days
    if days <= 0:
        return "Today"
    if days == 1:
        return "Yesterday"
    if days < 7:
        return "This Week"
    return "Earlier"


def uri_to_path(uri: str) -> str:
    """Convert a file:// URI to a local filesystem path."""
    if not uri:
        return ""
    if not uri.startswith("file://"):
        return uri
    parsed = urlparse(uri)
    path = unquote(parsed.path)
    # Windows file:///C:/... -> C:/...
    if len(path) >= 3 and path[0] == "/" and path[2] == ":":
        path = path[1:]
    return path


def format_relative_age(dt: datetime, now: datetime) -> str:
    secs = max(0, int((now - dt).total_seconds()))
    if secs < 60:
        return "now"
    mins = secs // 60
    if mins < 60:
        return f"{mins}m"
    hours = mins // 60
    if hours < 24:
        return f"{hours}h"
    days = hours // 24
    if days < 30:
        return f"{days}d"
    months = days // 30
    if months < 12:
        return f"{months}mo"
    return f"{days // 365}y"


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


def load_agy_projects() -> dict[str, dict]:
    """Load Antigravity project name, folder path, and default branch by UUID."""
    mapping: dict[str, dict] = {}
    proj_dir = AGY_CONFIG_DIR / "projects"
    if not proj_dir.is_dir():
        return mapping
    for p in proj_dir.glob("*.json"):
        try:
            data = json.loads(p.read_text(encoding="utf-8"))
            pid = str(data.get("id") or p.stem)
            name = str(data.get("name") or pid)
            folder = ""
            branch = ""
            resources = (data.get("projectResources") or {}).get("resources") or []
            for res in resources:
                if not isinstance(res, dict):
                    continue
                if isinstance(res.get("gitFolder"), dict):
                    folder = uri_to_path(str(res["gitFolder"].get("folderUri") or ""))
                    branch = str(res["gitFolder"].get("defaultBranch") or "")
                    if folder:
                        break
                elif isinstance(res.get("folderUri"), str):
                    folder = uri_to_path(res["folderUri"])
                    if folder:
                        break
            mapping[pid] = {"name": name, "path": folder, "branch": branch}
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

    projects = load_agy_projects()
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
            proj_name = "-"
            proj_path = ""
            branch = ""
        else:
            pinfo = projects.get(raw_proj) or {}
            proj_name = pinfo.get("name") or raw_proj
            proj_path = pinfo.get("path") or ""
            branch = pinfo.get("branch") or ""
        title = strip_known_prefix(c.get("title") or "(untitled)", create_dt) or "(untitled)"
        out.append(
            {
                "tool": "AGY",
                "id": c.get("id", ""),
                "project": proj_name,
                "path": proj_path,
                "branch": branch,
                "model": "",
                "turns": None,
                "context_pct": None,
                "title": title,
                "create_dt": create_dt,
                "sort_dt": update_dt or create_dt,
                "archived": bool(c.get("archived", False)),
                "pinned": bool(c.get("pinned", False)),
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
    if not text or text.startswith(("<", "Permission granted for ", "[Request interrupted")):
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
        cwd_val = ""
        branch_val = ""
        model_val = ""
        user_turns = 0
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
                    if not cwd_val and isinstance(obj.get("cwd"), str) and obj["cwd"].strip():
                        cwd_val = obj["cwd"].strip()
                    if isinstance(obj.get("gitBranch"), str) and obj["gitBranch"].strip():
                        branch_val = obj["gitBranch"].strip()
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
                    elif t == "user":
                        if not obj.get("isSidechain"):
                            msg = obj.get("message")
                            # Count real user prompts (not tool_result blocks)
                            if isinstance(msg, dict):
                                c = msg.get("content")
                                if isinstance(c, str) or (
                                    isinstance(c, list)
                                    and any(isinstance(b, dict) and b.get("type") == "text" for b in c)
                                ):
                                    user_turns += 1
                        if fallback_prompt is None:
                            fallback_prompt = extract_claude_user_text(obj)
                    elif t == "assistant":
                        msg = obj.get("message")
                        if isinstance(msg, dict) and isinstance(msg.get("model"), str) and msg["model"].strip():
                            model_val = msg["model"].strip()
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
                "path": cwd_val,
                "branch": branch_val,
                "model": model_val,
                "turns": user_turns if user_turns > 0 else None,
                "context_pct": None,
                "title": title,
                "create_dt": create_dt,
                "sort_dt": sort_dt,
                "archived": False,
                "pinned": False,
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

        state = data.get("session_state") if isinstance(data.get("session_state"), dict) else {}
        conv_meta = (
            state.get("conversation_metadata")
            if isinstance(state.get("conversation_metadata"), dict)
            else {}
        )
        turns_list = conv_meta.get("user_turn_metadatas")
        turns = len(turns_list) if isinstance(turns_list, list) and turns_list else None
        last_ctx = (
            conv_meta.get("last_context_usage")
            if isinstance(conv_meta.get("last_context_usage"), dict)
            else {}
        )
        ctx_pct = last_ctx.get("percentage")
        rts_state = (
            state.get("rts_model_state")
            if isinstance(state.get("rts_model_state"), dict)
            else {}
        )
        model_info = (
            rts_state.get("model_info")
            if isinstance(rts_state.get("model_info"), dict)
            else {}
        )
        model = str(last_ctx.get("model_id") or model_info.get("model_id") or "").strip()

        out.append(
            {
                "tool": "KIRO",
                "id": session_id,
                "project": proj,
                "path": cwd_val,
                "branch": "",
                "model": model,
                "turns": turns,
                "context_pct": round(float(ctx_pct), 1) if isinstance(ctx_pct, (int, float)) else None,
                "title": title,
                "create_dt": create_dt,
                "sort_dt": update_dt,
                "archived": False,
                "pinned": False,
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
        key_str = str(key) if key else ""
        proj = path_basename(key_str) if key_str else "-"
        title = strip_known_prefix(extract_kiro_title(str(value)), create_dt) or "(kiro session)"
        out.append(
            {
                "tool": "KIRO",
                "id": cid,
                "project": proj,
                "path": key_str,
                "branch": "",
                "model": "",
                "turns": None,
                "context_pct": None,
                "title": title,
                "create_dt": create_dt,
                "sort_dt": update_dt,
                "archived": False,
                "pinned": False,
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
    parser.add_argument("-p", "--project", default="", help="Filter by project, path, or title substring")
    parser.add_argument("-a", "--all", action="store_true", help="Include archived Antigravity chats")
    parser.add_argument("-c", "--compact", action="store_true", help="Single-line compact view (omit metadata line)")
    parser.add_argument("--json", dest="as_json", action="store_true", help="Output structured JSON")
    parser.add_argument("--version", action="version", version="agent-tools 0.3.1")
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
        sessions = [
            s
            for s in sessions
            if needle in s["project"].lower()
            or needle in s["path"].lower()
            or needle in s["title"].lower()
        ]

    sessions.sort(key=lambda s: s["sort_dt"], reverse=True)
    sessions = sessions[: args.limit]

    if args.as_json:
        payload = [
            {
                "tool": s["tool"],
                "id": s["id"],
                "project": s["project"],
                "path": s["path"],
                "branch": s["branch"],
                "model": s["model"],
                "turns": s["turns"],
                "context_pct": s["context_pct"],
                "title": s["title"],
                "created_at": s["create_dt"].isoformat(),
                "updated_at": s["sort_dt"].isoformat(),
                "archived": s["archived"],
                "pinned": s["pinned"],
            }
            for s in sessions
        ]
        print(json.dumps(payload, indent=2, ensure_ascii=False))
        return 0

    if not sessions:
        print("No sessions found.")
        return 0

    use_color = (
        sys.stdout.isatty()
        and not os.environ.get("NO_COLOR")
        and os.environ.get("TERM") != "dumb"
    )
    if use_color and os.name == "nt":
        os.system("")
    use_utf8 = "utf" in (sys.stdout.encoding or "").lower()
    g_tree = "└─ " if use_utf8 else "\\- "
    g_dot = " · " if use_utf8 else " | "
    g_ell = "…" if use_utf8 else ".."
    g_star = " ★" if use_utf8 else " *"
    g_arrow = " → " if use_utf8 else " -> "

    c_bold = "\033[1m" if use_color else ""
    c_dim = "\033[2m" if use_color else ""
    c_green = "\033[32m" if use_color else ""
    c_yellow = "\033[33m" if use_color else ""
    c_warn = "\033[22;33m" if use_color else ""
    c_crit = "\033[22;31m" if use_color else ""
    c_rst = "\033[0m" if use_color else ""
    colors = {
        "AGY": "\033[1;36m" if use_color else "",
        "CC": "\033[1;33m" if use_color else "",
        "KIRO": "\033[1;35m" if use_color else "",
    }

    if sys.stdout.isatty():
        max_cols = max(60, shutil.get_terminal_size((100, 24)).columns - 1)
    else:
        try:
            max_cols = max(60, int(os.environ.get("COLUMNS") or 120) - 1)
        except ValueError:
            max_cols = 119

    now = datetime.now().astimezone()
    current_year = now.year
    ts_strs = [format_display_ts(s["create_dt"], current_year) for s in sessions]
    ts_w = max(len(t) for t in ts_strs)
    proj_w = min(16, max(6, max(len(s["project"]) for s in sessions)))

    def resume_cmd_for(s: dict) -> str:
        if s["tool"] == "CC":
            return f"claude --resume {s['id'][:8]}"
        if s["tool"] == "KIRO":
            return f"kiro-cli --resume-id {s['id']}"
        return ""

    def format_meta_line(s: dict, budget: int) -> str:
        resume = resume_cmd_for(s)
        full_path = shorten_home(s["path"])
        branch = s["branch"]
        model = compact_model_name(s["model"])
        turns = s["turns"]
        ctx = s["context_pct"]

        def build_left(path_str: str, branch_cap: int | None) -> list[tuple[str, str]]:
            parts: list[tuple[str, str]] = []
            loc = path_str
            if branch:
                b = truncate_text(branch, branch_cap, g_ell) if branch_cap else branch
                loc = f"{loc} @{b}" if loc else f"@{b}"
            if loc:
                parts.append((loc, ""))
            if model:
                parts.append((model, ""))
            if turns is not None:
                style = c_warn if turns >= 25 else ""
                parts.append((f"{turns}t", style))
            if ctx is not None:
                style = c_crit if ctx >= 90 else (c_warn if ctx >= 80 else "")
                parts.append((f"{ctx:.0f}% ctx", style))
            return parts

        def plain_len(parts: list[tuple[str, str]]) -> int:
            left_len = sum(len(t) for t, _ in parts) + max(0, len(parts) - 1) * len(g_dot)
            if resume:
                return (left_len + len(g_arrow) + len(resume)) if parts else len(resume)
            return left_len

        # Progressive compaction that preserves `resume` intact
        candidates = [
            build_left(full_path, None),
            build_left(compact_middle_path(full_path, g_ell), 22),
            build_left("", 22),
        ]
        chosen = candidates[-1]
        for cand in candidates:
            if plain_len(cand) <= budget:
                chosen = cand
                break

        if not chosen and not resume:
            return ""

        # If still over budget, truncate plain left side before ever touching resume
        if plain_len(chosen) > budget:
            avail = budget - (len(g_arrow) + len(resume) if resume else 0)
            plain_left = g_dot.join(t for t, _ in chosen)
            if avail > 3:
                chosen = [(truncate_text(plain_left, avail, g_ell), "")]
            else:
                chosen = []

        rendered_left = g_dot.join(
            f"{st}{t}{c_dim}" if st else t for t, st in chosen
        )
        if rendered_left and resume:
            return f"{rendered_left}{g_arrow}{resume}"
        return rendered_left or resume

    def render_session(s: dict, ts: str) -> None:
        age = format_relative_age(s["sort_dt"], now)
        is_recent = age == "now" or age.endswith("m")
        age_col = c_green if is_recent else c_dim
        badge = f"{colors.get(s['tool'], '')}{s['tool']:<4}{c_rst}"
        proj = truncate_text(s["project"], proj_w, g_ell)

        if args.compact:
            resume = resume_cmd_for(s)
            extra_plain = resume or ("(archived)" if s["archived"] else "")
            prefix_w = ts_w + 2 + 4 + 1 + 4 + 2 + proj_w + 2
            suffix_w = (2 + len(extra_plain)) if extra_plain else 0
            title_w = max(12, max_cols - prefix_w - suffix_w)
            title = truncate_text(s["title"], title_w, g_ell)
            title_styled = f"{c_dim}{title}{c_rst}" if s["archived"] else f"{c_bold}{title}{c_rst}"
            extra_styled = f"  {c_dim}{extra_plain}{c_rst}" if extra_plain else ""
            print(
                f"{c_dim}{ts:<{ts_w}}{c_rst}  {badge} {age_col}{age:>4}{c_rst}  {proj:<{proj_w}}  {title_styled}{extra_styled}"
            )
            return

        flags_plain = ""
        flags_styled = ""
        if s["pinned"]:
            flags_plain += g_star
            flags_styled += f"{c_yellow}{g_star}{c_rst}"
        if s["archived"]:
            flags_plain += " (archived)"
            flags_styled += f" {c_dim}(archived){c_rst}"

        prefix_w = ts_w + 2 + 4 + 1 + 4 + 2 + proj_w + 2
        title_w = max(16, max_cols - prefix_w - len(flags_plain))
        title = truncate_text(s["title"], title_w, g_ell)
        title_styled = f"{c_dim}{title}{c_rst}" if s["archived"] else f"{c_bold}{title}{c_rst}"
        print(
            f"{c_dim}{ts:<{ts_w}}{c_rst}  {badge} {age_col}{age:>4}{c_rst}  {proj:<{proj_w}}  {title_styled}{flags_styled}"
        )

        indent_w = ts_w + 2
        budget = max(20, max_cols - indent_w - len(g_tree))
        meta_str = format_meta_line(s, budget)
        if meta_str:
            print(f"{' ' * indent_w}{c_dim}{g_tree}{meta_str}{c_rst}")

    if args.compact:
        for s, ts in zip(sessions, ts_strs):
            render_session(s, ts)
    else:
        groups: list[tuple[str, list[tuple[dict, str]]]] = []
        for s, ts in zip(sessions, ts_strs):
            b = activity_bucket(s["sort_dt"], now)
            if not groups or groups[-1][0] != b:
                groups.append((b, [(s, ts)]))
            else:
                groups[-1][1].append((s, ts))

        for idx, (bucket, items) in enumerate(groups):
            if idx > 0:
                print()
            print(f"{c_bold}{bucket}{c_rst} {c_dim}({len(items)}){c_rst}")
            for s, ts in items:
                render_session(s, ts)

    return 0


if __name__ == "__main__":
    sys.exit(main())
