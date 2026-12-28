"""Run from the repo root: python -m unittest discover tests"""

import json
import os
import runpy
import shutil
import sqlite3
import subprocess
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

    def run_script(self, *replies, gets=(), kb="kb", folder="in"):
        env = {
            "OPENWEBUI_API_TOKEN": "t",
            "OPENWEBUI_KNOWLEDGE_ID": kb,
            "OPENWEBUI_UPLOAD_DIR": folder,
        }
        with (
            patch.dict(os.environ, env),
            patch("requests.post", side_effect=replies) as post,
            patch("requests.get", side_effect=gets) as get,
            patch("time.sleep"),
        ):
            try:
                runpy.run_path(str(ROOT / "Upload/upload_and_add_to_collection.py"))
                failed = False
            except SystemExit as e:
                failed = bool(e.code)
        self.assertEqual(post.call_count, len(replies))
        self.assertEqual(get.call_count, len(gets))
        return failed

    def members(self):
        return [json.loads(x) for x in Path("memberships.jsonl").read_text().splitlines()]

    def test_denied_add_fails_then_resumes_without_reupload(self):
        uploaded = reply(200, b'{"id": "f1"}')
        self.assertTrue(self.run_script(uploaded, reply(403, b'{"detail": "denied"}')))
        self.assertFalse(Path("memberships.jsonl").exists())
        self.assertTrue(self.run_script(reply(200, b"null")))
        self.assertFalse(self.run_script(reply(200, b'{"id": "kb"}')))
        self.assertEqual(self.members(), [["kb", "f1"]])
        self.assertFalse(self.run_script())

    def test_interrupt_after_upload_resumes(self):
        with self.assertRaises(KeyboardInterrupt):
            self.run_script(reply(200, b'{"id": "f1"}'), KeyboardInterrupt())
        self.assertFalse(self.run_script(reply(200, b'{"id": "kb"}')))
        self.assertEqual(self.members(), [["kb", "f1"]])

    def test_timed_out_add_is_reconciled(self):
        self.assertTrue(self.run_script(reply(200, b'{"id": "f1"}'), requests.Timeout()))
        duplicate = b'{"detail": "Duplicate content detected."}'
        other = b'{"items": [{"id": "x", "filename": "x"}], "total": 1}'
        self.assertTrue(self.run_script(reply(400, duplicate), gets=[reply(200, other)]))
        page1 = b'{"items": [{"id": "x", "filename": "x"}], "total": 2}'
        page2 = b'{"items": [{"id": "f1", "filename": "a.txt"}], "total": 2}'
        gets = [reply(200, page1), reply(200, page2)]
        self.assertFalse(self.run_script(reply(400, duplicate), gets=gets))
        self.assertEqual(self.members(), [["kb", "f1"]])

    def test_progress_is_separate_by_source_content_and_collection(self):
        kb, kb2 = b'{"id": "kb"}', b'{"id": "kb2"}'
        self.assertFalse(self.run_script(reply(200, b'{"id": "f1"}'), reply(200, kb)))
        self.assertFalse(self.run_script(reply(200, kb2), kb="kb2"))
        Path("other").mkdir()
        Path("other/a.txt").write_text("hi")
        self.assertFalse(
            self.run_script(reply(200, b'{"id": "f2"}'), reply(200, kb2), kb="kb2", folder="other")
        )
        Path("in/a.txt").write_text("changed")
        self.assertFalse(self.run_script(reply(200, b'{"id": "f3"}'), reply(200, kb)))
        self.assertEqual(
            self.members(), [["kb", "f1"], ["kb2", "f1"], ["kb2", "f2"], ["kb", "f3"]]
        )

    def test_failed_upload_is_not_recorded(self):
        self.assertTrue(self.run_script(reply(500, b'{"id": "f1"}')))
        self.assertTrue(self.run_script(reply(200, b"[]")))
        self.assertFalse(Path("uploads.jsonl").exists())

    def test_old_progress_is_adopted_only_when_content_matches(self):
        Path("uploaded.txt").write_text("a.txt\n")
        listing = b'{"items": [{"id": "f1", "filename": "a.txt"}], "total": 1}'
        gets = [reply(200, listing), reply(200, b"hi")]
        self.assertFalse(self.run_script(gets=gets))
        self.assertEqual(self.members(), [["kb", "f1"]])
        self.assertFalse(self.run_script())
        Path("in/a.txt").write_text("changed")
        gets = [reply(200, listing), reply(200, b"hi")]
        posts = [reply(200, b'{"id": "f2"}'), reply(200, b'{"id": "kb"}')]
        self.assertFalse(self.run_script(*posts, gets=gets))


# Containers are files in $STATE holding their label; FAIL picks what breaks.
FAKE_DOCKER = r"""#!/bin/bash
echo "$*" >> "$STATE/../calls"
cd "$STATE" || exit 9
last="${@: -1}"
case "$1" in
  pull) [ "$FAIL" != pull ] ;;
  image) [ "$FAIL" != pull ] ;;
  container) [ -f "$last" ] ;;
  inspect)
    [ -f "$last" ] || exit 1
    case "$3" in
      *Restart*) [ "$FAIL" = crash ] && echo "1 restarting starting" || echo "0 running healthy" ;;
      *) echo true ;;
    esac ;;
  rename) mv "$2" "$3" ;;
  rm) rm "$last" ;;
  run)
    env > "$STATE/../env"
    [ "$FAIL" = run ] && exit 125
    echo new > open-webui ;;
esac
"""


class DeployTest(unittest.TestCase):
    def setUp(self):
        tmp = tempfile.TemporaryDirectory()
        self.addCleanup(tmp.cleanup)
        self.tmp = Path(tmp.name)
        for name in ("bin", "state"):
            (self.tmp / name).mkdir()
        self.stub("docker", FAKE_DOCKER)
        self.old = self.tmp / "state/open-webui"
        self.old.write_text("old\n")

    def stub(self, name, text):
        path = self.tmp / "bin" / name
        path.write_text(text)
        path.chmod(0o755)

    def launch(self, script, fail=""):
        env = {
            "PATH": f"{self.tmp / 'bin'}:/usr/bin:/bin",
            "STATE": str(self.tmp / "state"),
            "FAIL": fail,
        }
        return subprocess.run(
            ["/bin/bash", str(script)], cwd=self.tmp, env=env, capture_output=True, text=True
        )

    def test_launchers_replace_or_restore(self):
        (self.tmp / ".env.openwebui").write_text(
            "MICROSOFT_CLIENT_ID=id\nMICROSOFT_CLIENT_SECRET=secret\nMICROSOFT_CLIENT_TENANT_ID=t\n"
        )
        for name in ("systemctl", "firewall-cmd", "curl", "hostname"):
            self.stub(name, "#!/bin/bash\n")
        # The setup script insists on root; drop only that check.
        shutil.copytree(ROOT / "Deploy", self.tmp / "Deploy")
        setup = (ROOT / "setup-open-webui.sh").read_text()
        (self.tmp / "setup.sh").write_text(setup.replace("$EUID -ne 0", "1 -ne 1"))
        for script in ("Deploy/deploy_open_webui.sh", "Deploy/run_webui_oidc.sh", "setup.sh"):
            for fail in ("pull", "run", "crash", ""):
                with self.subTest(script=script, fail=fail):
                    self.old.write_text("old\n")
                    result = self.launch(self.tmp / script, fail)
                    self.assertEqual(result.returncode != 0, bool(fail), result.stderr)
                    self.assertEqual(self.old.read_text(), "old\n" if fail else "new\n")
                    self.assertEqual(len(list(self.old.parent.iterdir())), 1)
                    if fail:
                        self.assertNotIn("running at", result.stdout)

    def test_oidc_values_reach_docker(self):
        (self.tmp / ".env.openwebui").write_text(
            "# comment\nMICROSOFT_CLIENT_ID=id\nMICROSOFT_CLIENT_SECRET=s=$x `y` #z\n"
            "MICROSOFT_CLIENT_TENANT_ID=tenant\nOAUTH_CLIENT_ID=\n"
            "OAUTH_SCOPES=openid email profile\nOAUTH_PROVIDER_NAME=\"Login with SSO\""
        )
        result = self.launch(ROOT / "Deploy/run_webui_oidc.sh")
        self.assertEqual(result.returncode, 0, result.stderr)
        calls = (self.tmp / "calls").read_text()
        env = (self.tmp / "env").read_text().splitlines()
        self.assertNotIn("s=$x", calls)
        for expected in (
            "OAUTH_CLIENT_ID=id",
            "OAUTH_CLIENT_SECRET=s=$x `y` #z",
            "OPENID_PROVIDER_URL=https://login.microsoftonline.com/tenant/v2.0/.well-known/openid-configuration",
            "OAUTH_SCOPES=openid email profile",
            "OAUTH_PROVIDER_NAME=Login with SSO",
        ):
            self.assertIn(expected, env)
            self.assertIn(f"-e {expected.split('=')[0]} ", calls)


if __name__ == "__main__":
    unittest.main()
