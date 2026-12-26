"""Hybrid RAG: BM25 keyword + vector cosine, fused with Reciprocal Rank Fusion,
then a title-boost rerank. Citations always returned.

Backends:
- pgvector (real): if DATABASE_URL is set, queries Postgres/pgvector with
  HNSW cosine + tsvector keyword search (see db/schema.sql, app/pgvector_store.py).
- local (default): in-memory BM25 (rank-bm25 if installed, else token overlap)
  + embedding cosine. Same fusion logic, zero infra, reproducible eval.

Embeddings come from app/embeddings.py, NOT from hashing by default.
Provider chain (EMBED_PROVIDER=auto): fastembed bge-small-en-v1.5 (local
ONNX, semantic) -> sentence-transformers -> Gemini API -> OpenAI API ->
token-hashing fallback (labelled, semantic=False). Hashing is only the
last-resort fallback when no model/API is available.
Which provider is actually active right now: app.embeddings.provider_info()
or GET /health -> embeddings.provider. Force one with
EMBED_PROVIDER=fastembed|sentence-transformers|gemini|openai|hashing.

Relevance gate: vector >= provider threshold (0.62 semantic / 0.15 hashing)
or BM25 >= 1.8 with >=2 content-word overlaps — otherwise no citation and
the agent escalates to a human instead of guessing.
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

# Common words must not count as SOP relevance: "need a NEW chair" used to
# match SOP-003 ("New application/folder access...") on the word "new" alone,
# and "printer NOT working" matched SOP-005 ("Email NOT Syncing").
STOPWORDS = {"a","an","the","is","are","was","were","be","been","i","me","my",
  "we","our","you","your","it","its","this","that","to","of","for","on","in",
  "at","and","or","not","no","need","needed","needs","new","please","help",
  "issue","problem","broken","working","work","get","getting","very","can",
  "cant","cannot","when","with","from","hai","gayi","gaya"}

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
    content_q = q - STOPWORDS
    threshold = provider_info()["vector_threshold"]
    results = []
    for i, sop in enumerate(sops):
        # Relevance gate (unknown-question fix): a hit needs real signal —
        # semantic similarity above threshold (bge-small: unrelated tickets
        # score 0.50-0.58, true SOP matches 0.65+), OR strong lexical match
        # (BM25 >= 1.8 with >=2 content-word overlaps; covers hashing
        # fallback). Weak BM25 on one common word no longer cites an SOP.
        overlap = len(content_q & set(_tokens(sop["title"] + " " + sop["body"])))
        if vec_scores[i] < threshold and not (bm25_scores[i] >= 1.8 and overlap >= 2):
            continue  # no real signal -> no citation, agent escalates to HITL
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
