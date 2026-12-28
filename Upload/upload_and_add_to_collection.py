"""
upload_and_add_to_collection.py

🚚✨ Bulk uploader for Open WebUI with full crash-resume superpowers.

- Uploads every file in a directory to Open WebUI via API.
- Adds each file to a specified collection (knowledge base).
- Tracks all progress in plain text so you can stop, rage quit, or get rate-limited,
  and just re-run it later without duplicating anything.
- Throttles requests so you don't DDoS your own server or get yourself shadowbanned.
- Handles tens of thousands of files like a boss.

HOW TO USE:
1. Set environment variables OPENWEBUI_API_TOKEN, OPENWEBUI_KNOWLEDGE_ID, and OPENWEBUI_UPLOAD_DIR.
2. Run the script. If it borks, run it again. It'll pick up where it left off.

If you're reading this in the far future: yes, you really did upload 24,000+ files one by one, and you survived.

# Code by Me, vibes by caffeine.
"""

import os
import time
from pathlib import Path

import requests

# ========== CONFIG ==========
token = os.environ.get("OPENWEBUI_API_TOKEN")
knowledge_id = os.environ.get("OPENWEBUI_KNOWLEDGE_ID", "")
directory_path = os.environ.get("OPENWEBUI_UPLOAD_DIR", "")
uploaded_file_ids_path = "uploaded.txt"
added_to_collection_path = "added_to_collection.txt"
throttle_seconds = 1  # Pause between uploads (be kind to server!)


def upload_file(token, file_path):
    url = "http://localhost:3000/api/v1/files/"
    headers = {"Authorization": f"Bearer {token}", "Accept": "application/json"}
    # Wait for processing: the server rejects adding an unprocessed file to a collection.
    params = {"process_in_background": "false"}
    with open(file_path, "rb") as f:
        response = requests.post(
            url, headers=headers, params=params, files={"file": f}, timeout=300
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
    response.raise_for_status()
    result = response.json()
    if not isinstance(result, dict) or result.get("id") != knowledge_id:
        raise ValueError("response does not confirm the collection was updated")


def load_progress(file_path):
    if Path(file_path).exists():
        with open(file_path, "r", encoding="utf-8") as f:
            return set(line.strip() for line in f if line.strip())
    return set()


def save_progress(file_path, item):
    with open(file_path, "a", encoding="utf-8") as f:
        f.write(str(item) + "\n")


# === MAIN ===
for var_name, var_val in [("OPENWEBUI_API_TOKEN", token), ("OPENWEBUI_KNOWLEDGE_ID", knowledge_id), ("OPENWEBUI_UPLOAD_DIR", directory_path)]:
    if not var_val:
        raise SystemExit(f"ERROR: Required environment variable {var_name} is not set.")

if not Path(directory_path).is_dir():
    raise ValueError(f"The directory {directory_path} does not exist")

# Load progress so far
# Lines are "filename<TAB>file_id"; older lines have only the filename.
uploaded_files = {
    name: file_id
    for name, _, file_id in (
        line.partition("\t") for line in load_progress(uploaded_file_ids_path)
    )
}
added_file_ids = load_progress(added_to_collection_path)  # stores file ids
failures = 0

for filename in os.listdir(directory_path):
    file_path = Path(directory_path) / filename
    if not Path(file_path).is_file():
        print(f"Skipping {file_path}, not a file.")
        continue
    if filename in uploaded_files:
        file_id = uploaded_files[filename]
        if not file_id or file_id in added_file_ids:
            print(f"Already uploaded {filename}, skipping.")
            continue
        print(f"Already uploaded {filename}, retrying add to collection.")
    else:
        print(f"Uploading {file_path}...")
        try:
            file_id = upload_file(token, file_path)
        except Exception as e:
            print(f"Error uploading {filename}: {e}")
            failures += 1
            continue  # move on
        print(f"Uploaded {filename}: {file_id}")

        # Track the id too, so a failed add can be retried without re-uploading
        save_progress(uploaded_file_ids_path, f"{filename}\t{file_id}")

    try:
        add_file_to_knowledge(token, knowledge_id, file_id)
        print(f"Added to collection: {file_id}")
    except Exception as e:
        print(f"Error adding {file_id} to collection: {e}")
        failures += 1
        continue

    save_progress(added_to_collection_path, file_id)  # Track added file_id

    time.sleep(throttle_seconds)  # Respectful pause

if failures:
    raise SystemExit(f"❌ {failures} file(s) failed. Re-run to retry.")

print("✅ Done! Safe to re-run if anything borks.")
