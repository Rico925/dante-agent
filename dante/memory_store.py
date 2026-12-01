"""One connected memory store — SQLCipher SQLite in WAL mode.

Replaces the loose files (history.json, rag_store.jsonl, long_term.md): the
conversation window, the permanent RAG turns, standing rules and daily rollups
all live in one database, so every reader sees the same memory. WAL +
transactions keep concurrent writes from corrupting it, and the file is
encrypted at rest with a key kept beside it (memory/memory.key, mode 0600).

Encryption needs `sqlcipher3` (pip install sqlcipher3 — the wheel ships its
own libsqlcipher, no brew needed); without it the store falls back to plain
sqlite3 so the agent still runs — same schema, no encryption. An unreadable
DB (lost key, corrupt file) never blocks boot: the file is left untouched
and the session starts with empty in-memory memory.
"""
from __future__ import annotations

import datetime as _dt
import json
import re
import secrets
import threading
import time
from pathlib import Path

try:
    from sqlcipher3 import dbapi2 as _db
    ENCRYPTED = True
except ImportError:                     # pragma: no cover
    import sqlite3 as _db
    ENCRYPTED = False

_SCHEMA = """
CREATE TABLE IF NOT EXISTS messages (
    id      INTEGER PRIMARY KEY AUTOINCREMENT,
    ts      REAL NOT NULL,
    day     TEXT NOT NULL,             -- local YYYY-MM-DD, for daily rollups
    role    TEXT NOT NULL,
    content TEXT NOT NULL
);
CREATE INDEX IF NOT EXISTS idx_messages_day ON messages(day);
CREATE TABLE IF NOT EXISTS rules (
    id      INTEGER PRIMARY KEY AUTOINCREMENT,
    text    TEXT NOT NULL,
    said_at TEXT NOT NULL
);
CREATE TABLE IF NOT EXISTS day_summaries (
    day        TEXT PRIMARY KEY,
    summary    TEXT NOT NULL,
    updated_at REAL NOT NULL
);
"""

# rag-blueprint's hybrid search, at one-table scale: FTS5 sparse/BM25 index
# over the same rows, kept in sync by triggers (external-content table).
_FTS = """
CREATE VIRTUAL TABLE IF NOT EXISTS messages_fts
    USING fts5(content, content='messages', content_rowid='id',
               tokenize="porter unicode61");
CREATE TRIGGER IF NOT EXISTS messages_fts_ai AFTER INSERT ON messages BEGIN
    INSERT INTO messages_fts(rowid, content) VALUES (new.id, new.content);
END;
CREATE TRIGGER IF NOT EXISTS messages_fts_ad AFTER DELETE ON messages BEGIN
    INSERT INTO messages_fts(messages_fts, rowid, content)
    VALUES ('delete', old.id, old.content);
END;
"""

RULE_CAP = 40

# retrieval: query terms only — stopwords never carry meaning (was server's
# _RAG_STOP; lives here so the brain and the eval score through ONE path)
_STOP = set(("the and that this with for are was have has had you your what "
             "when where how why who its from they them their there then "
             "than about into over after before would could should will "
             "shall can may might must not but also very just like more "
             "most some such only other now have been does doing did get "
             "got and all any one out top day who's it's don't won't").split())


def query_terms(text: str) -> list[str]:
    """Meaningful, deduped search terms for a natural-language query."""
    seen = dict.fromkeys(
        w for w in re.findall(r"[a-z0-9']{3,}", (text or "").lower())
        if w not in _STOP)
    return list(seen)


class MemoryStore:
    def __init__(self, db_path: Path):
        self.db_path = Path(db_path)
        self.db_path.parent.mkdir(exist_ok=True)
        self._lock = threading.Lock()
        self._mem = False
        # capture before connect(): connecting to a new path CREATES the file
        fresh = (not self.db_path.exists()
                 or self.db_path.stat().st_size == 0)
        try:
            self.conn = _db.connect(str(self.db_path), timeout=5,
                                    check_same_thread=False)
            if ENCRYPTED:
                self.conn.execute(f"PRAGMA key = '{self._key(fresh)}'")
            self._pragmas()
            self._create()
        except Exception as e:
            # unreadable DB (lost key / corrupt file): boot must never die and
            # the on-disk file stays untouched — this session starts empty.
            print(f"[dante] {self.db_path.name} unreadable ({e}) — "
                  "starting with empty in-memory memory")
            self._mem = True
            self.conn = _db.connect(":memory:", check_same_thread=False)
            self._pragmas()
            self._create()
            return
        self._migrate_legacy()          # best-effort, never raises

    def _pragmas(self):
        self.conn.execute("PRAGMA journal_mode=WAL")
        self.conn.execute("PRAGMA synchronous=NORMAL")
        self.conn.execute("PRAGMA busy_timeout=5000")  # locked -> wait, not corrupt

    def _create(self):
        self.conn.executescript(_SCHEMA)
        self.conn.commit()
        try:                              # FTS5 ships in sqlcipher3 builds
            self.conn.executescript(_FTS)
            if self.conn.execute("SELECT count(*) FROM messages"
                                 ).fetchone()[0] and not self.conn.execute(
                    "SELECT count(*) FROM messages_fts").fetchone()[0]:
                self.conn.execute(
                    "INSERT INTO messages_fts(messages_fts) VALUES('rebuild')")
            self.conn.commit()
            self._fts = True
        except Exception:
            self.conn.rollback()
            self._fts = False             # search() falls back to overlap scan

    # ---- setup ----
    def _key(self, fresh: bool) -> str:
        key_path = self.db_path.with_suffix(".key")
        if not key_path.exists():
            if not fresh:
                # never invent a key for an existing DB — that would shadow
                # the real key if it ever comes back
                raise RuntimeError(f"{key_path.name} missing for an existing "
                                   "DB — restore the old key")
            key_path.write_text(secrets.token_hex(32))
            key_path.chmod(0o600)
        return key_path.read_text().strip()

    def _migrate_legacy(self):
        """One-time import of the old loose files, then rename them .migrated
        so nothing is ever lost and the import never runs twice."""
        mem = self.db_path.parent
        try:
            self.conn.commit()               # end any open txn before the guard
            # one importer at a time, across processes too (server + CLI can
            # both boot on first run): the loser waits, then sees rows and exits
            self.conn.execute("BEGIN IMMEDIATE")
            if self._count("messages"):
                self.conn.execute("ROLLBACK")
                return
            rag = mem / "rag_store.jsonl"
            if rag.exists():
                for ln in rag.read_text().splitlines():
                    try:
                        m = json.loads(ln)
                    except Exception:
                        continue
                    if m.get("content"):
                        self._insert(m.get("role") or "user", m["content"],
                                     ts=m.get("t") or time.time())
            hist = mem / "history.json"
            if hist.exists():
                seen = {r[0][:60] for r in
                        self.conn.execute("SELECT content FROM messages")}
                for m in json.loads(hist.read_text()):
                    c = m.get("content", "")
                    if c and c[:60] not in seen:
                        self._insert(m.get("role") or "user", c)
            digest = mem / "long_term.md"
            if digest.exists():
                for ln in digest.read_text().splitlines():
                    if ln.startswith("- "):
                        self.add_rule(ln[2:])
            self.conn.commit()
            for f in (rag, hist, digest):
                if f.exists():
                    f.rename(f.with_suffix(f.suffix + ".migrated"))
        except Exception:
            self.conn.rollback()          # partial import -> try again next run

    # ---- conversation (replaces history.json + rag_store.jsonl) ----
    def _insert(self, role: str, content: str, ts: float | None = None):
        ts = ts or time.time()
        day = _dt.date.fromtimestamp(ts).isoformat()
        self.conn.execute(
            "INSERT INTO messages (ts, day, role, content) VALUES (?,?,?,?)",
            (ts, day, role, content))

    def append(self, role: str, content: str):
        with self._lock:
            try:
                self._insert(role, content)
                self.conn.commit()
            except Exception:
                self.conn.rollback()      # best-effort: never block a reply

    def recent(self, limit: int) -> list[dict]:
        """The conversation window the brain sees (newest `limit` turns)."""
        with self._lock:
            rows = self.conn.execute(
                "SELECT role, content FROM messages ORDER BY id DESC LIMIT ?",
                (limit,)).fetchall()
        return [{"role": r, "content": c} for r, c in reversed(rows)]

    def tail(self, limit: int) -> list[dict]:
        """Newest `limit` turns for RAG scoring — the store is never trimmed."""
        return self.recent(limit)

    # ---- retrieval (rag-blueprint's hybrid search, at one-table scale) ----
    def search(self, terms: list[str], k: int = 4) -> list[str]:
        """Relevant excerpts for `terms`: FTS5 BM25 term match, newest-wins
        tie-break (the blueprint's weighted ranker here, minus dense vectors —
        shortcut: no embeddings, upgrade when an embedding key lands).
        Falls back to a lexical overlap scan if FTS5 is unavailable."""
        terms = [t for t in (re.sub(r"[^a-z0-9']", "", str(t).lower())
                             for t in terms) if len(t) >= 2]
        # split possessives: "sister's" -> "sister" (unicode61 splits on ')
        terms = [p for t in terms for p in t.split("'") if len(p) >= 2]
        terms = list(dict.fromkeys(terms))            # keep order, drop dupes
        if not terms:
            return []
        rows = None
        if self._fts:
            match = " OR ".join('"%s"' % t for t in terms)
            with self._lock:
                try:
                    rows = self.conn.execute(
                        "SELECT m.content, bm25(messages_fts) AS s "
                        "FROM messages_fts JOIN messages m "
                        "ON m.id = messages_fts.rowid "
                        "WHERE messages_fts MATCH ? "
                        "ORDER BY s, m.id DESC LIMIT ?", (match, k * 10)
                    ).fetchall()
                except Exception:
                    rows = None           # bad match syntax -> overlap scan
        if rows is None:
            qs = set(terms)
            scored = []
            for i, m in enumerate(self.tail(400)):
                ws = set(re.findall(r"[a-z0-9']{3,}", m["content"].lower()))
                if qs & ws:
                    scored.append((len(qs & ws) + i / 1e6, m["content"]))
            scored.sort(key=lambda t: -t[0])
            rows = [(c, 0) for _, c in scored]
        out, seen = [], set()
        for c, _ in rows:
            if not c or c[:60] in seen:
                continue
            seen.add(c[:60])
            out.append(c[:400])
            if len(out) >= k:
                break
        return out

    # ---- standing rules (replaces long_term.md) ----
    def add_rule(self, text: str, said_at: str | None = None):
        text = " ".join(text.split())[:150]
        key = text[:70].lower()
        with self._lock:
            try:
                # same rule if either text contains the other's first 40 chars
                for (old,) in self.conn.execute(
                        "SELECT text FROM rules").fetchall():
                    ol = old.lower()
                    if key[:40] in ol or ol[:40] in key:
                        self.conn.execute(
                            "DELETE FROM rules WHERE text = ?", (old,))
                self.conn.execute(
                    "INSERT INTO rules (text, said_at) VALUES (?,?)",
                    (text, said_at or _dt.date.today().isoformat()))
                # cap: drop the oldest beyond RULE_CAP
                self.conn.execute(
                    "DELETE FROM rules WHERE id NOT IN "
                    "(SELECT id FROM rules ORDER BY id DESC LIMIT ?)",
                    (RULE_CAP,))
                self.conn.commit()
            except Exception:
                self.conn.rollback()

    def rules(self) -> list[str]:
        strip_date = lambda t: re.sub(r"\s*\*?\(said [^)]+\)\*?$", "", t)
        with self._lock:
            rows = self.conn.execute(
                "SELECT text, said_at FROM rules ORDER BY id DESC").fetchall()
        # strip any date an older format baked into the text, show said_at once
        return [f"{strip_date(t)} (said {d})" for t, d in rows]

    # ---- daily rollups (VoiceOS' agent_day_summaries idea) ----
    def claim_day(self) -> str | None:
        """Earliest finished day nobody has claimed, claimed atomically by
        inserting an empty summary — the PK means only one caller (thread or
        process) can win a day. Never today: it's still being written.
        shortcut: a crash mid-rollup leaves the empty claim, that day is
        skipped until its row is deleted by hand."""
        today = _dt.date.today().isoformat()
        with self._lock:
            try:
                row = self.conn.execute(
                    "SELECT day FROM messages WHERE day < ? "
                    "AND day NOT IN (SELECT day FROM day_summaries) "
                    "ORDER BY day LIMIT 1", (today,)).fetchone()
                if not row:
                    return None
                cur = self.conn.execute(
                    "INSERT OR IGNORE INTO day_summaries "
                    "(day, summary, updated_at) VALUES (?, '', 0)",
                    (row[0],))
                self.conn.commit()
                return row[0] if cur.rowcount else None   # someone else won
            except Exception:
                self.conn.rollback()
                return None

    def release_day(self, day: str):
        """Give a failed claim back so the rollup retries next turn."""
        with self._lock:
            try:
                self.conn.execute(
                    "DELETE FROM day_summaries WHERE day = ? AND summary = ''",
                    (day,))
                self.conn.commit()
            except Exception:
                self.conn.rollback()

    def day_messages(self, day: str, cap: int = 120) -> list[str]:
        with self._lock:
            rows = self.conn.execute(
                "SELECT role, content FROM messages WHERE day = ? "
                "ORDER BY id DESC LIMIT ?", (day, cap)).fetchall()
        return [f"{r}: {c[:400]}" for r, c in reversed(rows)]

    def put_summary(self, day: str, summary: str):
        with self._lock:
            try:
                self.conn.execute(
                    "INSERT OR REPLACE INTO day_summaries "
                    "(day, summary, updated_at) VALUES (?,?,?)",
                    (day, summary.strip()[:2000], time.time()))
                self.conn.commit()
            except Exception:
                self.conn.rollback()

    def latest_summary(self) -> str | None:
        with self._lock:
            row = self.conn.execute(
                "SELECT summary FROM day_summaries WHERE summary != '' "
                "ORDER BY day DESC LIMIT 1").fetchone()
        return row[0] if row else None

    def counts(self) -> dict:
        with self._lock:
            m = self.conn.execute("SELECT count(*) FROM messages").fetchone()[0]
            r = self.conn.execute("SELECT count(*) FROM rules").fetchone()[0]
            d = self.conn.execute(
                "SELECT count(*) FROM day_summaries").fetchone()[0]
        return {"messages": m, "rules": r, "days": d,
                "encrypted": ENCRYPTED and not self._mem}

    def _count(self, table: str) -> int:
        return self.conn.execute(f"SELECT count(*) FROM {table}").fetchone()[0]
