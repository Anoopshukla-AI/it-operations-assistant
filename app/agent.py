"""Real LangGraph agent (StateGraph + checkpointer + HITL interrupt).

Graph: classify -> retrieve -> draft -> guardrails -> [hitl interrupt | finalize]
- Typed state (TypedDict), conditional edge after guardrails.
- Risky/low-confidence tickets pause at interrupt(); resume_ticket() continues
  the same thread with Command(resume=...) — real human-in-the-loop, not a flag.
- Checkpointer: MemorySaver locally; swap PostgresSaver when DATABASE_URL set
  (langgraph-checkpoint-postgres) for durable threads across restarts.
- Node logic is deterministic (no LLM key) so eval is reproducible; draft_node
  is the single swap point for GPT/Claude/Gemini.
- If langgraph is not installed, falls back to the same nodes run sequentially
  (statuses identical, HITL resume unavailable) so eval still runs anywhere.
Every node emits a tracing span (app/tracing.py).
"""
import uuid
from typing import TypedDict
from .rag import retrieve
from .guardrails import check, mask_pii
from .mcp_tools import user_lookup
from .llm import draft_reply
from .tracing import span

CATEGORIES = {
    "password": ["password", "locked", "login"],
    "vpn": ["vpn", "gateway", "remote connect"],
    "access": ["access", "permission", "grant", "admin"],
    "hardware": ["slow", "laptop", "disk", "battery"],
    "software": ["outlook", "email", "sync", "install"],
}

class State(TypedDict, total=False):
    email: str; subject: str; message: str; trace_id: str
    category: str; citations: list; sop: dict; draft: str
    confidence: float; needs_human: bool; reasons: list
    status: str; approval: dict; backend: str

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
        top = results[0] if results else None
        s.attributes.update({"hits": len(results),
                             "backend": top["backend"] if top else "none",
                             "top": top["id"] if top else None})
        confidence = min(0.95, 0.35 + 0.2 * (top["score"] if top else 0)) if top else 0.3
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
        g = check(state["subject"] + " " + state["message"], state.get("confidence", 0.0))
        s.attributes.update({"needs_human": g["needs_human"], "reasons": g["reasons"]})
        return {"needs_human": g["needs_human"], "reasons": g["reasons"]}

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
try:
    from langgraph.graph import StateGraph, START, END
    from langgraph.checkpoint.memory import MemorySaver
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
    _GRAPH = _b.compile(checkpointer=MemorySaver())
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
    }

def run_ticket(email, subject, message, trace_id=None):
    trace_id = trace_id or uuid.uuid4().hex[:12]
    init: State = {"email": email, "subject": subject, "message": message, "trace_id": trace_id}
    with span(trace_id, "run_ticket", {"log": mask_pii(f"{email} {subject}")}):
        if _GRAPH is not None:
            out = _GRAPH.invoke(init, {"configurable": {"thread_id": trace_id}})
            if "__interrupt__" in out:  # paused for human approval
                state = {**init, **{k: v for k, v in out.items() if k != "__interrupt__"}}
                # checkpoint holds full state; read it back for the response
                snap = _GRAPH.get_state({"configurable": {"thread_id": trace_id}})
                state = {**state, **snap.values, "status": "hitl_queue"}
                return _result(state)
            return _result({**init, **out})
        state = dict(init)
        for node in (classify, retrieve_node, draft_node, guardrail_node):
            state.update(node(state))
        state["status"] = "hitl_queue" if state.get("needs_human") else "draft_ready"
        return _result(state)

def resume_ticket(trace_id, approved=True, note=""):
    """Resume a HITL-paused thread. Returns result dict or error dict."""
    if _GRAPH is None:
        return {"error": "langgraph_not_installed"}
    from langgraph.types import Command
    cfg = {"configurable": {"thread_id": trace_id}}
    snap = _GRAPH.get_state(cfg)
    if not snap.values:
        return {"error": "not_in_queue"}
    if not snap.next:
        return {"error": "already_completed", "status": snap.values.get("status")}
    with span(trace_id, "hitl_resume", {"approved": approved}):
        out = _GRAPH.invoke(Command(resume={"approved": approved, "note": note}), cfg)
    return _result({**snap.values, **out})
