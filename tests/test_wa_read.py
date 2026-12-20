import datetime as dt
import json
import os
from pathlib import Path
import sqlite3
import subprocess
import sys
import tempfile
import time
import unittest
from unittest.mock import patch

ROOT = Path(__file__).resolve().parents[1]
SCRIPTS = ROOT / "skills/whatsapp-read/scripts"
sys.path.insert(0, str(SCRIPTS))
import wa_read as wa

TEXT = "  SGVsbG8gV29ybGQ=\n"
PREVIEW = "CgR0ZXN0"


class ReaderTests(unittest.TestCase):
    def setUp(self):
        temp = tempfile.TemporaryDirectory(prefix="fixture ?#% ", dir="/tmp")
        self.addCleanup(temp.cleanup)
        self.base = Path(temp.name).resolve()
        self.container = self.base / "container"
        self.media = self.container / "Message"
        self.media.mkdir(parents=True)
        (self.media / "sample").touch()
        self.db = self.container / "ChatStorage.sqlite"
        self.writer = sqlite3.connect(self.db)
        self.addCleanup(self.writer.close)
        self.writer.executescript("""
            CREATE TABLE ZWACHATSESSION(Z_PK INTEGER PRIMARY KEY, ZPARTNERNAME,
                ZCONTACTJID, ZSESSIONTYPE, ZMESSAGECOUNTER, ZUNREADCOUNT,
                ZARCHIVED, ZLASTMESSAGEDATE, ZLASTMESSAGE, ZLASTMESSAGETEXT, ZREMOVED);
            CREATE TABLE ZWAMESSAGE(Z_PK INTEGER PRIMARY KEY, ZCHATSESSION,
                ZMESSAGEDATE, ZISFROMME, ZMESSAGETYPE, ZFROMJID, ZTEXT,
                ZGROUPMEMBER, ZMEDIAITEM);
            CREATE TABLE ZWAGROUPMEMBER(Z_PK INTEGER PRIMARY KEY, ZCONTACTNAME,
                ZFIRSTNAME, ZMEMBERJID);
            CREATE TABLE ZWAMEDIAITEM(Z_PK INTEGER PRIMARY KEY, ZTITLE,
                ZFILESIZE, ZMEDIALOCALPATH);
            INSERT INTO ZWACHATSESSION VALUES
                (1,'Team','team@g.us',1,2,1,0,1,2,'CgR0ZXN0',0),
                (2,'Team B','b@example.invalid',0,0,0,0,0,NULL,NULL,0),
                (3,'Status','status@broadcast',0,1,0,0,0,NULL,NULL,0);
            INSERT INTO ZWAGROUPMEMBER VALUES(1,'Member',NULL,NULL);
            INSERT INTO ZWAMEDIAITEM VALUES(1,NULL,0,''),(2,'Preview',0,''),
                (3,'Sample',0,'sample'),(4,'Remote',10,NULL);
            INSERT INTO ZWAMESSAGE VALUES(1,1,0,0,0,NULL,'100%',1,1);
        """)
        self.add_message(2, 1, TEXT, 2)
        self.writer.commit()

    def add_message(self, key, date, text, media=None, chat=1):
        self.writer.execute("INSERT INTO ZWAMESSAGE VALUES(?,?,?,1,0,NULL,?,NULL,?)",
                            (key, chat, date, text, media))

    def cli(self, *args, code=0, container=None):
        result = subprocess.run(
            [sys.executable, str(SCRIPTS / "wa_read.py"), *args],
            env=dict(os.environ, WHATSAPP_CONTAINER_DIR=str(container or self.container)),
            capture_output=True, text=True, cwd=self.base)
        self.assertEqual(result.returncode, code, result.stderr)
        self.assertNotIn("Traceback", result.stderr)
        if code:
            self.assertFalse(result.stdout)
            return result.stderr
        return json.loads(result.stdout) if "--json" in args else result.stdout

    def test_chats(self):
        data = self.cli("chats", "--unread", "--json")
        self.assertEqual(data["count"], 1)
        self.assertEqual(data["chats"][0]["last_text"], TEXT)
        self.assertNotIn(PREVIEW, self.cli("chats"))
        self.assertEqual(self.cli("chats", "--json")["count"], 2)
        self.assertEqual(self.cli("chats", "--all", "--json")["count"], 3)
        self.assertIn("--limit", self.cli("chats", "--limit", "0", code=2))

    def test_messages(self):
        rows = self.cli("messages", "--chat", "Team", "--json")["messages"]
        first, second = rows
        self.assertEqual(dt.datetime.fromisoformat(first["time"]).timestamp(), 978307200)
        self.assertEqual(first["sender"], "Member")
        self.assertIsNone(first["media"])
        self.assertEqual(second["text"], TEXT)
        self.assertEqual(second["media"]["kind"], "link_preview")
        self.assertIn(TEXT.rstrip(), self.cli("messages", "--chat", "1"))
        self.assertIn("Multiple", self.cli("messages", "--chat", "tea", code=2))
        self.assertIn("No chat", self.cli("messages", "--chat", "99", code=2))

    def test_ambiguous_and_removed_chats(self):
        self.writer.execute("UPDATE ZWACHATSESSION SET ZREMOVED=1, ZPARTNERNAME=? WHERE Z_PK=2",
                            ("Team\nB",))
        self.add_message(3, 2, "retained", chat=2)
        self.writer.commit()
        self.assertEqual([c["id"] for c in self.cli("chats", "--all", "--json")["chats"]],
                         [1, 3])
        self.writer.executemany(
            "INSERT INTO ZWACHATSESSION(Z_PK,ZPARTNERNAME,ZLASTMESSAGEDATE) VALUES(?,?,?)",
            [(key, "Other", key) for key in range(4, 24)])
        self.writer.commit()
        self.assertNotIn(1, [c["id"] for c in self.cli("chats", "--json")["chats"]])
        error = self.cli("messages", "--chat", "tea", code=2)
        self.assertEqual(len(error.splitlines()), 1)
        self.assertIn("id=1 (Team)", error)
        self.assertIn("id=2 (Team B)", error)
        self.assertIn("retained", self.cli("messages", "--chat", "2"))
        self.writer.execute("UPDATE ZWACHATSESSION SET ZPARTNERNAME='Team' WHERE Z_PK=2")
        self.writer.commit()
        error = self.cli("messages", "--chat", "Team", code=2)
        self.assertIn("id=1 (Team)", error)
        self.assertIn("id=2 (Team)", error)

    def test_single_line_records(self):
        body = "first\r\nsecond\u2028third"
        self.add_message(3, time.time() - 978307200, body, 3)
        self.writer.execute("UPDATE ZWACHATSESSION SET ZLASTMESSAGE=3, ZPARTNERNAME=? WHERE Z_PK=1",
                            ("Team\nA",))
        self.writer.execute("UPDATE ZWAMEDIAITEM SET ZTITLE=? WHERE Z_PK=3", ("File\rTitle",))
        self.writer.commit()
        for args in (("chats",), ("messages", "--chat", "1"), ("search", "first"),
                     ("recent",), ("media",)):
            with self.subTest(args=args):
                lines = self.cli(*args, "--limit", "1").splitlines()
                self.assertEqual(len(lines), 2)
                self.assertIn("Team A", lines[1])
                self.assertIn("first second third", lines[1])
                if args[0] != "chats":
                    self.assertIn("File Title", lines[1])
        row = self.cli("media", "--json")["items"][0]
        self.assertEqual(row["text"], body)
        self.assertEqual(row["chat_name"], "Team\nA")
        self.assertEqual(row["media"]["title"], "File\rTitle")

    def test_since(self):
        rows = self.cli("messages", "--chat", "team@g.us", "--since",
                        "2001-01-01T00:00:01Z", "--json")["messages"]
        self.assertEqual([r["id"] for r in rows], [2])
        for bad in ("", "yesterday", "2024-02-30", "2024-01-01Z"):
            self.assertIn("--since", self.cli("search", "sample", "--since", bad, code=2))

    def test_search(self):
        self.assertIn("100%", self.cli("search", "%"))
        self.assertEqual(self.cli("search", "%", "--json")["count"], 1)
        self.assertEqual(self.cli("search", "preview", "--json")["messages"][0]["id"], 2)
        self.assertEqual(self.cli("search", "preview", "--chat", "2", "--json")["count"], 0)
        self.assertEqual(self.cli("search", PREVIEW, "--json")["count"], 0)
        self.assertIn("query", self.cli("search", "", code=2))

    def test_recent(self):
        now = time.time() - 978307200
        self.add_message(3, now, "new")
        self.add_message(4, now, "status", chat=3)
        self.writer.commit()
        rows = self.cli("recent", "--hours", "1", "--json")["messages"]
        self.assertEqual([r["text"] for r in rows], ["new"])
        self.assertIn("new", self.cli("recent"))
        self.assertIn("--hours", self.cli("recent", "--hours", "nan", code=2))

    def test_media(self):
        self.assertEqual(self.cli("media", "--json")["count"], 0)
        for key in range(3, 9):
            self.add_message(key, key, None, 3 if key == 3 else 4)
        self.writer.commit()
        rows = self.cli("media", "--json")["items"]
        self.assertEqual(len(rows), 6)
        self.assertFalse(rows[0]["media"]["downloaded"])
        self.assertEqual(rows[0]["media"]["kind"], "attachment")
        item, = self.cli("media", "--chat", "1", "--limit", "1",
                         "--downloaded-only", "--json")["items"]
        self.assertEqual(item["media"]["local_path"], str(self.media / "sample"))
        self.assertTrue(item["media"]["downloaded"])
        self.assertIn("REMOTE", self.cli("media"))
        self.assertIn("No chat", self.cli("media", "--chat", "missing", code=2))

    def test_unsafe_paths(self):
        outside = self.base / "outside"
        outside.touch()
        (self.media / "escape").symlink_to(outside)
        self.add_message(3, 3, None, 3)
        for name in (str(outside), "../../outside", "escape", "bad\x00path"):
            self.writer.execute("UPDATE ZWAMEDIAITEM SET ZMEDIALOCALPATH=? WHERE Z_PK=3",
                                (name,))
            self.writer.commit()
            row = self.cli("messages", "--chat", "1", "--json")["messages"][-1]
            media = row["media"]
            self.assertEqual(media["title"], "Sample")
            self.assertEqual(media["kind"], "link_preview")
            self.assertIsNone(media["local_rel_path"])
            self.assertIsNone(media["local_path"])
            self.assertFalse(media["downloaded"])
            self.assertEqual(self.cli("media", "--json")["count"], 0)
            self.assertEqual(self.cli("media", "--downloaded-only", "--json")["count"], 0)
        self.writer.execute("UPDATE ZWAMEDIAITEM SET ZFILESIZE=8, ZMEDIALOCALPATH=? WHERE Z_PK=3",
                            ("bad\x00path",))
        self.writer.commit()
        item, = self.cli("media", "--json")["items"]
        self.assertEqual(item["media"]["kind"], "attachment")
        self.assertFalse(item["media"]["downloaded"])
        self.assertIsNone(item["media"]["local_path"])
        self.assertIsNone(item["media"]["local_rel_path"])
        self.media.rename(self.container / "other")
        self.media.symlink_to(self.container / "other")
        self.writer.execute("UPDATE ZWAMEDIAITEM SET ZMEDIALOCALPATH='sample' WHERE Z_PK=3")
        self.writer.commit()
        self.assertEqual(self.cli("media", "--downloaded-only", "--json")["count"], 0)

    def test_live_wal(self):
        self.assertEqual(self.writer.execute("PRAGMA journal_mode=WAL").fetchone()[0], "wal")
        self.writer.execute("PRAGMA wal_autocheckpoint=0")
        self.add_message(3, 3, "committed")
        self.writer.commit()
        self.add_message(4, 4, "pending")
        self.assertGreater(Path(str(self.db) + "-wal").stat().st_size, 32)
        data = self.cli("messages", "--chat", "1", "--json")
        self.assertEqual([m["id"] for m in data["messages"]], [1, 2, 3])
        self.assertEqual(data["messages"][-1]["text"], "committed")
        self.assertIsNotNone(data["freshness"]["wal_mtime"])

    def test_readonly(self):
        before = self.db.read_bytes()
        with patch.object(sqlite3, "connect", wraps=sqlite3.connect) as connect:
            conn = wa.open_readonly_db(self.container)
            self.addCleanup(conn.close)
            self.assertEqual(connect.call_args.args[0], self.db.as_uri() + "?mode=ro")
            self.assertTrue(connect.call_args.kwargs["uri"])
        self.assertEqual(conn.execute("PRAGMA query_only").fetchone()[0], 1)
        self.assertEqual(conn.execute("PRAGMA busy_timeout").fetchone()[0], 3000)
        with self.assertRaisesRegex(sqlite3.OperationalError, "readonly"):
            conn.execute("DELETE FROM ZWAMESSAGE")
        self.assertEqual(conn.execute("SELECT COUNT(*) FROM ZWAMESSAGE").fetchone()[0], 2)
        self.assertEqual(self.db.read_bytes(), before)

    def test_missing_and_wrong_schema(self):
        self.assertIn("database", self.cli("chats", container=self.base, code=1))
        self.assertFalse((self.base / "ChatStorage.sqlite").exists())
        self.writer.execute("DROP TABLE ZWAMESSAGE")
        self.writer.commit()
        self.assertIn("ERROR", self.cli("recent", code=1))
