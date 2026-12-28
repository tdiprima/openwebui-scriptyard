"""Run from the repo root: python -m unittest discover tests"""

import os
import runpy
import sqlite3
import sys
import tempfile
import unittest
from pathlib import Path
from unittest.mock import patch

import requests

ROOT = Path(__file__).resolve().parent.parent
sys.path.insert(0, str(ROOT / "SQLite"))
import promote_users


class PromoteTest(unittest.TestCase):
    def setUp(self):
        tmp = tempfile.TemporaryDirectory()
        self.addCleanup(tmp.cleanup)
        self.db = Path(tmp.name) / "webui.db"
        self.conn = sqlite3.connect(self.db)
        self.addCleanup(self.conn.close)
        self.conn.execute("PRAGMA journal_mode=WAL")
        self.conn.execute("CREATE TABLE user (id TEXT, name TEXT, email TEXT, role TEXT)")
        self.rows = [
            ("1", "Alex", "alex@your-domain.com", "pending"),
            ("2", "Alex", "admin@your-domain.com", "admin"),
            ("3", "Alex", "alex@elsewhere.com", "pending"),
            ("4", "Alex", None, "pending"),
        ]
        self.conn.executemany("INSERT INTO user VALUES (?, ?, ?, ?)", self.rows)
        self.conn.commit()

    def roles(self):
        return [r for (r,) in self.conn.execute("SELECT role FROM user ORDER BY id")]

    def test_promotes_only_eligible_account(self):
        promote_users.promote_pending_users(self.db)
        self.assertEqual(self.roles(), ["user", "admin", "pending", "pending"])

    def test_backup_has_wal_commits_and_unique_path(self):
        first, second = promote_users.backup_db(self.db), promote_users.backup_db(self.db)
        self.assertNotEqual(first, second)
        backup = sqlite3.connect(first)
        self.addCleanup(backup.close)
        self.assertEqual(
            backup.execute("SELECT * FROM user ORDER BY id").fetchall(), self.rows
        )

    def test_failed_backup_aborts(self):
        with patch.object(promote_users, "backup_db", side_effect=sqlite3.Error("x")):
            with self.assertRaises(SystemExit):
                promote_users.promote_pending_users(self.db)
        self.assertEqual(self.roles(), ["pending", "admin", "pending", "pending"])


def reply(status, body):
    response = requests.Response()
    response.status_code = status
    response._content = body
    return response


class UploadTest(unittest.TestCase):
    def setUp(self):
        tmp = tempfile.TemporaryDirectory()
        self.addCleanup(tmp.cleanup)
        self.addCleanup(os.chdir, os.getcwd())
        os.chdir(tmp.name)
        Path("in").mkdir()
        Path("in/a.txt").write_text("hi")

    def run_script(self, *replies):
        env = {
            "OPENWEBUI_API_TOKEN": "t",
            "OPENWEBUI_KNOWLEDGE_ID": "kb",
            "OPENWEBUI_UPLOAD_DIR": "in",
        }
        with (
            patch.dict(os.environ, env),
            patch("requests.post", side_effect=replies) as post,
            patch("time.sleep"),
        ):
            try:
                runpy.run_path(str(ROOT / "Upload/upload_and_add_to_collection.py"))
                failed = False
            except SystemExit as e:
                failed = bool(e.code)
        self.assertEqual(post.call_count, len(replies))
        return failed

    def test_denied_add_fails_then_resumes_without_reupload(self):
        uploaded = reply(200, b'{"id": "f1"}')
        self.assertTrue(self.run_script(uploaded, reply(403, b'{"detail": "denied"}')))
        self.assertFalse(Path("added_to_collection.txt").exists())
        self.assertTrue(self.run_script(reply(200, b"null")))
        self.assertFalse(self.run_script(reply(200, b'{"id": "kb"}')))
        self.assertEqual(Path("added_to_collection.txt").read_text(), "f1\n")
        self.assertFalse(self.run_script())

    def test_failed_upload_is_not_recorded(self):
        self.assertTrue(self.run_script(reply(500, b'{"id": "f1"}')))
        self.assertTrue(self.run_script(reply(200, b"[]")))
        self.assertFalse(Path("uploaded.txt").exists())

    def test_old_progress_format_is_skipped(self):
        Path("uploaded.txt").write_text("a.txt\n")
        self.assertFalse(self.run_script())


if __name__ == "__main__":
    unittest.main()
