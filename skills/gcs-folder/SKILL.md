---
name: gcs-folder
description: "Work with a Google Cloud Storage folder (gs://bucket/folder): list its folder structure as a tree or JSON, and upload local files, folders, figures or Zarr stores to it. Existing objects are never replaced unless asked, and nothing is ever deleted. Listing public buckets needs no credentials; private buckets and every upload need Google Cloud credentials. Use when the user asks what is in a bucket or Google Cloud folder, or to upload, save or share outputs to Google Cloud. Not Google Drive."
license: MIT
compatibility: "Requires Python 3.12 and uv. Uses the Google Cloud Storage API. Private buckets and uploads require Google Cloud credentials: GCLOUD_SERVICE_CREDENTIALS (the raw JSON of a service-account key, or of the authorized_user application_default_credentials.json of a personal login), GOOGLE_APPLICATION_CREDENTIALS (the path of such a file), Application Default Credentials from `gcloud auth application-default login`, or a `gcloud auth login` session with the gcloud CLI on PATH."
allowed-tools: Bash(uv run ${CLAUDE_SKILL_DIR}/scripts/list.py *)
metadata:
  catalog-group: agent-tooling
  openclaw:
    primaryEnv: GCLOUD_SERVICE_CREDENTIALS
    envVars:
      - name: GCLOUD_SERVICE_CREDENTIALS
        description: Full contents of a GCP service-account key JSON, or of the application_default_credentials.json (type authorized_user) that `gcloud auth application-default login` writes. The account needs roles/storage.objectViewer on the bucket to list and roles/storage.objectUser to upload. Prefer a service account limited to the bucket; a personal login reaches everything its account can in Google Cloud.
      - name: GOOGLE_APPLICATION_CREDENTIALS
        description: Path to a JSON file of either type with that access. Used only if GCLOUD_SERVICE_CREDENTIALS is unset.
---

# gcs-folder

`list.py` prints what is in a `gs://` folder. `upload.py` copies local files and folders into one.

## Usage

```bash
uv run ${CLAUDE_SKILL_DIR}/scripts/list.py gs://BUCKET[/FOLDER] [--depth 1] [--max-entries 1000] [--format tree|json]
uv run ${CLAUDE_SKILL_DIR}/scripts/upload.py PATH [PATH ...] --dest gs://BUCKET[/FOLDER] [--overwrite] [--dry-run] [--workers 8]
```

### Arguments: list.py
- `uri` — the folder: `gs://bucket` or `gs://bucket/folder`.
- `--depth` — folder levels to show. Default 1, the direct contents.
- `--max-entries` — stop after this many entries. Default 1000; stderr says when the list was cut.
- `--format` — `tree` (default) or `json`.

### Arguments: upload.py
- `paths` — local files or folders. A Zarr store is a folder.
- `--dest` — destination folder. Each path keeps its own name inside it: `out.zarr` with `--dest gs://b/x` becomes `gs://b/x/out.zarr`. Folders are created as needed.
- `--overwrite` — replace objects that already exist.
- `--dry-run` — run every check and print the destinations without sending anything.
- `--workers` — parallel uploads. Default 8.

### Output
- `list.py` stdout, `tree`: the folder, then indented entries; folders end in `/`, files show size and last-modified date. `json`: a list of `{type, uri, level}` with `type` `folder`, `zarr` or `file`; files also have `size` (bytes) and `updated` (UTC).
- `upload.py` stdout: one `gs://` URI per given path. stderr: files, size, and how many objects are replaced.

### Notes
- Before an upload, tell the user the exact destination and get their go-ahead, unless they named it themselves. An upload is visible to everyone who can read the bucket, and some buckets are public (any with "public" in its name, and `gs://africa-forecasting-data`).
- Never upload licensed or private data (KMSA WRF, raw ECMWF 0.4° fields) to a public bucket, and never upload a folder that holds keys or credentials: hidden files are uploaded too.
- A `.zarr` store counts as one entry in a listing and is not opened; pass its own URI to see inside.
- Without `--overwrite`, one existing object stops the whole upload before anything is sent. Ask the user before adding `--overwrite`.
- A Zarr store is only overwritten by one that replaces every object in it, so two stores never mix. Its root metadata is uploaded last, so a new store opens only once it is complete.
- Nothing is deleted and no permissions are changed. A folder holding a symbolic link is refused.
- Never print a credential value.

### Errors
- Exit 1 — no credentials, an unusable credential JSON, an expired or revoked login, or access denied (the message lists the ways to authenticate); bucket or folder not found; objects already there; a transport failure (an interrupted upload says how many files went up, and `--overwrite` completes it).
- Exit 2 — not a `gs://` path; a file given to `list.py`; a local path that is missing, empty, a drive root, or holds a symbolic link; two paths with the same name; an out-of-range number.

### Example
```bash
uv run ${CLAUDE_SKILL_DIR}/scripts/list.py gs://africa-forecasting-data --depth 2 --max-entries 50
uv run ${CLAUDE_SKILL_DIR}/scripts/upload.py onset.png onset.zarr --dest gs://my-bucket/briefings/2026-11-30 --dry-run
```
The first needs no credentials. The second checks the destination and prints `gs://my-bucket/briefings/2026-11-30/onset.png` and `.../onset.zarr`; run it again without `--dry-run` to upload.
