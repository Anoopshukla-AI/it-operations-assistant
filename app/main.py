import json, os
from pathlib import Path
from fastapi import Depends, FastAPI
from fastapi.middleware.cors import CORSMiddleware
from pydantic import BaseModel, EmailStr
from .agent import run_ticket, resume_ticket, LANGGRAPH_AVAILABLE
from .auth import require_user, require_admin, auth_mode
from .embeddings import provider_info
from .llm import llm_info
from .store import save_ticket, update_status, list_tickets, store_info
from .tracing import recent_spans, trace_summary

app = FastAPI(title="IT Operations Assistant")
app.add_middleware(CORSMiddleware,
    allow_origins=[o.strip() for o in os.getenv("CORS_ORIGINS","*").split(",")],
    allow_methods=["*"], allow_headers=["*"])
EVAL_RESULTS = Path(__file__).parent.parent / "eval" / "results.json"

class Ticket(BaseModel):
    email: EmailStr; subject: str; message: str
class Approval(BaseModel):
    approved: bool = True; note: str = ""

@app.get("/health")
def health():
    return {"status":"ok","engine":"langgraph" if LANGGRAPH_AVAILABLE else "sequential-fallback",
      "rag_backend":"pgvector-hybrid" if os.getenv("DATABASE_URL") else "local-hybrid",
      "embeddings":provider_info(),"llm":llm_info(),"auth":auth_mode(),
      "persistence":store_info()}

@app.post("/ticket", dependencies=[Depends(require_user)])
def ticket(t: Ticket):
    r = run_ticket(t.email, t.subject, t.message)
    save_ticket(t.email, t.subject, t.message, r)
    return r

@app.get("/tickets", dependencies=[Depends(require_user)])
def tickets(limit: int = 50, status: str | None = None):
    return {"tickets": list_tickets(limit, status)}

@app.post("/approve/{trace_id}", dependencies=[Depends(require_admin)])
def approve(trace_id: str, body: Approval = Approval()):
    r = resume_ticket(trace_id, approved=body.approved, note=body.note)
    if "status" in r: update_status(trace_id, r["status"])
    return r

@app.get("/traces", dependencies=[Depends(require_admin)])
def traces(limit: int = 100):
    return {"summary": trace_summary(), "spans": recent_spans(limit)}

@app.get("/eval/summary")
def eval_summary():
    if not EVAL_RESULTS.exists():
        return {"error":"no_eval_run_yet","hint":"python eval/run_eval.py"}
    return json.loads(EVAL_RESULTS.read_text())
