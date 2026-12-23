"""SQLite persistence for tickets (survives restart; Postgres via DATABASE_URL is
the scale-up path for RAG, ticket store stays SQLite unless DB_PATH changed)."""
import json, os, sqlite3, threading
from datetime import datetime, timezone
from pathlib import Path
_LOCK=threading.Lock()
def _path():
    p=Path(os.getenv("DB_PATH",Path(__file__).parent.parent/"data"/"app.db"))
    p.parent.mkdir(parents=True,exist_ok=True); return p
def _conn():
    c=sqlite3.connect(_path()); c.row_factory=sqlite3.Row
    c.execute("""CREATE TABLE IF NOT EXISTS tickets(
      trace_id TEXT PRIMARY KEY,email TEXT,subject TEXT,message TEXT,category TEXT,
      status TEXT,citations TEXT,confidence REAL,draft TEXT,draft_source TEXT,
      reasons TEXT,created_at TEXT,updated_at TEXT)""")
    return c
def save_ticket(email,subject,message,result):
    now=datetime.now(timezone.utc).isoformat()
    with _LOCK,_conn() as c:
        c.execute("""INSERT INTO tickets VALUES(?,?,?,?,?,?,?,?,?,?,?,?,?)
          ON CONFLICT(trace_id) DO UPDATE SET status=excluded.status,
          draft=excluded.draft,updated_at=excluded.updated_at""",
          (result["trace_id"],email,subject,message,result.get("category"),
           result.get("status"),json.dumps(result.get("citations",[])),
           result.get("confidence"),result.get("draft"),result.get("draft_source"),
           json.dumps(result.get("reasons",[])),now,now))
def update_status(trace_id,status):
    with _LOCK,_conn() as c:
        c.execute("UPDATE tickets SET status=?,updated_at=? WHERE trace_id=?",
                  (status,datetime.now(timezone.utc).isoformat(),trace_id))
def list_tickets(limit=50,status=None):
    with _conn() as c:
        q="SELECT * FROM tickets"; args=[]
        if status: q+=" WHERE status=?"; args.append(status)
        rows=c.execute(q+" ORDER BY created_at DESC LIMIT ?",args+[limit]).fetchall()
    out=[]
    for r in rows:
        d=dict(r); d["citations"]=json.loads(d["citations"] or "[]")
        d["reasons"]=json.loads(d["reasons"] or "[]"); out.append(d)
    return out
def store_info():
    try: return {"backend":"sqlite","path":str(_path()),"tickets":len(list_tickets(10000))}
    except Exception as e: return {"backend":"sqlite","error":str(e)}
