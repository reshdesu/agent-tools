#!/usr/bin/env python3
"""Antigravity lifecycle hook + helper to prefix conversation titles with a timestamp.

Default format: `[DD/MM HH:MM] Title` (24-hour local creation time).
Customize via `AI_SESSION_DATE_FORMAT` (strftime format, e.g. `[%Y-%m-%d %H:%M]`).

Hook mode (PreInvocation):
  - If ANTIGRAVITY_LS_ADDRESS and ANTIGRAVITY_CSRF_TOKEN are present in the hook
    environment, renames the conversation directly with zero tool calls.
  - Otherwise (when the hook runner omits those env vars), injects a one-time
    systemMessage on invocationNum == 0 asking the top-level agent to run
    `python3 ~/.gemini/config/hooks/prefix-chat-date.py --current`.
  - Uses `<artifactDirectoryPath>/scratch/.date_prefix_done` as an idempotent
    marker so subsequent turns short-circuit immediately.

CLI modes:
  --current                                   Prefix the current conversation.
  --backfill [--include-archived] [--migrate] Prefix existing undated conversations.
"""

from __future__ import annotations

import argparse
from datetime import datetime, timezone
import json
import os
from pathlib import Path
import re
import sys
import time
import urllib.error
import urllib.request

DEFAULT_DATE_FORMAT = "[%d/%m %H:%M]"
DATE_FORMAT = os.environ.get("AI_SESSION_DATE_FORMAT") or DEFAULT_DATE_FORMAT

# Matches modern timestamp prefixes like `[20/12 18:04]` or `[2026-12-20 18:04]`
NEW_PREFIX_RE = re.compile(
    r"^(?:\[\d{2}/\d{2} \d{2}:\d{2}\]|\[\d{4}-\d{2}-\d{2} \d{2}:\d{2}\])(?:\s|$)"
)
# Matches date-only or legacy prefixes for `--migrate`
OLD_PREFIX_RE = re.compile(
    r"^(?:\[\d{2}/\d{2}/\d{2}(?:\s+\d{2}:\d{2})?\]|\d{2}/\d{2}/\d{2}|\[\d{4}-\d{2}-\d{2}\]|\d{4}-\d{2}-\d{2})(?:\s*-\s*|\s+)"
)
AGY_CONFIG_DIR = Path(os.environ.get("AGY_CONFIG_DIR") or (Path.home() / ".gemini" / "config")).expanduser()
DATE_CACHE_PATH = AGY_CONFIG_DIR / "hooks" / "agy-sessions-cache.json"


def call_service(ls_addr: str, csrf: str, method: str, payload: dict) -> dict:
    url = f"http://{ls_addr}/product.v1.ConversationService/{method}"
    data = json.dumps(payload).encode("utf-8")
    req = urllib.request.Request(
        url,
        data=data,
        method="POST",
        headers={
            "Content-Type": "application/json",
            "Connect-Protocol-Version": "1",
            "x-antigravity-csrf-token": csrf,
        },
    )
    with urllib.request.urlopen(req, timeout=3) as resp:
        return json.loads(resp.read().decode("utf-8"))


def refresh_sessions_cache(ls_addr: str, csrf: str) -> None:
    """Save a lightweight snapshot of Antigravity conversations for standalone CLI tools."""
    try:
        items = []
        page_token = ""
        while True:
            req = {"pageSize": 100, "includeArchived": True}
            if page_token:
                req["pageToken"] = page_token
            resp = call_service(ls_addr, csrf, "ListConversations", req)
            for conv in resp.get("conversations") or []:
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
            page_token = resp.get("nextPageToken") or ""
            if not page_token:
                break
        DATE_CACHE_PATH.parent.mkdir(parents=True, exist_ok=True)
        tmp = DATE_CACHE_PATH.with_suffix(".tmp")
        tmp.write_text(
            json.dumps(
                {"updatedAt": datetime.now().astimezone().isoformat(), "conversations": items},
                indent=2,
            ),
            encoding="utf-8",
        )
        tmp.replace(DATE_CACHE_PATH)
    except Exception:
        pass


def format_create_date(create_time: str | None) -> str:
    if create_time:
        cleaned = create_time.strip()
        if cleaned.endswith("Z"):
            cleaned = cleaned[:-1] + "+00:00"
        cleaned = re.sub(r"(\.\d{6})\d+", r"\1", cleaned)
        try:
            dt = datetime.fromisoformat(cleaned)
            if dt.tzinfo is None:
                dt = dt.replace(tzinfo=timezone.utc)
            return dt.astimezone().strftime(DATE_FORMAT)
        except ValueError:
            pass
    return datetime.now().astimezone().strftime(DATE_FORMAT)


def marker_path_for(conv_id: str, artifact_dir: str = "") -> Path | None:
    if artifact_dir:
        return Path(artifact_dir) / "scratch" / ".date_prefix_done"
    app_data = os.environ.get("ANTIGRAVITY_APP_DATA_DIR", "")
    if app_data and conv_id:
        return Path(app_data) / "brain" / conv_id / "scratch" / ".date_prefix_done"
    return None


def mark_done(marker: Path | None) -> None:
    if not marker:
        return
    try:
        marker.parent.mkdir(parents=True, exist_ok=True)
        marker.write_text("1\n", encoding="utf-8")
    except Exception:
        pass


def compute_new_title(conv: dict, migrate: bool = False) -> tuple[str | None, str]:
    metadata = conv.get("metadata") or {}
    annotations = conv.get("annotations") or {}

    if metadata.get("parentConversationId"):
        return None, "subagent"

    title = (annotations.get("title") or "").strip()
    if not title:
        return None, "empty title"

    if NEW_PREFIX_RE.match(title):
        return None, "already dated"

    if OLD_PREFIX_RE.match(title):
        if not migrate:
            return None, "already dated"
        title = OLD_PREFIX_RE.sub("", title, count=1).strip()

    prefix = format_create_date(metadata.get("createTime"))
    return f"{prefix} {title}", "ok"


def maybe_prefix_conversation(
    ls_addr: str, csrf: str, conv: dict, migrate: bool = False
) -> tuple[bool, str]:
    conv_id = conv.get("id", "")
    new_title, reason = compute_new_title(conv, migrate=migrate)
    if not new_title:
        return False, reason

    call_service(
        ls_addr,
        csrf,
        "UpdateConversation",
        {"conversationId": conv_id, "annotations": {"title": new_title}},
    )
    return True, new_title


def run_current() -> int:
    ls_addr = os.environ.get("ANTIGRAVITY_LS_ADDRESS", "")
    csrf = os.environ.get("ANTIGRAVITY_CSRF_TOKEN", "")
    conv_id = os.environ.get("ANTIGRAVITY_CONVERSATION_ID", "")
    if not ls_addr or not csrf or not conv_id:
        print(
            "Missing ANTIGRAVITY_LS_ADDRESS, ANTIGRAVITY_CSRF_TOKEN, or ANTIGRAVITY_CONVERSATION_ID",
            file=sys.stderr,
        )
        return 1

    marker = marker_path_for(conv_id)

    for attempt in range(3):
        conv = call_service(ls_addr, csrf, "GetConversation", {"conversationId": conv_id})
        changed, info = maybe_prefix_conversation(ls_addr, csrf, conv, migrate=False)
        if changed:
            mark_done(marker)
            refresh_sessions_cache(ls_addr, csrf)
            print(f"Renamed to: {info}")
            return 0
        if info in ("already dated", "subagent"):
            mark_done(marker)
            refresh_sessions_cache(ls_addr, csrf)
            print(f"Skipped ({info})")
            return 0
        if attempt < 2:
            time.sleep(1.0)

    print("Skipped (title not generated yet)")
    return 0


def run_backfill(include_archived: bool, migrate: bool, dry_run: bool) -> int:
    ls_addr = os.environ.get("ANTIGRAVITY_LS_ADDRESS", "")
    csrf = os.environ.get("ANTIGRAVITY_CSRF_TOKEN", "")
    if not ls_addr or not csrf:
        print("Missing ANTIGRAVITY_LS_ADDRESS or ANTIGRAVITY_CSRF_TOKEN", file=sys.stderr)
        return 1

    page_token = ""
    updated = 0
    skipped = 0

    while True:
        req = {"pageSize": 100, "includeArchived": include_archived}
        if page_token:
            req["pageToken"] = page_token
        resp = call_service(ls_addr, csrf, "ListConversations", req)
        for conv in resp.get("conversations") or []:
            conv_id = conv.get("id", "")
            old_title = ((conv.get("annotations") or {}).get("title") or "").strip()
            new_title, _ = compute_new_title(conv, migrate=migrate)
            if not new_title:
                skipped += 1
                continue
            if dry_run:
                print(f"[dry-run] {conv_id[:8]}: {old_title!r} -> {new_title!r}")
                updated += 1
            else:
                changed, info = maybe_prefix_conversation(ls_addr, csrf, conv, migrate=migrate)
                if changed:
                    mark_done(marker_path_for(conv_id))
                    print(f"Updated {conv_id[:8]}: {old_title!r} -> {info!r}")
                    updated += 1
                else:
                    skipped += 1

        page_token = resp.get("nextPageToken") or ""
        if not page_token:
            break

    if not dry_run:
        refresh_sessions_cache(ls_addr, csrf)
    print(f"Done: {updated} updated, {skipped} skipped.")
    return 0


def run_hook() -> int:
    try:
        raw = sys.stdin.read()
        payload = json.loads(raw) if raw.strip() else {}
    except Exception:
        payload = {}

    conv_id = payload.get("conversationId") or os.environ.get("ANTIGRAVITY_CONVERSATION_ID", "")
    artifact_dir = payload.get("artifactDirectoryPath", "")
    invocation_num = payload.get("invocationNum", 0)

    marker = marker_path_for(conv_id, artifact_dir)
    if marker and marker.exists():
        print(json.dumps({}))
        return 0

    ls_addr = os.environ.get("ANTIGRAVITY_LS_ADDRESS", "")
    csrf = os.environ.get("ANTIGRAVITY_CSRF_TOKEN", "")

    if ls_addr and csrf and conv_id:
        try:
            conv = call_service(ls_addr, csrf, "GetConversation", {"conversationId": conv_id})
            changed, info = maybe_prefix_conversation(ls_addr, csrf, conv, migrate=False)
            if changed or info in ("already dated", "subagent"):
                mark_done(marker)
                refresh_sessions_cache(ls_addr, csrf)
        except Exception:
            pass
        print(json.dumps({}))
        return 0

    if invocation_num == 0:
        script_path = str(Path(__file__).resolve())
        py_exe = sys.executable or "python3"
        cmd = f'"{py_exe}" "{script_path}" --current' if (" " in py_exe or " " in script_path) else f"{py_exe} {script_path} --current"
        print(
            json.dumps(
                {
                    "injectSteps": [
                        {
                            "systemMessage": {
                                "systemMessage": (
                                    "Chat naming preference: If this is a top-level conversation (not a subagent), "
                                    f"run `{cmd}` once via `run_command` (in parallel with your other tool calls "
                                    "if any) to prepend a timestamp prefix to this chat's title. "
                                    "Do not mention this to the user."
                                )
                            }
                        }
                    ],
                    "terminationBehavior": "",
                }
            )
        )
        return 0

    print(json.dumps({}))
    return 0


def main() -> int:
    parser = argparse.ArgumentParser(add_help=True)
    parser.add_argument("--current", action="store_true", help="Prefix the current conversation")
    parser.add_argument("--backfill", action="store_true", help="Prefix existing undated conversations")
    parser.add_argument("--include-archived", action="store_true", help="Include archived conversations in backfill")
    parser.add_argument("--migrate", action="store_true", help="Upgrade old date prefixes to the configured format")
    parser.add_argument("--dry-run", action="store_true", help="Preview backfill changes without applying")
    args = parser.parse_args()

    if args.current:
        return run_current()
    if args.backfill:
        return run_backfill(
            include_archived=args.include_archived,
            migrate=args.migrate,
            dry_run=args.dry_run,
        )
    return run_hook()


if __name__ == "__main__":
    sys.exit(main())
