#!/usr/bin/env python3
"""Read-only CLI for local macOS WhatsApp Desktop ChatStorage.sqlite."""

from __future__ import annotations

import argparse
import datetime as dt
import json
import math
import os
import sqlite3
import sys
from contextlib import closing
from pathlib import Path
from typing import Any

APPLE_EPOCH_OFFSET = 978307200
DEFAULT_CONTAINER = Path.home() / "Library" / "Group Containers" / "group.net.whatsapp.WhatsApp.shared"
DB_NAME = "ChatStorage.sqlite"


def get_container() -> Path:
    override = os.environ.get("WHATSAPP_CONTAINER_DIR")
    if override is not None and not override.strip():
        raise ValueError("WHATSAPP_CONTAINER_DIR must not be empty")
    return Path(override).expanduser() if override is not None else DEFAULT_CONTAINER


def open_readonly_db(container: Path) -> sqlite3.Connection:
    db_path = container / DB_NAME
    if not db_path.is_file():
        raise FileNotFoundError("WhatsApp database not found or inaccessible")
    uri = db_path.absolute().as_uri() + "?mode=ro"
    conn = sqlite3.connect(uri, uri=True, timeout=3.0)
    conn.row_factory = sqlite3.Row
    conn.execute("PRAGMA query_only = ON")
    conn.execute("PRAGMA busy_timeout = 3000")
    return conn


def apple_ts_to_iso(ts: float | int | None) -> str | None:
    if ts is None:
        return None
    try:
        unix_ts = float(ts) + APPLE_EPOCH_OFFSET
        return dt.datetime.fromtimestamp(unix_ts).astimezone().isoformat(timespec="seconds")
    except (ValueError, OSError, OverflowError):
        return None


def parse_since(value: str) -> float:
    value = value.strip()
    if value.endswith("Z") and len(value) > 11:
        value = value[:-1] + "+00:00"
    try:
        return dt.datetime.fromisoformat(value).timestamp() - APPLE_EPOCH_OFFSET
    except (ValueError, OverflowError, OSError):
        raise argparse.ArgumentTypeError("expected YYYY-MM-DD or ISO timestamp with optional zone")


def freshness(container: Path) -> dict:
    result = {}
    times = []
    for key, suffix in (("db_mtime", ""), ("wal_mtime", "-wal")):
        try:
            stamp = (container / (DB_NAME + suffix)).stat().st_mtime
        except FileNotFoundError:
            result[key] = None
            continue
        times.append(stamp)
        result[key] = dt.datetime.fromtimestamp(stamp).astimezone().isoformat(timespec="seconds")
    if times:
        result["age_minutes"] = round((dt.datetime.now().timestamp() - max(times)) / 60, 1)
    return result


def single_line(text):
    return " ".join(text.splitlines())


def resolve_chat(conn, selector):
    value = selector.strip()
    if not value:
        raise LookupError("No chat specified")
    sql = "SELECT Z_PK, ZPARTNERNAME, ZCONTACTJID FROM ZWACHATSESSION WHERE "
    if value.isdecimal():
        rows = conn.execute(sql + "Z_PK = ?", (value,)).fetchall()
    else:
        rows = conn.execute(sql + "ZCONTACTJID = ? COLLATE NOCASE OR ZPARTNERNAME = ? COLLATE NOCASE",
                            (value, value)).fetchall()
        if not rows:
            rows = conn.execute(sql + "instr(lower(ZCONTACTJID),lower(?)) OR "
                                "instr(lower(ZPARTNERNAME),lower(?))", (value, value)).fetchall()
    if not rows:
        raise LookupError("No chat matched. Check chats for an ID.")
    if len(rows) > 1:
        candidates = ", ".join(
            f"id={row['Z_PK']} ({row['ZPARTNERNAME'] or row['ZCONTACTJID']})"
            for row in rows
        )
        raise LookupError(f"Multiple chats matched: {single_line(candidates)}. Pass --chat <id>.")
    return rows[0]


def media_path(container, name):
    if not isinstance(name, str) or not name or Path(name).is_absolute() or ".." in Path(name).parts:
        return None
    try:
        root = container.resolve() / "Message"
        if root.is_symlink():
            return None
        path = root
        for part in Path(name).parts:
            path = path / part
            if path.is_symlink():
                return None
        if path != root and "\x00" not in name:
            return path
    except (OSError, RuntimeError, ValueError):
        pass
    return None


def format_media(container, row):
    path = media_path(container, row["media_local_path"])
    size = row["media_file_size"] or 0
    title = row["media_title"]
    if path is None and size <= 0 and not title:
        return None
    return {
        "media_id": row["media_pk"],
        "kind": "attachment" if path or size > 0 else "link_preview",
        "title": title,
        "file_size": size,
        "local_rel_path": row["media_local_path"] if path else None,
        "local_path": str(path) if path else None,
        "downloaded": bool(path and path.is_file()),
    }


def format_message(container: Path, row: sqlite3.Row) -> dict[str, Any]:
    is_from_me = bool(row["ZISFROMME"])
    is_group = (row["chat_jid"] or "").endswith("@g.us") or row["chat_session_type"] == 1
    if is_from_me:
        sender = "Me"
    elif is_group:
        sender = (
            row["group_sender_name"]
            or row["group_sender_first"]
            or row["group_sender_jid"]
            or row["ZFROMJID"]
            or "GroupMember"
        )
    else:
        sender = row["chat_name"] or row["ZFROMJID"] or row["chat_jid"] or "Unknown"
    return {
        "id": row["Z_PK"],
        "chat_id": row["ZCHATSESSION"],
        "chat_name": row["chat_name"] or row["chat_jid"],
        "time": apple_ts_to_iso(row["ZMESSAGEDATE"]),
        "from_me": is_from_me,
        "sender": sender,
        "type": row["ZMESSAGETYPE"],
        "text": row["ZTEXT"],
        "media": format_media(container, row),
    }


MESSAGE_SELECT = """
SELECT
    m.Z_PK,
    m.ZCHATSESSION,
    m.ZMESSAGEDATE,
    m.ZISFROMME,
    m.ZMESSAGETYPE,
    m.ZFROMJID,
    m.ZTEXT,
    c.ZPARTNERNAME AS chat_name,
    c.ZCONTACTJID AS chat_jid,
    c.ZSESSIONTYPE AS chat_session_type,
    gm.ZCONTACTNAME AS group_sender_name,
    gm.ZFIRSTNAME AS group_sender_first,
    gm.ZMEMBERJID AS group_sender_jid,
    mi.Z_PK AS media_pk,
    mi.ZTITLE AS media_title,
    mi.ZFILESIZE AS media_file_size,
    mi.ZMEDIALOCALPATH AS media_local_path
FROM ZWAMESSAGE m
LEFT JOIN ZWACHATSESSION c ON m.ZCHATSESSION = c.Z_PK
LEFT JOIN ZWAGROUPMEMBER gm ON m.ZGROUPMEMBER = gm.Z_PK
LEFT JOIN ZWAMEDIAITEM mi ON m.ZMEDIAITEM = mi.Z_PK
"""


def list_chats(conn, args):
    clauses = ["coalesce(c.ZREMOVED, 0) = 0"]
    if not args.all:
        clauses.append("coalesce(c.ZCONTACTJID, '') != 'status@broadcast'")
    if args.unread:
        clauses.append("coalesce(c.ZUNREADCOUNT, 0) > 0")
    where_sql = " AND ".join(clauses)
    rows = conn.execute(
        f"""
        SELECT
            c.Z_PK,
            c.ZPARTNERNAME,
            c.ZCONTACTJID,
            c.ZSESSIONTYPE,
            c.ZMESSAGECOUNTER,
            c.ZUNREADCOUNT,
            c.ZARCHIVED,
            c.ZLASTMESSAGEDATE,
            lm.ZTEXT AS last_message_text,
            lmi.ZTITLE AS last_media_title
        FROM ZWACHATSESSION c
        LEFT JOIN ZWAMESSAGE lm ON c.ZLASTMESSAGE = lm.Z_PK
        LEFT JOIN ZWAMEDIAITEM lmi ON lm.ZMEDIAITEM = lmi.Z_PK
        WHERE {where_sql}
        ORDER BY c.ZLASTMESSAGEDATE DESC, c.Z_PK DESC
        LIMIT ?
        """,
        (args.limit,),
    ).fetchall()

    return [
        {
            "id": r["Z_PK"],
            "name": r["ZPARTNERNAME"] or r["ZCONTACTJID"],
            "jid": r["ZCONTACTJID"],
            "is_group": (r["ZCONTACTJID"] or "").endswith("@g.us") or r["ZSESSIONTYPE"] == 1,
            "message_count": r["ZMESSAGECOUNTER"],
            "unread_count": r["ZUNREADCOUNT"] or 0,
            "archived": bool(r["ZARCHIVED"]),
            "last_time": apple_ts_to_iso(r["ZLASTMESSAGEDATE"]),
            "last_text": r["last_message_text"] or r["last_media_title"],
        }
        for r in rows
    ]


def query(conn, container, args):
    if args.cmd == "chats":
        return {"chats": list_chats(conn, args)}

    result = {}
    clauses = []
    params = []
    if getattr(args, "chat", None) is not None:
        chat = resolve_chat(conn, args.chat)
        clauses.append("m.ZCHATSESSION = ?")
        params.append(chat["Z_PK"])
        result["chat"] = {"id": chat["Z_PK"], "name": chat["ZPARTNERNAME"] or chat["ZCONTACTJID"],
                          "jid": chat["ZCONTACTJID"]}
    if getattr(args, "since", None) is not None:
        clauses.append("m.ZMESSAGEDATE >= ?")
        params.append(args.since)
    if args.cmd == "search":
        if not args.query.strip():
            raise ValueError("Specify a nonempty query")
        result["query"] = args.query
        clauses.append("(instr(lower(m.ZTEXT), lower(?)) OR instr(lower(mi.ZTITLE), lower(?)))")
        params.extend([args.query, args.query])
    elif args.cmd == "recent":
        result["hours"] = args.hours
        clauses.extend(["m.ZMESSAGEDATE >= ?", "coalesce(c.ZCONTACTJID, '') != 'status@broadcast'"])
        params.append(dt.datetime.now().timestamp() - args.hours * 3600 - APPLE_EPOCH_OFFSET)
    elif args.cmd == "media":
        clauses.append("(mi.ZMEDIALOCALPATH <> '' OR mi.ZFILESIZE > 0)")

    sql = MESSAGE_SELECT + " WHERE " + " AND ".join(clauses)
    sql += " ORDER BY m.ZMESSAGEDATE DESC, m.Z_PK DESC"
    if args.cmd != "media":
        sql += " LIMIT ?"
        params.append(args.limit)
    rows = []
    for row in conn.execute(sql, params):
        message = format_message(container, row)
        if args.cmd == "media":
            media = message["media"]
            if not media or media["kind"] != "attachment":
                continue
            if args.downloaded_only and not media["downloaded"]:
                continue
        rows.append(message)
        if len(rows) == args.limit:
            break
    if args.cmd == "messages":
        rows.reverse()
    result["items" if args.cmd == "media" else "messages"] = rows
    return result


def display(data, args):
    key = {"chats": "chats", "media": "items"}.get(args.cmd, "messages")
    rows = data[key]
    data["count"] = len(rows)
    if args.json:
        print(json.dumps(data, ensure_ascii=False))
        return
    print(f"{len(rows)} {key} | DB/WAL age (minutes): {data['freshness'].get('age_minutes', '?')}")
    for row in rows:
        if key == "chats":
            group = " [group]" if row["is_group"] else ""
            print(single_line(
                f"#{row['id']} {row['name']}{group} | {row['last_time']} | "
                f"unread:{row['unread_count']} | {row['last_text'] or ''}"
            ))
            continue
        note = ""
        media = row["media"]
        if media:
            if media["kind"] == "link_preview":
                note = f" [link_preview: {media['title']}]"
            else:
                location = "LOCAL " + media["local_path"] if media["downloaded"] else "REMOTE"
                note = f" [{location} {media['file_size']}B {media['title'] or ''}]"
        print(single_line(
            f"[{row['time']}] #{row['chat_id']} {row['chat_name']} | "
            f"{row['sender']}: {row['text'] or ''}{note}"
        ))


def build_parser() -> argparse.ArgumentParser:
    p = argparse.ArgumentParser(description="Read-only query tool for macOS WhatsApp Desktop SQLite DB.")
    sub = p.add_subparsers(dest="cmd", required=True)

    p_chats = sub.add_parser("chats", help="List recent WhatsApp chats")
    p_chats.add_argument("--limit", type=int, default=20)
    p_chats.add_argument("--unread", action="store_true")
    p_chats.add_argument("--all", action="store_true", help="Include status@broadcast")
    p_chats.add_argument("--json", action="store_true")

    p_msgs = sub.add_parser("messages", help="Read messages from a specific chat")
    p_msgs.add_argument("--chat", required=True, help="Chat ID, partner name, or JID")
    p_msgs.add_argument("--limit", type=int, default=30)
    p_msgs.add_argument("--since", type=parse_since, help="Filter messages on/after YYYY-MM-DD or ISO timestamp")
    p_msgs.add_argument("--json", action="store_true")

    p_search = sub.add_parser("search", help="Search message text and media titles")
    p_search.add_argument("query", help="Case-insensitive keyword")
    p_search.add_argument("--chat", help="Restrict to a chat ID, partner name, or JID")
    p_search.add_argument("--since", type=parse_since, help="Filter messages on/after YYYY-MM-DD or ISO timestamp")
    p_search.add_argument("--limit", type=int, default=30)
    p_search.add_argument("--json", action="store_true")

    p_recent = sub.add_parser("recent", help="List recent messages across all chats")
    p_recent.add_argument("--hours", type=float, default=24.0)
    p_recent.add_argument("--limit", type=int, default=50)
    p_recent.add_argument("--json", action="store_true")

    p_media = sub.add_parser("media", help="List media attachments and local file paths")
    p_media.add_argument("--chat", help="Restrict to a chat ID, partner name, or JID")
    p_media.add_argument("--downloaded-only", action="store_true")
    p_media.add_argument("--limit", type=int, default=20)
    p_media.add_argument("--json", action="store_true")

    return p


def main() -> int:
    parser = build_parser()
    args = parser.parse_args()
    if not 0 < args.limit <= sys.maxsize:
        parser.error("--limit must be a positive integer within system range")
    if args.cmd == "recent" and not (args.hours > 0 and math.isfinite(args.hours * 3600)):
        parser.error("--hours must be positive and finite")
    try:
        container = get_container()
        with closing(open_readonly_db(container)) as conn:
            data = query(conn, container, args)
            data["freshness"] = freshness(container)
        display(data, args)
        return 0
    except (LookupError, ValueError) as exc:
        print(f"ERROR: {exc}", file=sys.stderr)
        return 2
    except (OSError, sqlite3.Error, RuntimeError) as exc:
        print(f"ERROR: {exc}", file=sys.stderr)
        return 1


if __name__ == "__main__":
    raise SystemExit(main())
