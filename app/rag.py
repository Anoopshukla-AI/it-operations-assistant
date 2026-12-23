"""Hybrid RAG: BM25 keyword + vector cosine, fused with Reciprocal Rank Fusion,
then a title-boost rerank. Citations always returned.

Backends:
- pgvector (real): if DATABASE_URL is set, queries Postgres/pgvector with
  HNSW cosine + tsvector keyword search (see db/schema.sql, app/pgvector_store.py).
- local (default): in-memory BM25 (rank-bm25 if installed, else token overlap)
  + embedding cosine (real bge-small if fastembed installed). Same fusion logic, zero infra, reproducible eval.

Embeddings are deterministic hashing vectors (app/embeddings.py) until a real
embedding model is wired in — semantic quality is the known limitation.
"""
import os, re
from pathlib import Path
from .embeddings import embed, cosine, provider_info

SOP_PATH = Path(__file__).parent.parent / "knowledge" / "sops.md"
_CACHE: dict = {}

def load_sops() -> list[dict]:
    if "sops" not in _CACHE:
        text = SOP_PATH.read_text()
        sops = []
        for c in re.split(r"\n## ", text)[1:]:
            title, _, body = c.partition("\n")
            sops.append({"id": title.split()[0], "title": title.strip(), "body": body.strip()})
        _CACHE["sops"] = sops
        _CACHE["vectors"] = [embed(s["title"] + " " + s["body"]) for s in sops]
    return _CACHE["sops"]

def _tokens(s: str) -> list[str]:
    return re.findall(r"[a-z0-9]+", s.lower())

def _bm25_ranking(query: str, sops: list[dict]):
    corpus = [_tokens(s["title"] + " " + s["body"]) for s in sops]
    try:
        from rank_bm25 import BM25Okapi
        scores = list(BM25Okapi(corpus).get_scores(_tokens(query)))
    except ImportError:
        q = set(_tokens(query))
        scores = [float(len(q & set(c))) for c in corpus]
    order = sorted(range(len(sops)), key=lambda i: scores[i], reverse=True)
    return order, scores

def _rrf(rankings: list[list[int]], k: int = 60) -> dict[int, float]:
    fused: dict[int, float] = {}
    for ranking in rankings:
        for rank, idx in enumerate(ranking):
            fused[idx] = fused.get(idx, 0.0) + 1.0 / (k + rank + 1)
    return fused

def retrieve_local(query: str, top_k: int = 2) -> list[dict]:
    sops = load_sops()
    bm25_order, bm25_scores = _bm25_ranking(query, sops)
    qvec = embed(query)
    vec_scores = [cosine(qvec, v) for v in _CACHE["vectors"]]
    vec_order = sorted(range(len(sops)), key=lambda i: vec_scores[i], reverse=True)
    fused = _rrf([bm25_order, vec_order])
    q = set(_tokens(query))
    results = []
    for i, sop in enumerate(sops):
        if bm25_scores[i] <= 0 and vec_scores[i] < provider_info()["vector_threshold"]:
            continue  # no real signal -> no citation, agent escalates
        title_hits = len(q & set(_tokens(sop["title"])))
        score = fused[i] * 100 + title_hits * 0.5
        results.append({**sop, "score": round(score, 3),
                        "bm25": round(float(bm25_scores[i]), 3),
                        "vector": round(vec_scores[i], 3), "backend": "local-hybrid"})
    results.sort(key=lambda x: x["score"], reverse=True)
    return results[:top_k]

def retrieve(query: str, top_k: int = 2) -> list[dict]:
    if os.getenv("DATABASE_URL"):
        try:
            from .pgvector_store import retrieve_pgvector
            hits = retrieve_pgvector(query, top_k=top_k)
            if hits:
                return hits
        except Exception:
            pass  # fall back to local rather than fail the ticket
    return retrieve_local(query, top_k=top_k)
