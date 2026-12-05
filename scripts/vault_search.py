#!/usr/bin/env python3
"""vault_search.py — local-first SQLite hybrid note search (FTS5 + trigram + RRF).

Public, path-sanitised copy of a real Obsidian vault search module. Indexes only
Markdown files under ``raw/``, ``archive/Daily/``, ``wiki/`` and a projects folder
into ``.system/runtime/vault_search/index.db`` (WAL mode). Source notes are opened
read-only; they are never modified. Pass ``--vault`` to point at your own vault.

- Incremental: a file is re-read only when its mtime or size changed.
- Skips ``*.sync-conflict*`` files and any hidden (dot) folder.
- English + Thai via FTS5; when FTS5 finds nothing (contiguous Thai text has no
  word boundaries for the unicode61 tokenizer) it falls back to the trigram index
  then a LIKE scan.
- Three channels (exact, fuzzy title/heading, synonyms) fused with Reciprocal
  Rank Fusion for sub-0.1 s search on a personal vault, no vector DB required.

CLI
    python scripts/vault_search.py คำค้น --limit 10 --vault .
    python scripts/vault_search.py --index-only --vault .   # build / update only
    python scripts/vault_search.py --rebuild --vault .      # drop and rebuild
    python scripts/vault_search.py portfolio --json --vault .  # machine readable

Only the Python standard library (sqlite3) is used — no AI models, no heavy deps.
"""
from __future__ import annotations

import argparse
import difflib
import hashlib
import json
import os
import re
import sqlite3
import sys
import time
from pathlib import Path, PurePosixPath

ROOTS = ("raw", "archive/Daily", "wiki", "งานที่ทำอยู่")
DB_REL = Path(".system") / "runtime" / "vault_search" / "index.db"
# Folders synced by iCloud/Dropbox/OneDrive/Google Drive must not hold a live
# SQLite WAL database (sync clients copy -wal/-shm files mid-write and corrupt
# it), so for those vaults the index goes to a local cache instead.
SYNCED_MARKERS = ("Mobile Documents", "CloudStorage", "Dropbox", "OneDrive", "Google Drive")
CACHE_DIR = Path.home() / ".cache" / "vault_search"
_DB_OVERRIDE: Path | None = None
SYNC_CONFLICT_MARK = ".sync-conflict"
THAI_RE = re.compile(r"[\u0e00-\u0e7f]")

# Channel 3: bilingual Thai/English synonyms for the vault's main work areas.
SYNONYM_GROUPS = (
    ("ขดลวด-เยื้องศูนย์", "ขดลวดเยื้องศูนย์", "coil-misalignment",
     "coil misalignment", "misalignment", "eccentricity", "เยื้องศูนย์"),
    ("สะพาน-ใบงาน", "สะพานใบงาน", "bridge-task", "bridge task", "aipass", "ใบงาน"),
    ("พอร์ต-หุ้น", "พอร์ตหุ้น", "portfolio-holdings", "portfolio",
     "holdings", "พอร์ตการลงทุน", "หุ้น"),
    ("รายจ่าย", "ค่าใช้จ่าย", "expense", "expenses"),
    ("ประชุม", "meeting", "meetings"),
)

RRF_K = 60
CHANNEL_WEIGHTS = (1.0, 0.85, 0.75)  # direct, synonyms, fuzzy title/heading
FUZZY_MIN_RATIO = 0.72
_TITLE_CACHE: dict[str, tuple] = {}


def _norm(text: str) -> str:
    """Casefold and drop separators so ``coil-misalignment`` == ``coil misalignment``."""
    return re.sub(r"[^\w]+", "", text.casefold())


def _bigrams(text: str) -> set[str]:
    return _grams(text, 2)


def _grams(text: str, n: int) -> set[str]:
    if len(text) < n:
        return {text}
    return {text[i:i + n] for i in range(len(text) - n + 1)}


def _synonym_expansions(query: str) -> list[str]:
    qn = _norm(query)
    if not qn:
        return []
    candidates: list[tuple[str, str]] = []
    for group in SYNONYM_GROUPS:
        norms = [_norm(term) for term in group]
        if not any(len(n) >= 2 and (n in qn or qn in n) for n in norms):
            continue
        for term in group:
            n = _norm(term)
            if n and n != qn:
                candidates.append((n, term))
    # Keep the shortest representative so one LIKE scan covers longer variants.
    candidates.sort(key=lambda item: (len(item[0]), item[0]))
    kept: list[tuple[str, str]] = []
    for n, term in candidates:
        if any(kn == n or kn in n for kn, _ in kept):
            continue
        kept.append((n, term))
    return [term for _, term in kept][:12]

SCHEMA_SQL = """
CREATE TABLE IF NOT EXISTS files(
    path  TEXT PRIMARY KEY,
    mtime REAL NOT NULL,
    size  INTEGER NOT NULL
);
CREATE TABLE IF NOT EXISTS lines(
    id     INTEGER PRIMARY KEY,
    path   TEXT NOT NULL,
    lineno INTEGER NOT NULL,
    text   TEXT NOT NULL
);
CREATE INDEX IF NOT EXISTS lines_path ON lines(path);
CREATE VIRTUAL TABLE IF NOT EXISTS fts USING fts5(
    text, content='lines', content_rowid='id', tokenize='unicode61'
);
CREATE TRIGGER IF NOT EXISTS lines_ai AFTER INSERT ON lines BEGIN
    INSERT INTO fts(rowid, text) VALUES (new.id, new.text);
END;
CREATE TRIGGER IF NOT EXISTS lines_ad AFTER DELETE ON lines BEGIN
    INSERT INTO fts(fts, rowid, text) VALUES ('delete', old.id, old.text);
END;
CREATE TRIGGER IF NOT EXISTS lines_au AFTER UPDATE ON lines BEGIN
    INSERT INTO fts(fts, rowid, text) VALUES ('delete', old.id, old.text);
    INSERT INTO fts(rowid, text) VALUES (new.id, new.text);
END;
CREATE VIRTUAL TABLE IF NOT EXISTS fts_tri USING fts5(
    text, content='lines', content_rowid='id', tokenize='trigram'
);
CREATE TRIGGER IF NOT EXISTS lines_tri_ai AFTER INSERT ON lines BEGIN
    INSERT INTO fts_tri(rowid, text) VALUES (new.id, new.text);
END;
CREATE TRIGGER IF NOT EXISTS lines_tri_ad AFTER DELETE ON lines BEGIN
    INSERT INTO fts_tri(fts_tri, rowid, text) VALUES ('delete', old.id, old.text);
END;
CREATE TRIGGER IF NOT EXISTS lines_tri_au AFTER UPDATE ON lines BEGIN
    INSERT INTO fts_tri(fts_tri, rowid, text) VALUES ('delete', old.id, old.text);
    INSERT INTO fts_tri(rowid, text) VALUES (new.id, new.text);
END;
"""


def default_vault_root() -> Path:
    """Vault root used when ``--vault`` is not given: the current directory."""
    return Path.cwd()


def db_path_for(vault: Path | str) -> Path:
    """Index location: ``--db`` / ``$VAULT_SEARCH_DB``, else inside the vault,
    else (for cloud-synced vaults) ``~/.cache/vault_search/<hash>/index.db``."""
    override = _DB_OVERRIDE or os.environ.get("VAULT_SEARCH_DB")
    if override:
        return Path(override).expanduser().resolve()
    vault = Path(vault).resolve()
    if any(marker in str(vault) for marker in SYNCED_MARKERS):
        digest = hashlib.sha1(str(vault).encode("utf-8")).hexdigest()[:12]
        return CACHE_DIR / f"{vault.name}-{digest}" / "index.db"
    return vault / DB_REL


def configure(roots=None, synonyms_file=None, db=None) -> None:
    """Override the folder roots, synonym groups and DB path (CLI or env vars)."""
    global ROOTS, SYNONYM_GROUPS, _DB_OVERRIDE
    roots = roots if roots is not None else os.environ.get("VAULT_SEARCH_ROOTS")
    if roots:
        parts = tuple(r.strip() for r in str(roots).split(",") if r.strip())
        ROOTS = () if parts in (("all",), (".",)) else parts
    synonyms_file = synonyms_file or os.environ.get("VAULT_SEARCH_SYNONYMS")
    if synonyms_file:
        groups = json.loads(Path(synonyms_file).expanduser().read_text(encoding="utf-8"))
        if not isinstance(groups, list) or not all(isinstance(g, list) for g in groups):
            raise ValueError("synonyms file must be a JSON list of lists of strings")
        SYNONYM_GROUPS = tuple(tuple(str(t) for t in g) for g in groups)
    if db:
        _DB_OVERRIDE = Path(db).expanduser().resolve()


def iter_markdown(vault: Path | str):
    """Yield every indexable .md path (hidden folders and sync-conflicts skipped)."""
    vault = Path(vault)
    bases = [vault / root for root in ROOTS if (vault / root).is_dir()]
    if not bases:  # plain folder (e.g. cloned repo): index every .md under it
        bases = [vault]
    for base in bases:
        for dirpath, dirnames, filenames in os.walk(base):
            dirnames[:] = [d for d in dirnames if not d.startswith(".")]
            for name in filenames:
                if not name.endswith(".md") or SYNC_CONFLICT_MARK in name:
                    continue
                yield Path(dirpath) / name


def connect(db_path: Path | str) -> sqlite3.Connection:
    db_path = Path(db_path)
    db_path.parent.mkdir(parents=True, exist_ok=True)
    conn = sqlite3.connect(str(db_path))
    conn.execute("PRAGMA journal_mode=WAL")
    conn.execute("PRAGMA synchronous=NORMAL")
    conn.executescript(SCHEMA_SQL)
    _backfill_trigram(conn)
    return conn


def _backfill_trigram(conn: sqlite3.Connection) -> None:
    """One-time fill for DBs indexed before the trigram table existed."""
    try:
        if not conn.execute("SELECT 1 FROM fts_tri LIMIT 1").fetchone() and conn.execute(
            "SELECT 1 FROM lines LIMIT 1"
        ).fetchone():
            conn.execute("INSERT INTO fts_tri(fts_tri) VALUES('rebuild')")
            conn.commit()
    except sqlite3.OperationalError:
        pass


def rebuild_index(vault: Path | str) -> None:
    """Delete the index files so the next connect() recreates an empty DB."""
    db = db_path_for(vault)
    for suffix in ("", "-wal", "-shm"):
        try:
            os.remove(str(db) + suffix)
        except FileNotFoundError:
            pass


def update_index(conn: sqlite3.Connection, vault: Path | str) -> dict:
    """Bring the index up to date. Returns counts of what actually changed."""
    vault = Path(vault).resolve()
    prefix = vault.as_posix().rstrip("/") + "/"
    known = {
        row[0]: (row[1], row[2])
        for row in conn.execute("SELECT path, mtime, size FROM files")
    }
    seen: set[str] = set()
    updated = removed = line_count = 0

    for path in iter_markdown(vault):
        rel = path.as_posix()
        if rel.startswith(prefix):
            rel = rel[len(prefix):]
        seen.add(rel)
        try:
            st = path.stat()
        except OSError:
            continue
        sig = (st.st_mtime, st.st_size)
        if known.get(rel) == sig:
            continue

        text = path.read_text(encoding="utf-8", errors="replace")
        rows = [
            (rel, lineno, line)
            for lineno, line in enumerate(text.splitlines(), 1)
            if line.strip()
        ]
        conn.execute("DELETE FROM lines WHERE path = ?", (rel,))
        if rows:
            conn.executemany(
                "INSERT INTO lines(path, lineno, text) VALUES (?, ?, ?)", rows
            )
        conn.execute(
            "INSERT INTO files(path, mtime, size) VALUES (?, ?, ?) "
            "ON CONFLICT(path) DO UPDATE SET mtime=excluded.mtime, size=excluded.size",
            (rel, st.st_mtime, st.st_size),
        )
        updated += 1
        line_count += len(rows)

    for rel in set(known) - seen:
        conn.execute("DELETE FROM lines WHERE path = ?", (rel,))
        conn.execute("DELETE FROM files WHERE path = ?", (rel,))
        removed += 1

    conn.commit()
    return {
        "files": len(seen),
        "updated": updated,
        "removed": removed,
        "lines": line_count,
    }


def _fts_expression(query: str) -> str | None:
    terms = [t for t in query.split() if t]
    if not terms:
        return None
    return " AND ".join('"' + t.replace('"', '""') + '"' for t in terms)


def _snippet(text: str, query: str, width: int = 50) -> str:
    flat = " ".join(text.split())
    low = flat.casefold()
    pos = low.find(query.casefold())
    needle = query
    if pos < 0:
        for term in query.split():
            pos = low.find(term.casefold())
            if pos >= 0:
                needle = term
                break
    if pos < 0:
        pos, needle = 0, ""
    start = max(0, pos - width)
    end = min(len(flat), pos + len(needle) + width)
    body = flat[start:end]
    return ("…" if start > 0 else "") + body + ("…" if end < len(flat) else "")


def _direct_hits(
    conn: sqlite3.Connection, q: str, need: int, seen_ids: set[int] | None = None
) -> list[dict]:
    """Channel 1: exact FTS5 (bm25) then substring LIKE fallback."""
    seen_ids = seen_ids if seen_ids is not None else set()
    hits: list[dict] = []

    expr = _fts_expression(q)
    if expr:
        try:
            for rid, path, lineno, text in conn.execute(
                "SELECT l.id, l.path, l.lineno, l.text "
                "FROM fts JOIN lines l ON l.id = fts.rowid "
                "WHERE fts MATCH ? ORDER BY bm25(fts) LIMIT ?",
                (expr, need),
            ):
                if rid in seen_ids:
                    continue
                seen_ids.add(rid)
                hits.append(
                    {"path": path, "line": lineno, "snippet": _snippet(text, q)}
                )
                if len(hits) >= need:
                    break
        except sqlite3.OperationalError:
            pass

    if len(hits) < need:
        tri_used = False
        if len(q) >= 3:
            tri_expr = '"' + q.replace('"', '""') + '"'
            try:
                for rid, path, lineno, text in conn.execute(
                    "SELECT l.id, l.path, l.lineno, l.text "
                    "FROM fts_tri JOIN lines l ON l.id = fts_tri.rowid "
                    "WHERE fts_tri MATCH ? ORDER BY bm25(fts_tri) LIMIT ?",
                    (tri_expr, need),
                ):
                    if rid in seen_ids:
                        continue
                    seen_ids.add(rid)
                    hits.append(
                        {"path": path, "line": lineno, "snippet": _snippet(text, q)}
                    )
                    if len(hits) >= need:
                        break
                tri_used = True
            except sqlite3.OperationalError:
                pass

        if not tri_used and len(hits) < need:
            like = f"%{q}%"
            for rid, path, lineno, text in conn.execute(
                "SELECT id, path, lineno, text FROM lines "
                "WHERE text LIKE ? ORDER BY path, lineno LIMIT ?",
                (like, need),
            ):
                if rid in seen_ids:
                    continue
                seen_ids.add(rid)
                hits.append({"path": path, "line": lineno, "snippet": _snippet(text, q)})
                if len(hits) >= need:
                    break
    return hits


def _title_candidates(conn: sqlite3.Connection) -> list[tuple[str, int, str, str, set[str], set[str]]]:
    """Filename stems and Markdown headings, cached until the index changes."""
    signature = conn.execute(
        "SELECT COUNT(*), COALESCE(MAX(mtime), 0), COALESCE(SUM(size), 0) FROM files"
    ).fetchone()
    db_key = str(conn.execute("PRAGMA database_list").fetchone()[2])
    cached = _TITLE_CACHE.get(db_key)
    if cached and cached[0] == signature:
        return cached[1]

    rows: list[tuple[str, int, str, str, set[str], set[str]]] = []
    for (path,) in conn.execute("SELECT path FROM files"):
        title = PurePosixPath(path).stem
        tn = _norm(title)
        if tn:
            rows.append((path, 1, title, tn, _bigrams(tn), _grams(tn, 4)))
    for path, lineno, text in conn.execute(
        "SELECT path, lineno, text FROM lines WHERE text LIKE '#%'"
    ):
        title = text.lstrip("#").strip()
        tn = _norm(title)
        if tn:
            rows.append((path, lineno, title, tn, _bigrams(tn), _grams(tn, 4)))
    _TITLE_CACHE[db_key] = (signature, rows)
    return rows


def _fuzzy_ratio(qn: str, tn: str) -> float:
    """Similarity plus one aligned window so a typo inside a longer title still matches."""
    sm = difflib.SequenceMatcher(None, qn, tn)
    ratio = sm.ratio()
    match = sm.find_longest_match(0, len(qn), 0, len(tn))
    if len(qn) <= len(tn):
        start = max(0, match.b - match.a)
        window = tn[start:start + len(qn)]
        partner = qn
    else:
        start = max(0, match.a - match.b)
        window = qn[start:start + len(tn)]
        partner = tn
    if window:
        ratio = max(ratio, difflib.SequenceMatcher(None, partner, window).ratio())
    return ratio


def _fuzzy_title_hits(conn: sqlite3.Connection, query: str, need: int) -> list[dict]:
    """Channel 2: tolerant filename / heading match (typos and near words)."""
    qn = _norm(query)
    if len(qn) < 2:
        return []
    qb = _grams(qn, 4) if len(qn) >= 5 else _bigrams(qn)
    min_shared = 2 if len(qn) >= 5 else 1
    best: dict[str, tuple[float, int, str]] = {}
    for path, lineno, title, tn, tb, tg4 in _title_candidates(conn):
        inside = qn in tn or tn in qn
        if not inside:
            grams = tg4 if len(qn) >= 5 else tb
            if len(qb & grams) < min_shared:
                continue
            shorter, longer = sorted((len(qn), len(tn)))
            if longer and shorter / longer < 0.5:
                continue
        ratio = 0.95 if inside else _fuzzy_ratio(qn, tn)
        if ratio < FUZZY_MIN_RATIO:
            continue
        current = best.get(path)
        if current is None or ratio > current[0]:
            best[path] = (ratio, lineno, title)

    ranked = sorted(best.items(), key=lambda kv: (-kv[1][0], kv[0]))
    return [
        {"path": path, "line": info[1], "snippet": info[2]}
        for path, info in ranked[:need]
    ]


def _merge_rrf(channels: list[tuple[float, list[dict]]]) -> list[dict]:
    """Reciprocal Rank Fusion: score = sum(weight / (RRF_K + rank))."""
    scores: dict[tuple[str, int], float] = {}
    meta: dict[tuple[str, int], dict] = {}
    for weight, ranked in channels:
        for rank, hit in enumerate(ranked):
            key = (hit["path"], hit["line"])
            scores[key] = scores.get(key, 0.0) + weight / (RRF_K + rank + 1)
            meta.setdefault(key, hit)
    ordered = sorted(scores, key=lambda k: (-scores[k], meta[k]["path"], meta[k]["line"]))
    return [meta[key] for key in ordered]


def search(
    query: str,
    vault: Path | str,
    limit: int = 10,
    refresh: bool = True,
) -> list[dict]:
    """Return up to ``limit`` hits, each {path, line, snippet}.

    Three channels are fused with Reciprocal Rank Fusion: (1) exact FTS5 +
    substring, (2) tolerant filename/heading match, (3) Thai/English synonyms.
    """
    vault = Path(vault).resolve()
    q = (query or "").strip()
    if not q:
        return []
    conn = connect(db_path_for(vault))
    try:
        if refresh:
            update_index(conn, vault)

        need = limit * 4
        direct = _direct_hits(conn, q, need)

        synonym_seen: set[int] = set()
        synonym_hits: list[dict] = []
        for term in _synonym_expansions(q):
            synonym_hits.extend(_direct_hits(conn, term, need, synonym_seen))
            if len(synonym_hits) >= need:
                break
        synonym_hits = synonym_hits[:need]

        fuzzy = _fuzzy_title_hits(conn, q, need)

        merged = _merge_rrf(
            [
                (CHANNEL_WEIGHTS[0], direct),
                (CHANNEL_WEIGHTS[2], fuzzy),
                (CHANNEL_WEIGHTS[1], synonym_hits),
            ]
        )
        return merged[:limit]
    finally:
        conn.close()


def format_hit(hit: dict) -> str:
    return f"{hit['path']}:{hit['line']}: {hit['snippet']}"


def _build_parser() -> argparse.ArgumentParser:
    p = argparse.ArgumentParser(
        description="SQLite FTS5 fast search over the Simple Brain vault notes."
    )
    p.add_argument("query", nargs="*", help="คำค้น (Thai or English)")
    p.add_argument("--limit", type=int, default=10, help="max hits (default 10)")
    p.add_argument("--vault", default=None, help="vault root (default: auto)")
    p.add_argument("--json", action="store_true", help="print JSON results")
    p.add_argument(
        "--index-only", action="store_true", help="build/update the index, no search"
    )
    p.add_argument(
        "--no-update", action="store_true", help="search without refreshing the index"
    )
    p.add_argument(
        "--rebuild", action="store_true", help="drop the index and rebuild from scratch"
    )
    p.add_argument(
        "--roots", default=None,
        help="comma-separated folders to index, or 'all' (env VAULT_SEARCH_ROOTS)",
    )
    p.add_argument(
        "--synonyms", default=None,
        help="JSON file: list of synonym groups (env VAULT_SEARCH_SYNONYMS)",
    )
    p.add_argument("--db", default=None, help="index file path (env VAULT_SEARCH_DB)")
    return p


def main(argv: list[str] | None = None) -> int:
    if hasattr(sys.stdout, "reconfigure"):
        try:
            sys.stdout.reconfigure(encoding="utf-8")
        except Exception:
            pass

    args = _build_parser().parse_args(argv)
    configure(roots=args.roots, synonyms_file=args.synonyms, db=args.db)
    vault = Path(args.vault).resolve() if args.vault else default_vault_root()

    if args.rebuild:
        rebuild_index(vault)

    if args.index_only or args.rebuild:
        conn = connect(db_path_for(vault))
        started = time.perf_counter()
        try:
            stats = update_index(conn, vault)
        finally:
            conn.close()
        elapsed = time.perf_counter() - started
        print(
            json.dumps(
                {"index": str(db_path_for(vault)), "seconds": round(elapsed, 3), **stats},
                ensure_ascii=False,
            )
        )
        if args.index_only and not args.query:
            return 0

    query = " ".join(args.query).strip()
    if not query:
        print("Usage: python scripts/vault_search.py คำค้น --limit 10 --vault .", file=sys.stderr)
        return 2

    started = time.perf_counter()
    hits = search(query, vault, limit=max(1, args.limit), refresh=not args.no_update)
    elapsed = time.perf_counter() - started

    if args.json:
        print(
            json.dumps(
                {"query": query, "seconds": round(elapsed, 3), "hits": hits},
                ensure_ascii=False,
                indent=2,
            )
        )
    else:
        for hit in hits:
            print(format_hit(hit))
        if not hits:
            print("(no results)", file=sys.stderr)
    return 0 if hits else 1


if __name__ == "__main__":
    raise SystemExit(main())
