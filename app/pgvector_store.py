"""Real pgvector backend: HNSW cosine search + tsvector keyword search,
fused with Reciprocal Rank Fusion in SQL. Used only when DATABASE_URL is set
(docker-compose provides pgvector/pgvector:pg16). Local fallback in app/rag.py.
"""
import os
from .embeddings import embed
from .rag import load_sops

def _conn():
    import psycopg2
    from pgvector.psycopg2 import register_vector
    conn = psycopg2.connect(os.environ["DATABASE_URL"])
    register_vector(conn)
    return conn

def init_and_seed() -> int:
    """Create schema (db/schema.sql) and upsert SOP chunks. Returns row count."""
    from pathlib import Path
    schema = (Path(__file__).parent.parent / "db" / "schema.sql").read_text()
    sops = load_sops()
    with _conn() as conn, conn.cursor() as cur:
        cur.execute(schema)
        for s in sops:
            cur.execute(
                """INSERT INTO sop_chunks (id, title, body, embedding)
                   VALUES (%s, %s, %s, %s)
                   ON CONFLICT (id) DO UPDATE
                   SET title=EXCLUDED.title, body=EXCLUDED.body,
                       embedding=EXCLUDED.embedding, updated_at=now()""",
                (s["id"], s["title"], s["body"], embed(s["title"] + " " + s["body"])),
            )
        cur.execute("SELECT count(*) FROM sop_chunks")
        return cur.fetchone()[0]

def retrieve_pgvector(query: str, top_k: int = 2) -> list[dict]:
    qvec = embed(query)
    sql = """
    WITH vec AS (
        SELECT id, ROW_NUMBER() OVER (ORDER BY embedding <=> %s::vector) AS rnk,
               1 - (embedding <=> %s::vector) AS sim
        FROM sop_chunks ORDER BY embedding <=> %s::vector LIMIT 10
    ),
    kw AS (
        SELECT id, ROW_NUMBER() OVER (
                   ORDER BY ts_rank(tsv, plainto_tsquery('english', %s)) DESC) AS rnk,
               ts_rank(tsv, plainto_tsquery('english', %s)) AS rank
        FROM sop_chunks
        WHERE tsv @@ plainto_tsquery('english', %s) LIMIT 10
    )
    SELECT c.id, c.title, c.body,
           COALESCE(1.0/(60+vec.rnk),0) + COALESCE(1.0/(60+kw.rnk),0) AS fused,
           COALESCE(vec.sim,0), COALESCE(kw.rank,0)
    FROM sop_chunks c
    LEFT JOIN vec ON vec.id = c.id
    LEFT JOIN kw  ON kw.id  = c.id
    WHERE vec.id IS NOT NULL OR kw.id IS NOT NULL
    ORDER BY fused DESC LIMIT %s
    """
    with _conn() as conn, conn.cursor() as cur:
        cur.execute(sql, (qvec, qvec, qvec, query, query, query, top_k))
        rows = cur.fetchall()
    return [{"id": r[0], "title": r[1], "body": r[2], "score": round(float(r[3]) * 100, 3),
             "vector": round(float(r[4]), 3), "bm25": round(float(r[5]), 3),
             "backend": "pgvector-hybrid"} for r in rows if float(r[4]) >= 0.15 or float(r[5]) > 0]
