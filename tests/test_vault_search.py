import sys
import tempfile
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parents[1] / "scripts"))

import vault_search  # noqa: E402


def test_plain_folder_indexes_markdown():
    with tempfile.TemporaryDirectory() as tmp:
        root = Path(tmp)
        (root / "README.md").write_text("hello", encoding="utf-8")
        names = [p.name for p in vault_search.iter_markdown(root)]
        assert names == ["README.md"], names


def test_standard_vault_uses_known_roots_only():
    with tempfile.TemporaryDirectory() as tmp:
        root = Path(tmp)
        (root / "raw").mkdir()
        (root / "raw" / "note.md").write_text("hello", encoding="utf-8")
        (root / "outside.md").write_text("skip", encoding="utf-8")
        names = [p.name for p in vault_search.iter_markdown(root)]
        assert names == ["note.md"], names


def test_synced_vault_index_goes_to_local_cache(monkeypatch):
    monkeypatch.delenv("VAULT_SEARCH_DB", raising=False)
    monkeypatch.setattr(vault_search, "_DB_OVERRIDE", None)
    synced = Path.home() / "Library" / "Mobile Documents" / "iCloud~md~obsidian" / "Documents" / "V"
    db = vault_search.db_path_for(synced)
    assert "Mobile Documents" not in str(db)
    assert str(db).startswith(str(vault_search.CACHE_DIR))


def test_configure_roots_synonyms_and_db(tmp_path, monkeypatch):
    for name in ("ROOTS", "SYNONYM_GROUPS", "_DB_OVERRIDE"):
        monkeypatch.setattr(vault_search, name, getattr(vault_search, name))
    (tmp_path / "notes").mkdir()
    (tmp_path / "notes" / "a.md").write_text("แผนงานไตรมาสหน้า roadmap", encoding="utf-8")
    (tmp_path / "skip.md").write_text("roadmap", encoding="utf-8")
    syn = tmp_path / "syn.json"
    syn.write_text('[["แผนงาน", "roadmap", "plan"]]', encoding="utf-8")
    db = tmp_path / "cache" / "index.db"

    vault_search.configure(roots="notes", synonyms_file=str(syn), db=str(db))

    assert [p.name for p in vault_search.iter_markdown(tmp_path)] == ["a.md"]
    hits = vault_search.search("plan", tmp_path, limit=5)
    assert hits and hits[0]["path"].endswith("a.md"), hits
    assert db.exists() and not (tmp_path / ".system").exists()
