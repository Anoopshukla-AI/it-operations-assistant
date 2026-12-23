"""Real embeddings with graceful fallback chain (all 384-dim, matches db/schema.sql).
Order (EMBED_PROVIDER=auto): fastembed bge-small ONNX local -> sentence-transformers
-> Gemini API (GEMINI_API_KEY) -> OpenAI API (OPENAI_API_KEY) -> hashing fallback.
Force: EMBED_PROVIDER=fastembed|sentence-transformers|gemini|openai|hashing. EMBED_MODEL overrides.
"""
import hashlib, math, os, re
EMBED_DIM=384
_PROVIDER=None; _MODEL=None; _ERRORS=[]
def _tokens(t): return re.findall(r"[a-z0-9]+",t.lower())
def _norm(vec):
    v=[float(x) for x in vec]; n=math.sqrt(sum(x*x for x in v)) or 1.0
    return [x/n for x in v]
def _hash_embed(text):
    vec=[0.0]*EMBED_DIM; toks=_tokens(text)
    for f in toks+[f"{a}_{b}" for a,b in zip(toks,toks[1:])]:
        h=int(hashlib.md5(f.encode()).hexdigest(),16)
        vec[h%EMBED_DIM]+=1.0 if (h>>8)%2==0 else -1.0
    return _norm(vec)
def _load_local(kind):
    global _MODEL
    if _MODEL: return _MODEL
    name=os.getenv("EMBED_MODEL","BAAI/bge-small-en-v1.5")
    if kind=="fastembed":
        from fastembed import TextEmbedding; _MODEL=(kind,TextEmbedding(name))
    else:
        from sentence_transformers import SentenceTransformer; _MODEL=(kind,SentenceTransformer(name))
    return _MODEL
def _api_embed(text,kind):
    import httpx
    if kind=="gemini":
        key=os.getenv("GEMINI_API_KEY") or os.getenv("GOOGLE_API_KEY")
        model=os.getenv("EMBED_MODEL","text-embedding-004")
        r=httpx.post(f"https://generativelanguage.googleapis.com/v1beta/models/{model}:embedContent",
            headers={"x-goog-api-key":key},timeout=20,
            json={"content":{"parts":[{"text":text}]},"outputDimensionality":EMBED_DIM})
        r.raise_for_status(); return _norm(r.json()["embedding"]["values"])
    model=os.getenv("EMBED_MODEL","text-embedding-3-small")
    r=httpx.post("https://api.openai.com/v1/embeddings",timeout=20,
        headers={"Authorization":f"Bearer {os.getenv('OPENAI_API_KEY')}"},
        json={"model":model,"input":text,"dimensions":EMBED_DIM})
    r.raise_for_status(); return _norm(r.json()["data"][0]["embedding"])
def _resolve():
    global _PROVIDER
    if _PROVIDER: return _PROVIDER
    forced=os.getenv("EMBED_PROVIDER","auto").lower()
    if forced!="auto": _PROVIDER=forced; return _PROVIDER
    for kind in ("fastembed","sentence-transformers"):
        try: _load_local(kind); _PROVIDER=kind; return _PROVIDER
        except Exception as e: _ERRORS.append(f"{kind}: {type(e).__name__}")
    _PROVIDER="gemini" if (os.getenv("GEMINI_API_KEY") or os.getenv("GOOGLE_API_KEY")) else \
              "openai" if os.getenv("OPENAI_API_KEY") else "hashing"
    return _PROVIDER
def embed(text):
    global _PROVIDER
    p=_resolve()
    try:
        if p in ("fastembed","sentence-transformers"):
            kind,model=_load_local(p)
            return _norm(next(iter(model.embed([text])))) if kind=="fastembed" else _norm(model.encode([text])[0])
        if p in ("gemini","openai"): return _api_embed(text,p)
    except Exception as e:
        _ERRORS.append(f"{p} failed: {type(e).__name__}: {e}"); _PROVIDER="hashing"
    return _hash_embed(text)
def cosine(a,b): return sum(x*y for x,y in zip(a,b))
def provider_info():
    p=_resolve()
    return {"provider":p,"dim":EMBED_DIM,"semantic":p!="hashing",
      "model":os.getenv("EMBED_MODEL","BAAI/bge-small-en-v1.5") if p in("fastembed","sentence-transformers")
        else {"gemini":"text-embedding-004","openai":"text-embedding-3-small"}.get(p,"token-hashing"),
      "vector_threshold":0.15 if p=="hashing" else 0.50,"fallback_errors":_ERRORS[-3:]}
