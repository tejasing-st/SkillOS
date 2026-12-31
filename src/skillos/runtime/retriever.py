"""Hybrid retrieval.

    score = alpha * S_semantic + beta * S_keyword + gamma * S_capability

S_semantic   max cosine similarity between the query and a skill's description,
             capabilities, instructions-summary and I/O representations.
S_keyword    BM25 (SQLite FTS5, porter stemming) divided by the best BM25 in the result
             set, times the fraction of query terms the skill matches. In [0, 1].
S_capability max cosine similarity between the query and any single capability phrase;
             boosted to 1.0 for capabilities the caller requires explicitly.
"""

from __future__ import annotations

import re
from collections import defaultdict
from dataclasses import dataclass
from typing import TYPE_CHECKING, Literal

from ..models import SearchHit

if TYPE_CHECKING:
    from ..embeddings import Embedder
    from ..registry import Registry

Mode = Literal["hybrid", "semantic", "keyword", "capability"]
MODES: tuple[str, ...] = ("hybrid", "semantic", "keyword", "capability")

STOPWORDS = set(
    """a an the and or but if of to in on for with without from by at as is are was were be been being
    this that these those it its i me my we our you your can could would should will shall may might must
    do does did done have has had having find need want help please some any all into about over under
    skill skills something someone thing things use using make get give show me us them they there here
    what which who whom how why when where one two""".split()
)
TOKEN_RE = re.compile(r"[a-z0-9]+")
SEMANTIC_KINDS = {"description", "capabilities", "summary", "io"}
CAPABILITY_MATCH = 0.45  # similarity at which a capability counts as "matched" (for --explain)


def query_terms(query: str) -> list[str]:
    return [t for t in TOKEN_RE.findall(query.lower()) if t not in STOPWORDS and len(t) > 1]


@dataclass
class Weights:
    alpha: float = 0.55
    beta: float = 0.25
    gamma: float = 0.20


class Retriever:
    def __init__(self, registry: "Registry", embedder: "Embedder", weights: Weights | None = None):
        self.registry = registry
        self.embedder = embedder
        self.weights = weights or Weights()

    def search(
        self,
        query: str,
        k: int = 5,
        mode: Mode = "hybrid",
        required_capabilities: list[str] | None = None,
    ) -> list[SearchHit]:
        if mode not in MODES:
            raise ValueError(f"mode must be one of {MODES}")
        skills = {s.name: s for s in self.registry.list()}
        if not skills or not query.strip():
            return []

        qvec = self.embedder.encode([query])[0]
        semantic: dict[str, float] = defaultdict(float)
        capability: dict[str, float] = defaultdict(float)
        matched: dict[str, list[tuple[float, str]]] = defaultdict(list)
        for name, kind, text, sim in self.registry.rep_similarities(qvec, self.embedder):
            if kind in SEMANTIC_KINDS:
                semantic[name] = max(semantic[name], sim)
            elif kind == "capability":
                capability[name] = max(capability[name], sim)
                if sim >= CAPABILITY_MATCH:
                    matched[name].append((sim, text))

        required = {c.strip().lower() for c in (required_capabilities or []) if c.strip()}
        if required:
            for name, skill in skills.items():
                have = {c.lower() for c in skill.metadata.capabilities}
                hit = required & have
                if hit:
                    capability[name] = max(capability[name], len(hit) / len(required))
                    matched[name].extend((1.0, c.replace("_", " ")) for c in hit)

        # BM25 is unbounded and corpus-relative: normalize by the best score, then scale by
        # query-term coverage so a single incidental word ("report") can't score 1.0.
        raw_kw = self.registry.keyword_scores(query_terms(query))
        top_kw = max((v for v, _ in raw_kw.values()), default=0.0)
        keyword = {n: (v / top_kw) * cov if top_kw > 0 else 0.0 for n, (v, cov) in raw_kw.items()}

        w = self.weights
        hits = []
        for name, skill in skills.items():
            s, kw, cap = max(semantic[name], 0.0), keyword.get(name, 0.0), max(capability[name], 0.0)
            score = {
                "hybrid": w.alpha * s + w.beta * kw + w.gamma * cap,
                "semantic": s,
                "keyword": kw,
                "capability": cap,
            }[mode]
            caps = [t for _, t in sorted(set(matched[name]), reverse=True)]
            hits.append(
                SearchHit(
                    name=name,
                    version=skill.metadata.version,
                    description=skill.metadata.description,
                    score=round(score, 4),
                    semantic=round(s, 4),
                    keyword=round(kw, 4),
                    capability=round(cap, 4),
                    matched_capabilities=list(dict.fromkeys(caps))[:4],
                )
            )
        hits.sort(key=lambda h: (-h.score, h.name))
        return hits[:k]
