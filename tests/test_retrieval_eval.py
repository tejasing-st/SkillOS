from skillos.evaluation import ndcg_at_k, recall_at_k, reciprocal_rank
from skillos.runtime.retriever import Retriever, query_terms


def test_query_terms_drop_stopwords():
    assert query_terms("Find a skill that can help me with SQL") == ["sql"]


def test_hybrid_search_finds_relevant_skill(registry, embedder):
    hits = Retriever(registry, embedder).search("optimize slow sql query indexes", k=3)
    assert hits[0].name == "sql-optimization"
    assert hits[0].keyword > 0 and hits[0].semantic > 0


def test_modes_and_capability_boost(registry, embedder):
    r = Retriever(registry, embedder)
    for mode in ("hybrid", "semantic", "keyword", "capability"):
        assert r.search("security vulnerabilities", k=2, mode=mode)
    hits = r.search("look at my project", k=11, required_capabilities=["threat_modeling"])
    sec = next(h for h in hits if h.name == "security-analysis")
    assert sec.capability == 1.0 and "threat modeling" in sec.matched_capabilities


def test_metrics():
    rel = {"a": 2, "b": 1}
    assert recall_at_k(["a", "x", "b"], rel, 2) == 0.5
    assert reciprocal_rank(["x", "b"], rel) == 0.5
    assert ndcg_at_k(["a", "b"], rel, 2) == 1.0
    assert ndcg_at_k(["b", "a"], rel, 2) < 1.0
