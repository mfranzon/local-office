import asyncio
import os
import shutil

import pytest

from app import db as dbmod
from app import ingest, sources, wiki


@pytest.fixture
def env(tmp_path, monkeypatch):
    monkeypatch.setattr(dbmod, "DATA_DIR", tmp_path)
    monkeypatch.setattr(ingest, "FILES", tmp_path / "files")
    monkeypatch.setattr(ingest, "PAGES", tmp_path / "pages")
    monkeypatch.setattr(ingest, "enqueue", lambda doc_id: None)   # no models in tests
    (tmp_path / "files").mkdir()
    dbmod.init()
    return tmp_path


@pytest.fixture(autouse=True)
def no_models(monkeypatch):
    async def index_page(*_): pass
    monkeypatch.setattr(ingest, "_index_page", index_page)
    monkeypatch.setattr(wiki, "enqueue", lambda doc_id: None)


def read(doc_id):
    asyncio.run(ingest.process(doc_id))


def page_texts(doc_id):
    with dbmod.db() as conn:
        return [r[0] for r in conn.execute("SELECT text FROM pages WHERE doc_id=? ORDER BY n", (doc_id,))]


def folder(env, **files):
    root = env / "Clienti"
    root.mkdir()
    for name, text in files.items():
        (root / f"{name}.txt").write_text(text)
    sid = sources.create("Clienti", {"path": str(root)})
    return root, sid, lambda: sources.sync_folder(sources.get(dbmod._connect(), sid))


def names():
    with dbmod.db() as conn:
        return {r[0] for r in conn.execute("SELECT source_key FROM documents")}


def test_folder_sync_adds_updates_and_removes(env):
    root = env / "Clienti"
    (root / "2026").mkdir(parents=True)
    (root / "2026" / "offerta.txt").write_text("Offerta per Acme")
    (root / "note.md").write_text("Note")
    (root / ".hidden.txt").write_text("skip")
    (root / "~$lock.docx").write_text("skip")            # Office lock file
    (root / "photo.raw").write_text("unsupported")
    sid = sources.create("Clienti", {"path": str(root)})
    src = lambda: sources.get(dbmod._connect(), sid)

    assert sources.sync_folder(src()) == {"added": 2, "changed": 0, "removed": 0, "skipped": {}, "cited": []}
    assert sources.sync_folder(src())["added"] == 0                     # nothing new the second time
    (root / "note.md").write_text("Note aggiornate")
    os.utime(root / "note.md", (1e9, 1e9))
    (root / "2026" / "offerta.txt").unlink()
    assert sources.sync_folder(src()) == {"added": 0, "changed": 1, "removed": 1, "skipped": {}, "cited": []}
    with dbmod.db() as conn:
        [(doc_id, key)] = conn.execute("SELECT id, source_key FROM documents").fetchall()
    assert key == "note.md"
    read(doc_id)
    assert ingest.file_path(doc_id, ".md").read_text() == "Note aggiornate"
    assert page_texts(doc_id) == ["Note aggiornate"]


def test_missing_folder_is_an_error_not_a_wipe(env):
    sid = sources.create("USB", {"path": str(env / "gone")})
    with pytest.raises(RuntimeError, match="folder not found"):
        sources.sync_folder(sources.get(dbmod._connect(), sid))


def test_one_unreadable_file_does_not_stop_the_sync(env, monkeypatch):
    root, sid, sync = folder(env, a="A", b="B", c="C")
    sync()
    (root / "a.txt").write_text("A2")
    os.utime(root / "a.txt", (1e9, 1e9))
    (root / "b.txt").unlink()
    (root / "d.txt").write_text("D")
    (root / "e.txt").write_text("E")
    copyfile, locked = shutil.copyfile, {"a.txt", "d.txt"}

    def copy(src, dst):
        if src.name in locked:
            dst.write_text("half")
            raise PermissionError(13, "Permission denied", str(src))
        return copyfile(src, dst)
    monkeypatch.setattr(shutil, "copyfile", copy)

    asyncio.run(sources.sync(sid))
    assert names() == {"a.txt", "c.txt", "e.txt"}
    [src] = sources.listing()
    assert (src["status"], src["skipped"]) == ("idle", 2)
    assert src["error"] == "a.txt: Permission denied\nd.txt: Permission denied"
    assert len(list(ingest.FILES.iterdir())) == 3            # no half-copied files left behind

    locked.clear()                                           # the next sync picks them up
    asyncio.run(sources.sync(sid))
    [src] = sources.listing()
    assert names() == {"a.txt", "c.txt", "d.txt", "e.txt"} and (src["skipped"], src["error"]) == (0, None)


def test_documents_in_an_unreadable_folder_are_kept(env, monkeypatch):
    root, _, sync = folder(env, a="A")
    (root / "sub" / "deep").mkdir(parents=True)
    (root / "sub" / "deep" / "b.txt").write_text("B")
    sync()
    scandir = os.scandir

    def deny(path):
        if os.fspath(path) == str(root / "sub"):
            raise PermissionError(13, "Permission denied", str(path))
        return scandir(path)
    monkeypatch.setattr(os, "scandir", deny)
    result = sync()
    assert result["removed"] == 0 and result["skipped"] == {"sub": "Permission denied"}
    assert names() == {"a.txt", "sub/deep/b.txt"}


def during_first_page(monkeypatch, action):
    """Runs action once, while the document's first page is being indexed. Returns the pages indexed."""
    indexed = []

    async def index_page(doc_id, name, n, text):
        indexed.append(text[:3])
        if len(indexed) == 1:
            action(doc_id)
    monkeypatch.setattr(ingest, "_index_page", index_page)
    return indexed


def test_file_changed_while_being_read_is_read_again_once(env, monkeypatch):
    root, _, sync = folder(env, a="old" * 3000)              # three pages
    sync()
    [doc_id] = [p.stem for p in ingest.FILES.iterdir()]
    wiki_runs = []
    monkeypatch.setattr(wiki, "enqueue", wiki_runs.append)

    def change(_):
        (root / "a.txt").write_text("new")
        os.utime(root / "a.txt", (1e9, 1e9))
        assert sync()["changed"] == 1
        assert ingest.file_path(doc_id, ".txt").read_text().startswith("old")   # not swapped under the reader
    indexed = during_first_page(monkeypatch, change)
    read(doc_id)
    assert ingest._status(doc_id) == "queued" and wiki_runs == []
    read(doc_id)
    read(doc_id)                                             # queued twice: nothing left to do
    assert indexed == ["old", "new"] and wiki_runs == [doc_id]
    assert ingest._status(doc_id) == "ready" and page_texts(doc_id) == ["new"]


def test_document_deleted_while_being_read_leaves_nothing_behind(env, monkeypatch):
    doc_id = ingest.add("a.txt", ".txt", data=b"x" * 9000)

    def delete(_):
        with dbmod.db() as conn:
            ingest.remove(conn, [doc_id])
        (ingest.PAGES / doc_id).mkdir(parents=True)          # a page image saved just after the delete
    indexed = during_first_page(monkeypatch, delete)
    read(doc_id)
    assert len(indexed) == 1
    assert not (ingest.PAGES / doc_id).exists() and not list(ingest.FILES.iterdir())


def test_failed_and_interrupted_documents(env, monkeypatch):
    bad = ingest.add("bad.pdf", ".pdf", data=b"not a pdf")
    read(bad)
    assert ingest._status(bad) == "error"
    cut = ingest.add("cut.txt", ".txt", data=b"text")
    with dbmod.db() as conn:
        conn.execute("UPDATE documents SET status='processing' WHERE id=?", (cut,))
    queued = []
    monkeypatch.setattr(ingest, "enqueue", queued.append)
    ingest.resume_pending()
    assert queued == [cut]
    read(cut)
    assert ingest._status(cut) == "ready"
