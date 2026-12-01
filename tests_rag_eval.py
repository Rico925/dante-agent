"""RECALL@K EVAL — scores Dante's memory retrieval on the synthetic dataset.

rag-blueprint's evaluation idea (recall at top-k cutoffs) over
data-designer's synthetic dataset in evals/rag_eval_dataset.py.

Run:
    source .venv/bin/activate && python tests_rag_eval.py
"""
import shutil
import sys
import tempfile
from pathlib import Path

ROOT = Path(__file__).parent
sys.path.insert(0, str(ROOT))
sys.path.insert(0, str(ROOT / "evals"))

from dante.memory_store import MemoryStore, query_terms   # noqa: E402
from rag_eval_dataset import CASES, DISTRACTORS     # noqa: E402

K = 4                                    # k the brain actually prompts with
MIN_RECALL = 0.85                        # floor — fails the build below this


tmp = Path(tempfile.mkdtemp(prefix="dante-rag-eval-"))
try:
    store = MemoryStore(tmp / "memory.db")
    for d in DISTRACTORS:
        store.append("user", d)
    for c in CASES:
        role, body = c["turn"].split(":", 1)
        store.append(role, body.strip())

    table = {}
    for k in (1, 3, 4, 5):
        hits = 0
        for c in CASES:
            out = store.search(query_terms(c["query"]), k)
            if any(c["expected"] in h for h in out):
                hits += 1
        table[k] = hits / len(CASES)

    print(f"{'recall@k':>10} {'score':>7}")
    for k, v in table.items():
        print(f"{('recall@' + str(k)):>10} {v:>7.0%}")
    missed = [c["query"] for c in CASES
              if not any(c["expected"] in h
                         for h in store.search(query_terms(c["query"]), K))]
    if missed:
        print(f"missed at @{K}: {missed}")
    assert table[K] >= MIN_RECALL, \
        f"recall@{K} = {table[K]:.0%} < floor {MIN_RECALL:.0%}"
    print(f"\nRAG EVAL GREEN — recall@{K} = {table[K]:.0%} "
          f"over {len(CASES)} synthetic cases (FTS5 = {store._fts})")
finally:
    shutil.rmtree(tmp, ignore_errors=True)
