"""The raw-layer manifest: one entry per source (source, URL, time, records, files, checksum).

Re-running an extractor replaces its entry, so the manifest never holds duplicates.
"""
import hashlib
import json
from pathlib import Path


def sha256_of(path):
    digest = hashlib.sha256()
    with open(path, "rb") as fh:
        for chunk in iter(lambda: fh.read(1 << 20), b""):
            digest.update(chunk)
    return digest.hexdigest()


def read_manifest(raw_dir):
    path = Path(raw_dir) / "manifest.json"
    if not path.exists():
        return []
    return json.loads(path.read_text(encoding="utf-8"))


def get_entry(raw_dir, source):
    return next((m for m in read_manifest(raw_dir) if m["source"] == source), None)


def write_entry(raw_dir, entry):
    """Insert or replace the manifest entry of one source."""
    path = Path(raw_dir) / "manifest.json"
    manifest = [m for m in read_manifest(raw_dir) if m["source"] != entry["source"]]
    manifest.append(entry)
    manifest.sort(key=lambda m: m["source"])
    path.write_text(json.dumps(manifest, indent=2), encoding="utf-8")
