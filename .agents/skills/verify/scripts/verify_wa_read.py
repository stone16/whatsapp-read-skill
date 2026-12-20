#!/usr/bin/env python3
"""Isolated synthetic verification harness for stone16/whatsapp-read-skill.

Exit codes:
  0 - PASS (executed > 0, failed == 0, env_errors == 0, no_checks == 0)
  1 - FAIL (one or more behavioral assertions failed)
  2 - INVALID / NO-OP (0 checks executed, all checks skipped, inner unittest 0/all-skipped, or invalid args)
  3 - ENV_ERROR (missing runtime dependency, unsafe/missing CLI, or I/O error)
"""

from __future__ import annotations

import argparse
import ast
import datetime as dt
import hashlib
import json
import os
import sqlite3
import subprocess
import sys
import tempfile
import time
from pathlib import Path
from typing import Any, Callable

APPLE_EPOCH_OFFSET = 978307200
REPO_ROOT = Path(__file__).resolve().parents[4]
DEFAULT_CLI = REPO_ROOT / "skills/whatsapp-read/scripts/wa_read.py"
DEFAULT_TESTS_DIR = REPO_ROOT / "tests"
FORBIDDEN_IMPORTS = {
    "urllib",
    "http",
    "socket",
    "ssl",
    "requests",
    "httpx",
    "aiohttp",
    "subprocess",
    "ftplib",
    "smtplib",
    "xmlrpc",
    "webbrowser",
}

CMD_PAYLOAD_KEYS = {
    "chats": "chats",
    "messages": "messages",
    "search": "messages",
    "recent": "messages",
    "media": "items",
}


class EnvError(RuntimeError):
    """Unexpected environment or setup failure (distinct from assertion failure)."""


class CheckFailure(AssertionError):
    """Behavioral verification assertion failure."""


class NoChecksExecuted(Exception):
    """Feature discovered 0 executable tests or all tests were skipped."""


def parse_csv_list(values: list[str] | None) -> list[str]:
    if not values:
        return []
    items: list[str] = []
    for raw in values:
        for part in raw.split(","):
            part = part.strip()
            if part:
                items.append(part)
    return items


def sha256_file(path: Path) -> str:
    h = hashlib.sha256()
    with path.open("rb") as fh:
        for chunk in iter(lambda: fh.read(65536), b""):
            h.update(chunk)
    return h.hexdigest()


def check_cli_static_safety(cli_path: Path) -> list[str]:
    """Ensure the CLI script does not import network or subprocess modules."""
    try:
        tree = ast.parse(cli_path.read_text(encoding="utf-8"), filename=str(cli_path))
    except (OSError, SyntaxError) as exc:
        raise EnvError(f"Failed to parse CLI script {cli_path}: {exc}") from exc

    found: list[str] = []
    for node in ast.walk(tree):
        if isinstance(node, ast.Import):
            for alias in node.names:
                root = alias.name.split(".")[0]
                if root in FORBIDDEN_IMPORTS:
                    found.append(alias.name)
        elif isinstance(node, ast.ImportFrom) and node.module:
            root = node.module.split(".")[0]
            if root in FORBIDDEN_IMPORTS:
                found.append(node.module)
    return sorted(set(found))


def run_doctor(cli_path: Path) -> int:
    report: dict[str, Any] = {
        "mode": "doctor",
        "repo_root": str(REPO_ROOT),
        "cli_path": str(cli_path),
        "python_version": sys.version.split()[0],
        "sqlite_version": sqlite3.sqlite_version,
        "checks": {},
    }
    try:
        if sys.version_info < (3, 9):
            raise EnvError(f"Python 3.9+ required, found {sys.version.split()[0]}")
        report["checks"]["python_version_ok"] = True

        if not cli_path.is_file():
            raise EnvError(f"CLI script not found: {cli_path}")
        report["checks"]["cli_exists"] = True

        forbidden = check_cli_static_safety(cli_path)
        if forbidden:
            raise EnvError(f"CLI imports forbidden network/subprocess modules: {forbidden}")
        report["checks"]["static_no_network_imports"] = True

        with tempfile.TemporaryDirectory(prefix="wa-doctor-") as tmp:
            probe = Path(tmp) / "probe"
            probe.write_text("ok", encoding="utf-8")
            if probe.read_text(encoding="utf-8") != "ok":
                raise EnvError("Temp directory readback failed")
        report["checks"]["temp_isolation_writable"] = True
        report["status"] = "ok"
        print(json.dumps(report, indent=2, ensure_ascii=False))
        return 0
    except (EnvError, OSError) as exc:
        report["status"] = "env_error"
        report["error"] = str(exc)
        print(json.dumps(report, indent=2, ensure_ascii=False))
        print(f"ENV_ERROR: {exc}", file=sys.stderr)
        return 3


class IsolatedHarness:
    """Manages disposable synthetic SQLite containers and isolated HOME/XDG."""

    def __init__(self, cli_path: Path, tests_dir: Path, work_dir: Path, transcript: list[str]) -> None:
        self.cli_path = cli_path
        self.tests_dir = tests_dir
        self.work_dir = work_dir.resolve()
        self.iso_home = self.work_dir / "home"
        self.iso_home.mkdir(parents=True, exist_ok=True)
        self.container = self.work_dir / "container"
        self.media_dir = self.container / "Message"
        self.media_dir.mkdir(parents=True, exist_ok=True)
        self.db_path = self.container / "ChatStorage.sqlite"
        self.transcript = transcript
        self._seed_primary_fixture()

    def _base_env(self, container: Path | str | None, unset_container: bool = False) -> dict[str, str]:
        env = {
            "PATH": os.environ.get("PATH", "/usr/bin:/bin"),
            "HOME": str(self.iso_home),
            "XDG_CONFIG_HOME": str(self.work_dir / "xdg_config"),
            "XDG_DATA_HOME": str(self.work_dir / "xdg_data"),
            "XDG_CACHE_HOME": str(self.work_dir / "xdg_cache"),
            "PYTHONDONTWRITEBYTECODE": "1",
            "LC_ALL": "C.UTF-8",
        }
        if not unset_container and container is not None:
            env["WHATSAPP_CONTAINER_DIR"] = str(container)
        return env

    def _seed_primary_fixture(self) -> None:
        (self.media_dir / "report.pdf").write_bytes(b"%PDF-1.4 synthetic fixture\n")
        conn = sqlite3.connect(self.db_path)
        try:
            conn.executescript(
                """
                CREATE TABLE ZWACHATSESSION(
                    Z_PK INTEGER PRIMARY KEY, ZPARTNERNAME, ZCONTACTJID,
                    ZSESSIONTYPE, ZMESSAGECOUNTER, ZUNREADCOUNT, ZARCHIVED,
                    ZLASTMESSAGEDATE, ZLASTMESSAGE, ZLASTMESSAGETEXT, ZREMOVED
                );
                CREATE TABLE ZWAMESSAGE(
                    Z_PK INTEGER PRIMARY KEY, ZCHATSESSION, ZMESSAGEDATE,
                    ZISFROMME, ZMESSAGETYPE, ZFROMJID, ZTEXT, ZGROUPMEMBER,
                    ZMEDIAITEM
                );
                CREATE TABLE ZWAGROUPMEMBER(
                    Z_PK INTEGER PRIMARY KEY, ZCONTACTNAME, ZFIRSTNAME, ZMEMBERJID
                );
                CREATE TABLE ZWAMEDIAITEM(
                    Z_PK INTEGER PRIMARY KEY, ZTITLE, ZFILESIZE, ZMEDIALOCALPATH
                );
                INSERT INTO ZWACHATSESSION VALUES
                    (1, 'Alpha Team', 'alpha@g.us', 1, 2, 1, 0, 20, 2, 'CgR0ZXN0', 0),
                    (2, 'Alpha Ops', 'ops@s.whatsapp.net', 0, 1, 0, 0, 15, 3, NULL, 0),
                    (3, 'Status', 'status@broadcast', 0, 1, 0, 0, 25, 4, NULL, 0),
                    (4, 'Removed Chat', 'removed@s.whatsapp.net', 0, 1, 1, 0, 30, 5, NULL, 1);
                INSERT INTO ZWAGROUPMEMBER VALUES
                    (1, 'Alice', NULL, 'alice@s.whatsapp.net');
                INSERT INTO ZWAMEDIAITEM VALUES
                    (1, NULL, 0, ''),
                    (2, 'LinkPreviewTitle', 0, ''),
                    (3, 'Report.pdf', 25, 'report.pdf'),
                    (4, 'RemoteArchive.zip', 4096, NULL);
                INSERT INTO ZWAMESSAGE VALUES
                    (1, 1, 10, 0, 0, NULL, 'Initial hello 100%', 1, 1),
                    (2, 1, 20, 1, 0, NULL, 'See attached\nreport', NULL, 2),
                    (3, 2, 15, 0, 0, 'ops@s.whatsapp.net', 'Ops media item', NULL, 3),
                    (4, 3, 25, 0, 0, NULL, 'Broadcast status 1000 update', NULL, NULL),
                    (5, 4, 30, 0, 0, NULL, 'Retained removed msg', NULL, 4);
                """
            )
            conn.commit()
        finally:
            conn.close()

    def run_cli(
        self,
        *args: str,
        expected_code: int = 0,
        container: Path | str | None = None,
        unset_container: bool = False,
    ) -> tuple[int, str, str]:
        target_container = self.container if (container is None and not unset_container) else container
        env = self._base_env(target_container, unset_container=unset_container)
        cmd = [sys.executable, str(self.cli_path), *args]
        proc = subprocess.run(
            cmd,
            env=env,
            capture_output=True,
            text=True,
            cwd=self.work_dir,
            timeout=15,
        )
        self.transcript.append(
            f"$ WHATSAPP_CONTAINER_DIR={env.get('WHATSAPP_CONTAINER_DIR', '<UNSET>')} "
            f"wa_read.py {' '.join(args)} -> exit {proc.returncode}"
        )
        if proc.stdout:
            self.transcript.append(f"  stdout: {proc.stdout.strip()[:400]}")
        if proc.stderr:
            self.transcript.append(f"  stderr: {proc.stderr.strip()[:400]}")

        if "Traceback" in proc.stderr:
            raise CheckFailure(f"Unexpected Python Traceback for {args}: {proc.stderr}")
        if proc.returncode != expected_code:
            raise CheckFailure(
                f"Command {args} exited {proc.returncode}, expected {expected_code}. "
                f"stderr={proc.stderr!r} stdout={proc.stdout!r}"
            )
        if expected_code != 0 and proc.stdout:
            raise CheckFailure(f"Non-zero command {args} produced non-empty stdout: {proc.stdout!r}")
        return proc.returncode, proc.stdout, proc.stderr

    def run_cli_json(
        self,
        *args: str,
        container: Path | str | None = None,
        expected_key: str | None = None,
    ) -> dict[str, Any]:
        _, out, _ = self.run_cli(*args, "--json", expected_code=0, container=container)
        try:
            data = json.loads(out)
        except json.JSONDecodeError as exc:
            raise CheckFailure(f"Invalid JSON output for {args}: {exc}\n{out}") from exc
        if not isinstance(data, dict):
            raise CheckFailure(f"JSON payload must be an object for {args}: {data!r}")
        if not isinstance(data.get("count"), int) or not isinstance(data.get("freshness"), dict):
            raise CheckFailure(f"JSON missing valid count/freshness keys for {args}: {data!r}")
        payload_key = expected_key or (CMD_PAYLOAD_KEYS.get(args[0]) if args else None)
        if payload_key is not None:
            if payload_key not in data or not isinstance(data[payload_key], list):
                raise CheckFailure(f"JSON missing list key {payload_key!r} for {args}: {data!r}")
            if len(data[payload_key]) != data["count"]:
                raise CheckFailure(
                    f"JSON count ({data['count']}) != len({payload_key}) ({len(data[payload_key])}) for {args}"
                )
        return data


def assert_true(cond: bool, msg: str) -> None:
    if not cond:
        raise CheckFailure(msg)


def verify_chats(h: IsolatedHarness) -> dict[str, Any]:
    before_hash = sha256_file(h.db_path)

    all_visible = h.run_cli_json("chats")
    assert_true(all_visible["count"] == 2, f"Expected 2 visible chats, got {all_visible['count']}")
    assert_true(
        [c["id"] for c in all_visible["chats"]] == [1, 2],
        f"Expected chat IDs [1, 2], got {[c['id'] for c in all_visible['chats']]}",
    )
    assert_true(
        all_visible["chats"][0]["last_text"] == "See attached\nreport",
        "JSON must preserve newline and follow ZLASTMESSAGE instead of ZLASTMESSAGETEXT",
    )
    assert_true(all_visible["freshness"].get("db_mtime") is not None, "db_mtime must be populated")

    unread = h.run_cli_json("chats", "--unread")
    assert_true(unread["count"] == 1 and unread["chats"][0]["id"] == 1, f"Unexpected unread chats: {unread}")

    with_status = h.run_cli_json("chats", "--all")
    assert_true(
        with_status["count"] == 3 and [c["id"] for c in with_status["chats"]] == [3, 1, 2],
        f"Expected --all to include status@broadcast and exclude ZREMOVED: {with_status}",
    )

    _, plain, _ = h.run_cli("chats")
    lines = plain.splitlines()
    assert_true(len(lines) == 3, f"Expected header + 2 single-line chat rows, got {len(lines)}: {lines}")
    assert_true("CgR0ZXN0" not in plain, "Plain output must not leak raw base64 ZLASTMESSAGETEXT")
    assert_true("See attached report" in lines[1], f"Plain output should fold newline: {lines[1]}")

    after_hash = sha256_file(h.db_path)
    assert_true(before_hash == after_hash, "CLI reads modified ChatStorage.sqlite")
    return {"visible_chats": all_visible["count"], "unread_chats": unread["count"], "db_hash_unchanged": True}


def verify_messages(h: IsolatedHarness) -> dict[str, Any]:
    by_id = h.run_cli_json("messages", "--chat", "1")
    msgs = by_id["messages"]
    assert_true(by_id["count"] == 2 and [m["id"] for m in msgs] == [1, 2], f"Expected chronological [1,2]: {msgs}")
    assert_true(msgs[0]["sender"] == "Alice", f"Expected group sender Alice, got {msgs[0]['sender']}")
    assert_true(msgs[0]["media"] is None, f"Empty media stub must be ignored: {msgs[0]['media']}")
    assert_true(
        dt.datetime.fromisoformat(msgs[0]["time"]).timestamp() == APPLE_EPOCH_OFFSET + 10,
        f"Unexpected Apple timestamp conversion: {msgs[0]['time']}",
    )
    assert_true(msgs[1]["media"]["kind"] == "link_preview", f"Expected link_preview: {msgs[1]['media']}")

    by_name = h.run_cli_json("messages", "--chat", "Alpha Team")
    assert_true(by_name["count"] == 2, "Exact chat name lookup failed")

    by_jid = h.run_cli_json("messages", "--chat", "alpha@g.us")
    assert_true(by_jid["count"] == 2, "Exact chat JID lookup failed")

    by_sub = h.run_cli_json("messages", "--chat", "Ops")
    assert_true(by_sub["count"] == 1 and by_sub["messages"][0]["id"] == 3, "Unique substring lookup failed")

    since = h.run_cli_json("messages", "--chat", "1", "--since", "2001-01-01T00:00:20Z")
    assert_true([m["id"] for m in since["messages"]] == [2], f"Inclusive --since failed: {since}")

    _, plain, _ = h.run_cli("messages", "--chat", "1")
    assert_true(len(plain.splitlines()) == 3, "Plain messages output must fold records to single lines")
    return {"messages_checked": 2, "selectors_verified": ["id", "name", "jid", "substring", "since"]}


def verify_search(h: IsolatedHarness) -> dict[str, Any]:
    # Fixture also contains 'Broadcast status 1000 update', so unescaped LIKE '%100%%' would match 2 rows.
    literal_pct = h.run_cli_json("search", "100%")
    assert_true(
        literal_pct["count"] == 1 and literal_pct["messages"][0]["id"] == 1,
        f"Literal % search failed (must not match 1000 via LIKE wildcard): {literal_pct}",
    )

    by_title = h.run_cli_json("search", "linkpreviewtitle")
    assert_true(
        by_title["count"] == 1 and by_title["messages"][0]["id"] == 2,
        f"Case-insensitive media title search failed: {by_title}",
    )

    scoped = h.run_cli_json("search", "linkpreviewtitle", "--chat", "2")
    assert_true(scoped["count"] == 0, f"Scoped search should return 0 for chat 2: {scoped}")

    no_proto = h.run_cli_json("search", "CgR0ZXN0")
    assert_true(no_proto["count"] == 0, "Search must not match base64 ZLASTMESSAGETEXT")

    empty_ok = h.run_cli_json("search", "no-such-synthetic-token-999")
    assert_true(empty_ok["count"] == 0, "Empty search result must succeed with count 0")
    return {"literal_percent_count": literal_pct["count"], "title_match_count": by_title["count"]}


def verify_recent_wal(h: IsolatedHarness) -> dict[str, Any]:
    wal_container = h.work_dir / "wal_container"
    wal_container.mkdir(parents=True, exist_ok=True)
    wal_db = wal_container / "ChatStorage.sqlite"
    writer = sqlite3.connect(wal_db)
    try:
        mode = writer.execute("PRAGMA journal_mode=WAL").fetchone()[0]
        assert_true(str(mode).lower() == "wal", f"Failed to enable WAL mode: {mode}")
        writer.execute("PRAGMA wal_autocheckpoint=0")
        writer.executescript(
            """
            CREATE TABLE ZWACHATSESSION(
                Z_PK INTEGER PRIMARY KEY, ZPARTNERNAME, ZCONTACTJID,
                ZSESSIONTYPE, ZMESSAGECOUNTER, ZUNREADCOUNT, ZARCHIVED,
                ZLASTMESSAGEDATE, ZLASTMESSAGE, ZLASTMESSAGETEXT, ZREMOVED
            );
            CREATE TABLE ZWAMESSAGE(
                Z_PK INTEGER PRIMARY KEY, ZCHATSESSION, ZMESSAGEDATE,
                ZISFROMME, ZMESSAGETYPE, ZFROMJID, ZTEXT, ZGROUPMEMBER,
                ZMEDIAITEM
            );
            CREATE TABLE ZWAGROUPMEMBER(
                Z_PK INTEGER PRIMARY KEY, ZCONTACTNAME, ZFIRSTNAME, ZMEMBERJID
            );
            CREATE TABLE ZWAMEDIAITEM(
                Z_PK INTEGER PRIMARY KEY, ZTITLE, ZFILESIZE, ZMEDIALOCALPATH
            );
            INSERT INTO ZWACHATSESSION VALUES
                (1, 'Live Team', 'live@g.us', 1, 1, 0, 0, 10, NULL, NULL, 0),
                (2, 'Status', 'status@broadcast', 0, 1, 0, 0, 10, NULL, NULL, 0);
            """
        )
        now_apple = time.time() - APPLE_EPOCH_OFFSET
        writer.execute(
            "INSERT INTO ZWAMESSAGE VALUES(1, 1, ?, 1, 0, NULL, 'wal-committed-1', NULL, NULL)",
            (now_apple - 5,),
        )
        writer.execute(
            "INSERT INTO ZWAMESSAGE VALUES(2, 2, ?, 0, 0, NULL, 'wal-status-hidden', NULL, NULL)",
            (now_apple - 4,),
        )
        writer.commit()

        # Write-then-readback: commit a second message, then stage an uncommitted message
        writer.execute(
            "INSERT INTO ZWAMESSAGE VALUES(3, 1, ?, 1, 0, NULL, 'wal-committed-2', NULL, NULL)",
            (now_apple - 2,),
        )
        writer.commit()
        writer.execute(
            "INSERT INTO ZWAMESSAGE VALUES(4, 1, ?, 1, 0, NULL, 'wal-uncommitted-hidden', NULL, NULL)",
            (now_apple - 1,),
        )

        wal_file = Path(str(wal_db) + "-wal")
        assert_true(wal_file.is_file() and wal_file.stat().st_size > 32, "Expected active non-empty -wal file")

        recent = h.run_cli_json("recent", "--hours", "1", container=wal_container)
        texts = [m["text"] for m in recent["messages"]]
        assert_true(
            texts == ["wal-committed-2", "wal-committed-1"],
            f"WAL write-then-readback mismatch: {texts}",
        )
        assert_true(recent["freshness"].get("wal_mtime") is not None, "Expected wal_mtime in freshness")
    finally:
        writer.rollback()
        writer.close()
    return {"wal_committed_readback": 2, "uncommitted_isolated": True}


def verify_media_safety(h: IsolatedHarness) -> dict[str, Any]:
    all_media = h.run_cli_json("media")
    assert_true(all_media["count"] == 2, f"Expected 2 attachment items (link_preview excluded): {all_media}")

    dl_only = h.run_cli_json("media", "--downloaded-only")
    assert_true(dl_only["count"] == 1, f"Expected 1 downloaded attachment: {dl_only}")
    item = dl_only["items"][0]["media"]
    assert_true(item["downloaded"] is True and item["kind"] == "attachment", f"Unexpected media item: {item}")
    assert_true(item["local_path"] == str(h.media_dir / "report.pdf"), f"Unexpected local_path: {item}")

    _, plain, _ = h.run_cli("media")
    assert_true("LOCAL " in plain and "REMOTE" in plain, f"Plain media should distinguish LOCAL/REMOTE: {plain}")

    unsafe_dir = h.work_dir / "unsafe_container"
    unsafe_media = unsafe_dir / "Message"
    unsafe_media.mkdir(parents=True, exist_ok=True)
    outside = h.work_dir / "outside_secret.txt"
    outside.write_text("do-not-expose", encoding="utf-8")
    (unsafe_media / "escape_link").symlink_to(outside)

    unsafe_db = unsafe_dir / "ChatStorage.sqlite"
    conn = sqlite3.connect(unsafe_db)
    try:
        conn.executescript(
            """
            CREATE TABLE ZWACHATSESSION(
                Z_PK INTEGER PRIMARY KEY, ZPARTNERNAME, ZCONTACTJID,
                ZSESSIONTYPE, ZMESSAGECOUNTER, ZUNREADCOUNT, ZARCHIVED,
                ZLASTMESSAGEDATE, ZLASTMESSAGE, ZLASTMESSAGETEXT, ZREMOVED
            );
            CREATE TABLE ZWAMESSAGE(
                Z_PK INTEGER PRIMARY KEY, ZCHATSESSION, ZMESSAGEDATE,
                ZISFROMME, ZMESSAGETYPE, ZFROMJID, ZTEXT, ZGROUPMEMBER,
                ZMEDIAITEM
            );
            CREATE TABLE ZWAGROUPMEMBER(
                Z_PK INTEGER PRIMARY KEY, ZCONTACTNAME, ZFIRSTNAME, ZMEMBERJID
            );
            CREATE TABLE ZWAMEDIAITEM(
                Z_PK INTEGER PRIMARY KEY, ZTITLE, ZFILESIZE, ZMEDIALOCALPATH
            );
            INSERT INTO ZWACHATSESSION VALUES(1, 'Unsafe', 'u@s.whatsapp.net', 0, 4, 0, 0, 10, NULL, NULL, 0);
            """
        )
        bad_paths = [str(outside), "../../outside_secret.txt", "escape_link", "bad\x00path"]
        for idx, bad in enumerate(bad_paths, start=1):
            conn.execute("INSERT INTO ZWAMEDIAITEM VALUES(?, 'Bad', 0, ?)", (idx, bad))
            conn.execute("INSERT INTO ZWAMESSAGE VALUES(?, 1, ?, 0, 0, NULL, NULL, NULL, ?)", (idx, idx, idx))
        conn.commit()
    finally:
        conn.close()

    unsafe_dl = h.run_cli_json("media", "--downloaded-only", container=unsafe_dir)
    assert_true(unsafe_dl["count"] == 0, f"Unsafe paths must never pass --downloaded-only: {unsafe_dl}")
    return {"attachments_total": all_media["count"], "downloaded_only": dl_only["count"], "unsafe_paths_rejected": 4}


def verify_error_paths(h: IsolatedHarness) -> dict[str, Any]:
    _, _, err_limit = h.run_cli("chats", "--limit", "0", expected_code=2)
    assert_true("--limit" in err_limit, f"Expected --limit error: {err_limit}")

    _, _, err_hours = h.run_cli("recent", "--hours", "nan", expected_code=2)
    assert_true("--hours" in err_hours, f"Expected --hours error: {err_hours}")

    _, _, err_since = h.run_cli("messages", "--chat", "1", "--since", "not-a-date", expected_code=2)
    assert_true("--since" in err_since, f"Expected --since error: {err_since}")

    _, _, err_query = h.run_cli("search", "", expected_code=2)
    assert_true("query" in err_query.lower(), f"Expected empty query error: {err_query}")

    _, _, err_ambig = h.run_cli("messages", "--chat", "Alpha", expected_code=2)
    assert_true(
        "Multiple chats matched" in err_ambig and "id=1 (Alpha Team)" in err_ambig and "id=2 (Alpha Ops)" in err_ambig,
        f"Expected ambiguous candidates in stderr: {err_ambig}",
    )

    _, _, err_missing_chat = h.run_cli("messages", "--chat", "999", expected_code=2)
    assert_true("No chat matched" in err_missing_chat, f"Expected No chat matched: {err_missing_chat}")

    _, _, err_empty_env = h.run_cli("chats", expected_code=2, container="")
    assert_true("WHATSAPP_CONTAINER_DIR" in err_empty_env, f"Expected empty env error: {err_empty_env}")

    empty_dir = h.work_dir / "empty_container"
    empty_dir.mkdir(exist_ok=True)
    _, _, err_missing_db = h.run_cli("chats", expected_code=1, container=empty_dir)
    assert_true("not found" in err_missing_db.lower(), f"Expected missing DB error: {err_missing_db}")

    _, _, err_default_home = h.run_cli("chats", expected_code=1, unset_container=True)
    assert_true("not found" in err_default_home.lower(), f"Isolated HOME default container must miss cleanly: {err_default_home}")

    broken_dir = h.work_dir / "broken_schema"
    broken_dir.mkdir(exist_ok=True)
    broken_db = broken_dir / "ChatStorage.sqlite"
    conn = sqlite3.connect(broken_db)
    try:
        conn.execute("CREATE TABLE UNRELATED(id INTEGER PRIMARY KEY)")
        conn.commit()
    finally:
        conn.close()
    _, _, err_schema = h.run_cli("recent", expected_code=1, container=broken_dir)
    assert_true("ERROR:" in err_schema, f"Expected schema ERROR in stderr: {err_schema}")

    return {"exit_2_cases": 7, "exit_1_cases": 3}


UNITTEST_RUNNER_CODE = """
import json, pathlib, sys, unittest
tests_dir = sys.argv[1]
out_path = pathlib.Path(sys.argv[2])
suite = unittest.defaultTestLoader.discover(start_dir=tests_dir)
result = unittest.TextTestRunner(verbosity=2).run(suite)
payload = {
    "tests_run": result.testsRun,
    "skipped": len(result.skipped),
    "failures": len(result.failures),
    "errors": len(result.errors),
    "unexpected_successes": len(result.unexpectedSuccesses),
    "was_successful": result.wasSuccessful(),
}
out_path.write_text(json.dumps(payload), encoding="utf-8")
raise SystemExit(0 if result.wasSuccessful() else 1)
"""


def verify_unit_tests(h: IsolatedHarness) -> dict[str, Any]:
    if not h.tests_dir.is_dir():
        raise EnvError(f"Tests directory not found: {h.tests_dir}")

    result_file = h.work_dir / "unittest_result.json"
    env = h._base_env(None, unset_container=True)
    proc = subprocess.run(
        [sys.executable, "-c", UNITTEST_RUNNER_CODE, str(h.tests_dir), str(result_file)],
        env=env,
        capture_output=True,
        text=True,
        cwd=REPO_ROOT,
        timeout=60,
    )
    h.transcript.append(f"$ unittest discover -s {h.tests_dir} -v -> exit {proc.returncode}")
    if proc.stderr:
        h.transcript.append(f"  stderr: {proc.stderr.strip()[:400]}")

    if not result_file.is_file():
        raise CheckFailure(
            f"Unit test runner did not produce structured results (exit {proc.returncode}):\n"
            f"{proc.stderr}\n{proc.stdout}"
        )
    try:
        payload = json.loads(result_file.read_text(encoding="utf-8"))
    except (OSError, json.JSONDecodeError) as exc:
        raise EnvError(f"Failed to read unit test result file: {exc}") from exc

    tests_run = int(payload.get("tests_run", 0))
    tests_skipped = int(payload.get("skipped", 0))
    tests_executed = max(0, tests_run - tests_skipped)

    if (
        proc.returncode != 0
        or not payload.get("was_successful", False)
        or int(payload.get("failures", 0)) > 0
        or int(payload.get("errors", 0)) > 0
        or int(payload.get("unexpected_successes", 0)) > 0
    ):
        raise CheckFailure(
            f"Unit tests failed (exit {proc.returncode}, payload={payload}):\n{proc.stderr}\n{proc.stdout}"
        )

    if tests_run == 0 or tests_executed == 0:
        raise NoChecksExecuted(
            f"unit-tests discovered {tests_run} tests, skipped {tests_skipped}, executed 0"
        )

    return {
        "tests_run": tests_run,
        "tests_skipped": tests_skipped,
        "tests_executed": tests_executed,
        "tests_dir": str(h.tests_dir),
        "tested_cli_path": str(DEFAULT_CLI.resolve()),
        "unittest_exit": proc.returncode,
    }


FEATURES: dict[str, Callable[[IsolatedHarness], dict[str, Any]]] = {
    "chats": verify_chats,
    "messages": verify_messages,
    "search": verify_search,
    "recent-wal": verify_recent_wal,
    "media-safety": verify_media_safety,
    "error-paths": verify_error_paths,
    "unit-tests": verify_unit_tests,
}


def build_parser() -> argparse.ArgumentParser:
    p = argparse.ArgumentParser(
        description="Synthetic isolated verification harness for stone16/whatsapp-read-skill."
    )
    p.add_argument("--doctor", action="store_true", help="Run read-only environment preflight and exit")
    p.add_argument("--list-features", action="store_true", help="List available verification feature IDs")
    p.add_argument(
        "--feature",
        action="append",
        help="Feature ID(s) to run (comma-separated or repeatable; default: all)",
    )
    p.add_argument(
        "--skip",
        action="append",
        help="Feature ID(s) to skip (comma-separated or repeatable)",
    )
    p.add_argument(
        "--evidence-dir",
        help="Directory to store proof artifacts (summary.json, transcript.log). Preserved after cleanup.",
    )
    p.add_argument(
        "--cli",
        default=str(DEFAULT_CLI),
        help="Path to wa_read.py (default: skills/whatsapp-read/scripts/wa_read.py)",
    )
    p.add_argument(
        "--tests-dir",
        default=str(DEFAULT_TESTS_DIR),
        help="Directory for unittest discovery (default: tests)",
    )
    return p


def write_evidence_files(evidence_dir: Path, summary: dict[str, Any], transcript: list[str]) -> None:
    summary_text = json.dumps(summary, indent=2, ensure_ascii=False) + "\n"
    transcript_text = "\n".join(transcript) + "\n"
    (evidence_dir / "summary.json").write_text(summary_text, encoding="utf-8")
    (evidence_dir / "transcript.log").write_text(transcript_text, encoding="utf-8")


def main() -> int:
    parser = build_parser()
    args = parser.parse_args()
    cli_path = Path(args.cli).resolve()
    tests_dir = Path(args.tests_dir).resolve()

    if args.list_features:
        for name in FEATURES:
            print(name)
        return 0

    if args.doctor:
        return run_doctor(cli_path)

    requested = parse_csv_list(args.feature)
    skipped = set(parse_csv_list(args.skip))

    if args.feature is None or requested == ["all"]:
        selected = list(FEATURES.keys())
    elif not requested:
        selected = []
    else:
        unknown = [f for f in requested if f not in FEATURES]
        if unknown:
            print(f"ERROR: unknown feature(s): {', '.join(unknown)}", file=sys.stderr)
            return 2
        selected = list(dict.fromkeys(requested))

    unknown_skips = [s for s in skipped if s not in FEATURES]
    if unknown_skips:
        print(f"ERROR: unknown --skip feature(s): {', '.join(unknown_skips)}", file=sys.stderr)
        return 2

    active_features = [f for f in selected if f not in skipped]
    if "unit-tests" in active_features and cli_path != DEFAULT_CLI.resolve():
        print(
            "ERROR: --cli override cannot be combined with unit-tests (tests import default wa_read.py); "
            "pass --skip unit-tests or select CLI features explicitly.",
            file=sys.stderr,
        )
        return 2

    run_id = dt.datetime.now(dt.timezone.utc).strftime("%Y%m%dT%H%M%SZ") + f"-{os.getpid()}"
    try:
        if args.evidence_dir:
            evidence_dir = Path(args.evidence_dir).resolve()
            if evidence_dir.exists() and not evidence_dir.is_dir():
                raise EnvError(f"Evidence path exists and is not a directory: {evidence_dir}")
            evidence_dir.mkdir(parents=True, exist_ok=True)
        else:
            evidence_dir = Path(tempfile.mkdtemp(prefix=f"wa-read-verify-evidence-{run_id}-")).resolve()
    except (EnvError, OSError) as exc:
        print(f"ENV_ERROR: cannot prepare evidence directory: {exc}", file=sys.stderr)
        return 3

    transcript: list[str] = [
        f"run_id={run_id}",
        f"cli={cli_path}",
        f"tests_dir={tests_dir}",
        f"python={sys.version.split()[0]}",
    ]
    results: dict[str, Any] = {}
    executed = 0
    passed = 0
    failed = 0
    env_errors = 0
    no_checks = 0
    skipped_list: list[str] = []

    try:
        if sys.version_info < (3, 9):
            raise EnvError(f"Python 3.9+ required, found {sys.version.split()[0]}")
        if not cli_path.is_file():
            raise EnvError(f"CLI script not found: {cli_path}")
        forbidden = check_cli_static_safety(cli_path)
        if forbidden:
            raise EnvError(f"CLI imports forbidden network/subprocess modules: {forbidden}")

        with tempfile.TemporaryDirectory(prefix=f"wa-read-verify-work-{run_id}-") as tmp_work:
            harness = IsolatedHarness(
                cli_path=cli_path,
                tests_dir=tests_dir,
                work_dir=Path(tmp_work),
                transcript=transcript,
            )
            for name in selected:
                if name in skipped:
                    skipped_list.append(name)
                    results[name] = {"status": "skipped"}
                    continue
                try:
                    detail = FEATURES[name](harness)
                    executed += 1
                    passed += 1
                    results[name] = {"status": "passed", "detail": detail}
                except NoChecksExecuted as exc:
                    no_checks += 1
                    results[name] = {"status": "no_checks_executed", "error": str(exc)}
                except (CheckFailure, KeyError, TypeError) as exc:
                    executed += 1
                    failed += 1
                    results[name] = {"status": "failed", "error": str(exc)}
                except (EnvError, OSError) as exc:
                    env_errors += 1
                    results[name] = {"status": "env_error", "error": f"{type(exc).__name__}: {exc}"}
                except Exception as exc:  # noqa: BLE001
                    env_errors += 1
                    results[name] = {"status": "env_error", "error": f"{type(exc).__name__}: {exc}"}
    except (EnvError, OSError) as exc:
        env_errors += 1
        results["_preflight"] = {"status": "env_error", "error": str(exc)}

    if env_errors > 0:
        exit_code = 3
        overall = "env_error"
    elif failed > 0:
        exit_code = 1
        overall = "failed"
    elif executed == 0 or no_checks > 0:
        exit_code = 2
        overall = "no_checks_executed"
    else:
        exit_code = 0
        overall = "passed"

    summary = {
        "run_id": run_id,
        "status": overall,
        "exit_code": exit_code,
        "executed": executed,
        "passed": passed,
        "failed": failed,
        "no_checks": no_checks,
        "skipped": len(skipped_list),
        "skipped_features": skipped_list,
        "env_errors": env_errors,
        "evidence_dir": str(evidence_dir),
        "cli_path": str(cli_path),
        "tests_dir": str(tests_dir),
        "results": results,
    }

    try:
        write_evidence_files(evidence_dir, summary, transcript)
    except OSError as exc:
        print(f"ENV_ERROR: failed to write evidence files in {evidence_dir}: {exc}", file=sys.stderr)
        return 3

    print(json.dumps(summary, indent=2, ensure_ascii=False))
    if exit_code == 2:
        print("ERROR: 0 checks executed (all skipped, empty selection, or inner unittest ran 0 tests).", file=sys.stderr)
    elif exit_code == 3:
        print("ENV_ERROR: verification environment preflight or execution error.", file=sys.stderr)
    return exit_code


if __name__ == "__main__":
    raise SystemExit(main())
