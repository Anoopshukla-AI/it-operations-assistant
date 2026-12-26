"""Real LangGraph agent (StateGraph + checkpointer + HITL interrupt).

Graph: classify -> retrieve -> draft -> guardrails -> [hitl interrupt | finalize]
- Typed state (TypedDict), conditional edge after guardrails.
- Risky/low-confidence tickets pause at interrupt(); resume_ticket() continues
  the same thread with Command(resume=...) — real human-in-the-loop, not a flag.
- Checkpointer: SqliteSaver when langgraph-checkpoint-sqlite is installed
  (CHECKPOINT_DB / DB_PATH), else MemorySaver. Either way pending HITL
  state is ALSO persisted to SQLite (store.pending_approvals), so approval
  survives a restart and resume_ticket() recovers from the durable row.
- Node logic is deterministic (no LLM key) so eval is reproducible; draft_node
  is the single swap point for GPT/Claude/Gemini.
- If langgraph is not installed, falls back to the same nodes run sequentially
  (statuses identical, HITL resume unavailable) so eval still runs anywhere.
Every node emits a tracing span (app/tracing.py).
"""
import os, uuid
from typing import TypedDict
from .rag import retrieve
from .guardrails import check, mask_pii
from .mcp_tools import user_lookup
from .llm import draft_reply
from .tracing import span, set_trace_context
from .investigate import investigate
from .embeddings import provider_info

CATEGORIES = {
    "password": ["password", "locked", "login", "sign in", "forgot"],
    "vpn": ["vpn", "gateway", "remote connect", "remote connection"],
    "access": ["access", "permission", "grant", "admin"],
    "hardware": ["slow", "laptop", "disk", "battery", "ssd"],
    "software": ["outlook", "email", "sync", "install", "mailbox"],
}
# Which category each approved SOP actually answers. A retrieved SOP from a
# different category than the ticket is a mismatch, not an answer.
SOP_CATEGORY = {"SOP-001": "password", "SOP-002": "vpn", "SOP-003": "access",
                "SOP-004": "hardware", "SOP-005": "software"}

class State(TypedDict, total=False):
    email: str; subject: str; message: str; trace_id: str
    category: str; citations: list; sop: dict; draft: str
    confidence: float; needs_human: bool; reasons: list
    status: str; approval: dict; backend: str

def calibrated_confidence(top, vector_threshold):
    """Confidence from measured relevance only — never the RRF rank score.

    A hit that barely passes the relevance gate stays below the 0.6
    guardrail line (human review); only clearly-strong vector AND/OR
    lexical evidence earns auto-draft confidence. Hard cap 0.90: retrieval
    similarity alone never justifies near-certainty. No hit -> 0.30.
    """
    if not top:
        return 0.3
    vec, bm25 = top.get("vector", 0) or 0, top.get("bm25", 0) or 0
    vec_conf = 0.0
    if vec >= vector_threshold:
        norm = (vec - vector_threshold) / max(1e-9, 1.0 - vector_threshold)
        vec_conf = 0.58 + 0.32 * min(1.0, norm)
    bm25_conf = 0.52 + 0.33 * min(1.0, (bm25 - 1.8) / 6.0) if bm25 >= 1.8 else 0.0
    conf = max(vec_conf, bm25_conf)
    if vec_conf >= 0.6 and bm25_conf >= 0.6:
        conf += 0.03  # independent signals agree
    return round(min(0.90, conf), 2)


# ---- nodes (pure functions over state; shared by graph + fallback) ----
def classify(state: State) -> State:
    with span(state["trace_id"], "classify"):
        text = (state["subject"] + " " + state["message"]).lower()
        best, hits = "other", 0
        for cat, words in CATEGORIES.items():
            h = sum(1 for w in words if w in text)
            if h > hits:
                best, hits = cat, h
        return {"category": best}

def retrieve_node(state: State) -> State:
    with span(state["trace_id"], "retrieve_sop") as s:
        results = retrieve(state["subject"] + " " + state["message"])
        # Category/SOP agreement: e.g. a hardware ticket must not be answered
        # from the email SOP just because retrieval ranked it first.
        category = state.get("category", "other")
        if category != "other":
            results = [r for r in results
                       if SOP_CATEGORY.get(r["id"], category) == category]
        top = results[0] if results else None
        s.attributes.update({"hits": len(results),
                             "backend": top["backend"] if top else "none",
                             "top": top["id"] if top else None})
        confidence = calibrated_confidence(top, provider_info()["vector_threshold"])
        return {"citations": [r["id"] for r in results], "sop": top or {},
                "confidence": confidence, "backend": top["backend"] if top else "none"}

def draft_node(state: State) -> State:
    with span(state["trace_id"], "draft_reply") as sp:
        name = user_lookup(state["email"]).get("name", "there")
        sop = state.get("sop") or {}
        draft, source = draft_reply(name, state["subject"], state["message"], sop)
        sp.attributes.update({"draft_source": source})
        out = {"draft": draft, "draft_source": source}
        if not sop:
            out["confidence"] = min(state.get("confidence", 0.3), 0.4)
        return out

def guardrail_node(state: State) -> State:
    with span(state["trace_id"], "guardrails") as s:
        g = check(state["subject"] + " " + state["message"],
                  state.get("confidence", 0.0), category=state.get("category"))
        reasons = list(g["reasons"])
        if not state.get("citations"):
            reasons.append("no_relevant_sop")
        needs_human = bool(reasons)
        s.attributes.update({"needs_human": needs_human, "reasons": reasons})
        return {"needs_human": needs_human, "reasons": reasons}

def finalize_node(state: State) -> State:
    return {"status": "draft_ready"}

def hitl_node(state: State) -> State:
    from langgraph.types import interrupt
    with span(state["trace_id"], "hitl_interrupt",
              {"reasons": state.get("reasons", [])}):
        decision = interrupt({
            "trace_id": state["trace_id"], "reasons": state.get("reasons", []),
            "draft": state.get("draft", ""), "citations": state.get("citations", []),
            "question": "Approve sending this draft?",
        })
    approved = bool(decision.get("approved")) if isinstance(decision, dict) else bool(decision)
    return {"approval": decision if isinstance(decision, dict) else {"approved": approved},
            "status": "approved_and_sent" if approved else "rejected_by_human"}

def _route(state: State) -> str:
    return "hitl" if state.get("needs_human") else "finalize"

# ---- graph construction ----
_GRAPH = None
LANGGRAPH_AVAILABLE = False
_CHECKPOINT_MODE = "none"


def _make_checkpointer():
    global _CHECKPOINT_MODE
    try:
        import sqlite3
        from pathlib import Path
        from langgraph.checkpoint.sqlite import SqliteSaver
        db = os.getenv("CHECKPOINT_DB") or str(
            Path(os.getenv("DB_PATH", "data/app.db")).parent / "checkpoints.db")
        Path(db).parent.mkdir(parents=True, exist_ok=True)
        saver = SqliteSaver(sqlite3.connect(db, check_same_thread=False))
        saver.setup()
        _CHECKPOINT_MODE = "sqlite-durable"
        return saver
    except Exception:
        from langgraph.checkpoint.memory import MemorySaver
        _CHECKPOINT_MODE = "memory+pending-store"
        return MemorySaver()


def checkpoint_mode():
    return _CHECKPOINT_MODE


try:
    from langgraph.graph import StateGraph, START, END
    _b = StateGraph(State)
    _b.add_node("classify", classify)
    _b.add_node("retrieve", retrieve_node)
    _b.add_node("draft", draft_node)
    _b.add_node("guardrails", guardrail_node)
    _b.add_node("hitl", hitl_node)
    _b.add_node("finalize", finalize_node)
    _b.add_edge(START, "classify")
    _b.add_edge("classify", "retrieve")
    _b.add_edge("retrieve", "draft")
    _b.add_edge("draft", "guardrails")
    _b.add_conditional_edges("guardrails", _route, {"hitl": "hitl", "finalize": "finalize"})
    _b.add_edge("hitl", END)
    _b.add_edge("finalize", END)
    _GRAPH = _b.compile(checkpointer=_make_checkpointer())
    LANGGRAPH_AVAILABLE = True
except ImportError:
    _GRAPH = None

def _result(state: dict) -> dict:
    return {
        "trace_id": state["trace_id"], "category": state.get("category", "other"),
        "citations": state.get("citations", []),
        "confidence": round(state.get("confidence", 0.0), 2),
        "status": state.get("status", "hitl_queue" if state.get("needs_human") else "draft_ready"),
        "reasons": state.get("reasons", []), "draft": state.get("draft", ""),
        "draft_source": state.get("draft_source", "template"),
        "rag_backend": state.get("backend", "none"),
        "engine": "langgraph" if LANGGRAPH_AVAILABLE else "sequential-fallback",
        "log": mask_pii(f"{state['email']} {state['subject']}"),
        "investigation": investigate(state.get("category", "other"), state["email"],
                                      state["subject"], state["message"]),
    }

def _sequential(init):
    state = dict(init)
    for node in (classify, retrieve_node, draft_node, guardrail_node):
        state.update(node(state))
    state["status"] = "hitl_queue" if state.get("needs_human") else "draft_ready"
    if state.get("needs_human"):
        try:
            from . import store as _store
            _store.save_pending(state["trace_id"], state)
        except Exception:
            pass
    return _result(state)

def run_ticket(email, subject, message, trace_id=None, tenant_id="default", user_id="", role=""):
    """Never raises: a graph/tool failure degrades to the sequential path,
    and a total failure escalates to a human with the ticket intact."""
    trace_id = trace_id or uuid.uuid4().hex[:12]
    # Tag spans with the caller's tenant here, not only in the auth
    # dependency: contextvars set in a FastAPI dependency do not reliably
    # propagate to the sync endpoint thread, which leaked trace visibility.
    set_trace_context(tenant_id, user_id, role)
    init: State = {"email": email, "subject": subject, "message": message, "trace_id": trace_id}
    with span(trace_id, "run_ticket", {"log": mask_pii(f"{email} {subject}")}):
        try:
            if _GRAPH is not None:
                out = _GRAPH.invoke(init, {"configurable": {"thread_id": trace_id}})
                if "__interrupt__" in out:  # paused for human approval
                    snap = _GRAPH.get_state({"configurable": {"thread_id": trace_id}})
                    try:
                        from . import store as _store
                        _store.save_pending(trace_id, {**init, **snap.values})
                    except Exception:
                        pass  # ticket row still saved by caller; graph holds state
                    return _result({**init, **snap.values, "status": "hitl_queue"})
                return _result({**init, **out})
            return _sequential(init)
        except Exception as e:  # agent failure: recover, do not lose the ticket
            try:
                r = _sequential(init)
                r["status"] = "hitl_queue"
                r["reasons"] = list(r.get("reasons", [])) + ["agent_failure_recovered"]
                r["recovered_from"] = type(e).__name__
                return r
            except Exception:
                return {"trace_id": trace_id, "category": "other", "citations": [],
                        "confidence": 0.0, "status": "hitl_queue",
                        "reasons": ["agent_failure_escalated"], "draft": "",
                        "draft_source": "none", "rag_backend": "none",
                        "engine": "recovery", "log": mask_pii(f"{email} {subject}"),
                        "investigation": {"root_cause": {"likely_cause": "unknown — needs human investigation",
                            "evidence_signals": [], "confidence": 0.2,
                            "verify_with": ["gather logs/screenshot"],
                            "status": "hypothesis_not_fact"},
                            "tool_log": [], "memory": {}, "recommended_fix": None,
                            "fix_requires_approval": False}}

def _resume_from_pending(trace_id, approved, note):
    """Restart recovery: graph checkpoint gone, durable pending row remains."""
    try:
        from . import store as _store
        pending = _store.get_pending(trace_id)
    except Exception:
        pending = None
    if not pending:
        return None
    state = pending["state"]
    state["approval"] = {"approved": approved, "note": note, "recovered_after_restart": True}
    state["status"] = "approved_and_sent" if approved else "rejected_by_human"
    _store.clear_pending(trace_id)
    return _result(state)


def resume_ticket(trace_id, approved=True, note=""):
    """Resume a HITL-paused thread. Returns result dict or error dict."""
    if _GRAPH is None:
        return _resume_from_pending(trace_id, approved, note) or {"error": "not_in_queue"}
    from langgraph.types import Command
    cfg = {"configurable": {"thread_id": trace_id}}
    try:
        snap = _GRAPH.get_state(cfg)
        if not snap.values:
            return _resume_from_pending(trace_id, approved, note) or {"error": "not_in_queue"}
        if not snap.next:
            return {"error": "already_completed", "status": snap.values.get("status")}
        with span(trace_id, "hitl_resume", {"approved": approved}):
            out = _GRAPH.invoke(Command(resume={"approved": approved, "note": note}), cfg)
        try:
            from . import store as _store
            _store.clear_pending(trace_id)
        except Exception:
            pass
        return _result({**snap.values, **out})
    except Exception as e:  # checkpoint stays paused; human can retry approve
        return {"error": "resume_failed_retryable", "detail": type(e).__name__}
