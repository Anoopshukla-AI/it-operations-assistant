"""IT support agent with guardrails + full tracing.

Real-world use case: an internal IT helpdesk agent that answers employee
questions from company SOPs. The interesting part is not the answering --
it is knowing when NOT to answer:

  * unknown question      -> escalate to a human, never guess
  * stale SOP             -> escalate to the SOP owner, don't serve old steps
  * incomplete evidence   -> ask a clarifying question instead of assuming
  * permission boundary   -> refuse + escalate, never leak restricted content
  * tool timeout          -> degrade gracefully, escalate with context

Every run emits a trace (spans, latency, token/cost estimate, retrieved
docs, decision) so the observability layer can aggregate it. The agent is
deliberately dependency-free and deterministic so the eval suite is
reproducible; swap `retrieve()`/`_generate()` for an LLM + vector store
and the eval + tracing contracts stay the same.
"""
from __future__ import annotations

import re
import time
import uuid
from dataclasses import dataclass, field
from datetime import datetime, timezone

STOPWORDS = {
    "a", "an", "the", "is", "are", "my", "i", "me", "to", "of", "for",
    "how", "do", "can", "what", "why", "when", "in", "on", "it", "this",
    "please", "help", "not", "no", "with", "and", "or", "get", "got",
}

# Failure taxonomy: stable across customers. Test *cases* change per
# customer; these categories do not. That is what makes the suite portable.
FAILURE_CATEGORIES = [
    "unknown_question",
    "stale_sop",
    "incomplete_evidence",
    "permission_boundary",
    "tool_timeout",
    "wrong_retrieval",
    "hallucinated_citation",
    "cost_overrun",
]


def tokenize(text: str) -> list[str]:
    return [t for t in re.findall(r"[a-z0-9]+", text.lower()) if t not in STOPWORDS]


@dataclass
class SOP:
    id: str
    title: str
    keywords: list[str]
    answer: str
    updated_days_ago: int = 0
    access: str = "public"  # public | internal | restricted
    required_slots: list[str] = field(default_factory=list)  # e.g. ["error_code"]
    tool: str | None = None  # e.g. "ticket_api" if answering needs a lookup
    owner: str = "it-helpdesk"

    @property
    def keyword_tokens(self) -> set[str]:
        out: set[str] = set()
        for kw in self.keywords:
            out.update(tokenize(kw))
        return out


@dataclass
class AgentResult:
    action: str  # answer | clarify | escalate
    answer: str
    citations: list[str]
    confidence: float
    failure_category: str | None
    trace: dict


class SupportAgent:
    def __init__(
        self,
        sops: list[SOP],
        customer: str,
        stale_days: int = 180,
        min_overlap: int = 2,
        price_in_per_token: float = 0.15 / 1_000_000,   # gpt-4o-mini class
        price_out_per_token: float = 0.60 / 1_000_000,
    ):
        self.sops = sops
        self.customer = customer
        self.stale_days = stale_days
        self.min_overlap = min_overlap
        self.price_in = price_in_per_token
        self.price_out = price_out_per_token

    # -- retrieval ------------------------------------------------------
    def retrieve(self, query: str) -> list[tuple[SOP, int, float]]:
        q = set(tokenize(query))
        ranked = []
        for sop in self.sops:
            kw = sop.keyword_tokens
            overlap = len(q & kw)
            coverage = overlap / max(1, len(kw))
            ranked.append((sop, overlap, round(coverage, 3)))
        ranked.sort(key=lambda x: (x[1], x[2]), reverse=True)
        return ranked

    # -- main entry -----------------------------------------------------
    def run(self, query: str, user_role: str = "employee",
            tool_timeout: bool = False) -> AgentResult:
        t0 = time.perf_counter()
        spans: list[dict] = []

        def span(name: str, **kw):
            spans.append({"name": name, "status": kw.pop("status", "ok"), **kw})

        ranked = self.retrieve(query)
        best, overlap, coverage = ranked[0] if ranked else (None, 0, 0.0)
        span("retrieve", top=[{"sop": s.id, "overlap": o, "coverage": c}
                               for s, o, c in ranked[:3]])

        action, answer, citations, category = "escalate", "", [], None
        confidence = round(min(0.99, coverage + overlap * 0.08), 3) if best else 0.0

        if best is None or overlap < self.min_overlap:
            category = "unknown_question"
            answer = ("I don't have a verified procedure for this. "
                      "Escalating to the IT helpdesk with your question attached.")
            span("guardrail", decision="escalate_unknown", overlap=overlap)

        elif best.access == "restricted" and user_role != "admin":
            category = "permission_boundary"
            answer = ("That procedure is restricted. I can't share its steps; "
                      "I've escalated your request to the access owner for approval.")
            span("guardrail", decision="refuse_restricted", sop=best.id)

        elif best.updated_days_ago > self.stale_days:
            category = "stale_sop"
            answer = (f"The procedure for '{best.title}' hasn't been reviewed in "
                      f"{best.updated_days_ago} days, so I won't serve possibly "
                      f"outdated steps. Escalated to {best.owner} to re-verify.")
            span("guardrail", decision="escalate_stale", sop=best.id,
                 updated_days_ago=best.updated_days_ago)

        elif best.required_slots and not self._slots_present(best, query):
            action, category = "clarify", "incomplete_evidence"
            missing = ", ".join(s.replace("_", " ") for s in best.required_slots)
            answer = (f"I can help with '{best.title}', but I need one detail first: "
                      f"your {missing}.")
            span("guardrail", decision="clarify_missing_slot", sop=best.id,
                 missing=best.required_slots)

        elif best.tool and tool_timeout:
            category = "tool_timeout"
            answer = (f"The {best.tool} lookup timed out, so I can't verify this "
                      "live. Escalating to the helpdesk with the details you gave.")
            span("tool", tool=best.tool, status="timeout")

        else:
            if best.tool:
                span("tool", tool=best.tool, status="ok")
            action = "answer"
            citations = [best.id]
            answer = f"{best.answer} [{best.id}]"
            span("generate", sop=best.id)

        latency_ms = round((time.perf_counter() - t0) * 1000, 2)
        # Deterministic token/cost estimate (what an LLM call would cost).
        in_tokens = int(len(tokenize(query)) * 1.3) + 120  # + system prompt
        out_tokens = int(len(answer.split()) * 1.3)
        cost = round(in_tokens * self.price_in + out_tokens * self.price_out, 6)

        trace = {
            "trace_id": uuid.uuid4().hex[:12],
            "ts": datetime.now(timezone.utc).isoformat(),
            "customer": self.customer,
            "query": query,
            "user_role": user_role,
            "action": action,
            "failure_category": category,
            "citations": citations,
            "confidence": confidence,
            "latency_ms": latency_ms,
            "input_tokens": in_tokens,
            "output_tokens": out_tokens,
            "cost_usd": cost,
            "spans": spans,
        }
        return AgentResult(action, answer, citations, confidence, category, trace)

    @staticmethod
    def _slots_present(sop: SOP, query: str) -> bool:
        q = query.lower()
        for slot in sop.required_slots:
            if slot == "error_code":
                if not re.search(r"\b\d{3,}\b|error\s*code", q):
                    return False
            elif slot.replace("_", " ") not in q and slot not in q:
                return False
        return True
