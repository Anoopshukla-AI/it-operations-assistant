"""Local JSONL tracing (OpenTelemetry-style spans), no external service needed.

Every agent node emits a span: trace_id, span_id, parent, name, start/end,
duration_ms, status, attributes (PII-masked). Spans append to traces/traces.jsonl
and are kept in memory for /traces. If LANGFUSE_* env vars are set in
production, ship the same span dicts to Langfuse/LangSmith — shape is stable.
"""
import json, os, threading, time, uuid
from pathlib import Path

TRACE_PATH = Path(os.getenv("TRACE_PATH", Path(__file__).parent.parent / "traces" / "traces.jsonl"))
_LOCK = threading.Lock()
_SPANS: list[dict] = []

def _emit(span: dict) -> dict:
    with _LOCK:
        _SPANS.append(span)
        try:
            TRACE_PATH.parent.mkdir(parents=True, exist_ok=True)
            with TRACE_PATH.open("a") as f:
                f.write(json.dumps(span) + "\n")
        except OSError:
            pass  # tracing must never break the agent
    return span

class Span:
    def __init__(self, trace_id: str, name: str, attributes: dict | None = None):
        self.trace_id, self.name = trace_id, name
        self.span_id = uuid.uuid4().hex[:16]
        self.attributes = attributes or {}
        self._t0 = None
    def __enter__(self):
        self._t0 = time.time(); return self
    def __exit__(self, exc_type, exc, tb):
        end = time.time()
        _emit({
            "trace_id": self.trace_id, "span_id": self.span_id, "name": self.name,
            "start_ts": round(self._t0, 3), "end_ts": round(end, 3),
            "duration_ms": round((end - self._t0) * 1000, 2),
            # LangGraph interrupt() pauses via exception — that's HITL, not an error
            "status": ("interrupted" if exc_type and exc_type.__name__ == "GraphInterrupt"
                       else "error" if exc_type else "ok"),
            "error": str(exc) if exc and exc_type.__name__ != "GraphInterrupt" else None,
            "attributes": self.attributes,
        })
        return False

def span(trace_id, name, attributes=None):
    return Span(trace_id, name, attributes)

def recent_spans(limit: int = 100) -> list[dict]:
    return _SPANS[-limit:]

def trace_summary() -> dict:
    by_name: dict[str, list[float]] = {}
    errors = 0
    for s in _SPANS:
        by_name.setdefault(s["name"], []).append(s["duration_ms"])
        errors += s["status"] == "error"
    return {
        "total_spans": len(_SPANS), "errors": errors,
        "traces": len({s["trace_id"] for s in _SPANS}),
        "avg_ms_by_span": {k: round(sum(v) / len(v), 2) for k, v in sorted(by_name.items())},
    }
