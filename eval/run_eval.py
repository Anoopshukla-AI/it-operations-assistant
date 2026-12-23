"""Golden-case eval + dashboard data.

Writes eval/results.json (machine-readable, served at GET /eval/summary) and
eval/dashboard.html (static, open in browser / GitHub Pages). Exit 1 on any fail
so CI can gate merges. Metrics: pass rate, citation accuracy, HITL precision
(expected-human cases actually held), avg confidence, avg latency per case.
"""
import json, sys, time
from datetime import datetime, timezone
from pathlib import Path
sys.path.insert(0, str(Path(__file__).parent.parent))
from app.agent import run_ticket, LANGGRAPH_AVAILABLE
from app.tracing import trace_summary

HERE = Path(__file__).parent
cases = [json.loads(l) for l in (HERE / "cases.jsonl").read_text().splitlines() if l.strip()]
rows, passed = [], 0
for c in cases:
    t0 = time.time()
    r = run_ticket(c["email"], c["subject"], c["message"])
    latency_ms = round((time.time() - t0) * 1000, 2)
    status_ok = r["status"] == c["expect_status"]
    citation_ok = (c["expect_citation"] in r["citations"]) if c["expect_citation"] else None
    ok = status_ok and (citation_ok is not False)
    passed += ok
    rows.append({**c, "got_status": r["status"], "citations": r["citations"],
                 "category": r["category"], "confidence": r["confidence"],
                 "reasons": r["reasons"], "rag_backend": r["rag_backend"],
                 "latency_ms": latency_ms, "pass": ok, "trace_id": r["trace_id"]})
    print(("PASS" if ok else "FAIL"), c["name"], r["status"], r["citations"], r["reasons"], f"{latency_ms}ms")

hitl_expected = [r for r in rows if r["expect_status"] == "hitl_queue"]
cited = [r for r in rows if r["expect_citation"]]
summary = {
    "run_at": datetime.now(timezone.utc).isoformat(),
    "engine": "langgraph" if LANGGRAPH_AVAILABLE else "sequential-fallback",
    "total": len(rows), "passed": passed,
    "pass_rate": round(passed / len(rows), 3) if rows else 0,
    "citation_accuracy": round(sum(r["expect_citation"] in r["citations"] for r in cited) / len(cited), 3) if cited else None,
    "hitl_precision": round(sum(r["got_status"] == "hitl_queue" for r in hitl_expected) / len(hitl_expected), 3) if hitl_expected else None,
    "avg_confidence": round(sum(r["confidence"] for r in rows) / len(rows), 3) if rows else 0,
    "avg_latency_ms": round(sum(r["latency_ms"] for r in rows) / len(rows), 2) if rows else 0,
    "tracing": trace_summary(),
    "cases": rows,
}
(HERE / "results.json").write_text(json.dumps(summary, indent=2))

def pct(x): return "—" if x is None else f"{x*100:.0f}%"
trs = "".join(
    f"<tr><td>{'✅' if r['pass'] else '❌'} {r['name']}</td><td>{r['category']}</td>"
    f"<td>{r['got_status']}</td><td>{', '.join(r['citations']) or '—'}</td>"
    f"<td>{r['confidence']}</td><td>{r['latency_ms']} ms</td><td>{r['rag_backend']}</td></tr>"
    for r in rows)
(HERE / "dashboard.html").write_text(f"""<!doctype html><meta charset="utf-8">
<title>IT Ops Assistant — Eval Dashboard</title>
<style>body{{font-family:system-ui;background:#0b0b0f;color:#fff;margin:2rem}}
.card{{display:inline-block;background:#17171f;border:1px solid #333;border-radius:12px;padding:1rem 1.4rem;margin:.4rem}}
.card b{{font-size:1.8rem;display:block}}table{{border-collapse:collapse;margin-top:1rem}}
td,th{{border:1px solid #333;padding:.5rem .8rem;text-align:left}}</style>
<h1>IT Operations Assistant — Eval Dashboard</h1>
<p>Run {summary['run_at']} · engine: {summary['engine']} · golden cases only, no fake metrics</p>
<div class="card"><b>{passed}/{len(rows)}</b>passed ({pct(summary['pass_rate'])})</div>
<div class="card"><b>{pct(summary['citation_accuracy'])}</b>citation accuracy</div>
<div class="card"><b>{pct(summary['hitl_precision'])}</b>HITL precision</div>
<div class="card"><b>{summary['avg_latency_ms']} ms</b>avg latency</div>
<div class="card"><b>{summary['tracing']['total_spans']}</b>trace spans</div>
<table><tr><th>Case</th><th>Category</th><th>Status</th><th>Citations</th>
<th>Confidence</th><th>Latency</th><th>RAG backend</th></tr>{trs}</table>
""")
print(f"{passed}/{len(rows)} passed · dashboard: eval/dashboard.html · data: eval/results.json")
sys.exit(0 if passed == len(rows) else 1)
