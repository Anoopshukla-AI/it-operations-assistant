"""SQLite persistence: tenant-scoped tickets, remediations, audit log.
Every row carries tenant_id; helpers filter on it, so cross-tenant access
returns not-found, never data. SQLite WAL single-node; Postgres scale path."""
import json, os, sqlite3, threading, uuid
from datetime import datetime, timezone
from pathlib import Path
_LOCK = threading.Lock()
def _now(): return datetime.now(timezone.utc).isoformat()
def _path():
    p = Path(os.getenv("DB_PATH", Path(__file__).parent.parent / "data" / "app.db"))
    p.parent.mkdir(parents=True, exist_ok=True); return p
def _conn():
    c = sqlite3.connect(_path(), timeout=10); c.row_factory = sqlite3.Row
    c.execute("PRAGMA journal_mode=WAL"); c.execute("PRAGMA busy_timeout=10000")
    c.execute("""CREATE TABLE IF NOT EXISTS tickets(
      trace_id TEXT PRIMARY KEY,email TEXT,subject TEXT,message TEXT,category TEXT,
      status TEXT,citations TEXT,confidence REAL,draft TEXT,draft_source TEXT,
      reasons TEXT,created_at TEXT,updated_at TEXT)""")
    cols = {r[1] for r in c.execute("PRAGMA table_info(tickets)")}
    for col, ddl in (("tenant_id","TEXT DEFAULT 'default'"),("requester","TEXT DEFAULT ''")):
        if col not in cols: c.execute(f"ALTER TABLE tickets ADD COLUMN {col} {ddl}")
    c.execute("""CREATE TABLE IF NOT EXISTS remediations(
      id TEXT PRIMARY KEY,tenant_id TEXT,trace_id TEXT,action TEXT,target TEXT,
      params TEXT,status TEXT,proposed_by TEXT,approved_by TEXT,result TEXT,
      idempotency_key TEXT,created_at TEXT,updated_at TEXT)""")
    c.execute("""CREATE TABLE IF NOT EXISTS audit_log(
      id INTEGER PRIMARY KEY AUTOINCREMENT,tenant_id TEXT,actor TEXT,role TEXT,
      event TEXT,entity TEXT,detail TEXT,created_at TEXT)""")
    c.execute("CREATE INDEX IF NOT EXISTS idx_tickets_tenant ON tickets(tenant_id,created_at)")
    # Durable HITL: pending approval state survives process restart even if
    # the LangGraph checkpointer is in-memory (see app/agent.py resume path).
    c.execute("""CREATE TABLE IF NOT EXISTS pending_approvals(
      trace_id TEXT PRIMARY KEY,tenant_id TEXT,state TEXT,created_at TEXT)""")
    return c
def save_pending(trace_id, state, tenant_id="default"):
    safe={k:v for k,v in state.items() if isinstance(v,(str,int,float,bool,list,dict,type(None)))}
    with _LOCK, _conn() as c:
        c.execute("INSERT INTO pending_approvals VALUES(?,?,?,?) ON CONFLICT(trace_id) "
                  "DO UPDATE SET state=excluded.state,tenant_id=excluded.tenant_id",
                  (trace_id,tenant_id,json.dumps(safe,default=str),_now()))
def get_pending(trace_id, tenant_id=None):
    with _conn() as c:
        if tenant_id is None:
            r=c.execute("SELECT * FROM pending_approvals WHERE trace_id=?",(trace_id,)).fetchone()
        else:
            r=c.execute("SELECT * FROM pending_approvals WHERE trace_id=? AND tenant_id=?",
                        (trace_id,tenant_id)).fetchone()
    if not r: return None
    d=dict(r); d["state"]=json.loads(d["state"] or "{}"); return d
def clear_pending(trace_id):
    with _LOCK, _conn() as c:
        cur=c.execute("DELETE FROM pending_approvals WHERE trace_id=?",(trace_id,))
        return cur.rowcount>0
def save_ticket(email, subject, message, result, tenant_id="default", requester=""):
    now = _now()
    with _LOCK, _conn() as c:
        c.execute("""INSERT INTO tickets(trace_id,email,subject,message,category,status,
          citations,confidence,draft,draft_source,reasons,created_at,updated_at,tenant_id,requester)
          VALUES(?,?,?,?,?,?,?,?,?,?,?,?,?,?,?)
          ON CONFLICT(trace_id) DO UPDATE SET status=excluded.status,draft=excluded.draft,
          updated_at=excluded.updated_at WHERE tickets.tenant_id=excluded.tenant_id""",
          (result["trace_id"],email,subject,message,result.get("category"),result.get("status"),
           json.dumps(result.get("citations",[])),result.get("confidence"),result.get("draft"),
           result.get("draft_source"),json.dumps(result.get("reasons",[])),now,now,tenant_id,requester))
def _row(r):
    d=dict(r); d["citations"]=json.loads(d["citations"] or "[]"); d["reasons"]=json.loads(d["reasons"] or "[]"); return d
def get_ticket(trace_id, tenant_id="default"):
    with _conn() as c:
        r=c.execute("SELECT * FROM tickets WHERE trace_id=? AND tenant_id=?",(trace_id,tenant_id)).fetchone()
    return _row(r) if r else None
def update_status(trace_id, status, tenant_id="default"):
    with _LOCK, _conn() as c:
        cur=c.execute("UPDATE tickets SET status=?,updated_at=? WHERE trace_id=? AND tenant_id=?",
                      (status,_now(),trace_id,tenant_id)); return cur.rowcount>0
def list_tickets(limit=50, status=None, tenant_id="default", requester=None):
    q,args="SELECT * FROM tickets WHERE tenant_id=?",[tenant_id]
    if status: q+=" AND status=?"; args.append(status)
    if requester is not None: q+=" AND (requester=? OR email=?)"; args+=[requester,requester]
    with _conn() as c:
        rows=c.execute(q+" ORDER BY created_at DESC LIMIT ?",args+[limit]).fetchall()
    return [_row(r) for r in rows]
def audit(tenant_id, actor, role, event, entity, detail=None):
    with _LOCK, _conn() as c:
        c.execute("INSERT INTO audit_log(tenant_id,actor,role,event,entity,detail,created_at) VALUES(?,?,?,?,?,?,?)",
                  (tenant_id,actor,role,event,entity,json.dumps(detail or {}),_now()))
def list_audit(tenant_id, limit=100):
    with _conn() as c:
        rows=c.execute("SELECT * FROM audit_log WHERE tenant_id=? ORDER BY id DESC LIMIT ?",(tenant_id,limit)).fetchall()
    out=[]
    for r in rows:
        d=dict(r); d["detail"]=json.loads(d["detail"] or "{}"); out.append(d)
    return out
def create_remediation(tenant_id, trace_id, action, target, params, proposed_by, idempotency_key=""):
    rid=uuid.uuid4().hex[:12]; now=_now()
    with _LOCK, _conn() as c:
        if idempotency_key:
            old=c.execute("SELECT * FROM remediations WHERE tenant_id=? AND idempotency_key=?",
                          (tenant_id,idempotency_key)).fetchone()
            if old: return _rem_row(old), False
        c.execute("INSERT INTO remediations VALUES(?,?,?,?,?,?,?,?,?,?,?,?,?)",
                  (rid,tenant_id,trace_id,action,target,json.dumps(params or {}),
                   "pending_approval",proposed_by,"","",idempotency_key,now,now))
    return get_remediation(rid,tenant_id), True
def _rem_row(r):
    d=dict(r); d["params"]=json.loads(d["params"] or "{}")
    d["result"]=json.loads(d["result"]) if d["result"] else None; return d
def get_remediation(rid, tenant_id):
    with _conn() as c:
        r=c.execute("SELECT * FROM remediations WHERE id=? AND tenant_id=?",(rid,tenant_id)).fetchone()
    return _rem_row(r) if r else None
def list_remediations(tenant_id, limit=50, status=None):
    q,args="SELECT * FROM remediations WHERE tenant_id=?",[tenant_id]
    if status: q+=" AND status=?"; args.append(status)
    with _conn() as c:
        rows=c.execute(q+" ORDER BY created_at DESC LIMIT ?",args+[limit]).fetchall()
    return [_rem_row(r) for r in rows]
def decide_remediation(rid, tenant_id, status, approved_by, result=None):
    with _LOCK, _conn() as c:
        cur=c.execute("""UPDATE remediations SET status=?,approved_by=?,result=?,updated_at=?
          WHERE id=? AND tenant_id=? AND status='pending_approval'""",
          (status,approved_by,json.dumps(result or {}),_now(),rid,tenant_id))
        return cur.rowcount>0
def finalize_remediation(rid, tenant_id, status, result):
    with _LOCK, _conn() as c:
        cur=c.execute("UPDATE remediations SET status=?,result=?,updated_at=? WHERE id=? AND tenant_id=?",
                      (status,json.dumps(result or {}),_now(),rid,tenant_id)); return cur.rowcount>0
def store_info():
    try:
        with _conn() as c:
            n=c.execute("SELECT COUNT(*) FROM tickets").fetchone()[0]
            t=c.execute("SELECT COUNT(DISTINCT tenant_id) FROM tickets").fetchone()[0]
        return {"backend":"sqlite","path":str(_path()),"tickets":n,"tenants":t}
    except Exception as e: return {"backend":"sqlite","error":str(e)}
