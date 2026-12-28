"""
upload_and_add_to_collection.py

🚚✨ Bulk uploader for Open WebUI with full crash-resume superpowers.

- Uploads every file in a directory to Open WebUI via API.
- Adds each file to a specified collection (knowledge base).
- Tracks all progress in JSON lines, by source path + content and by collection, so you can stop, rage quit, or get rate-limited,
  and just re-run it later without duplicating anything.
- Throttles requests so you don't DDoS your own server or get yourself shadowbanned.
- Handles tens of thousands of files like a boss.

HOW TO USE:
1. Set environment variables OPENWEBUI_API_TOKEN, OPENWEBUI_KNOWLEDGE_ID, and OPENWEBUI_UPLOAD_DIR.
2. Run the script. If it borks, run it again. It'll pick up where it left off.

If you're reading this in the far future: yes, you really did upload 24,000+ files one by one, and you survived.

# Code by Me, vibes by caffeine.
"""

import hashlib
import json
import os
import time
from pathlib import Path

import requests

# ========== CONFIG ==========
token = os.environ.get("OPENWEBUI_API_TOKEN")
knowledge_id = os.environ.get("OPENWEBUI_KNOWLEDGE_ID", "")
directory_path = os.environ.get("OPENWEBUI_UPLOAD_DIR", "")
uploads_path = "uploads.jsonl"  # [source path, sha256, file id]
memberships_path = "memberships.jsonl"  # [collection id, file id]
legacy_uploads_path = "uploaded.txt"  # old format: "filename" or "filename<TAB>file_id"
throttle_seconds = 1  # Pause between uploads (be kind to server!)


def upload_file(token, filename, content):
    url = "http://localhost:3000/api/v1/files/"
    headers = {"Authorization": f"Bearer {token}", "Accept": "application/json"}
    # Wait for processing: the server rejects adding an unprocessed file to a collection.
    params = {"process_in_background": "false"}
    response = requests.post(
        url,
        headers=headers,
        params=params,
        files={"file": (filename, content)},
        timeout=300,
    )
    response.raise_for_status()
    result = response.json()
    if not isinstance(result, dict) or not result.get("id"):
        raise ValueError("upload response has no file id")
    return result["id"]


def add_file_to_knowledge(token, knowledge_id, file_id):
    url = f"http://localhost:3000/api/v1/knowledge/{knowledge_id}/file/add"
    headers = {"Authorization": f"Bearer {token}", "Content-Type": "application/json"}
    data = {"file_id": file_id}
    response = requests.post(url, headers=headers, json=data, timeout=30)
    # An earlier add that timed out here may have finished on the server.
    if response.status_code == 400 and "Duplicate content" in response.text:
        if file_id in collection_file_ids(token, knowledge_id):
            return
    response.raise_for_status()
    result = response.json()
    if not isinstance(result, dict) or result.get("id") != knowledge_id:
        raise ValueError("response does not confirm the collection was updated")


def collection_file_ids(token, knowledge_id, filename=None):
    """Ids of the files in the collection, optionally only those with this name."""
    url = f"http://localhost:3000/api/v1/knowledge/{knowledge_id}/files"
    headers = {"Authorization": f"Bearer {token}", "Accept": "application/json"}
    ids, seen, page = [], 0, 1
    while True:
        params = {"page": page, "order_by": "created_at", "direction": "asc"}
        if filename:
            params["query"] = filename
        response = requests.get(url, headers=headers, params=params, timeout=30)
        response.raise_for_status()
        result = response.json()
        items = result["items"]
        ids += [i["id"] for i in items if filename in (None, i["filename"])]
        seen += len(items)
        if not items or seen >= result["total"]:
            return ids
        page += 1


def has_content(token, file_id, content):
    url = f"http://localhost:3000/api/v1/files/{file_id}/content"
    headers = {"Authorization": f"Bearer {token}"}
    response = requests.get(url, headers=headers, timeout=300)
    if response.status_code == 404:
        return False
    response.raise_for_status()
    return response.content == content


def load_progress(file_path):
    if Path(file_path).exists():
        with open(file_path, "r", encoding="utf-8") as f:
            return [json.loads(line) for line in f if line.strip()]
    return []


def save_progress(file_path, *record):
    with open(file_path, "a", encoding="utf-8") as f:
        f.write(json.dumps(record) + "\n")


def load_legacy_uploads(file_path):
    if not Path(file_path).exists():
        return {}
    lines = Path(file_path).read_text(encoding="utf-8").splitlines()
    return {
        name: file_id
        for name, _, file_id in (line.strip().partition("\t") for line in lines)
        if name
    }


# === MAIN ===
for var_name, var_val in [("OPENWEBUI_API_TOKEN", token), ("OPENWEBUI_KNOWLEDGE_ID", knowledge_id), ("OPENWEBUI_UPLOAD_DIR", directory_path)]:
    if not var_val:
        raise SystemExit(f"ERROR: Required environment variable {var_name} is not set.")

if not Path(directory_path).is_dir():
    raise ValueError(f"The directory {directory_path} does not exist")

# Load progress so far
uploads = {(path, digest): file_id for path, digest, file_id in load_progress(uploads_path)}
memberships = {tuple(record) for record in load_progress(memberships_path)}
legacy_uploads = load_legacy_uploads(legacy_uploads_path)
failures = 0

for filename in os.listdir(directory_path):
    file_path = Path(directory_path).resolve() / filename
    if not file_path.is_file():
        print(f"Skipping {file_path}, not a file.")
        continue

    try:
        content = file_path.read_bytes()
        source = (str(file_path.resolve()), hashlib.sha256(content).hexdigest())
        file_id = uploads.get(source)

        if not file_id and filename in legacy_uploads:
            # The old record has no path or digest, so match it by the server's copy.
            members = collection_file_ids(token, knowledge_id, filename)
            candidates = dict.fromkeys([legacy_uploads[filename], *members])
            file_id = next(
                (c for c in candidates if c and has_content(token, c, content)), None
            )
            if file_id:
                save_progress(uploads_path, *source, file_id)
                if file_id in members and (knowledge_id, file_id) not in memberships:
                    save_progress(memberships_path, knowledge_id, file_id)
                    memberships.add((knowledge_id, file_id))

        if not file_id:
            print(f"Uploading {file_path}...")
            file_id = upload_file(token, filename, content)
            # Save the id before adding, so an interrupted add resumes without re-uploading
            save_progress(uploads_path, *source, file_id)
            print(f"Uploaded {filename}: {file_id}")
    except Exception as e:
        print(f"Error uploading {filename}: {e}")
        failures += 1
        continue  # move on

    if (knowledge_id, file_id) in memberships:
        print(f"Already in collection: {filename}, skipping.")
        continue

    try:
        add_file_to_knowledge(token, knowledge_id, file_id)
        print(f"Added to collection: {file_id}")
    except Exception as e:
        print(f"Error adding {file_id} to collection: {e}")
        failures += 1
        continue

    save_progress(memberships_path, knowledge_id, file_id)
    memberships.add((knowledge_id, file_id))

    time.sleep(throttle_seconds)  # Respectful pause

if failures:
    raise SystemExit(f"❌ {failures} file(s) failed. Re-run to retry.")

print("✅ Done! Safe to re-run if anything borks.")
