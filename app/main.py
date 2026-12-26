import json, os
from pathlib import Path
from fastapi import Depends, FastAPI, Header, HTTPException
from fastapi.middleware.cors import CORSMiddleware
from pydantic import BaseModel, EmailStr, Field
from .agent import run_ticket, resume_ticket, LANGGRAPH_AVAILABLE, checkpoint_mode
from .enterprise import Principal, AuthError, resolve_principal, auth_configured, auth_mode
from .endpoint import EndpointAdapter
from .analytics import tenant_analytics
from .remediation import propose, decide, RemediationError
from .embeddings import provider_info
from .llm import llm_info
from . import store
from .store import save_ticket, update_status, list_tickets, store_info
from .tracing import recent_spans, trace_summary, trace_tree, set_trace_context

app = FastAPI(title="IT Operations Assistant — Enterprise")
app.add_middleware(CORSMiddleware,
    allow_origins=[o.strip() for o in os.getenv("CORS_ORIGINS", "*").split(",")],
    allow_methods=["GET", "POST"],
    allow_headers=["Content-Type", "X-API-Key", "X-Tenant-Id"],
    allow_credentials=False)
EVAL_RESULTS = Path(__file__).parent.parent / "eval" / "results.json"


def principal(x_api_key: str = Header(default=""),
              x_tenant_id: str = Header(default="")) -> Principal:
    try:
        p = resolve_principal(x_api_key, x_tenant_id)
    except AuthError as e:
        raise HTTPException(e.status, e.code)
    set_trace_context(p.tenant_id, p.user_id, p.role)
    return p


def need(permission):
    def dep(p: Principal = Depends(principal)):
        try:
            return p.require(permission)
        except AuthError as e:
            raise HTTPException(e.status, e.code)
    return dep


class Ticket(BaseModel):
    email: EmailStr; subject: str = Field(max_length=200); message: str = Field(max_length=5000)
class Approval(BaseModel):
    approved: bool = True; note: str = ""
class RemediationIn(BaseModel):
    action: str; target: str = Field(max_length=200); trace_id: str = ""
    params: dict = {}; idempotency_key: str = Field(default="", max_length=128)


@app.get("/health")
def health():
    return {"status": "ok", "engine": "langgraph" if LANGGRAPH_AVAILABLE else "sequential-fallback",
      "rag_backend": "pgvector-hybrid" if os.getenv("DATABASE_URL") else "local-hybrid",
      "embeddings": provider_info(), "llm": llm_info(),
      "auth": auth_mode(), "checkpoint": checkpoint_mode(),
      "endpoint": EndpointAdapter().info(), "persistence": store_info()}


@app.get("/me")
def me(p: Principal = Depends(principal)):
    return p.public()


@app.post("/ticket")
def ticket(t: Ticket, p: Principal = Depends(need("ticket:create"))):
    r = run_ticket(t.email, t.subject, t.message, tenant_id=p.tenant_id, user_id=p.user_id, role=p.role)
    save_ticket(t.email, t.subject, t.message, r, tenant_id=p.tenant_id, requester=p.user_id)
    store.audit(p.tenant_id, p.user_id, p.role, "ticket.created", r["trace_id"],
                {"status": r["status"], "category": r["category"]})
    return {**r, "tenant_id": p.tenant_id}


@app.get("/tickets")
def tickets(limit: int = 50, status: str | None = None, p: Principal = Depends(principal)):
    own_only = not p.can("ticket:read_tenant")
    if own_only and not p.can("ticket:read_own"):
        raise HTTPException(403, "ticket_read_not_permitted")
    return {"tenant_id": p.tenant_id,
            "tickets": list_tickets(min(max(limit, 1), 200), status,
                                    tenant_id=p.tenant_id,
                                    requester=p.user_id if own_only else None)}


@app.post("/approve/{trace_id}")
def approve(trace_id: str, body: Approval = Approval(),
            p: Principal = Depends(need("ticket:approve"))):
    if not store.get_ticket(trace_id, p.tenant_id):
        raise HTTPException(404, "ticket_not_found_in_tenant")
    r = resume_ticket(trace_id, approved=body.approved, note=body.note)
    if "status" in r:
        update_status(trace_id, r["status"], tenant_id=p.tenant_id)
    store.audit(p.tenant_id, p.user_id, p.role, "ticket.approval", trace_id,
                {"approved": body.approved, "result": r.get("status", r.get("error"))})
    return r


@app.get("/traces")
def traces(limit: int = 100, p: Principal = Depends(need("trace:read"))):
    return {"summary": trace_summary(p.tenant_id),
            "spans": recent_spans(limit, tenant_id=p.tenant_id)}


@app.get("/traces/{trace_id}")
def trace_one(trace_id: str, p: Principal = Depends(need("trace:read"))):
    tree = trace_tree(trace_id, tenant_id=p.tenant_id)
    if not tree["spans"]:
        raise HTTPException(404, "trace_not_found_in_tenant")
    return tree


@app.get("/analytics")
def analytics(p: Principal = Depends(need("analytics:read"))):
    return tenant_analytics(p.tenant_id)


@app.get("/audit")
def audit_log(limit: int = 100, p: Principal = Depends(need("analytics:read"))):
    return {"tenant_id": p.tenant_id, "events": store.list_audit(p.tenant_id, min(limit, 500))}


@app.post("/remediations")
def remediations_create(body: RemediationIn, p: Principal = Depends(principal)):
    try:
        return propose(p, body.action, body.target, body.trace_id,
                       body.params, body.idempotency_key)
    except (AuthError, RemediationError) as e:
        raise HTTPException(e.status, e.code)


@app.get("/remediations")
def remediations_list(status: str | None = None, p: Principal = Depends(need("remediation:read"))):
    return {"tenant_id": p.tenant_id,
            "remediations": store.list_remediations(p.tenant_id, status=status)}


@app.post("/remediations/{remediation_id}/decide")
def remediations_decide(remediation_id: str, body: Approval = Approval(),
                        p: Principal = Depends(principal)):
    try:
        return decide(p, remediation_id, body.approved)
    except (AuthError, RemediationError) as e:
        raise HTTPException(e.status, e.code)


@app.get("/eval/summary")
def eval_summary(p: Principal = Depends(need("eval:read"))):
    if not EVAL_RESULTS.exists():
        return {"error": "no_eval_run_yet", "hint": "python eval/run_eval.py"}
    return json.loads(EVAL_RESULTS.read_text())
