"""
Backup + Log Pending Users + Promote (with email domain check)
python promote_users.py /app/backend/data/webui.db
python promote_users.py /data/docker/volumes/open-webui/_data/webui.db
"""

import os
import sqlite3
import sys
import tempfile
from contextlib import closing
from datetime import datetime
from pathlib import Path


def backup_db(db_path):
    timestamp = datetime.now().strftime("%Y%m%d-%H%M%S")
    source_path = Path(db_path)
    fd, backup_path = tempfile.mkstemp(
        prefix=f"{source_path.name}.bak.{timestamp}.", dir=source_path.parent
    )
    os.close(fd)
    try:
        # A plain file copy would miss commits still in the write-ahead log.
        with (
            closing(sqlite3.connect(db_path)) as source,
            closing(sqlite3.connect(backup_path)) as dest,
        ):
            source.backup(dest)
    except BaseException:
        Path(backup_path).unlink(missing_ok=True)
        raise
    print(f"🗂️  Backup created: {backup_path}")
    return backup_path


def promote_pending_users(db_path):
    if not Path(db_path).exists():
        print(f"❌ Database file not found: {db_path}")
        return

    try:
        backup_db(db_path)
    except (sqlite3.Error, OSError) as e:
        raise SystemExit(f"❌ Backup failed, no users promoted: {e}")

    conn = sqlite3.connect(db_path)
    cursor = conn.cursor()

    # Verify table exists
    cursor.execute("SELECT name FROM sqlite_master WHERE type='table' AND name='user'")
    if not cursor.fetchone():
        print("❌ Table 'user' not found.")
        conn.close()
        return

    try:
        cursor.execute("SELECT id, name, email FROM user WHERE ROLE = 'pending'")
        pending_users = cursor.fetchall()
    except sqlite3.OperationalError as e:
        print(f"❌ Query failed: {e}")
        conn.close()
        return

    if not pending_users:
        print("ℹ️ No users with ROLE='pending' to update.")
        conn.close()
        return

    promoted = []
    skipped = []

    for user_id, name, email in pending_users:
        changed = 0
        if email and email.endswith("@your-domain.com"):
            # Role and email are rechecked in case the row changed since the SELECT.
            changed = cursor.execute(
                "UPDATE user SET ROLE = 'user' "
                "WHERE id = ? AND ROLE = 'pending' AND email = ?",
                (user_id, email),
            ).rowcount
        (promoted if changed else skipped).append((name, email))

    conn.commit()
    conn.close()

    print(f"\n✅ Promoted {len(promoted)} user(s):")
    for name, email in promoted:
        print(f" - {name} ({email})")

    print(f"\n❌ Skipped {len(skipped)} user(s):")
    for name, email in skipped:
        print(f" - {name} ({email})")


if __name__ == "__main__":
    if len(sys.argv) != 2:
        print("Usage: python promote_users.py <path_to_db>")
    else:
        promote_pending_users(sys.argv[1])
