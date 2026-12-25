"""Connected sources: local folders, kept in sync with the documents (read-only).

Folders are scanned for supported files: new files are added, changed ones read again, deleted ones removed.
Each folder syncs every few minutes and on demand.
"""
import asyncio
import json
import logging
import os
import stat
from collections.abc import Callable
from pathlib import Path, PurePosixPath

from . import ingest, wiki
from .db import db

log = logging.getLogger(__name__)

INTERVAL = 5 * 60
MAX_FILE_MB = 200
HIDDEN = (".", "~$")          # "~$": Office lock files
pick_folder: Callable[[], str | None] | None = None   # set by the desktop app: the native folder dialog
_locks: dict[int, asyncio.Lock] = {}


def get(conn, source_id: int) -> dict | None:
    row = conn.execute("SELECT * FROM sources WHERE id=?", (source_id,)).fetchone()
    return {**dict(row), "config": json.loads(row["config"])} if row else None


def listing() -> list[dict]:
    with db() as conn:
        rows = conn.execute("""SELECT s.*, (SELECT COUNT(*) FROM documents d WHERE d.source_id = s.id) AS doc_count
                               FROM sources s ORDER BY s.created_at""")
        return [{**dict(r), "config": json.loads(r["config"])} for r in rows]


def create(name: str, config: dict) -> int:
    with db() as conn:
        return conn.execute("INSERT INTO sources(kind, name, config) VALUES ('folder',?,?)",
                            (name, json.dumps(config))).lastrowid


def delete(source_id: int) -> list[int]:
    """Removes the source and the documents it brought in. Returns the wiki entities they cited."""
    with db() as conn:
        ids = [r[0] for r in conn.execute("SELECT id FROM documents WHERE source_id=?", (source_id,))]
        cited = ingest.remove(conn, ids)
        conn.execute("DELETE FROM sources WHERE id=?", (source_id,))
    return cited


# --- folders ---

def scan(root: Path) -> tuple[dict[str, tuple[Path, float]], dict[str, str]]:
    """Supported files under root by relative path, skipping hidden files and folders (e.g. .git, .DS_Store).
    Also returns the files and folders that couldn't be read, with the reason."""
    files, unreadable = {}, {}

    def folder_failed(e: OSError):
        if Path(e.filename) == root:
            raise e
        unreadable[Path(e.filename).relative_to(root).as_posix()] = _reason(e)

    for folder, subfolders, names in os.walk(root, onerror=folder_failed):
        subfolders[:] = [d for d in subfolders if not d.startswith(HIDDEN)]
        for name in names:
            p = Path(folder, name)
            if name.startswith(HIDDEN) or p.suffix.lower() not in ingest.SUPPORTED:
                continue
            rel = p.relative_to(root).as_posix()
            try:
                st = p.stat()
            except FileNotFoundError:   # just deleted, or a broken link
                continue
            except OSError as e:
                unreadable[rel] = _reason(e)
                continue
            if stat.S_ISREG(st.st_mode) and st.st_size <= MAX_FILE_MB * 2**20:
                files[rel] = (p, st.st_mtime)
    return files, unreadable


def _reason(e: OSError) -> str:
    return e.strerror or str(e)


def sync_folder(src: dict) -> dict:
    root = Path(src["config"]["path"])
    if not root.is_dir():
        raise RuntimeError("folder not found (moved, renamed or on a disconnected drive)")
    files, unreadable = scan(root)
    with db() as conn:
        known = {r["source_key"]: (r["id"], r["ext"], r["source_mtime"]) for r in conn.execute(
            "SELECT id, ext, source_key, source_mtime FROM documents WHERE source_id=?", (src["id"],))}
    # What can't be read isn't gone: keep those documents, and everything under an unreadable folder.
    gone = [doc_id for rel, (doc_id, _, _) in known.items() if rel not in files
            and not any(p in unreadable for p in (rel, *(d.as_posix() for d in PurePosixPath(rel).parents)))]
    added = changed = 0
    for rel, (path, mtime) in files.items():
        try:
            if rel not in known:
                ingest.add(path.name, path.suffix.lower(), src=path, source_id=src["id"], source_key=rel, mtime=mtime)
                added += 1
            elif known[rel][2] != mtime:
                ingest.replace(known[rel][0], known[rel][1], path, mtime)
                changed += 1
        except OSError as e:   # locked, no permission, not downloaded from the cloud...: the next sync tries again
            log.warning("sync of source %s skipped a file: %s", src["id"], e)
            unreadable[rel] = _reason(e)
    cited = []
    if gone:
        with db() as conn:
            cited = ingest.remove(conn, gone)
    return {"added": added, "changed": changed, "removed": len(gone), "skipped": unreadable, "cited": cited}


# --- scheduling ---

async def sync(source_id: int):
    lock = _locks.setdefault(source_id, asyncio.Lock())
    if lock.locked():
        return
    async with lock:
        with db() as conn:
            src = get(conn, source_id)
            if src is None:
                return
            conn.execute("UPDATE sources SET status='syncing', error=NULL WHERE id=?", (source_id,))
        try:
            result = await asyncio.to_thread(sync_folder, src)
        except Exception as e:
            log.warning("sync of source %s failed: %s", source_id, e)
            with db() as conn:
                conn.execute("UPDATE sources SET status='error', error=?, skipped=0, last_sync=datetime('now') WHERE id=?",
                             (str(e)[:300], source_id))
            return
        skipped = result["skipped"]
        details = "\n".join(f"{rel}: {reason}" for rel, reason in sorted(skipped.items())[:10]) or None
        with db() as conn:
            conn.execute("UPDATE sources SET status='idle', error=?, skipped=?, last_sync=datetime('now') WHERE id=?",
                         (details, len(skipped), source_id))
        if result["cited"]:
            await wiki.refresh_summaries(result["cited"])


async def worker():
    while True:
        with db() as conn:
            due = [r["id"] for r in conn.execute("SELECT id, last_sync FROM sources") if r["last_sync"] is None or
                   conn.execute("SELECT (julianday('now') - julianday(?)) * 86400 > ?",
                                (r["last_sync"], INTERVAL)).fetchone()[0]]
        for source_id in due:
            await sync(source_id)
        await asyncio.sleep(30)
