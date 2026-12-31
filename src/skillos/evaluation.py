"""Retrieval evaluation: Recall@K, MRR and NDCG@K over a labeled query set.

Query file (YAML):
    - query: "find security holes in my flask app"
      relevant: {security-analysis: 2, code-review: 1}   # graded relevance (2 = ideal, 1 = useful)
"""

from __future__ import annotations

import math
from dataclasses import dataclass
from pathlib import Path
from typing import TYPE_CHECKING

import yaml

if TYPE_CHECKING:
    from .runtime.retriever import Retriever


@dataclass
class LabeledQuery:
    query: str
    relevant: dict[str, int]


def load_queries(path: Path) -> list[LabeledQuery]:
    data = yaml.safe_load(Path(path).read_text(encoding="utf-8")) or []
    out = []
    for i, row in enumerate(data):
        rel = row.get("relevant")
        if isinstance(rel, list):
            rel = {name: 1 for name in rel}
        if not row.get("query") or not rel:
            raise ValueError(f"{path}: entry {i} needs 'query' and 'relevant'")
        out.append(LabeledQuery(row["query"], {k: int(v) for k, v in rel.items()}))
    return out


def recall_at_k(ranked: list[str], relevant: dict[str, int], k: int) -> float:
    return len(set(ranked[:k]) & set(relevant)) / len(relevant)


def reciprocal_rank(ranked: list[str], relevant: dict[str, int]) -> float:
    for i, name in enumerate(ranked, start=1):
        if name in relevant:
            return 1.0 / i
    return 0.0


def ndcg_at_k(ranked: list[str], relevant: dict[str, int], k: int) -> float:
    dcg = sum((2 ** relevant.get(n, 0) - 1) / math.log2(i + 2) for i, n in enumerate(ranked[:k]))
    ideal = sorted(relevant.values(), reverse=True)[:k]
    idcg = sum((2**g - 1) / math.log2(i + 2) for i, g in enumerate(ideal))
    return dcg / idcg if idcg else 0.0


def evaluate(retriever: "Retriever", queries: list[LabeledQuery], k: int, mode: str) -> dict:
    per_query = []
    for q in queries:
        ranked = [h.name for h in retriever.search(q.query, k=max(k, 10), mode=mode)]  # type: ignore[arg-type]
        per_query.append(
            {
                "query": q.query,
                "top": ranked[:k],
                "recall": recall_at_k(ranked, q.relevant, k),
                "rr": reciprocal_rank(ranked, q.relevant),
                "ndcg": ndcg_at_k(ranked, q.relevant, k),
                "hit@1": ranked[:1] and ranked[0] in q.relevant,
            }
        )
    n = len(per_query) or 1
    return {
        "mode": mode,
        "k": k,
        "queries": len(per_query),
        f"recall@{k}": sum(p["recall"] for p in per_query) / n,
        "mrr": sum(p["rr"] for p in per_query) / n,
        f"ndcg@{k}": sum(p["ndcg"] for p in per_query) / n,
        "hit@1": sum(1 for p in per_query if p["hit@1"]) / n,
        "per_query": per_query,
    }
