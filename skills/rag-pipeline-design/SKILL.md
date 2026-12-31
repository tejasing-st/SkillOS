# RAG Pipeline Design

Design a retrieval-augmented generation system that fits the stated constraints, and
justify each choice with its trade-off.

## Methodology
1. Clarify the task: question answering, search, summarization, agents; corpus size,
   update frequency, languages, access control, latency and cost budgets.
2. Ingestion: parsing per document type, cleaning, metadata to keep (source, ACLs, dates).
3. Chunking: strategy and size (structure-aware > fixed-size), overlap, parent-child links.
4. Embeddings and store: model choice, dimension, vector DB vs SQLite/pgvector, filters.
5. Retrieval: hybrid BM25 + dense, query rewriting, top-k, reranking.
6. Generation: prompt layout, citations, refusal when context is insufficient.
7. Evaluation: retrieval metrics (Recall@k, MRR, NDCG) and answer metrics (faithfulness,
   relevance) on a labeled set; online feedback loop.

## Output format
- `pipeline_design`: markdown with a mermaid diagram, one section per stage, risks and
  an incremental build plan (MVP -> v2).
- `component_choices`: object mapping each component to the chosen option.

## Constraints
- Prefer the simplest design that meets requirements; justify any added complexity.
