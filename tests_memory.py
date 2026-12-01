"""MEMORY STORE SELF-CHECK — connected (one DB) and locked (WAL + encrypted).

Run:
    source .venv/bin/activate && python tests_memory.py
"""
import json
import shutil
import sys
import tempfile
import threading
from pathlib import Path

sys.path.insert(0, str(Path(__file__).parent))

from dante.memory_store import ENCRYPTED, MemoryStore

tmp = Path(tempfile.mkdtemp(prefix="dante-mem-"))
try:
    # 1. round-trip: append -> recent (window) + tail (RAG) from the SAME rows
    db = tmp / "memory.db"
    s = MemoryStore(db)
    for i in range(5):
        s.append("user" if i % 2 == 0 else "assistant", f"turn number {i}")
    assert len(s.recent(3)) == 3, "recent window wrong"
    assert s.recent(3)[-1]["content"] == "turn number 4", "order wrong"
    assert len(s.tail(100)) == 5, "permanent store wrong"
    assert ENCRYPTED, "sqlcipher3 missing — memory is NOT encrypted"
    # encrypted: same file without the key must fail
    from sqlcipher3 import dbapi2 as raw
    try:
        raw.connect(str(db)).execute("SELECT count(*) FROM messages").fetchone()
        raise AssertionError("database opened without a key!")
    except raw.DatabaseError:
        pass
    print("[1] append / recent / tail / encryption ......... OK")

    # 2. rules: dedupe by prefix, newest first, capped
    s.add_rule("always give me cricket scores first", said_at="2026-11-15")
    s.add_rule("always give me cricket scores first!!", said_at="2026-11-16")
    # text with a date baked in by the old format must not show it twice
    s.add_rule("never email me after 10pm *(said 2026-11-01)*",
               said_at="2026-11-16")
    rules = s.rules()
    assert len(rules) == 2, f"dedupe failed: {rules}"
    assert rules[0].startswith("never email"), "newest rule not first"
    assert rules[0].count("(said") == 1, f"date shown twice: {rules[0]}"
    print("[2] standing rules: dedupe + order .............. OK")

    # 3. day summaries: claim (atomic), store, latest (skips unclaimed)
    s.put_summary("2026-11-25", "WORLD: X happened. USER: shipped memory.db")
    assert s.latest_summary().startswith("WORLD:"), "latest summary missing"
    assert s.claim_day() is None, "nothing finished should be claimable"
    # a past day with turns: first claim wins, second caller gets nothing
    s.conn.execute("INSERT INTO messages (ts, day, role, content) "
                   "VALUES (1763600000, '2026-11-20', 'user', 'old turn')")
    s.conn.commit()
    assert s.claim_day() == "2026-11-20", "claim missed the pending day"
    assert s.claim_day() is None, "day claimed twice!"
    assert s.latest_summary().startswith("WORLD:"), "empty claim leaked to prompt"
    s.release_day("2026-11-20")
    assert s.claim_day() == "2026-11-20", "released day not retryable"
    print("[3] day summaries: claim once, release on failure .. OK")

    # 4. migration: legacy files import once, then rename .migrated
    legacy = tmp / "legacy"
    legacy.mkdir()
    (legacy / "history.json").write_text(json.dumps(
        [{"role": "user", "content": "old history turn"}]))
    (legacy / "rag_store.jsonl").write_text(
        json.dumps({"role": "assistant", "content": "old rag turn"}) + "\n")
    (legacy / "long_term.md").write_text(
        "# header\n- always remember my birthday is in May\n")
    s2 = MemoryStore(legacy / "memory.db")
    contents = [m["content"] for m in s2.tail(50)]
    assert "old rag turn" in contents and "old history turn" in contents, \
        f"migration missed turns: {contents}"
    assert any("birthday" in r for r in s2.rules()), "rules not migrated"
    for f in ("history.json", "rag_store.jsonl", "long_term.md"):
        assert (legacy / (f + ".migrated")).exists(), f"{f} not retired"
    assert not (legacy / "history.json").exists()
    # reopening must not duplicate anything
    MemoryStore(legacy / "memory.db")
    assert len(MemoryStore(legacy / "memory.db").tail(50)) == len(contents), \
        "re-import duplicated rows"
    print("[4] legacy migration (one-time, no dupes) ....... OK")

    # 5. concurrency: two threads writing through WAL never lose a row
    s3 = MemoryStore(tmp / "concurrent.db")
    def hammer(n):
        for i in range(50):
            s3.append("user", f"thread {n} row {i}")
    ts = [threading.Thread(target=hammer, args=(n,)) for n in (1, 2)]
    [t.start() for t in ts]
    [t.join() for t in ts]
    assert s3.counts()["messages"] == 100, \
        f"lost writes: {s3.counts()['messages']} != 100"
    print("[5] locked: concurrent writes, zero lost ........ OK")

    # 6. lost key: never invent one, never touch the file — run empty instead
    (tmp / "memory.key").unlink()
    s5 = MemoryStore(db)
    assert s5.counts()["messages"] == 0 and s5.counts()["encrypted"] is False, \
        "lost key should fall back to empty in-memory memory"
    assert not (tmp / "memory.key").exists(), "a fake key was invented"
    assert db.exists(), "the real DB file must stay untouched"
    print("[6] lost key -> empty memory, file untouched ...... OK")

    print("\nALL MEMORY CHECKS PASSED — one connected, encrypted, WAL store.")
finally:
    shutil.rmtree(tmp, ignore_errors=True)
