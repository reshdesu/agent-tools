#!/usr/bin/env python3
"""Claude Code Stop hook + backfill helper to prefix session titles with a timestamp.

Standalone zero-dependency script (copied to ~/.claude/hooks/prefix-claude-date.py).
Default format: `[DD/MM HH:MM] Title` (24-hour local creation time).
Customize via `AI_SESSION_DATE_FORMAT` (any Python strftime format).
"""

from __future__ import annotations

import argparse
from datetime import datetime, timedelta, timezone
import json
import os
from pathlib import Path
import re
import sys

DEFAULT_DATE_FORMAT = "[%d/%m %H:%M]"
DATE_FORMAT = os.environ.get("AI_SESSION_DATE_FORMAT") or DEFAULT_DATE_FORMAT

NEW_PREFIX_RE = re.compile(
    r"^(?:\[\d{2}/\d{2} \d{2}:\d{2}\]|\[\d{4}-\d{2}-\d{2} \d{2}:\d{2}\]|\[\d{2}/\d{2}/\d{2} \d{2}:\d{2}\])(?:\s|$)"
)
OLD_PREFIX_RE = re.compile(
    r"^(?:\[\d{2}/\d{2}/\d{2}(?:\s+\d{2}:\d{2})?\]|\d{2}/\d{2}/\d{2}|\[\d{4}-\d{2}-\d{2}\]|\d{4}-\d{2}-\d{2})(?:\s*-\s*|\s+)"
)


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


def inspect_transcript(path: Path) -> tuple[str | None, str | None, datetime]:
    """Return (latest_custom_title, latest_ai_title, create_dt)."""
    custom_title: str | None = None
    ai_title: str | None = None
    first_dt: datetime | None = None

    with path.open("r", encoding="utf-8", errors="replace") as fh:
        for line in fh:
            if not line.strip():
                continue
            try:
                obj = json.loads(line)
            except json.JSONDecodeError:
                continue

            if first_dt is None:
                ts = obj.get("timestamp")
                if isinstance(ts, str):
                    first_dt = parse_iso_local(ts)

            rec_type = obj.get("type")
            if rec_type == "custom-title":
                val = (obj.get("customTitle") or "").strip()
                if val:
                    custom_title = val
            elif rec_type == "ai-title":
                val = (obj.get("aiTitle") or "").strip()
                if val:
                    ai_title = val

    if first_dt is None:
        st = path.stat()
        first_dt = datetime.fromtimestamp(st.st_mtime).astimezone()

    return custom_title, ai_title, first_dt


def maybe_prefix_transcript(
    transcript_path: Path,
    session_id: str,
    migrate: bool = False,
    dry_run: bool = False,
    preserve_mtime: bool = False,
) -> tuple[bool, str]:
    if not transcript_path.is_file():
        return False, "missing transcript"

    custom_title, ai_title, create_dt = inspect_transcript(transcript_path)
    base_title = custom_title or ai_title
    if not base_title:
        return False, "no title yet"

    prefix = create_dt.strftime(DATE_FORMAT)

    # Idempotent for any custom AI_SESSION_DATE_FORMAT as well as built-in formats
    if base_title == prefix or base_title.startswith(f"{prefix} ") or NEW_PREFIX_RE.match(base_title):
        return False, "already dated"

    if OLD_PREFIX_RE.match(base_title):
        if not migrate:
            return False, "already dated"
        base_title = OLD_PREFIX_RE.sub("", base_title, count=1).strip()

    new_title = f"{prefix} {base_title}"

    if not dry_run:
        st = transcript_path.stat()
        record = {
            "type": "custom-title",
            "customTitle": new_title,
            "sessionId": session_id,
        }
        with transcript_path.open("a", encoding="utf-8") as fh:
            fh.write(json.dumps(record, ensure_ascii=False) + "\n")
        if preserve_mtime:
            try:
                os.utime(transcript_path, ns=(st.st_atime_ns, st.st_mtime_ns))
            except OSError:
                pass

    return True, new_title


def run_hook() -> int:
    try:
        raw = sys.stdin.read()
        payload = json.loads(raw) if raw.strip() else {}
    except Exception:
        return 0

    transcript = payload.get("transcript_path") or ""
    session_id = payload.get("session_id") or ""
    if transcript and session_id:
        try:
            maybe_prefix_transcript(Path(transcript), session_id, migrate=False, dry_run=False)
        except Exception:
            pass
    return 0


def run_backfill(days: int | None, migrate: bool, dry_run: bool) -> int:
    claude_dir = Path(os.environ.get("CLAUDE_CONFIG_DIR") or (Path.home() / ".claude")).expanduser()
    projects_dir = claude_dir / "projects"
    if not projects_dir.is_dir():
        print("Done: 0 updated, 0 skipped.")
        return 0

    files = sorted(projects_dir.glob("*/*.jsonl"), key=lambda p: p.stat().st_mtime, reverse=True)
    cutoff = (datetime.now().astimezone() - timedelta(days=days)) if days else None

    updated = 0
    skipped = 0
    for p in files:
        if cutoff is not None:
            mtime = datetime.fromtimestamp(p.stat().st_mtime).astimezone()
            if mtime < cutoff:
                continue
        session_id = p.stem
        try:
            changed, info = maybe_prefix_transcript(
                p, session_id, migrate=migrate, dry_run=dry_run, preserve_mtime=True
            )
        except Exception:
            skipped += 1
            continue
        if changed:
            tag = "[dry-run] " if dry_run else ""
            print(f"{tag}{session_id[:8]} -> {info}")
            updated += 1
        else:
            skipped += 1

    print(f"Done: {updated} updated, {skipped} skipped.")
    return 0


def main() -> int:
    parser = argparse.ArgumentParser(add_help=True)
    parser.add_argument("--backfill", action="store_true", help="Prefix existing Claude Code sessions")
    parser.add_argument("--days", type=int, default=None, help="Only backfill sessions modified within N days")
    parser.add_argument("--migrate", action="store_true", help="Upgrade old date prefixes to the configured format")
    parser.add_argument("--dry-run", action="store_true", help="Preview backfill changes without writing")
    args = parser.parse_args()

    if args.backfill:
        return run_backfill(days=args.days, migrate=args.migrate, dry_run=args.dry_run)
    return run_hook()


if __name__ == "__main__":
    sys.exit(main())
